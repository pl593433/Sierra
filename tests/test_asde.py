"""Persistent ASDE unit tests and opt-in live sandbox acceptance checks."""

from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from core import asde_engine, asde_state, asde_workspace, local_data
from core.asde_actions import dispatch
from core.background_tasks import BackgroundTasks


class DevelopmentFixture(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix="sierra-asde-"))
        self.base = Path(folder).resolve()
        self.enterContext(patch.object(local_data, "DATA_DIR", self.base / "Sierra Data"))
        self.enterContext(patch.dict(os.environ, {
            "SIERRA_VSCODE_HOME": str(self.base / "bridge"),
            "SIERRA_SKILL_SOURCE": str(self.base / "skillrepo"),
            "SIERRA_SKILL_STATE": str(self.base / "SkillEngine"),
        }))
        self.background = BackgroundTasks(lambda _job: None)

    def start(self, *, template="static", name="Sample", preview=False):
        return asde_state.start("Build a local sample website and test browser assets.",
                                template=template, name=name, preview=preview)


class DevelopmentTests(DevelopmentFixture):
    def test_requirements_distinguish_user_constraints_from_defaults(self):
        result = asde_engine.requirements("Build a website. Publish nowhere; use SQLite and test validation.")
        self.assertIn("Publish nowhere", result["explicit"]["deployment"])
        self.assertIn("Use local development infrastructure.", result["inferred"]["deployment"])

    def test_resolves_managed_projects_and_prevents_traversal(self):
        first = self.start()
        second = self.start()
        self.assertEqual((first.name, second.name), ("Sample", "Sample-2"))
        self.assertEqual(asde_state.resolve("Sample 2"), second)
        with self.assertRaises(asde_state.DevelopmentError):
            asde_state.resolve("../Sample")

    def test_plan_orders_dependencies_and_rejects_cycles_and_conflicts(self):
        session = asde_state.load(self.start())
        primary = {"id": "first", "objective": "Page", "files": ["index.html"], "depends_on": []}
        followup = {"id": "last", "objective": "Update", "files": ["index.html"], "depends_on": ["first"]}
        raw = {"tasks": [followup, primary], "technology": "static", "architecture": "Static layout"}
        self.assertEqual([task["id"] for task in asde_engine.validate_plan(raw, session)[0]], ["first", "last"])
        followup["depends_on"] = []
        with self.assertRaisesRegex(asde_state.DevelopmentError, "Overlapping"):
            asde_engine.validate_plan(raw, session)
        followup["depends_on"] = ["first"]
        primary["depends_on"] = ["last"]
        with self.assertRaisesRegex(asde_state.DevelopmentError, "cycle"):
            asde_engine.validate_plan(raw, session)

    def test_planner_retries_once_when_it_includes_a_protected_file(self):
        from types import SimpleNamespace

        root = self.start(template="auto")
        base = {"technology": "static", "architecture": "Static page"}
        bad = {**base, "tasks": [{"id": "Task 1", "objective": "Page",
                                  "files": [".gitignore", "index.html"], "depends_on": []}]}
        good = {**base, "tasks": [
            {"id": "Task 2", "objective": "Styles", "files": ["styles.css"], "depends_on": ["Task 1"]},
            {"id": "Task 1", "objective": "Page", "files": ["index.html"], "depends_on": []},
        ]}
        with patch("core.gemini.call", side_effect=[
            SimpleNamespace(text=json.dumps(bad)), SimpleNamespace(text=json.dumps(good)),
        ]) as call:
            asde_engine._plan(root, asde_state.load(root))
        saved = asde_state.load(root)
        self.assertEqual([task["id"] for task in saved["plan"]], ["task-1", "task-2"])
        self.assertEqual(saved["model_calls"], 2)
        self.assertIn("protected path", call.call_args.args[0])
        self.assertIn("response_schema", call.call_args.kwargs["config"])

    def test_resumes_blocked_portfolio_in_same_folder_with_no_model_call(self):
        root = asde_state.start("Ek professional responsive portfolio website banao. "
                                "Dark theme aur About, Skills, Projects, Contact sections add karo.",
                                name="Saved Portfolio", preview=False)
        session = asde_state.load(root)
        session["error"] = "A task contains invalid IDs, dependencies, or target files."
        session["model_calls"] = 1
        asde_state.transition(root, session, "blocked", session["error"])
        with (patch.object(asde_engine, "_model", side_effect=AssertionError("Portfolio called the provider")),
              patch.object(asde_engine, "_verify", return_value={"build": {"status": "passed"},
                            "tests": {"status": "passed"}, "preview": {"status": "not_requested"}})):
            result = asde_engine.run(root, self.background)
        self.assertEqual(result["stage"], "completed", result)
        self.assertEqual(result["path"], str(root))
        saved = asde_state.load(root)
        self.assertEqual(saved["resolved_template"], "portfolio")
        self.assertEqual(saved["model_calls"], 1)
        body = (root / "index.html").read_text()
        for section in ("about", "skills", "projects", "contact"):
            self.assertIn(f'id="{section}"', body)
        self.assertEqual(list(local_data.projects_directory().iterdir()), [root])

    def test_react_source_only_plan_creates_both_build_files(self):
        root = asde_state.start("Build a React portfolio website.", name="React Portfolio", preview=False)
        task = {"id": "client", "objective": "Create the React entry", "files": ["src/main.jsx"], "depends_on": []}
        plan = {"technology": "vite", "architecture": "React frontend", "tasks": [task]}
        source = ("import React from 'react';\nimport {createRoot} from 'react-dom/client';\n"
                  "createRoot(document.getElementById('root')).render(<h1>Portfolio</h1>);\n")
        with patch.object(asde_engine, "_model", side_effect=[
            dict(plan, technology="static"), plan, [{"path": "src/main.jsx", "text": source}],
        ]) as model:
            result = asde_engine.run(root, self.background)
        self.assertIn("React-capable build", model.call_args_list[1].args[0])
        self.assertIn("local npm dependencies", result["error"])
        package = json.loads((root / "package.json").read_text())
        self.assertIn("vite", package["devDependencies"])
        self.assertIn("react", package["dependencies"])
        self.assertIn("start", package["scripts"])
        self.assertIn('src="/src/main.jsx"', (root / "index.html").read_text())
        self.assertEqual((root / "src/main.jsx").read_text(), source)
        session = asde_state.load(root)
        self.assertEqual(set(session["owned"]), {"package.json", "index.html", "src/main.jsx"})
        self.assertEqual(session["completed"], ["client"])

    def test_portfolio_uses_local_plan_when_provider_is_unavailable(self):
        intent = "Ek professional responsive portfolio website banao. Dark theme aur smooth animations add karo."
        for saved_failure in (False, True):
            with self.subTest(saved_failure=saved_failure):
                root = asde_state.start(intent, name="Offline Portfolio", preview=False)
                if saved_failure:
                    session = asde_state.load(root)
                    asde_state.transition(root, session, "blocked", asde_engine._PROVIDER_UNAVAILABLE)
                with patch("core.gemini.call", return_value=None) as provider:
                    asde_engine._plan(root, asde_state.load(root))
                saved = asde_state.load(root)
                self.assertEqual(saved["resolved_template"], "portfolio")
                self.assertEqual(provider.call_count, 0 if saved_failure else 1)
                self.assertIn("index.html", saved["plan"][0]["files"])

    def test_named_dark_portfolio_routes_without_provider(self):
        request = ("Ek professional responsive portfolio website banao. Premium dark theme, About, Skills, "
                   "Projects aur Contact sections add karo. Projects folder mein Portfolio naam ka separate project create karo.")
        with patch("core.asde_actions._queue", return_value={}) as queue:
            self.assertEqual(dispatch("start", {"request": request}, background=self.background)["status"], "ok")
        root = queue.call_args.args[0]
        self.assertEqual(root.name, "Portfolio")
        state = asde_state.load(root)
        with patch.object(asde_engine, "_model", side_effect=AssertionError("unexpected model")):
            asde_engine._plan(root, state)
            page = asde_engine._generate(root, state, state["plan"][0])
        self.assertEqual(state["technology"], "static")
        self.assertEqual({item["path"] for item in page}, {"styles.css", "app.js", "index.html"})
        self.assertIn("canvas", page[0]["text"])

    def test_generation_constrains_paths_and_rejects_wrong_entry(self):
        root = self.start(template="auto")
        state = asde_state.load(root)
        state.update(technology="vite", architecture="Vite", skill_guidance="")
        task = {"id":"ui", "objective":"Page", "files":["src/main.js", "src/style.css"]}
        with patch.object(asde_engine, "_model", return_value=[{"path":"src/main.tsx", "text":"wrong"}]) as model:
            with self.assertRaisesRegex(asde_state.DevelopmentError, "scope"):
                asde_engine._generate(root, state, task)
        schema = model.call_args.kwargs["schema"]
        self.assertEqual(schema["items"]["properties"]["path"]["enum"], task["files"])
        self.assertFalse((root / "src").exists())

    def test_development_lease_excludes_other_writers(self):
        project = self.start()
        with asde_state.hold(project):
            with self.assertRaisesRegex(asde_state.DevelopmentError, "already owns"):
                with asde_state.hold(project):
                    pass

    def test_generated_paths_reject_links_and_edited_files(self):
        root = self.start()
        outside = self.base / "outside.js"
        outside.write_text("outside")
        (root / "app.js").symlink_to(outside)
        with self.assertRaises(OSError):
            asde_workspace.read(root, "app.js")
        with self.assertRaises(asde_state.DevelopmentError):
            asde_workspace.read(root, "../outside.js")
        self.assertEqual(outside.read_text(), "outside")

    def test_rollback_refuses_user_edit(self):
        root = self.start()
        session = asde_state.load(root)
        asde_engine._pending(root, session, [{"path": "index.html", "text": "<main>first</main>"}], "page")
        (root / "index.html").write_text("<main>user edit</main>")
        with self.assertRaisesRegex(asde_state.DevelopmentError, "user change"):
            asde_workspace.rollback_last(root, session)

    def test_rollback_requires_existing_confirmation(self):
        root = self.start()
        session = asde_state.load(root)
        asde_engine._pending(root, session, [{"path": "index.html", "text": "<main>first</main>"}], "page")
        result = dispatch("rollback", {"project": root.name})
        self.assertIn("interface", result["data"]["message"])
        self.assertTrue((root / "index.html").exists())

    def test_resumes_persisted_write_without_modifying_it_twice(self):
        root = self.start()
        session = asde_state.load(root)
        session["pending"] = asde_workspace.prepare(root, session, [{"path": "index.html", "text": "Written"}])
        session["pending_task"] = "page"
        asde_state.save(root, session)
        (root / "index.html").write_text("Written")
        with patch("core.asde_workspace._write", side_effect=AssertionError("repeated write")):
            asde_engine._apply(root, asde_state.load(root))
        self.assertEqual(asde_state.load(root)["completed"], ["page"])
        self.assertEqual((root / "index.html").read_text(), "Written")

    def test_pause_resume_and_cancel_persist_control(self):
        root = self.start()
        dispatch("pause", {"project": root.name})
        self.assertEqual(asde_engine.run(root, self.background)["stage"], "paused")
        dispatch("cancel", {"project": root.name})
        self.assertEqual(asde_state.load(root)["stage"], "cancelled")
        self.assertEqual(dispatch("resume", {"project": root.name})["status"], "error")

    def test_blocks_on_provider_failure_without_reporting_completion(self):
        root = self.start(template="auto")
        with patch("core.gemini.call", return_value=None):
            result = asde_engine.run(root, self.background)
        self.assertEqual(result["stage"], "blocked")
        self.assertEqual(asde_state.load(root)["model_calls"], 1)
        self.assertIn("provider", result["error"])

    def test_financial_execution_denied_before_creation(self):
        result = dispatch("start", {"request": "Build a website to place live orders through Fyers"})
        self.assertEqual(result["status"], "error")
        self.assertFalse(local_data.projects_directory().exists())

    def test_no_verified_lesson_from_unverified_project(self):
        root = self.start()
        with patch("core.prog_learning.record_lesson") as record:
            result = dispatch("learn", {"project": root.name, "lesson": "An unverified idea."})
        record.assert_not_called()
        self.assertEqual(result["status"], "error")

    def test_uses_approved_sdie_versions_without_executing_their_instructions(self):
        from zipfile import ZipFile
        from core.skill_actions import dispatch as skills
        from core.skill_sources import directories

        source, _ = directories()
        with ZipFile(source / "skills.zip", "w") as archive:
            archive.writestr("website/ui/SKILL.md", "---"
                             "\nname: Responsive website\ndescription: Design responsive website assets.\n"
                             "categories: [frontend]\nlicense: MIT\n---\n# Website\nUse semantic HTML.")
        self.assertEqual(skills("scan")["status"], "ok")
        identifier = skills("list")["data"]["items"][0]["id"]
        root = self.start()
        session = asde_state.load(root)
        asde_engine._plan(root, session)
        self.assertEqual(session["skills"], [])
        self.assertEqual(skills("approve", {"id": identifier})["status"], "ok")
        asde_engine._plan(root, session)
        self.assertEqual(session["skills"], [identifier])
        self.assertNotIn("Use semantic HTML", session["skill_guidance"])

    def test_default_text_commands(self):
        from core.vscode_intent import parse

        self.assertEqual(parse("Sierra, project ki progress batao")[0], "asde_status")
        self.assertEqual(parse("Sierra, project check karo"), ("asde_status", {}))
        self.assertEqual(parse("Sierra, ek professional portfolio website banao")[0], "asde_start")

    def test_existing_edit_requires_targeted_unique_text_and_editor_revision(self):
        root = self.start()
        session = asde_state.load(root)
        session["existing"] = True
        session["targets"] = ["styles.css"]
        raw = "body { color: black; }\n"
        session["initial"] = {"styles.css": asde_workspace.checksum(raw)}
        document = {"text": raw, "dirty": False, "version": 7, "revision": "before"}
        def editor(location, operation, args=None):
            self.assertEqual(location, root)
            match operation:
                case "read_file":
                    return dict(document)
                case "apply_edit":
                    change = args["changes"][0]
                    self.assertEqual((change["version"], change["revision"]), (7, "before"))
                    document.update(text=raw.replace("black", "blue"), version=8, revision="after", dirty=True)
                    return {"checkpoint": "fixture-token"}
                case "save_file":
                    self.assertEqual(args["revision"], "after")
                    document["dirty"] = False
                    return {"saved": "styles.css"}
                case _:
                    self.fail(operation)
        with patch.object(asde_workspace, "request", side_effect=editor), patch.object(asde_workspace, "need_bridge"):
            asde_engine._pending(root, session, [{"path": "styles.css", "find": "black", "replace": "blue"}], "edit")
        self.assertIn("blue", document["text"])
        self.assertEqual(asde_state.load(root)["checkpoints"][0]["changes"][0]["token"], "fixture-token")


