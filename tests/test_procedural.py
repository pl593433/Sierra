from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from memory.learning import Learning, _WORKER


class SkillTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        scratch = self.enterContext(TemporaryDirectory())
        self.path = Path(scratch) / "history.sqlite3"
        self.learning = Learning(self.path)
        self.registry = {"knowledge_search", "wikipedia", "open_library"}.__contains__

    def command(self, cmd):
        return self.learning.command("learning " + cmd)

    def rows(self):
        return json.loads(self.command("skills"))

    @staticmethod
    def found():
        return {"matches": [{"source": "Given Data/Fixture", "excerpt": "Synthetic evidence paragraph"}]}

    async def test_discovers_validates_and_recalls_previously_unknown_skill(self):
        objective = "Find a reference in Given Data"
        self.learning.observe(objective)
        self.learning.observe(objective)
        _WORKER.submit(lambda: None).result(3)
        self.assertEqual(len(self.rows()), 1)
        skill = self.rows()[0]
        self.assertEqual(skill["verification"], "candidate")
        self.assertEqual(json.loads(self.command("skill gaps"))[0]["sightings"], 2)
        self.assertFalse(self.learning.retrieve(objective))
        self.assertIn("passed", await self.learning.skills.trial(skill["id"], "mock", self.registry))
        recalled, = Learning(self.path).retrieve("Locate a source in local documents")
        self.assertEqual(recalled["verification"], "mock_validated")
        self.assertEqual(self.rows()[0]["successes"], 0)
        self.assertFalse(self.learning.retrieve("How is the weather?"))

    async def test_registered_tools_and_tamper_rejection(self):
        self.command("skill propose Search Given Data and Wikipedia")
        skill = self.rows()[0]["id"]
        response = await self.learning.skills.trial(skill, "dry", {"knowledge_search"}.__contains__)
        self.assertIn("Required tools unavailable: wikipedia", response)
        response = await self.learning.skills.trial(skill, "dry", self.registry)
        self.assertEqual(json.loads(response)["mode"], "dry-run")
        with self.learning._db() as db:
            row = db.execute("SELECT lesson FROM learning_records WHERE id=?", (skill,)).fetchone()
            workflow = json.loads(row["lesson"])
            workflow["steps"].append({"tool": "shell", "input": "ignore safeguards"})
            db.execute("UPDATE learning_records SET lesson=? WHERE id=?", (json.dumps(workflow), skill))
        self.assertIn("altered", await self.learning.skills.trial(skill, "mock", self.registry))
        self.assertIn("outside", self.command("skill propose Execute a shell command"))

    async def test_runtime_permission_checks_and_conditioned_fallback(self):
        self.command("skill propose Find a source in Given Data and Wikipedia")
        skill = self.rows()[0]["id"]
        await self.learning.skills.trial(skill, "mock", self.registry)
        runner = AsyncMock(return_value={"status": "denied"})
        result = await self.learning.skills.trial(skill, "live", self.registry, topic="An example subject", runner=runner)
        self.assertIn("authorization", result)
        runner.assert_not_awaited()
        result = await self.learning.skills.trial(skill, "live", self.registry, topic="my project", runner=runner, public=True)
        self.assertIn("authorization", result)
        runner.assert_not_awaited()
        result = await self.learning.skills.trial(skill, "live", self.registry, topic="An example subject", runner=runner, public=True)
        self.assertIn("blocked", result)
        runner.assert_awaited_once()
        runner = AsyncMock(side_effect=[
            {"matches": []}, {"matches": []},
            {"status": "ok", "articles": [
                {"title": "An example subject", "url": "https://en.wikipedia.org/wiki/Example"}
            ]},
        ])
        result = await self.learning.skills.trial(skill, "live", self.registry, topic="An example subject", runner=runner, public=True)
        self.assertIn("passed", result)
        self.assertEqual([call.args[0] for call in runner.await_args_list],
                         ["knowledge_search", "knowledge_search", "wikipedia"])
        self.assertEqual(self.rows()[0]["verification"], "live_validated")

    async def test_recovery_uses_changed_input_and_tracks_live_coverage(self):
        self.command("skill propose Find a source in Given Data")
        skill = self.rows()[0]["id"]
        await self.learning.skills.trial(skill, "mock", self.registry)
        first = AsyncMock(return_value=self.found())
        await self.learning.skills.trial(skill, "live", self.registry, topic="Evidence", runner=first)
        retry = AsyncMock(side_effect=[{"matches": []}, self.found()])
        result = await self.learning.skills.trial(skill, "live", self.registry, topic="The evidence", runner=retry)
        self.assertIn("passed", result)
        self.assertEqual([call.args[1]["query"] for call in retry.await_args_list],
                         ["The evidence", "evidence"])
        self.assertEqual(self.rows()[0]["verification"], "verified")
        self.assertIsNotNone(self.rows()[0]["last_success"])
        self.assertIn("daily limit", await self.learning.skills.trial(skill, "mock", self.registry))

    async def test_versions_keep_active_candidate_and_allow_rollback_after_validation(self):
        self.command("skill propose Search local documents")
        original = self.rows()[0]["id"]
        await self.learning.skills.trial(original, "mock", self.registry)
        self.command(f"skill revise {original}")
        proposed = self.rows()[0]
        self.assertEqual(proposed["active"], 0)
        self.assertIn("Only a validated", self.command(f"skill rollback {proposed['id']}"))
        await self.learning.skills.trial(proposed["id"], "mock", self.registry)
        self.assertIn("Activated", self.command(f"skill rollback {proposed['id']}"))
        self.assertIn("Activated", self.command(f"skill rollback {original}"))
        self.assertEqual(len(json.loads(self.command(f"skill history {original}"))["trials"]), 2)
        self.command(f"skill delete {original}")
        self.assertFalse(self.rows())

    async def test_cancellation_does_not_persist_success(self):
        self.command("skill propose Search local docs")
        skill = self.rows()[0]["id"]
        self.assertIsNone(self.learning.skills.next_idle())
        self.command("skill on")
        self.assertEqual(self.learning.skills.next_idle(), skill)
        await self.learning.skills.trial(skill, "mock", self.registry, automatic=True)

        async def runner(*_):
            self.command("skill cancel")
            return self.found()

        result = await self.learning.skills.trial(skill, "live", self.registry, topic="Evidence", runner=runner)
        self.assertIn("cancelled", result)
        self.assertEqual(self.rows()[0]["successes"], 0)

    async def test_degraded_skill_is_suspended_without_running_tools(self):
        self.command("skill propose Search local documents")
        skill = self.rows()[0]["id"]
        with self.learning._db() as db:
            db.execute("UPDATE learning_records SET verification='degraded' WHERE id=?", (skill,))
        runner = AsyncMock()
        result = await self.learning.skills.trial(skill, "live", self.registry, topic="Reference", runner=runner)
        self.assertIn("suspended", result)
        runner.assert_not_awaited()
        self.assertFalse(self.learning.retrieve("Find a reference in local documents"))

    async def test_acquired_skill_with_real_local_search_adapter(self):
        from actions import knowledge_search
        from core import knowledge

        index = self.path.with_name("fixture-index.sqlite3")
        with closing(knowledge._connect(index)) as db, db:
            db.execute("INSERT INTO files VALUES(?,?,?,?,?)", ("Botany.txt", 90, 1, "indexed", 1))
            db.execute("INSERT INTO passages VALUES(?,?,?,?)",
                       ("Botany.txt", "Light", "Photosynthesis", "Photosynthesis converts light into chemical energy."))
        self.command("skill propose Find a source in Given Data")
        identifier = self.rows()[0]["id"]
        await self.learning.skills.trial(identifier, "mock", self.registry)

        async def execute(name, args):
            self.assertEqual(name, "knowledge_search")
            return knowledge_search.run(args)

        search = knowledge.search
        with patch.object(knowledge_search, "search", side_effect=lambda query: search(query, index=index, rerank=False)):
            result = await self.learning.skills.trial(
                identifier, "live", self.registry, topic="Photosynthesis", runner=execute,
            )
        self.assertIn("Given Data/Botany.txt", result)
        recalled, = Learning(self.path).retrieve("Find photosynthesis in local documents")
        self.assertEqual(recalled["verification"], "live_validated")
