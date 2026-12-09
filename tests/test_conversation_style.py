from pathlib import Path
import unittest

from core.pronunciation import live_guidance, normalize


class ConversationStyleTests(unittest.TestCase):
    def test_additive_layer_preserves_core_contract(self):
        prompt = (Path(__file__).resolve().parents[1] / "core" / "prompt.txt").read_text()
        core, _, tail = prompt.partition("[HUMOUR, URDU AND CONVERSATIONAL CONNECTION]")
        self.assertTrue(tail)
        self.assertIn("Humor: 80%", core)
        for name in ("Ayanokoji", "Johan Liebert", "L Lawliet", "Light Yagami", "Lelouch", "Senku Ishigami"):
            self.assertIn(name, core)
        layer = tail.split("[CREATOR]", 1)[0]
        for instruction in ("authorized memory", "serious financial", "evidence", "plain English",
                            "explicit feedback", "within the same reply"):
            self.assertIn(instruction, layer)
        for instruction in ("[EXECUTION]", "[GIVEN DATA FOR TOPICAL QUESTIONS]", "recall_memory", "confirmation_pending", "Avoid “ji”"):
            self.assertIn(instruction, tail)

    def test_urdu_hints_cover_hinglish_and_live_speech(self):
        self.assertEqual(normalize("Aap ki khairiyat? API ki tasdeeq.", {}),
                         "Aap ki ख़ैरियत? A P I ki तस्दीक़.")
        self.assertIn("shukriya → शुक्रिया", live_guidance())
        self.assertEqual(normalize("The test is complete.", {}), "The test is complete.")