@unittest.skipUnless(os.getenv("SIERRA_ASDE_LIVE") == "1", "Requires the real macOS sandbox and loopback.")
class LiveDevelopmentTests(DevelopmentFixture):
    def test_static_website_preview_http_tests_and_documentation(self):
        from core.vscode_process import manager

        root = self.start(preview=True)
        result = asde_engine.run(root, self.background)
        self.assertEqual(result["stage"], "completed", result)
        preview = result["verification"]["preview"]
        url = urlsplit(preview["url"])
        try:
            with closing(http.client.HTTPConnection(url.hostname, url.port, timeout=2)) as client:
                client.request("GET", "/")
                response = client.getresponse()
                self.assertEqual(response.status, 200)
                self.assertIn(b'id="theme"', response.read())
            self.assertEqual(result["verification"]["tests"]["status"], "passed")
            self.assertTrue((root / "SIERRA-DEVELOPMENT.md").is_file())
        finally:
            manager().status(root, preview["process_id"], stop=True, server=True)

    def test_backend_runs_wsgi_api_unittest(self):
        root = self.start(template="python-api")
        result = asde_engine.run(root, self.background)
        self.assertEqual(result["stage"], "completed", result)
        self.assertIn("Ran 3 tests", result["verification"]["tests"]["stderr"])

    def test_debugging_repairs_implementation_and_preserves_test(self):
        root = self.start(template="auto")
        plan = {"technology": "python", "architecture": "One calculation with a regression test.", "tasks": [
            {"id": "module", "objective": "Create calculator", "files": ["answer.py"], "depends_on": []},
            {"id": "tests", "objective": "Verify calculator", "files": ["tests/test_answer.py"], "depends_on": ["module"]},
        ]}
        test = "import unittest\nfrom answer import answer\n\nclass Answer(unittest.TestCase):\n    def test_answer(self):\n        self.assertEqual(answer(), 42)\n"
        model_outputs = [
            plan, [{"path": "answer.py", "text": "def answer():\n    return 41\n"}],
            [{"path": "tests/test_answer.py", "text": test}],
            [{"path": "answer.py", "text": "def answer():\n    return 42\n"}],
        ]
        with patch.object(asde_engine, "_model", side_effect=model_outputs):
            result = asde_engine.run(root, self.background)
        self.assertEqual(result["stage"], "completed", result)
        self.assertEqual(asde_state.load(root)["retries"], 1)
        self.assertEqual((root / "tests" / "test_answer.py").read_text(), test)

    def test_restart_recovers_verified_files_without_a_model(self):
        project = self.start()
        session = asde_state.load(project)
        asde_engine._plan(project, session)
        task = session["plan"][0]
        from core.asde_templates import files

        asde_engine._pending(project, session, files("static", task["id"], project.name), task["id"])
        saved = (project / "index.html").stat().st_mtime_ns
        result = dispatch("resume", {"project": project.name})
        self.assertEqual(result["data"]["stage"], "completed", result)
        self.assertEqual((project / "index.html").stat().st_mtime_ns, saved)

    @unittest.skipUnless(os.getenv("SIERRA_ASDE_VITE") == "1", "Requires the cached frontend packages.")
    def test_vite_build_node_test_and_preview_cleanup(self):
        root = self.start(template="auto")
        plan = {"technology": "vite", "architecture": "An isolated Vite React fixture.", "tasks": [
            {"id": "client", "objective": "Create React entry", "files": ["src/main.jsx"], "depends_on": []},
            {"id": "tests", "objective": "Test the selected React package", "files": ["client.test.mjs"], "depends_on": ["client"]},
        ]}
        model_outputs = [
            plan, [{"path": "src/main.jsx", "text": "import React from 'react'; import {createRoot} from 'react-dom/client'; createRoot(document.querySelector('#root')).render(<h1>Vite acceptance</h1>);"}],
            [{"path": "client.test.mjs", "text": "import test from 'node:test'; import assert from 'node:assert/strict'; import React from 'react'; test('React runtime', () => assert.ok(React.createElement));"}],
        ]
        with patch.object(asde_engine, "_model", side_effect=model_outputs):
            blocked = asde_engine.run(root, self.background)
        self.assertIn("local npm dependencies", blocked["error"])
        files = {filename: (root / filename).stat().st_mtime_ns for filename in ("package.json", "index.html")}
        fixture_lock = Path(__file__).resolve().parent / "fixtures" / "vite-package-lock.json"
        lock_data = json.loads(fixture_lock.read_text(encoding="utf-8"))
        manifest = json.loads((root / "package.json").read_text(encoding="utf-8"))
        lock_data["name"] = manifest["name"]
        lock_data["packages"][""]["name"] = manifest["name"]
        lock_data["packages"][""]["dependencies"] = manifest.get("dependencies", {})
        lock_data["packages"][""]["devDependencies"] = manifest.get("devDependencies", {})
        (root / "package-lock.json").write_text(json.dumps(lock_data, indent=2) + "\n", encoding="utf-8")
        with patch("core.confirm.request", side_effect=lambda _k, _t, _d, approved, **_: approved()):
            installed = dispatch("deps_install", {"project": root.name}, background=self.background)
        self.assertEqual(installed["status"], "ok", installed)
        import time as _t_mod
        from core.vscode_process import manager as _proc_manager
        deadline = _t_mod.monotonic() + 25
        while _t_mod.monotonic() < deadline:
            proc_item = _proc_manager().status(root, name="offline npm install")[0]
            if proc_item["state"] not in {"queued", "starting", "running"}:
                break
            _t_mod.sleep(0.08)
        self.assertEqual(proc_item["state"], "done", proc_item)
        with patch.object(asde_engine, "_model", side_effect=AssertionError("Resume requested new source")):
            result = asde_engine.run(root, self.background)
        self.assertEqual(result["stage"], "completed", result)
        self.assertEqual({filename: (root / filename).stat().st_mtime_ns for filename in files}, files)
        self.assertEqual(result["verification"]["build"]["status"], "passed")
        self.assertEqual(result["verification"]["tests"]["status"], "passed")
        self.assertEqual(result["verification"]["preview"]["status"], "verified_then_stopped")
