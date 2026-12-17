from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from actions.proactive import InteractionAction, InteractionPriority, ProactiveEngine
from core.cognitive_engine import check_calculation_claim
from core.speech_delivery import (
    EmotionMode,
    PersonalityState,
    live_guidance,
    make_plan,
    select_personality_state,
)
from memory import config_manager


class AmbientCompanionTests(unittest.TestCase):
    def test_preferred_behavioral_targets_and_22_emotions(self) -> None:
        self.assertEqual(config_manager.VOICE_PREFERENCE_DEFAULTS["expressiveness"], 1.0)
        self.assertEqual(config_manager.VOICE_PREFERENCE_DEFAULTS["softness"], 1.0)
        self.assertEqual(config_manager.VOICE_PREFERENCE_DEFAULTS["humor"], 1.0)
        self.assertEqual(config_manager.COGNITIVE_PREFERENCE_DEFAULTS["innocence_nature"], 1.0)
        self.assertEqual(config_manager.COGNITIVE_PREFERENCE_DEFAULTS["spontaneous_initiative"], 1.0)
        self.assertEqual(config_manager.COGNITIVE_PREFERENCE_DEFAULTS["professional_discipline"], 1.0)
        # Privacy defaults remain strictly opt-in
        self.assertFalse(config_manager.COGNITIVE_PREFERENCE_DEFAULTS["privacy_screen_context"])
        self.assertFalse(config_manager.COGNITIVE_PREFERENCE_DEFAULTS["privacy_mic_ambient"])

        for mode in (EmotionMode.GENTLE_EMBARRASSMENT, EmotionMode.RELIEF, EmotionMode.APPRECIATION):
            plan = make_plan(
                "Achha, thank you so much!",
                "natural",
                emotion_labels=[mode.value],
                confidence="clear",
                preferences=dict(config_manager.VOICE_PREFERENCE_DEFAULTS),
                normalized=True,
            )
            self.assertEqual(plan.emotion, mode.value)
            self.assertGreaterEqual(plan.words_per_minute, 140)
            self.assertLessEqual(plan.words_per_minute, 188)

    def test_adaptive_personality_states_and_transitions(self) -> None:
        cp = dict(config_manager.COGNITIVE_PREFERENCE_DEFAULTS)
        # Everyday casual default
        self.assertEqual(select_personality_state("Aaj mausam kitna achha hai", cognitive_prefs=cp), PersonalityState.EVERYDAY_COMPANION)
        # Browser open alone must NOT assume professional/trading mode if casual chat
        self.assertEqual(select_personality_state("Let's chat", context_text="App open: Safari", cognitive_prefs=cp), PersonalityState.EVERYDAY_COMPANION)
        # Transition into trading discipline
        self.assertEqual(select_personality_state("Check Nifty option chain VaR and drawdown", cognitive_prefs=cp), PersonalityState.PROFESSIONAL_TRADING)
        # Transition into coding/work
        self.assertEqual(select_personality_state("Debug this Python API traceback", cognitive_prefs=cp), PersonalityState.PROFESSIONAL_WORK)
        # Emotional support state
        self.assertEqual(select_personality_state("Mujhe aaj bahut udaas lag raha hai", emotion_labels=["sadness"], cognitive_prefs=cp), PersonalityState.EMOTIONAL_SUPPORT)
        # Playful state
        self.assertEqual(select_personality_state("Haha that was funny!", emotion_labels=["amusement"], cognitive_prefs=cp), PersonalityState.PLAYFUL)
        # Explicit silence -> Quiet companion
        self.assertEqual(select_personality_state("Hi Sierra", cognitive_prefs={**cp, "silence_requested": True}), PersonalityState.QUIET_COMPANION)

        guide = live_guidance("natural", dict(config_manager.VOICE_PREFERENCE_DEFAULTS), cp)
        self.assertIn("innocent-natured warmth", guide)
        self.assertIn("Never simulate guilt, jealousy", guide)
        self.assertIn("khair, sukoon", guide)

    def test_calculation_correction_check(self) -> None:
        ok = check_calculation_claim(100.5, 100.0, rel_tol=0.01)
        self.assertFalse(ok["mismatch"])
        bad = check_calculation_claim(125.0, 100.0, rel_tol=0.01)
        self.assertTrue(bad["mismatch"])
        self.assertIn("discrepancy", bad["note"].lower())

    def test_spontaneous_decision_engine_cooldown_backoff_quiet_focus(self) -> None:
        pe = ProactiveEngine(min_silence_secs=900, check_cooldown=900)
        prefs = dict(config_manager.COGNITIVE_PREFERENCE_DEFAULTS)
        t0 = 10_000.0
        dt_day = datetime(2026, 12, 9, 14, 0)
        dt_night = datetime(2026, 12, 9, 23, 30)

        # No meaningful candidate -> silent even when idle
        d_empty = pe.decide_interaction(last_user_speech=t0 - 2000, candidates=[], prefs=prefs, now=t0, now_dt=dt_day)
        self.assertEqual(d_empty.action, InteractionAction.REMAIN_SILENT.value)

        cand = [{"topic_key": "proj:sierra", "priority": InteractionPriority.CASUAL.value, "hint": "Project check", "question": True}]
        # Eligible idle + meaningful candidate -> ask_brief_question
        d_ok = pe.decide_interaction(last_user_speech=t0 - 1200, candidates=cand, prefs=prefs, now=t0, now_dt=dt_day)
        self.assertEqual(d_ok.action, InteractionAction.ASK_BRIEF_QUESTION.value)
        pe.mark_triggered(now=t0, topic_key="proj:sierra", casual=True)

        # Duplicate topic within 60 min discarded
        d_dup = pe.decide_interaction(last_user_speech=t0 - 2500, candidates=cand, prefs=prefs, now=t0 + 1500, now_dt=dt_day)
        self.assertEqual(d_dup.action, InteractionAction.DISCARD.value)

        # Casual suppressed during focus_mode / trading_mode; critical warning still allowed
        cand2 = [{"topic_key": "idea:2", "priority": InteractionPriority.CASUAL.value, "hint": "Casual idea"}]
        d_focus = pe.decide_interaction(last_user_speech=t0 - 2500, candidates=cand2, prefs={**prefs, "focus_mode": True}, now=t0 + 1500, now_dt=dt_day)
        self.assertEqual(d_focus.action, InteractionAction.QUEUE_OBSERVATION.value)

        crit = [{"topic_key": "risk:drawdown", "priority": InteractionPriority.SIGNIFICANT_WARNING.value, "hint": "Drawdown alert"}]
        d_crit = pe.decide_interaction(last_user_speech=t0 - 2500, candidates=crit, prefs={**prefs, "trading_mode": True}, now=t0 + 1500, now_dt=dt_day)
        self.assertEqual(d_crit.action, InteractionAction.PROFESSIONAL_WARNING.value)

        # Quiet hours block casual chat
        d_quiet = pe.decide_interaction(last_user_speech=t0 - 2500, candidates=cand2, prefs={**prefs, "quiet_hours_enabled": True}, now=t0 + 1500, now_dt=dt_night)
        self.assertEqual(d_quiet.action, InteractionAction.REMAIN_SILENT.value)

        # 2 unanswered casual attempts trigger >= 60-minute backoff
        pe.record_unanswered(now=t0 + 1500)
        pe.record_unanswered(now=t0 + 1600)
        d_backoff = pe.decide_interaction(last_user_speech=t0 - 3000, candidates=cand2, prefs=prefs, now=t0 + 2600, now_dt=dt_day)
        self.assertEqual(d_backoff.action, InteractionAction.REMAIN_SILENT.value)
        # Engaging resets backoff cleanly
        pe.record_user_engaged()
        d_resumed = pe.decide_interaction(last_user_speech=t0 - 3000, candidates=cand2, prefs=prefs, now=t0 + 2600, now_dt=dt_day)
        self.assertEqual(d_resumed.action, InteractionAction.SPEAK_IMMEDIATELY.value)

        # Interaction feedback bounds
        pe.record_feedback("too_frequent")
        self.assertLess(pe._user_engagement_bias, 0.0)

    def test_natural_language_companion_commands_and_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "api_keys.json"
            cfg.write_text("{}", encoding="utf-8")
            with patch.object(config_manager, "CONFIG_DIR", Path(tmp)), patch.object(config_manager, "CONFIG_FILE", cfg):
                self.assertIsNotNone(config_manager.apply_natural_companion_command("Trading mode on"))
                self.assertTrue(config_manager.get_cognitive_preferences()["trading_mode"])

                self.assertIsNotNone(config_manager.apply_natural_companion_command("Sierra, aaj thoda casually baat karo."))
                self.assertFalse(config_manager.get_cognitive_preferences()["trading_mode"])
                self.assertFalse(config_manager.get_cognitive_preferences()["focus_mode"])

                self.assertIsNotNone(config_manager.apply_natural_companion_command("Abhi mujhe disturb mat karna"))
                self.assertTrue(config_manager.get_cognitive_preferences()["silence_requested"])

                self.assertIsNotNone(config_manager.apply_natural_companion_command("Spontaneous conversation band karo"))
                self.assertEqual(config_manager.get_cognitive_preferences()["spontaneous_initiative"], 0.0)
                self.assertFalse(config_manager.get_cognitive_preferences()["proactive_suggestions"])

                # Security invariant unaffected by NL preferences
                self.assertTrue(config_manager.get_cognitive_preferences()["confirm_high_impact"])

    def test_sierra_live_initializes_ambient_proactive_and_config(self) -> None:
        from unittest.mock import Mock
        import main as sierra_main

        ui_stub = MagicMock()
        ui_stub.muted = False
        ui_stub.current_file = ""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "api_keys.json"
            cfg.write_text('{"assistant_name": "Sierra"}\n', encoding="utf-8")
            with (
                patch.object(sierra_main.local_data, "DATA_DIR", Path(tmp)),
                patch.object(config_manager, "CONFIG_FILE", cfg),
                patch.object(sierra_main, "discover_actions", return_value=Mock(names=Mock(return_value=set()), get_tool_declarations=Mock(return_value=[]))),
                patch.object(sierra_main, "discover_plugins", return_value=Mock(list_for_ui=Mock(return_value=[]), settings_schemas=Mock(return_value=[]), get_tool_declarations=Mock(return_value=[]), has=Mock(return_value=False))),
                patch.object(sierra_main, "get_wake_word_enabled", return_value=False),
                patch.object(sierra_main, "get_push_to_talk_enabled", return_value=False),
                patch.object(sierra_main, "OfflineAgent", return_value=Mock()),
            ):
                sierra = sierra_main.SierraLive(ui_stub)
                try:
                    self.assertTrue(hasattr(sierra, "_proactive"))
                    gcfg = sierra._build_config()
                    self.assertIn("innocent-natured warmth", gcfg.system_instruction)
                finally:
                    sierra.shutdown()


if __name__ == "__main__":
    unittest.main()
