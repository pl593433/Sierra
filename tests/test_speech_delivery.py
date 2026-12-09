from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core.speech_delivery import Delivery, live_guidance, make_plan
from core.tts import MacOSTTSEngine, TTSPlayer


class SpeechDeliveryTests(unittest.TestCase):
    def test_context_rate_stays_bounded(self):
        base = make_plan("Ready.", "natural", normalized=True)
        gentle = make_plan("Take your time…", "gentle", normalized=True)
        bright = make_plan("Well done!", "expressive", normalized=True)
        urgent = make_plan("Leave through the nearest exit.", "gentle", Delivery.FOCUSED, normalized=True)
        self.assertEqual((gentle.delivery, bright.delivery), (Delivery.REFLECTIVE, Delivery.BRIGHT))
        self.assertLess(gentle.words_per_minute, base.words_per_minute)
        self.assertGreater(bright.words_per_minute, base.words_per_minute)
        self.assertGreaterEqual(urgent.words_per_minute, base.words_per_minute)
        self.assertEqual(make_plan("[laugh] All done.", normalized=True).spoken_text, "All done.")

    def test_macos_command_applies_rate_and_keeps_voice_selection(self):
        for text, voice in (("All done.", "Samantha"), ("ठीक है।", "Lekha")):
            plan = make_plan(text, "gentle", normalized=True)
            args = MacOSTTSEngine.say_arguments(plan)
            self.assertEqual(args, ["/usr/bin/say", "-v", voice, "-r", "155", "--", text])

    def test_legacy_provider_receives_text_only(self):
        engine = SimpleNamespace(speak=Mock())
        with patch("memory.config_manager.get_voice_style", return_value="expressive"):
            TTSPlayer(engine).speak("[sigh] All done.")
        engine.speak.assert_called_once_with("All done.")

    def test_live_styles_supply_guidance_only(self):
        self.assertNotEqual(live_guidance("gentle"), live_guidance("expressive"))
        self.assertIn("selected speaker throughout", live_guidance("natural"))
        self.assertIn("confirmations, or stop handling", live_guidance("natural"))
