import json
import os
import shutil
import socket
import subprocess
import time
import unittest
from queue import Queue
from urllib.request import urlopen
from unittest.mock import patch

from core import asde_state
from core.asde_actions import dispatch
from core.background_tasks import BackgroundTasks
from core.vscode_intent import parse
from core.vscode_process import manager
from tests.test_asde import DevelopmentFixture


class DevelopmentCommandsTests(DevelopmentFixture):
    def test_workspace_listing_and_dependency_conflict(self):
        root = self.start(name="Dependency Fixture")
        (root / "package.json").write_text('{"dependencies":{"react":"19"}}')
        self.assertEqual(dispatch("dependencies", {"project": root.name})["data"]["node"]["missing_direct"], ["react"])
        self.assertEqual(dispatch("workspaces")["data"]["projects"][0]["path"], str(root))
        (root / "package-lock.json").touch()
        (root / "yarn.lock").touch()
        self.assertEqual(dispatch("dependencies", {"project": root.name})["data"]["status"], "conflict")

    def test_routes_engineering_commands(self):
        self.assertEqual(parse("Sierra, development server hot reload ke saath start karo"), ("asde_dev_start", {}))
        self.assertEqual(parse("dependencies install karne ka plan batao"), ("asde_dependencies", {}))

    def test_workspace_switch_only_changes_implicit_project(self):
        first = self.start(name="First")
        second = self.start(name="Second")
        with patch.object(asde_state, "_active_workspace", None):
            self.assertEqual(dispatch("workspace_use", {"project": first.name})["data"]["path"], str(first))
            self.assertEqual(dispatch("status")["data"]["path"], str(first))
            self.assertEqual(dispatch("status", {"project": second.name})["data"]["path"], str(second))
            self.assertEqual(dispatch("workspaces")["data"]["active"], first.name)

    def test_offline_install_does_not_queue_before_approval(self):
        root = self.start()
        (root / "package.json").write_text('{}')
        (root / "package-lock.json").write_text('{"lockfileVersion":3,"packages":{"":{}}}')
        with patch("core.confirm.request", return_value="Waiting for approval") as approval:
            result = dispatch("deps_install", {"project": root.name}, background=self.background)
        self.assertEqual(result["data"]["message"], "Waiting for approval")
        approval.assert_called_once()
        self.assertFalse((root / "node_modules").exists())
        self.assertEqual(manager().status(root), [])


