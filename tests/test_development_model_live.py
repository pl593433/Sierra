"""Opt-in developer acceptance using the configured provider and a disposable project."""

import os
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from core import asde_engine, asde_state
from core.skill_actions import dispatch as skill_command
from core.skill_sources import directories
from tests.test_asde import DevelopmentFixture


@unittest.skipUnless(os.getenv("SIERRA_PHASE5_MODEL") == "1", "Uses the configured Gemini provider.")
class LiveDevelopmentModelTests(DevelopmentFixture):
    def test_plan_implement_correct_and_verify_preview(self):
        skills, _ = directories()
        with ZipFile(skills / "frontend.zip", "w") as archive:
            archive.writestr("frontend/SKILL.md", "---\nname: Semantic frontend\n"
                             "description: Semantic HTML and responsive website design\n"
                             "categories: [frontend]\nlicense: MIT\n---\nMark the document language.\n")
        self.assertEqual(skill_command("scan")["status"], "ok")
        identifier = skill_command("list")["data"]["items"][0]["id"]
        self.assertEqual(skill_command("approve", {"id": identifier})["status"], "ok")
        root = asde_state.start(
            "Build a small static HTML website in one file, index.html. Put the text Pending in its h1 heading. "
            "Serve a local preview. The acceptance harness provides the tests.",
            name="Provider Acceptance", preview=True, retries=1,
        )
        verify = asde_engine._verify
        test = ("from pathlib import Path\nimport unittest\n\n"
                "class SiteAcceptance(unittest.TestCase):\n"
                "    def test_heading(self):\n"
                "        self.assertIn('<h1>Ready</h1>', Path('index.html').read_text(), 'Set the h1 to Ready')\n")

        def verify_with_fixture(project, session, background):
            if "tests/test_site.py" not in session["owned"]:
                self.assertIn("Pending", (project / "index.html").read_text())
                session["requirements"] = asde_engine.requirements("Preserve the page and change its h1 heading to Ready.")
                asde_engine._pending(project, session, [{"path": "tests/test_site.py", "text": test}], "debug")
            return verify(project, session, background)

        with (patch.object(asde_engine, "MAX_MODEL_CALLS", 4),
              patch.object(asde_engine, "MAX_PROVIDER_ATTEMPTS", 1),
              patch.object(asde_engine, "MAX_MODEL_OUTPUT", 4096),
              patch.object(asde_engine, "_verify", side_effect=verify_with_fixture)):
            result = asde_engine.run(root, self.background)
        saved = asde_state.load(root)
        if result.get("error") == asde_engine._PROVIDER_UNAVAILABLE:
            self.skipTest(f"Blocked by provider availability after {saved['model_calls']} request(s).")
        if saved.get("active_preview"):
            self.addCleanup(asde_engine.stop_preview, root, saved["active_preview"])
        self.assertEqual(result["stage"], "completed", result)
        self.assertIn(identifier, result["skills"])
        self.assertEqual(saved["retries"], 1, "The controlled failure did not exercise ASDE repair.")
        self.assertEqual(result["verification"]["tests"]["status"], "passed")
        self.assertEqual(result["verification"]["preview"]["status"], "passed")
        self.assertIn("Ready", (root / "index.html").read_text())
        self.assertEqual((root / "tests/test_site.py").read_text(), test)
