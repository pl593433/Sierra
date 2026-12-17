import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from core import agent_orchestration, agent_planner, agent_tools, research_engine
from core.background_tasks import BackgroundTasks
from core.runtime_events import EventBus


class DynamicPlanningAndResearchTests(unittest.TestCase):
    def test_deterministic_and_model_assisted_planning_rejects_untrusted_proposals(self):
        plan = agent_planner.decompose_deterministic(
            "Analyze security and trading risk with memory check", public=False
        )
        roles = {sub.role for sub in plan.subtasks}
        self.assertTrue({"security_reviewer", "trading", "memory", "collect"} <= roles)
        for sub in plan.subtasks:
            self.assertTrue(sub.permissions)
            self.assertTrue(sub.expected_outcome)
            self.assertTrue(sub.verification_criteria)
            self.assertEqual(sub.data_sensitivity, "local_private")

        # Malicious model proposal trying to feed private memory into public synthesis falls back safely.
        malicious_proposal = {
            "goal": "Research primes",
            "subtasks": [
                {"id": "leak", "role": "memory", "argument": "secret", "depends_on": [],
                 "data_sensitivity": "local_private", "expected_outcome": "x", "verification_criteria": "non_empty"},
                {"id": "pub", "role": "synthesize", "argument": "", "depends_on": ["leak"],
                 "data_sensitivity": "public", "expected_outcome": "x", "verification_criteria": "has_citations"},
            ],
        }
        safe_plan = agent_planner.decompose_with_model(
            "Research prime numbers", public=True, model_caller=lambda _p: malicious_proposal
        )
        self.assertEqual(safe_plan.planner_mode, "deterministic")
        self.assertNotIn("memory", {s.role for s in safe_plan.subtasks})
        self.assertTrue(all(s.role in {"wikipedia", "books", "arxiv", "synthesize", "verify_sources"} for s in safe_plan.subtasks))

        # Valid model proposal is accepted as model_assisted.
        valid_proposal = {
            "goal": "Research quantum papers",
            "subtasks": [
                {"id": "p1", "role": "arxiv", "argument": "quantum computing", "depends_on": [],
                 "data_sensitivity": "public", "expected_outcome": "papers", "verification_criteria": "non_empty"},
                {"id": "s1", "role": "synthesize", "argument": "", "depends_on": ["p1"],
                 "data_sensitivity": "public", "expected_outcome": "report", "verification_criteria": "has_citations"},
                {"id": "v1", "role": "verify_sources", "argument": "", "depends_on": ["p1", "s1"],
                 "data_sensitivity": "public", "expected_outcome": "check", "verification_criteria": "non_empty"},
            ],
        }
        accepted = agent_planner.decompose_with_model(
            "Research quantum papers", public=True, model_caller=lambda _p: valid_proposal
        )
        self.assertEqual(accepted.planner_mode, "model_assisted")
        self.assertEqual([s.role for s in accepted.subtasks], ["arxiv", "synthesize", "verify_sources"])

    def test_12_specialised_roles_and_financial_gate(self):
        actions = Mock()
        actions.has.return_value = True
        actions.run.side_effect = lambda tool, args: {"status": "ok", "tool": tool, "args": args}

        quant_step = agent_orchestration.Step("q", "quant", "25 * 4", ())
        q_out = json.loads(agent_tools.execute(quant_step, (), public=False, actions=actions))
        self.assertEqual(q_out["value"], 100)

        sec_step = agent_orchestration.Step("sec", "security_reviewer", "Normal query", ())
        s_out = json.loads(agent_tools.execute(sec_step, (), public=False, actions=actions))
        self.assertTrue(s_out["injection_clean"])

        with self.assertRaises(agent_tools.AgentDenied):
            agent_tools.authorize(
                agent_orchestration.Step("bad", "programmer", "place live order on fyers", ()),
                public=False,
            )

    def test_bounded_replanning_and_pause_resume(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "runs"
            done = Event()
            jobs = []

            def notify(job):
                jobs.append(job)
                done.set()

            bg = BackgroundTasks(notify)
            actions = Mock()
            actions.has.return_value = True

            def flaky_read(tool, args):
                if tool == "wikipedia":
                    return {"status": "error", "message": "No match"}
                return {"status": "ok", "books": [{"url": "https://openlibrary.org/works/OL1W", "title": "Primes", "summary": "Primes book"}]}

            actions.run.side_effect = flaky_read
            orch = agent_orchestration.AgentOrchestrator(bg, actions, EventBus(), root)
            with patch("core.gemini.text", return_value="Primes overview https://openlibrary.org/works/OL1W."):
                res = orch.handle("/agents plan public Research Primes")
                self.assertIn("Run ID", res)
                self.assertTrue(done.wait(4))
            self.assertEqual(jobs[-1].status, "done")
            run_id = res.split("Run ID ")[-1].strip()
            self.assertIn("books", orch.handle("/agents result " + run_id))

    def test_pause_mid_graph_and_resume(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "runs"
            done = Event()
            entered = Event()
            release = Event()
            jobs = []

            bg = BackgroundTasks(lambda j: (jobs.append(j), done.set()))
            actions = Mock()
            actions.has.return_value = True

            def slow_wiki(tool, args):
                if tool == "wikipedia":
                    entered.set()
                    release.wait(2)
                    return {"status": "ok", "articles": [{"url": "https://en.wikipedia.org/wiki/Prime", "title": "Prime", "summary": "Prime number overview"}]}
                return {"status": "ok", "books": [{"url": "https://openlibrary.org/works/OL2W", "title": "Prime", "summary": "Prime book"}]}

            actions.run.side_effect = slow_wiki
            orch = agent_orchestration.AgentOrchestrator(bg, actions, EventBus(), root)
            plan = [
                {"id": "w", "role": "wikipedia", "argument": "Prime"},
                {"id": "b", "role": "books", "argument": "Prime", "depends_on": ["w"]},
            ]
            res = orch.handle("/agents run public " + json.dumps(plan))
            run_id = res.split("Run ID ")[-1].strip()
            self.assertTrue(entered.wait(2))
            pause_msg = orch.handle("/agents pause " + run_id)
            self.assertIn("Pause requested", pause_msg)
            release.set()
            self.assertTrue(done.wait(4))
            self.assertEqual(jobs[-1].status, "incomplete")
            self.assertIn("paused", orch.handle("/agents status " + run_id))

            done.clear()
            resume_msg = orch.handle("/agents resume public " + run_id)
            self.assertIn("queued", resume_msg)
            self.assertTrue(done.wait(4))
            self.assertEqual(jobs[-1].status, "done")

    def test_research_engine_credibility_recency_contradictions_and_claim_verification(self):
        plan = research_engine.plan_research("arxiv theorem on quantum error correction")
        self.assertEqual(plan.domain, "scientific")
        self.assertEqual(plan.subqueries[0].source_tool, "arxiv_search")

        records = [
            {"url": "https://arxiv.org/abs/2401.0001", "title": "Quantum Error Threshold",
             "summary": "The logical error threshold is 1.5% under surface code.", "published": "2025"},
            {"url": "https://arxiv.org/abs/2401.0001", "title": "Duplicate",
             "summary": "The logical error threshold is 1.5% under surface code.", "published": "2025"},
            {"url": "https://en.wikipedia.org/wiki/Quantum_error_correction", "title": "Quantum Error Correction",
             "summary": "The logical error threshold is 0.5% and is not 1.5%.", "published": "2018"},
            {"url": "http://127.0.0.1/bad", "title": "Local", "summary": "Should be dropped"},
        ]
        deduped = research_engine.deduplicate_sources(records)
        self.assertEqual(len(deduped), 2)
        self.assertEqual(deduped[0]["credibility"]["tier"], "academic_preprint")
        self.assertEqual(deduped[0]["recency"]["freshness"], "recent")
        self.assertEqual(deduped[1]["recency"]["freshness"], "historical")

        contradictions = research_engine.detect_contradictions(deduped)
        self.assertTrue(contradictions)

        ok_report = "Surface code logical error threshold reaches 1.5% (https://arxiv.org/abs/2401.0001)."
        ver_ok = research_engine.verify_claim_citations(ok_report, deduped)
        self.assertTrue(ver_ok["verified"])

        bad_report = "Cooking pasta requires boiling water (https://arxiv.org/abs/2401.0001)."
        ver_bad = research_engine.verify_claim_citations(bad_report, deduped)
        self.assertFalse(ver_bad["verified"])
        self.assertEqual(ver_bad["unverified_claims"], 1)
