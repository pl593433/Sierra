import hashlib
import json
import os
import time
from unittest import skipUnless
from unittest.mock import patch
from urllib.request import urlopen
from zipfile import ZipFile

from core import asde_engine, asde_state
from core.asde_actions import dispatch
from core.development_commands import dependency_plan
from core.development_dependencies import LockedWheels
from core.development_platform import release_files
from core.vscode_bridge import BridgeError
from core.vscode_intent import parse
from core.vscode_process import manager
from tests.test_asde import DevelopmentFixture


def approve(key, title, detail, callback, **kwargs):
    return callback()


class EngineeringTests(DevelopmentFixture):
    def test_routes_and_toolchain_evidence(self):
        self.assertEqual(parse("Sierra, MCP server banao")[1]["template"], "mcp")
        self.assertEqual(parse("Sierra, Docker configuration banao")[1], {"kind": "docker"})
        self.assertIn("flutter", dispatch("capabilities")["data"]["executables"])
        self.assertEqual(dispatch("deploy")["status"], "error")
        self.assertEqual(dispatch("debug", {"action": "evaluate", "expression": "x"})["status"], "error")
        self.assertEqual(dispatch("build", {"target": "node"}, source="Place a live order on Fyers")["status"], "error")

    def test_confirmation_and_lock(self):
        root = self.start()
        with patch("core.confirm.request", return_value="waiting") as ask:
            self.assertEqual(dispatch("git", {"action": "init"})["data"]["message"], "waiting")
        self.assertFalse((root / ".git").exists())
        (root / ".git").mkdir()
        with self.assertRaises(BridgeError):
            ask.call_args.args[3]()
        with asde_state.hold(root):
            self.assertEqual(dispatch("code_map")["status"], "error")

    def test_migration_is_memory_only(self):
        root = self.start()
        from core.asde_templates import files
        schema = root / "schema.sql"
        schema.write_text(next(f["text"] for f in files("sqlite-app", "starter", "demo") if f["path"] == "schema.sql"))
        (root / "query.sql").write_text("SELECT id FROM tasks WHERE list_id=1")
        result = dispatch("migration_check", {"query": "query.sql"})["data"]
        self.assertEqual(result["status"], "ok", result)
        self.assertTrue(result["query_plan"])
        self.assertEqual(result["foreign_key_violations"], [])
        for statement in ("ATTACH ':memory:' AS other", "DROP TABLE t", "PRAGMA writable_schema=ON"):
            schema.write_text("CREATE TABLE t(x); " + statement)
            self.assertEqual(dispatch("migration_check")["data"]["status"], "sql_error")

    def test_api_and_artifact_review(self):
        root = self.start()
        from core.asde_templates import files
        for item in files("sqlite-app", "starter", "test"):
            if item["path"] == "openapi.json":
                (root / item["path"]).write_text(item["text"])
        old = json.loads((root / "openapi.json").read_text())
        del old["paths"]["/api/v1/tasks"]["post"]
        (root / "new.json").write_text(json.dumps(old))
        report = dispatch("api_review", {"path": "new.json", "previous": "openapi.json"})
        self.assertEqual(report["data"]["removed"], ["POST /api/v1/tasks"])
        (root / "demo.wasm").write_bytes(bytes.fromhex("0061736d01000000"))
        self.assertEqual(dispatch("binary_metadata", {"path": "demo.wasm"})["data"]["header_hint"], "WebAssembly")
        self.assertEqual(dispatch("binary_metadata", {"path": "../demo.wasm"})["status"], "error")
        (root / "release").mkdir()
        for kind in ("ci", "docker", "deploy"):
            for name, text in release_files(kind).items():
                (root / "release" / name).write_text(text)
            self.assertTrue(dispatch("release_check", {"kind": kind})["data"]["matches_preset"])
        (root / "release/compose.yaml").write_text('{"privileged":true}')
        self.assertFalse(dispatch("release_check", {"kind": "docker"})["data"]["matches_preset"])

    def test_incremental_map(self):
        root = self.start()
        (root / "app.py").write_text("def f(x):\n a=x+1\n return a\n")
        (root / "test_app.py").write_text("from app import f\ndef g(x):\n a=x+1\n return a\n")
        (root / "private.py").write_text("password = 'sensitive'\n")
        (root / "link.py").symlink_to(self.base / "other")
        result = dispatch("code_map")["data"]
        self.assertEqual(result["imports"], [("test_app.py", "app.py")])
        self.assertEqual(len(result["duplicates"]), 1)
        self.assertNotIn("private.py", result["files"])
        self.assertEqual(dispatch("code_map")["data"]["reused"], 2)
        (root / "app.py").write_text("def f(x): return x\n")
        self.assertEqual(dispatch("code_map")["data"]["reused"], 1)

    def test_lock_and_wheels(self):
        root = self.start()
        (root / "package.json").write_text('{"dependencies":{"vue":"3"}}')
        (root / "package-lock.json").write_text('{"lockfileVersion":3,"packages":{"":{}}}')
        self.assertEqual(dependency_plan(root)["status"], "conflict")
        (root / "requirements.lock").write_text("--index-url https://example.invalid")
        with self.assertRaises(BridgeError):
            LockedWheels(root)
        (root / "requirements.lock").write_text("a==1 --hash=sha256:" + "0" * 64)
        (root / "wheels").mkdir()
        (root / "wheels/a.whl").write_bytes(b"invalid")
        with self.assertRaises(BridgeError):
            LockedWheels(root).prepare(self.base)

    def test_release_boundaries(self):
        recipe = release_files("docker")
        demo = json.loads(recipe["compose.yaml"])["services"]["demo"]
        self.assertEqual(demo["cap_drop"], ["ALL"])
        self.assertTrue(demo["ports"][0].startswith("127.0.0.1:"))
        self.assertFalse(set(demo) & {"volumes", "privileged"})
        ci = json.loads(release_files("ci")["checks.yaml"])
        self.assertEqual(ci["permissions"], {"contents": "read"})
        self.assertEqual(list(ci["on"]), ["workflow_dispatch"])
        self.assertEqual(dispatch("prepare", {"kind": "publish"})["status"], "error")


    def test_scoped_network_approval_and_integrity(self):
        import base64
        from core.development_dependencies import LockedNpmInstall
        root = self.start()
        (root / "package.json").write_text('{"dependencies":{"demo":"1.0.0"}}')
        entry = {"resolved": "https://registry.npmjs.org/demo/-/demo-1.0.0.tgz",
                 "integrity": "sha512-" + base64.b64encode(hashlib.sha512(b"demo").digest()).decode()}
        lock = {"lockfileVersion": 3, "packages": {"": {"dependencies": {"demo": "1.0.0"}},
                                                  "node_modules/demo": entry}}
        path = root / "package-lock.json"
        path.write_text(json.dumps(lock))
        with patch("http.client.HTTPSConnection") as client, patch("core.confirm.request", return_value="waiting") as ask:
            result = dispatch("deps_install", {"network": True}, background=self.background)
            self.assertEqual(result["data"]["message"], "waiting")
            self.assertEqual(ask.call_args.args[0], "network-npm")
            client.assert_not_called()
            install = LockedNpmInstall(root, network=True)
            response = client.return_value.getresponse.return_value
            response.status = 200
            response.read1.side_effect = [b"wrong", b""]
            with self.assertRaisesRegex(BridgeError, "integrity"):
                install.prepare(self.base)
            entry["resolved"] = "https://example.invalid/demo.tgz"
            path.write_text(json.dumps(lock))
            with self.assertRaises(BridgeError):
                ask.call_args.args[3]()
            with self.assertRaises(BridgeError):
                LockedNpmInstall(root, network=True)

    def test_task_focus_rechecks_approval_and_budget(self):
        from core.development_roles import task_focus
        root = self.start()
        state = asde_state.load(root)
        task = {"files": ["tests/test_app.py"], "objective": "Exercise an API", "id": "test"}
        with patch("core.skill_engine.development_context", side_effect=[(["verified"], "approved"), ([], "")]):
            self.assertEqual(task_focus(state, task, False)[0]["role"], "testing")
            self.assertEqual(task_focus(state, task, True)[1], "")
            self.assertEqual(state["roles"]["test"]["skills"], [])
        with patch("core.gemini.call") as model:
            with self.assertRaises(asde_state.DevelopmentError):
                asde_engine._model("a" * 48001, root, state)
            model.assert_not_called()

    def test_security_and_mobile(self):
        from core.development_quality import configuration_review
        from core.asde_templates import files
        findings = list(configuration_review("compose.yaml", "privileged: true\n"))
        self.assertEqual(findings[0]["severity"], "high")
        self.assertIn("test/widget_test.dart", [f["path"] for f in files("flutter", "starter", "Demo")])
        root = self.start(template="flutter")
        with patch("core.vscode_process._executable", side_effect=BridgeError("tool", "Flutter unavailable")):
            result = asde_engine.run(root, self.background)
            self.assertEqual(result["stage"], "blocked")
            self.assertEqual(result["model_calls"], 0)

    def test_git_metadata_symlink_denied(self):
        root = self.start()
        git = root / ".git"
        git.mkdir()
        (git / "HEAD").symlink_to(self.base / "outside")
        self.assertEqual(dispatch("git", {"action": "branch", "name": "test"})["status"], "error")