@unittest.skipUnless(os.getenv("SIERRA_PHASE5_LIVE") == "1", "Requires live macOS sandbox and browser fixtures.")
class LiveDevelopmentRuntimeTests(DevelopmentFixture):
    def server(self, root, framework):
        started = dispatch("dev_start", {"project": root.name, "framework": framework}, background=self.background)
        self.assertEqual(started["status"], "ok", started)
        process = started["data"]["process_id"]
        self.addCleanup(self.stop, root, process)
        deadline = time.monotonic() + 19
        while time.monotonic() < deadline:
            status = manager().status(root, process, logs=True, server=True)
            if status["state"] not in {"queued", "starting"}:
                self.assertEqual(status["state"], "ready", status)
                return status
            time.sleep(0.08)
        self.fail(status)

    def stop(self, root, process):
        manager().status(root, process, stop=True, server=True)
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if manager().status(root, process)["state"] in {"cancelled", "failed", "timed_out", "exited"}:
                return
            time.sleep(0.05)
        self.fail("Owned server did not stop.")

    def test_wsgi_http_and_listener_isolation(self):
        root = self.start(name="Backend")
        with socket.socket() as unrelated:
            unrelated.bind(("127.0.0.1", 0))
            unrelated.listen()
            (root / "app.py").write_text(f'''import socket
def application(env, respond):
    failures = []
    with socket.socket() as probe:
        try:
            probe.bind(('0.0.0.0', 0))
        except PermissionError:
            failures.append('bind denied')
    with socket.socket() as probe:
        try:
            probe.connect(('127.0.0.1', {unrelated.getsockname()[1]}))
        except PermissionError:
            failures.append('connect denied')
    respond('200 OK', [('Content-Type', 'text/plain')])
    return [';'.join(failures).encode()]
''')
            server = self.server(root, "wsgi")
            with urlopen(server["url"], timeout=3) as response:
                self.assertEqual(response.read(), b"bind denied;connect denied")

    def test_wsgi_sqlite_http_and_concurrent_workspace_cleanup(self):
        from core.development_runtime import browser_check

        root = self.start(name="Full Stack")
        second = self.start(name="Independent API")
        (root / "app.py").write_text('''import sqlite3
from contextlib import closing

def application(env, respond):
    if env['PATH_INFO'] == '/api/value':
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('CREATE TABLE sample (value INTEGER NOT NULL)')
            db.execute('INSERT INTO sample VALUES (?)', (42,))
            value = db.execute('SELECT value FROM sample').fetchone()[0]
        respond('200 OK', [('Content-Type', 'application/json')])
        return [str(value).encode()]
    if env['PATH_INFO'] == '/favicon.ico':
        respond('204 No Content', [])
        return [b'']
    respond('200 OK', [('Content-Type', 'text/html; charset=utf-8')])
    return [b"""<!doctype html><html lang='en'><title>Local SQLite</title><main>Loading</main>
        <script>fetch('/api/value').then(r => r.json()).then(value => {
          document.querySelector('main').textContent = value;
        });</script></html>"""]
''')
        (second / "app.py").write_text("def application(env, respond):\n    respond('200 OK', [])\n    return [b'Other workspace']\n")
        first_server = self.server(root, "wsgi")
        second_server = self.server(second, "wsgi")
        self.assertNotEqual(first_server["url"], second_server["url"])
        self.assertEqual(dispatch("dev_stop", {"project": root.name, "process_id": second_server["process_id"]},
                                  background=self.background)["status"], "error")
        with urlopen(first_server["url"].removesuffix("/health") + "/api/value", timeout=3) as response:
            self.assertEqual(json.load(response), 42)
        self.assertTrue(browser_check(first_server["url"], "chromium")["passed"])
        self.stop(root, first_server["process_id"])
        with urlopen(second_server["url"], timeout=3) as response:
            self.assertEqual(response.read(), b"Other workspace")

    def test_vite_native_reload_and_browser_check(self):
        from core.development_runtime import browser_check
        from playwright.sync_api import sync_playwright

        root = self.start(name="Web")
        manifest = {"name": root.name.lower(), "version": "0.1.0", "private": True, "type": "module",
                    "devDependencies": {"vite": "8.2.1"},
                    "overrides": {"postcss": "8.5.26"},
                    "scripts": {"postinstall": "node -e \"process.exit(77)\""}}
        (root / "package.json").write_text(json.dumps(manifest))
        from pathlib import Path
        lock_src = Path(__file__).resolve().parent / "fixtures" / "vite-minimal-package-lock.json"
        lock_data = json.loads(lock_src.read_text(encoding="utf-8"))
        lock_data["name"] = manifest["name"]
        lock_data["packages"][""]["name"] = manifest["name"]
        (root / "package-lock.json").write_text(json.dumps(lock_data, indent=2) + "\n", encoding="utf-8")
        lock = (root / "package-lock.json").read_bytes()
        with patch("core.confirm.request", side_effect=lambda _key, _title, _detail, approved, **_: approved()):
            installation = dispatch("deps_install", {"project": root.name}, background=self.background)
        self.assertEqual(installation["status"], "ok", installation)
        deadline = time.monotonic() + 18
        while time.monotonic() < deadline:
            item = manager().status(root, name="offline npm install")[0]
            if item["state"] not in {"queued", "starting", "running"}:
                break
            time.sleep(0.09)
        self.assertEqual(item["state"], "done", manager().status(root, item["process_id"], logs=True))
        self.assertEqual((root / "package-lock.json").read_bytes(), lock)
        (root / "index.html").write_text('<!doctype html><html lang="en"><title>Live</title><h1></h1>'
                                         '<script type="module" src="/main.js"></script></html>')
        entry = root / "main.js"
        entry.write_text("document.querySelector('h1').textContent = 'Before';\n")
        server = self.server(root, "vite")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page()
                events = []
                page.on("console", lambda message: events.append(message.text))
                with page.expect_websocket(timeout=5000):
                    page.goto(server["url"])
                page.get_by_text("Before", exact=True).wait_for(timeout=5000)
                page.wait_for_function("() => performance.getEntriesByType('resource').some(e => e.name.includes('/@vite/client'))", timeout=5000)
                entry.write_text("document.querySelector('h1').textContent = 'After';\n")
                try:
                    page.get_by_text("After", exact=True).wait_for(timeout=7000)
                except Exception as exc:
                    self.fail((str(exc), events, manager().status(root, server["process_id"], logs=True)))
            finally:
                browser.close()
        result = browser_check(server["url"], "chromium")
        self.assertTrue(result["passed"], result)

    def test_static_review_and_sandboxed_profile(self):
        root = self.start(name="Quality")
        (root / "quality.py").write_text("def sample(values=[]):\n    return len(values)\n")
        (root / "tests").mkdir()
        (root / "tests/test_quality.py").write_text("import unittest\nfrom quality import sample\n\n"
                                                   "class Checks(unittest.TestCase):\n"
                                                   "    def test_sample(self): self.assertEqual(sample(), 0)\n")
        events = Queue()
        background = BackgroundTasks(events.put)
        result = dispatch("audit", {"project": root.name}, background=background)
        self.assertEqual(result["status"], "ok", result)
        audit = json.loads(events.get(timeout=5).result)
        self.assertTrue(any(item["path"] == "quality.py" and item["category"] == "anti_pattern" for item in audit["findings"]))
        result = dispatch("profile", {"project": root.name}, background=background)
        self.assertEqual(result["status"], "ok", result)
        events.get(timeout=10)
        profile = manager().status(root, result["data"]["process_id"], logs=True)
        self.assertEqual(profile["state"], "done", profile)
        self.assertIn("function calls", profile["stdout"])
