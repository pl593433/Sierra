"""Project creation uses the same named Sierra Data folders across entry points."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from actions import code_helper, dev_agent
from core import local_data
from core.vscode_actions import dispatch
from core.vscode_bridge import settings


class ProjectStorageTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory(dir="/private/tmp" if os.name == "posix" and
                                                              Path("/private/tmp").is_dir() else None))
        self.directory = Path(temp)
        self.data = self.directory / "Sierra Data"
        self.projects = self.data / "Projects"
        self.enterContext(patch.object(local_data, "DATA_DIR", self.data))
        self.enterContext(patch.dict(os.environ, {"SIERRA_VSCODE_HOME": str(self.directory / "bridge")}))

    def test_dev_agent_writes_web_app_in_fresh_named_directory(self):
        plan = {"project_name": "Suggested", "entry_point": "index.html", "files": [
            {"path": "index.html"}, {"path": "assets/main.css"},
        ]}
        model = Mock()
        model.generate_content.side_effect = [
            SimpleNamespace(text="<h1>Web App</h1>"),
            SimpleNamespace(text="body { color: black; }"),
        ]
        existing = local_data.create_project_directory("My Web App")
        (existing / "index.html").write_text("original", encoding="utf-8")
        with (patch.object(dev_agent, "_plan_project", return_value=plan),
              patch.object(dev_agent, "_get_model", return_value=model),
              patch.object(dev_agent, "_open_vscode") as open_code,
              patch.object(dev_agent, "_run_project", return_value="ok"),
              patch.object(dev_agent.time, "sleep")):
            result = dev_agent.dev_agent({"description": "Build HTML and CSS", "language": "html",
                                          "project_name": "My Web App"})
        built = self.projects / "My Web App-2"
        self.assertIn(str(built), result)
        self.assertEqual((built / "index.html").read_text(), "<h1>Web App</h1>")
        self.assertEqual((built / "assets" / "main.css").read_text(), "body { color: black; }")
        self.assertEqual((existing / "index.html").read_text(), "original")
        open_code.assert_called_once_with(built)

    def test_vscode_creation_keeps_the_current_authorized_project(self):
        first = dispatch("create-workspace", {"name": "Dashboard"})
        second = dispatch("create_workspace", {"name": "Dashboard"})
        self.assertEqual(first["data"]["authorized_root"], str(self.projects / "Dashboard"))
        self.assertEqual(second["data"]["created"], str(self.projects / "Dashboard-2"))
        self.assertEqual(settings()[0], self.projects / "Dashboard")
        self.assertEqual(dispatch("create_workspace", {"name": "../outside"})["code"], "request")
        self.assertFalse((self.data / "outside").exists())

    def test_code_helper_build_and_relative_write_use_projects(self):
        model = Mock()
        model.generate_content.return_value = SimpleNamespace(text="print('ready')")
        with (patch.object(code_helper, "_get_gemini", return_value=model),
              patch.object(code_helper, "_run_file", return_value="ready")):
            result = code_helper.code_helper({"action": "build", "description": "a utility",
                                              "project_name": "My Utility", "output_path": "main.py"})
            written = code_helper.code_helper({"action": "write", "description": "a print demo",
                                               "output_path": "hello.py"})
        self.assertIn(str(self.projects / "My Utility" / "main.py"), result)
        script = self.projects / "hello" / "hello.py"
        self.assertIn(str(script), written)
        self.assertEqual(script.read_text(), "print('ready')")

    def test_linked_projects_directory_is_rejected(self):
        self.data.mkdir()
        elsewhere = self.directory / "Elsewhere"
        elsewhere.mkdir()
        self.projects.symlink_to(elsewhere, target_is_directory=True)
        with self.assertRaises(ValueError):
            local_data.create_project_directory("My App")
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_generated_file_cannot_escape_new_project(self):
        project = local_data.create_project_directory("Test")
        with self.assertRaises(ValueError):
            dev_agent._project_file(project, "../outside.txt")

    def test_missing_package_manifest_reports_incomplete_react_project(self):
        root = local_data.create_project_directory("React Portfolio")
        (root / "src").mkdir()
        (root / "src" / "App.jsx").write_text("export default App")
        result = dispatch("run_project", {"name": "react-portfolio"}, source="Run project React Portfolio")
        self.assertEqual(result["code"], "manifest")
        self.assertIn("package.json", result["message"])

    def test_project_resolver_finds_nested_vite_working_directory(self):
        from core.project_runtime import find_web_project

        root = local_data.create_project_directory("React Portfolio")
        app = root / "client"
        vite = app / "node_modules" / "vite" / "bin"
        vite.mkdir(parents=True)
        (vite / "vite.js").touch()
        (app / "index.html").touch()
        (app / "package.json").write_text(json.dumps({"devDependencies": {"vite": "8"}}))
        project = find_web_project("react-portfolio")
        self.assertEqual(project.root, root)
        self.assertEqual(project.working_directory, app)
        self.assertEqual(project.vite_cli, vite / "vite.js")

    def test_react_scaffold_completes_a_missing_package_and_index(self):
        from core.project_runtime import prepare_react_project

        app = local_data.create_project_directory("React Portfolio")
        (app / "src").mkdir()
        (app / "src" / "main.jsx").touch()
        prepare_react_project(app, title=app.name, entry_point="src/main.jsx")
        package = json.loads((app / "package.json").read_text())
        self.assertEqual(package["scripts"]["build"], "vite build")
        self.assertIn('src="/src/main.jsx"', (app / "index.html").read_text())

    def test_react_project_intent_and_financial_gate(self):
        from core.vscode_intent import parse

        self.assertEqual(parse("Sierra, react portfolio run karo"), ("run_project", {"name": "react portfolio"}))
        self.assertEqual(parse("run the react-portfolio project"), ("run_project", {"name": "react-portfolio"}))
        self.assertIsNone(parse("try to install dependencies and run"))
        refused = dispatch("run_project", {"name": "react portfolio"},
                           source="Run project react-portfolio and place a live order")
        self.assertEqual(refused["code"], "denied")
