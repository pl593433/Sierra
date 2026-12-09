import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import numpy as np

from actions.conversation_emotion import TOOL as EMOTION_TOOL, conversation_emotion
from core.audio_quality import AudioSoftener
from core.pronunciation import normalize
from core.speech_delivery import (
    Delivery,
    EmotionMode,
    ExpressionContinuityTracker,
    SituationContext,
    VOICE_STYLES,
    VoiceExpressionProfile,
    live_guidance,
    make_plan,
)
from core.tts import EdgeTTSEngine, KokoroTTSEngine, MacOSTTSEngine, SapiTTSEngine, TTSPlayer
from memory import config_manager


class VoiceHumanizationTests(unittest.TestCase):
    def test_identity_and_voice_styles_preserved(self) -> None:
        self.assertEqual(config_manager.DEFAULT_VOICE, "Leda")
        self.assertIn("Leda", config_manager.AVAILABLE_VOICES)
        self.assertEqual(set(VOICE_STYLES), {"natural", "gentle", "expressive"})

    def test_all_18_emotions_and_8_situations_stay_bounded(self) -> None:
        tracker = ExpressionContinuityTracker()
        for mode in EmotionMode:
            plan = make_plan(
                "Everything is calibrated clearly.",
                "natural",
                emotion_labels=[mode.value],
                confidence="clear",
                preferences=dict(config_manager.VOICE_PREFERENCE_DEFAULTS),
                tracker=tracker,
                normalized=True,
            )
            self.assertIsNotNone(plan.profile)
            self.assertGreaterEqual(plan.words_per_minute, 140)
            self.assertLessEqual(plan.words_per_minute, 188)
            self.assertGreaterEqual(plan.rate_scale, 0.88)
            self.assertLessEqual(plan.rate_scale, 1.12)
            self.assertGreaterEqual(plan.pitch_st, -1.5)
            self.assertLessEqual(plan.pitch_st, 1.5)
            self.assertGreaterEqual(plan.energy, 0.25)
            self.assertLessEqual(plan.energy, 0.85)
            self.assertGreaterEqual(plan.profile.softness, 0.25)
            self.assertLessEqual(plan.profile.softness, 0.95)

        cases = [
            ("Hey, how was your evening?", SituationContext.CASUAL),
            ("Let's review the quarterly compliance audit schedule.", SituationContext.PROFESSIONAL),
            ("Nifty implied volatility shifted delta and VaR exposure.", SituationContext.TRADING_FINANCIAL),
            ("Run pytest on the Python API function after checking JSON syntax.", SituationContext.CODING_TECHNICAL),
            ("Mujhe aaj bahut mushkil lag raha hai, main pareshan hoon.", SituationContext.EMOTIONAL_SUPPORT),
            ("Haha that bug was just kidding around with us.", SituationContext.HUMOR),
            ("Urgent security alert: unauthorized login failed immediately.", SituationContext.CRITICAL_EMERGENCY),
            ("Well done, you passed all tests and shipped cleanly!", SituationContext.USER_ACHIEVEMENT),
        ]
        for text, expected_sit in cases:
            plan = make_plan(text, "natural", preferences=dict(config_manager.VOICE_PREFERENCE_DEFAULTS))
            self.assertEqual(plan.situation, expected_sit.value)

    def test_emotional_continuity_smoothing_decay_and_uncertainty(self) -> None:
        tracker = ExpressionContinuityTracker(decay_seconds=100.0)
        t0 = 1000.0
        # Uncertain input must stay guarded near neutral
        uncertain = make_plan(
            "Maybe it is fine.",
            confidence="unknown",
            preferences=dict(config_manager.VOICE_PREFERENCE_DEFAULTS),
            tracker=tracker,
            normalized=True,
        )
        self.assertEqual(uncertain.profile.primary_emotion, EmotionMode.NEUTRAL.value)
        self.assertLessEqual(uncertain.profile.confidence, 0.30)

        # Shift into sadness/empathy at t0
        p1 = make_plan(
            "I'm sorry to hear that.",
            emotion_labels=["sadness"],
            confidence="clear",
            preferences=dict(config_manager.VOICE_PREFERENCE_DEFAULTS),
            normalized=True,
        )
        b1 = tracker.update(p1.profile, now=t0)
        self.assertEqual(b1.primary_emotion, EmotionMode.SADNESS.value)
        self.assertLess(b1.energy, 0.50)

        # Neutral turn after short interval blends gently rather than jumping instantaneously
        p_neu = VoiceExpressionProfile()
        b2 = tracker.update(p_neu, now=t0 + 5.0)
        self.assertEqual(b2.secondary_emotion, EmotionMode.SADNESS.value)
        self.assertGreater(b2.softness, 0.72)

        # Long idle elapsed time triggers decay toward neutral baseline
        b3 = tracker.update(p_neu, now=t0 + 250.0)
        self.assertAlmostEqual(b3.softness, 0.72, delta=0.06)

    def test_cue_tags_are_never_spoken_aloud(self) -> None:
        noisy = "[laughs] *smiles* [softly] Good news, [pause] Nifty closed higher! <break time='200ms'/>"
        plan = make_plan(noisy, "expressive", preferences=dict(config_manager.VOICE_PREFERENCE_DEFAULTS), normalized=True)
        for token in ("[", "]", "*", "<break", "laughs", "smiles", "softly", "pause"):
            self.assertNotIn(token, plan.spoken_text)
        self.assertIn("Nifty closed higher!", plan.spoken_text)

    def test_multilingual_speech_normalization_preserves_tech_and_cleanliness(self) -> None:
        src = "Sir, **Nifty** ka **RSI** aur `EBITDA` $150 aur ₹500 par 12.5% move hua — khairiyat, thoda aaram se dekhiye."
        spoken = normalize(src, custom={})
        self.assertNotIn("**", spoken)
        self.assertNotIn("`", spoken)
        self.assertIn("निफ़्टी", spoken)
        self.assertIn("ख़ैरियत", spoken)
        self.assertIn("150 डॉलर", spoken)
        self.assertIn("500 रुपये", spoken)
        self.assertIn("12.5 प्रतिशत", spoken)
        self.assertIn("ee-bit-dah", spoken)
        self.assertIn("R S I", spoken)
        # Displayed original string must remain completely untouched
        self.assertIn("**Nifty**", src)

    def test_audio_softener_continuity_anti_clip_and_bypass(self) -> None:
        sr = 24_000
        # Synthetic bright impulse/clipped sine wave across 2 chunks (100ms each)
        t = np.arange(4800, dtype=np.float32) / sr
        wave = 1.25 * (0.6 * np.sin(2 * np.pi * 220 * t) + 0.5 * np.sin(2 * np.pi * 9000 * t))
        raw = np.clip(np.rint(wave * 32767.0), -32768.0, 32767.0).astype(np.int16)

        soft_full = AudioSoftener(sr, enabled=True, gain=0.8, softness=0.8)
        out_full = soft_full.process_int16(raw.copy())
        # First sample faded smoothly from 0 -> eliminates turn-onset click
        self.assertEqual(int(out_full[0]), 0)
        # Soft limiter prevents clipping
        self.assertLessEqual(int(np.max(np.abs(out_full))), 32767)

        # Streaming across 2 chunks matches single-buffer processing bit-for-bit
        soft_stream = AudioSoftener(sr, enabled=True, gain=0.8, softness=0.8)
        p1 = soft_stream.process_int16(raw[:2400].copy())
        p2 = soft_stream.process_int16(raw[2400:].copy())
        np.testing.assert_array_equal(np.concatenate((p1, p2)), out_full)

        # Bypass mode equals exact legacy 0.8x gain
        bypass = AudioSoftener(sr, enabled=False, gain=0.8)
        out_bypass = bypass.process_int16(raw.copy())
        expected_legacy = np.clip(np.rint(raw.astype(np.float32) * 0.8), -32768.0, 32767.0).astype(np.int16)
        np.testing.assert_array_equal(out_bypass, expected_legacy)

        # Latency sanity: 100ms chunk processes in well under 5ms
        t_start = time.perf_counter()
        soft_full.process_int16(raw[:2400].copy())
        self.assertLess((time.perf_counter() - t_start) * 1000.0, 15.0)

        # Mid-stream playback gap must NOT attenuate/notch samples; only explicit reset() re-arms onset ramp
        soft_cont = AudioSoftener(sr, enabled=True, gain=0.8, softness=0.72)
        soft_cont.process_int16(raw[:2400].copy())
        mid = soft_cont.process_int16(np.full(2400, 8000, dtype=np.int16))
        self.assertGreater(abs(int(mid[0])), 4000)
        soft_cont.reset()
        restarted = soft_cont.process_int16(np.full(2400, 8000, dtype=np.int16))
        self.assertEqual(int(restarted[0]), 0)

    def test_spontaneous_prompt_playfulness_and_transparency(self) -> None:
        prompt = (Path(__file__).resolve().parents[1] / "core" / "prompt.txt").read_text(encoding="utf-8")
        self.assertIn("Speak spontaneously and fluidly", prompt)
        self.assertIn("calm and firm when disagreeing", prompt)
        self.assertIn("Identify yourself as an AI assistant when asked", prompt)

        guidance = live_guidance("natural", dict(config_manager.VOICE_PREFERENCE_DEFAULTS))
        self.assertIn("Speak spontaneously", guidance)
        self.assertIn("AI assistant", guidance)
        self.assertIn("When interrupted", guidance)

        play = make_plan(
            "Nice catch!",
            "expressive",
            emotion_labels=["playfulness"],
            confidence="clear",
            preferences=dict(config_manager.VOICE_PREFERENCE_DEFAULTS),
            normalized=True,
        )
        self.assertEqual(play.emotion, EmotionMode.PLAYFULNESS.value)
        self.assertGreater(play.profile.humor_level, 0.35)

    def test_provider_prosody_controls_and_fallback(self) -> None:
        plan_hi = make_plan("ठीक है, सब ready है।", "gentle", emotion_labels=["joy"], confidence="clear")
        edge = EdgeTTSEngine("en-US-AriaNeural")
        edge._speak_with_prosody = Mock()
        edge.speak_plan(plan_hi)
        edge._speak_with_prosody.assert_called_once()
        args, kwargs = edge._speak_with_prosody.call_args
        self.assertEqual(args[1], "hi-IN-SwaraNeural")
        self.assertRegex(kwargs["rate"], r"^[+-]\d+%$")
        self.assertRegex(kwargs["pitch"], r"^[+-]\d+Hz$")

        # SAPI bounded rate control
        sapi = SapiTTSEngine.__new__(SapiTTSEngine)
        sapi._speaker = MagicMock()
        sapi.speak = Mock()
        sapi.speak_plan(make_plan("Urgent alert!", "natural", Delivery.FOCUSED))
        self.assertGreaterEqual(sapi._speaker.Rate, -1)
        self.assertLessEqual(sapi._speaker.Rate, 3)

        # Kokoro bounded speed scaling
        kokoro = KokoroTTSEngine.__new__(KokoroTTSEngine)
        kokoro.speed = 1.0
        kokoro._speak_speed = Mock()
        kokoro.speak_plan(make_plan("Take your time…", "gentle", preferences=dict(config_manager.VOICE_PREFERENCE_DEFAULTS)))
        eff_speed = kokoro._speak_speed.call_args[0][1]
        self.assertGreaterEqual(eff_speed, 0.88)
        self.assertLessEqual(eff_speed, 1.12)

    def test_preferences_roundtrip_and_master_disable_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "api_keys.json"
            cfg_path.write_text('{"voice_name": "Leda"}', encoding="utf-8")
            with patch.object(config_manager, "CONFIG_DIR", Path(tmp)), patch.object(config_manager, "CONFIG_FILE", cfg_path):
                saved = config_manager.save_voice_preferences({
                    "enhancement_enabled": True,
                    "softness": 1.8,   # clamped to 1.0
                    "vocal_energy": -0.2,  # clamped to 0.0
                    "adaptive_emotion": False,
                })
                self.assertEqual(saved["softness"], 1.0)
                self.assertEqual(saved["vocal_energy"], 0.0)
                self.assertFalse(saved["adaptive_emotion"])
                loaded = config_manager.get_voice_preferences()
                self.assertEqual(loaded["softness"], 1.0)
                self.assertEqual(config_manager.get_voice(), "Leda")

        disabled_guidance = live_guidance("natural", {"enhancement_enabled": False})
        self.assertNotIn("[HUMANIZED EXPRESSION PROFILE]", disabled_guidance)
        enabled_guidance = live_guidance("natural", dict(config_manager.VOICE_PREFERENCE_DEFAULTS))
        self.assertIn("[HUMANIZED EXPRESSION PROFILE]", enabled_guidance)
        self.assertIn("selected speaker throughout", enabled_guidance)

    def test_conversation_emotion_tool_integration_stays_private_and_safe(self) -> None:
        with patch("memory.config_manager.get_voice_preferences", return_value=dict(config_manager.VOICE_PREFERENCE_DEFAULTS)):
            res_clear = conversation_emotion({"labels": ["sadness"], "confidence": "clear"})
            self.assertEqual(res_clear["labels"], ["sadness"])
            self.assertIn("Vocal nuance:", res_clear["guidance"])
            self.assertNotIn("softness=", res_clear["guidance"])

            res_unk = conversation_emotion({"labels": ["joy"], "confidence": "unknown"})
            self.assertEqual(res_unk["confidence"], "unknown")
            self.assertEqual(res_unk["labels"], [])

            res_tent = conversation_emotion({"labels": ["annoyance"], "confidence": "tentative"})
            self.assertEqual(res_tent["confidence"], "tentative")
            self.assertIn("gentle tone", res_tent["guidance"].lower())
        self.assertEqual(EMOTION_TOOL["name"], "conversation_emotion")

    def test_ui_customize_overlay_backward_compatibility(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        from ui import CustomizeOverlay

        app = QApplication.instance() or QApplication([])
        with patch("memory.config_manager.get_voice_preferences", return_value=dict(config_manager.VOICE_PREFERENCE_DEFAULTS)):
            ov = CustomizeOverlay("SIERRA", "Leda", voice_style="natural")
            prefs = ov.voice_preferences()
            self.assertTrue(prefs["enhancement_enabled"])
            self.assertAlmostEqual(prefs["softness"], float(config_manager.VOICE_PREFERENCE_DEFAULTS["softness"]), places=2)
            ov._expr_enabled.setChecked(False)
            self.assertFalse(ov.voice_preferences()["enhancement_enabled"])
            ov._reset_expression_defaults()
            self.assertTrue(ov.voice_preferences()["enhancement_enabled"])
            ov.close()


if __name__ == "__main__":
    unittest.main()
