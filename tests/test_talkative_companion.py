from datetime import datetime
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from actions.proactive import (
    InteractionAction,
    InteractionCategory,
    InteractionPriority,
    ProactiveEngine,
    SilenceType,
    classify_work_domain,
)
from core.speech_delivery import (
    PersonalityState,
    live_guidance,
    make_plan,
    select_personality_state,
)
from memory import config_manager


class TalkativeCompanionTests(unittest.TestCase):
    def test_default_personality_preference_targets(self) -> None:
        cp = config_manager.COGNITIVE_PREFERENCE_DEFAULTS
        vp = config_manager.VOICE_PREFERENCE_DEFAULTS
        self.assertEqual(vp["expressiveness"], 1.0)
        self.assertEqual(vp["softness"], 1.0)
        self.assertEqual(vp["humor"], 1.0)
        self.assertEqual(cp["innocence_nature"], 1.0)
        self.assertEqual(cp["spontaneous_initiative"], 1.0)
        self.assertEqual(cp["talkativeness"], 1.0)
        self.assertEqual(cp["curiosity"], 1.0)
        self.assertEqual(cp["playfulness"], 1.0)
        self.assertEqual(cp["professional_discipline"], 1.0)
        self.assertTrue(cp["conversational_momentum"])
        self.assertTrue(cp["memory_continuation"])
        self.assertTrue(cp["independent_topics"])
        self.assertEqual(cp["relaxed_silence_min"], 3)
        self.assertEqual(cp["routine_work_interval_min"], 7)
        self.assertFalse(cp["privacy_screen_context"])
        self.assertFalse(cp["privacy_mic_ambient"])

    def test_relaxed_and_routine_work_initiation_without_total_inactivity(self) -> None:
        pe = ProactiveEngine()
        prefs = dict(config_manager.COGNITIVE_PREFERENCE_DEFAULTS)
        t0 = 10_000.0
        dt_day = datetime(2026, 12, 9, 15, 0)
        cand = pe.gather_candidates(
            memory={"projects": {"Sierra": {"value": "Voice companion upgrade"}}},
            active_app="Visual Studio Code",
            has_screen_context=False,
            prefs=prefs,
        )

        # Relaxed background activity: eligible within 2-5 minutes (e.g. 210s)
        d_relaxed = pe.decide_interaction(
            last_user_speech=t0 - 210,
            candidates=cand,
            prefs=prefs,
            now=t0,
            now_dt=dt_day,
        )
        self.assertIn(d_relaxed.action, {InteractionAction.SPEAK_IMMEDIATELY.value, InteractionAction.ASK_BRIEF_QUESTION.value})
        self.assertEqual(d_relaxed.silence_type, SilenceType.RELAXED_SILENCE.value)

        # Routine work while user IS actively typing/coding on machine (user_active_on_machine=True)
        # Wait 450s (~7.5 min, within 5-10 min window) -> eligible without requiring machine inactivity
        pe2 = ProactiveEngine()
        d_routine = pe2.decide_interaction(
            last_user_speech=t0 - 450,
            candidates=cand,
            prefs=prefs,
            active_app="Visual Studio Code",
            user_active_on_machine=True,
            now=t0,
            now_dt=dt_day,
        )
        self.assertEqual(d_routine.silence_type, SilenceType.ROUTINE_WORK.value)
        self.assertIn(d_routine.action, {InteractionAction.SPEAK_IMMEDIATELY.value, InteractionAction.ASK_BRIEF_QUESTION.value})

    def test_meaningful_silence_types_and_authorized_context_boundaries(self) -> None:
        pe = ProactiveEngine()
        prefs = dict(config_manager.COGNITIVE_PREFERENCE_DEFAULTS)
        t0 = 20_000.0
        cand = [{"topic_key": "t:1", "priority": InteractionPriority.CASUAL.value, "category": InteractionCategory.CASUAL_CONVERSATION.value, "hint": "Chat"}]

        # Temporary absence (>= 45 min with no machine activity) -> remain silent
        d_absent = pe.decide_interaction(last_user_speech=t0 - 3000, candidates=cand, prefs=prefs, user_active_on_machine=False, now=t0)
        self.assertEqual(d_absent.silence_type, SilenceType.TEMPORARY_ABSENCE.value)
        self.assertEqual(d_absent.action, InteractionAction.REMAIN_SILENT.value)

        # Natural completion -> wait rather than forcing continuation
        pe.observe_exchange("Thanks, that's all for now, bye!", "Okay, anytime!", now=t0 - 20)
        d_done = pe.decide_interaction(last_user_speech=t0 - 20, candidates=cand, prefs=prefs, now=t0)
        self.assertEqual(d_done.silence_type, SilenceType.NATURAL_COMPLETION.value)
        self.assertEqual(d_done.action, InteractionAction.WAIT.value)

        # Deep focus -> suppress casual and queue observation
        pe.record_user_engaged()
        d_focus = pe.decide_interaction(last_user_speech=t0 - 500, candidates=cand, prefs={**prefs, "focus_mode": True}, now=t0)
        self.assertEqual(d_focus.silence_type, SilenceType.DEEP_FOCUS.value)
        self.assertEqual(d_focus.action, InteractionAction.QUEUE_OBSERVATION.value)

        # Trading mode -> suppress casual; allow professional warning; resume casual when off
        d_trade_casual = pe.decide_interaction(last_user_speech=t0 - 500, candidates=cand, prefs={**prefs, "trading_mode": True}, now=t0)
        self.assertEqual(d_trade_casual.silence_type, SilenceType.ACTIVE_TRADING.value)
        self.assertEqual(d_trade_casual.action, InteractionAction.QUEUE_OBSERVATION.value)

        warn = [{"topic_key": "risk:1", "priority": InteractionPriority.SIGNIFICANT_WARNING.value, "category": InteractionCategory.IMPORTANT_WARNING.value, "hint": "Margin risk"}]
        d_trade_warn = pe.decide_interaction(last_user_speech=t0 - 500, candidates=warn, prefs={**prefs, "trading_mode": True}, now=t0)
        self.assertEqual(d_trade_warn.action, InteractionAction.PROFESSIONAL_WARNING.value)

        # Prompt with only active app name explicitly forbids fabricating file contents
        prompt_app_only = pe.build_prompt(
            {},
            decision=d_focus,
            active_app="Xcode",
            has_screen_context=False,
            prefs=prefs,
        )
        self.assertIn("ONLY application name is available", prompt_app_only)
        self.assertIn("Never fabricate knowledge", prompt_app_only)

    def test_memory_continuation_independent_topics_and_category_diversity(self) -> None:
        pe = ProactiveEngine()
        prefs = dict(config_manager.COGNITIVE_PREFERENCE_DEFAULTS)
        mem = {
            "sessions": [{"date": "2026-12-08", "summary": "Discussed optimizing Sierra audio latency"}],
            "projects": {"Sierra": {"value": "Desktop AI companion"}},
            "preferences": {"astronomy": {"value": "Deep space telescopes"}},
            "notes": {"sensitive_note": {"value": "My bank otp token is 1234"}},
        }
        candidates = pe.gather_candidates(memory=mem, prefs=prefs)
        keys = {c["topic_key"] for c in candidates}
        cats = {c["category"] for c in candidates}
        # Sensitive memory note must NOT be surfaced in spontaneous candidates
        self.assertFalse(any("otp" in str(c.get("hint", "")).lower() for c in candidates))
        self.assertIn(InteractionCategory.MEMORY_CONTINUATION.value, cats)
        self.assertIn(InteractionCategory.INTERESTING_QUESTION.value, cats)
        self.assertIn(InteractionCategory.HUMOROUS_OBSERVATION.value, cats)
        self.assertTrue(any(k.startswith("indep:") for k in keys))

        # Category diversity: mark one category used, next selection avoids repeating it
        t0 = 30_000.0
        dt_day = datetime(2026, 12, 9, 16, 0)
        d1 = pe.decide_interaction(last_user_speech=t0 - 400, candidates=candidates, prefs=prefs, now=t0, now_dt=dt_day)
        pe.mark_triggered(now=t0, topic_key=d1.topic_key, casual=True, category=d1.category)
        d2 = pe.decide_interaction(last_user_speech=t0 - 400, candidates=candidates, prefs=prefs, now=t0 + 400, now_dt=dt_day)
        self.assertNotEqual(d1.topic_key, d2.topic_key)
        self.assertNotEqual(d1.category, d2.category)

    def test_conversational_momentum_and_api_budget_cap(self) -> None:
        pe = ProactiveEngine()
        # Brief reply while coding is interpreted as concentration, not rejection
        snap_brief = pe.observe_exchange("ok", work_domain="coding")
        self.assertEqual(snap_brief["interpretation"], "likely_concentrating")
        self.assertFalse(snap_brief["natural_end"])

        # Engaged reply boosts momentum
        snap_eng = pe.observe_exchange("Wait, what if we try a different async pattern for this?", "Good question!")
        self.assertEqual(snap_eng["interpretation"], "engaged")
        self.assertGreater(snap_eng["momentum"], 0.5)

        # API budget cap bounds background inference calls
        prefs = {**config_manager.COGNITIVE_PREFERENCE_DEFAULTS, "bg_inference_hourly_limit": 2, "spontaneous_max_per_hour": 10}
        t0 = 40_000.0
        pe.mark_triggered(now=t0 - 1200, topic_key="a", casual=True, used_inference=True)
        pe.mark_triggered(now=t0 - 600, topic_key="b", casual=True, used_inference=True)
        cand = [{"topic_key": "c", "priority": InteractionPriority.CASUAL.value, "hint": "New idea"}]
        d_capped = pe.decide_interaction(last_user_speech=t0 - 500, candidates=cand, prefs=prefs, now=t0)
        self.assertEqual(d_capped.action, InteractionAction.REMAIN_SILENT.value)
        self.assertIn("budget", d_capped.reason.lower())

    def test_all_section_17_natural_language_commands(self) -> None:
        commands = [
            "Sierra, aaj zyada baat karo.",
            "Mere kaam ke saath casually baat karti raho.",
            "Khud se conversation start kiya karo.",
            "Purani baatein bhi kabhi continue kiya karo.",
            "Thoda mazaak bhi kiya karo.",
            "Abhi main free hoon.",
            "Abhi mujhe focus karna hai.",
            "Thodi der chup raho.",
            "Sirf important baaton ke liye bolna.",
            "Trading mode on.",
            "Normal personality mein aa jao.",
            "Background conversation band karo.",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "api_keys.json"
            cfg.write_text("{}", encoding="utf-8")
            with (
                patch.object(config_manager, "CONFIG_DIR", Path(tmp)),
                patch.object(config_manager, "CONFIG_FILE", cfg),
                patch("memory.config_manager._record_companion_learning_signal"),
            ):
                for cmd in commands:
                    msg = config_manager.apply_natural_companion_command(cmd)
                    self.assertIsNotNone(msg, f"NL command not matched: {cmd}")

                # Verify specific state effects
                config_manager.apply_natural_companion_command("Abhi main free hoon.")
                self.assertEqual(config_manager.get_cognitive_preferences()["user_availability"], "free")
                self.assertFalse(config_manager.get_cognitive_preferences()["focus_mode"])

                config_manager.apply_natural_companion_command("Thodi der chup raho.")
                self.assertGreater(config_manager.get_cognitive_preferences()["silence_until_epoch"], int(time.time()))
                self.assertEqual(
                    select_personality_state("Hello", cognitive_prefs=config_manager.get_cognitive_preferences()),
                    PersonalityState.QUIET_COMPANION,
                )

                config_manager.apply_natural_companion_command("Normal personality mein aa jao.")
                self.assertEqual(config_manager.get_cognitive_preferences()["silence_until_epoch"], 0)
                self.assertTrue(config_manager.get_cognitive_preferences()["confirm_high_impact"])

    def test_voice_and_prompt_integration(self) -> None:
        cp = dict(config_manager.COGNITIVE_PREFERENCE_DEFAULTS)
        vp = dict(config_manager.VOICE_PREFERENCE_DEFAULTS)
        guide = live_guidance("natural", vp, cp)
        self.assertIn("naturally talkative", guide.lower())
        self.assertIn("conversational momentum", guide.lower())
        self.assertIn("subtle natural micro-expressions", guide.lower())

        prompt = (Path(__file__).resolve().parents[1] / "core" / "prompt.txt").read_text(encoding="utf-8")
        self.assertIn("[NATURALLY TALKATIVE & PROACTIVE COMPANION]", prompt)
        self.assertIn("never invent unseen screen/file contents", prompt)

        plan = make_plan(
            "Hehe, ye bug toh bada shaitaan nikla! Chaliye isko fix karte hain.",
            "expressive",
            emotion_labels=["amusement", "curiosity"],
            confidence="clear",
            preferences=vp,
            normalized=True,
        )
        self.assertEqual(plan.emotion, "amusement")
        self.assertNotIn("[", plan.spoken_text)
        self.assertEqual(classify_work_domain("Safari", []), "routine")


if __name__ == "__main__":
    unittest.main()