@skipUnless(os.getenv("SIERRA_PHASE5_LIVE") == "1", "Requires macOS sandbox and isolated tooling.")
class LiveEngineeringTests(DevelopmentFixture):
    def develop(self, template, preview=False):
        root = self.start(template=template, preview=preview)
        with patch.object(asde_engine, "_model", side_effect=AssertionError("unexpected provider request")):
            result = asde_engine.run(root, self.background)
        self.assertEqual(result["stage"], "completed", (result, asde_state.load(root)["evidence"]))
        return root, result["verification"]

    def test_refactor_and_rollback(self):
        root, evidence = self.develop("python-api")
        self.assertEqual(evidence["tests"]["status"], "passed")
        path = root / "app.py"
        original = path.read_text()
        self.assertIn("def application(", original)
        changed = original.replace("def application(", "def _handle(", 1)
        changed += "\n\ndef application(environ, start_response):\n    return _handle(environ, start_response)\n"
        with asde_state.hold(root):
            state = asde_state.load(root)
            asde_engine._pending(root, state, [{"path": "app.py", "text": changed}], "debug")
            self.assertFalse([f for f in asde_engine._inspect_changes(root, state) if f["severity"] == "high"])
            checks = asde_engine._verify(root, state, self.background)
            self.assertEqual(checks["tests"]["status"], "passed", checks)
            from core.asde_workspace import rollback_last
            rollback_last(root, state)
        self.assertEqual(path.read_text(), original)

    def test_mcp(self):
        _, evidence = self.develop("mcp")
        self.assertEqual(evidence["tests"]["status"], "passed")

    def test_swift(self):
        _, evidence = self.develop("swiftui")
        self.assertEqual(evidence["build"]["status"], "passed")
        self.assertEqual(evidence["tests"]["status"], "not_executed")

    def test_full_stack(self):
        from core.development_runtime import browser_check
        root, evidence = self.develop("sqlite-app", True)
        preview = evidence["preview"]
        self.addCleanup(asde_engine.stop_preview, root, preview["process_id"])
        url = preview["url"].removesuffix("/health").rstrip("/")
        check = browser_check(url, "chromium", [{"action": "fill", "id": "title"}, {"action": "click", "id": "save"}])
        self.assertTrue(check["passed"], check)
        with urlopen(url + "/api/v1/tasks", timeout=2) as response:
            self.assertTrue(json.load(response))
        for kind in ("docker", "ci"):
            result = dispatch("prepare", {"kind": kind})
            self.assertFalse(result["data"]["published"], result)

    def test_static_browser(self):
        from core.development_runtime import browser_check
        root, evidence = self.develop("static", True)
        preview = evidence["preview"]
        self.addCleanup(asde_engine.stop_preview, root, preview["process_id"])
        for engine in ("chromium", "firefox"):
            with self.subTest(engine=engine):
                result = browser_check(preview["url"], engine, [{"action": "click", "id": "theme"}])
                self.assertTrue(result["passed"], result)
        self.assertFalse(dispatch("prepare", {"kind": "deploy"})["data"]["published"])

    def test_node(self):
        root = self.start()
        (root / "app.mjs").write_text("export default (req,res) => res.end('ok');")
        result = dispatch("dev_start", {"framework": "node"}, background=self.background)
        identifier = result["data"]["process_id"]
        self.addCleanup(manager().status, root, identifier, stop=True, server=True)
        item = self.wait(root, identifier)
        self.assertEqual(item["state"], "ready", item)
        with urlopen(item["url"], timeout=2) as response:
            self.assertEqual(response.read(), b"ok")

    def wait(self, root, identifier):
        for _ in range(200):
            item = manager().status(root, identifier, logs=True)
            if item["state"] not in {"queued", "starting", "running"}:
                return item
            time.sleep(0.1)
        self.fail(item)

    def test_wheel(self):
        root = self.start()
        (root / "wheels").mkdir()
        path = root / "wheels/demo-1.0-py3-none-any.whl"
        with ZipFile(path, "w") as wheel:
            wheel.writestr("demo.py", "value = 42")
            wheel.writestr("demo-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: demo\nVersion: 1.0\n")
            wheel.writestr("demo-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
            wheel.writestr("demo-1.0.dist-info/RECORD", "demo.py,,\n")
        (root / "requirements.lock").write_text("demo==1.0 --hash=sha256:" + hashlib.sha256(path.read_bytes()).hexdigest())
        with patch("core.confirm.request", side_effect=approve):
            result = dispatch("deps_install", {"manager": "pip"}, background=self.background)
        self.assertEqual(result["status"], "ok", result)
        item = self.wait(root, manager().status(root)[0]["process_id"])
        self.assertEqual(item["state"], "done", item)
        self.assertEqual((root / "vendor/demo.py").read_text(), "value = 42")

    def test_git(self):
        root = self.start()
        path = root / "sample.py"
        path.write_text("value = 1")
        with patch("core.confirm.request", side_effect=approve):
            for action in ("init", "stage", "commit", "branch", "stage", "commit", "tag", "history"):
                args = {"action": action, "name": "feature"}
                if action in ("stage", "commit"):
                    args["files"] = ["sample.py"]
                result = dispatch("git", args)
                self.assertEqual(result["status"], "ok", result)
                if action == "branch":
                    path.write_text("value = 2")
            self.assertEqual(len(result["data"]["output"].splitlines()), 2)
        self.assertEqual(dispatch("git", {"action": "merge_plan", "name": "main"})["data"]["incoming_files"], 0)
        self.assertEqual(dispatch("git", {"action": "reset"})["status"], "error")
