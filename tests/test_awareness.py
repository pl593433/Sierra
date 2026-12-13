import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

from core.awareness import Awareness, MODULES, is_control, is_observable_tool, memory_health, outcome
from core.background_tasks import BackgroundTasks
from core.financial_policy import denial
from memory.learning import Learning


class AwarenessTests(unittest.TestCase):
    def setUp(self):
        self.epoch = 1_800_000_000.0
        self.mono = 1000.0
        self.settings = {}
        self.engine = self.restart()

    def restart(self):
        return Awareness(lambda: dict(self.settings), self.settings.update,
                         clock=lambda: self.epoch, monotonic=lambda: self.mono)

    def advance(self, seconds):
        self.epoch += seconds
        self.mono += seconds

    def message(self, text):
        self.engine.observe_message(text, "typed")

    def command(self, text, **kwargs):
        return self.engine.command(text, **kwargs)

    def activate_notice(self):
        self.command("Proactive on")
        self.command("Proactive frequency high")
        self.advance(200)

    def test_frustration_after_repeated_coding_failures(self):
        for _ in range(2):
            self.engine.observe_tool("code_helper", "Could not compile")
        self.message("The Python tests failed again")
        self.assertIn("possible frustration", self.command("Awareness status"))

    def test_emotional_voice_guidance_uses_existing_delivery(self):
        self.message("I am very frustrated")
        with patch("core.speech_delivery.guidance_for_emotion", return_value="Speak calmly.") as guide:
            self.assertIn("Speak calmly", self.engine.delivery_hint())
        self.assertEqual(guide.call_args.args[:2], (["annoyance"], "tentative"))

    def test_user_correction_beats_later_model_guess(self):
        self.message("I am not sad")
        self.engine.observe_model_emotion(["sadness"], "I am not sad")
        self.assertIn("user corrected estimate", self.command("Awareness status"))
        self.assertEqual(self.engine.delivery_hint(), "")

    def test_project_preference_change_is_scoped(self):
        self.command("Awareness project Alpha")
        self.command("Awareness preference brief")
        self.assertIn("brief", self.engine.delivery_hint())
        self.command("Awareness project Beta")
        self.assertNotIn("brief", self.engine.delivery_hint())
        self.command("Awareness preference detailed")
        self.assertIn("fuller", self.engine.delivery_hint())
        self.command("Awareness project Alpha")
        self.assertIn("brief", self.engine.delivery_hint())

    def test_ambiguous_reference_requests_grounding(self):
        self.message("Use the same as before")
        self.assertIn("reference remains ambiguous", self.engine.delivery_hint())

    def test_project_switch_preserves_distinct_job_context(self):
        self.command("Awareness project Alpha")
        self.engine.observe_task(1, "queued", 0, ())
        self.command("Awareness project Beta")
        self.engine.observe_task(1, "done", 0, ())
        self.engine.observe_task(2, "running", 2, (1,))
        self.assertIn("1 running", self.command("Awareness status"))
        self.command("Awareness project Alpha")
        self.assertIn("1 done", self.command("Awareness status"))

    def test_tasks_can_run_concurrently_and_keep_their_states(self):
        released = Event()
        started = [Event(), Event()]
        finished = Event()
        completed = []
        def work(event):
            event.set()
            released.wait(3)
            return "Done."
        def report(job):
            completed.append(job.id)
            if len(completed) == 2:
                finished.set()
        queue = BackgroundTasks(report, observe=self.engine.observe_task)
        for i, event in enumerate(started):
            queue.submit("work", "private description", lambda e=event: work(e), lane=str(i))
        try:
            self.assertTrue(all(event.wait(2) for event in started))
            self.assertIn("2 running", self.command("Awareness status"))
        finally:
            released.set()
        self.assertTrue(finished.wait(2))
        self.assertIn("2 done", self.command("Awareness status"))

    def test_failed_task_produces_at_most_one_notice(self):
        self.activate_notice()
        self.engine.observe_task(1, "failed", 0, ())
        self.assertIn("task 1 failed", self.engine.proactive({}).text)
        self.assertIn("reported a failure", self.command("Awareness explain"))
        self.advance(200)
        self.assertIsNone(self.engine.proactive({}))

    def test_existing_task_notification_prevents_duplicate(self):
        self.activate_notice()
        self.engine.observe_task(1, "failed", 0, ())
        self.engine.task_notification_delivered(1)
        self.assertIsNone(self.engine.proactive({}))

    def test_deadline_has_priority_over_failed_task(self):
        self.activate_notice()
        self.engine.observe_task(1, "failed", 0, ())
        due = datetime.fromtimestamp(self.epoch + 480).strftime("%Y-%m-%d %H:%M")
        self.assertIn("deadline tracked", self.command(f"Awareness deadline {due}"))
        self.assertIn("deadline", self.engine.proactive({}).text)
        self.assertIn("deadline is approaching", self.command("Awareness explain"))

    def test_clock_and_due_reminder_use_real_time_data(self):
        self.engine.observe_deadline(7, self.epoch)
        signal = self.engine._get("temporal")
        self.assertEqual(signal.value, "Reminder 7 is due")
        self.assertIn(datetime.fromtimestamp(self.epoch).strftime("%Y"), signal.evidence)
        self.advance(300)
        self.assertIsNone(self.engine._get("temporal"))

    def test_offline_mode_reports_observed_connection_loss(self):
        self.engine.observe_service("offline")
        self.assertIn("System: offline", self.command("Awareness status"))
        self.engine.observe_service("online")
        self.assertIn("System: online", self.command("Awareness status"))

    def test_api_failure_and_rate_limit_are_distinct_from_connectivity(self):
        self.engine.observe_tool("google_gmail_search", {"status": "error", "message": "HTTP 429"})
        report = self.command("Awareness status")
        self.assertIn("System: tool error observed", report)
        self.assertIn("Resource: API rate limit", report)
        self.assertNotIn("offline", report)

    def test_destructive_file_wording_never_performs_action(self):
        self.message("Delete my old project directory and overwrite it")
        self.assertIn("possible data loss", self.command("Awareness status"))

    def test_financial_policy_still_enforces_read_only(self):
        verdict = denial("browser_control", {"action": "click"}, "Place a live order for Nifty")
        self.assertTrue(verdict)
        self.engine.observe_tool("browser_control", None, blocked=True)
        self.assertIn("financial action blocked", self.command("Awareness status"))
        self.assertIsNone(denial("market_details", {"action": "depth"}, "Read Nifty quotes"))

    def test_stale_market_data_is_uncertain(self):
        self.message("Nifty trading analysis using stale data")
        self.assertIn("verify financial evidence", self.command("Awareness status"))
        self.assertIn("Distinguish estimates", self.engine.delivery_hint())

    def test_dismissal_suppresses_new_suggestions(self):
        self.activate_notice()
        self.engine.observe_task(1, "failed", 0, ())
        self.command("Awareness dismiss")
        self.advance(1000)
        self.engine.observe_task(2, "failed", 0, ())
        self.assertIsNone(self.engine.proactive({}))
        self.advance(800)
        self.assertIsNotNone(self.engine.proactive({}))

    def test_focus_mode_uses_existing_preferences(self):
        self.activate_notice()
        self.engine.observe_task(1, "failed", 0, ())
        prefs = {}
        self.command("Focus mode on", preferences=prefs, save_preferences=prefs.update)
        self.assertTrue(prefs["focus_mode"])
        self.assertIsNone(self.engine.proactive(prefs))
        self.command("Focus mode off", preferences=prefs, save_preferences=prefs.update)
        self.advance(46)
        self.assertIsNotNone(self.engine.proactive(prefs))

    def test_quiet_mode_and_busy_override_urgency(self):
        self.activate_notice()
        self.engine.observe_task(1, "failed", 0, ())
        prefs = {}
        self.command("Quiet mode on", preferences=prefs, save_preferences=prefs.update)
        self.assertIsNone(self.engine.proactive(prefs))
        self.command("Quiet mode off", preferences=prefs, save_preferences=prefs.update)
        self.advance(46)
        self.assertIsNone(self.engine.proactive(prefs, quiet_hours=True))
        self.assertIsNone(self.engine.proactive(prefs, busy=True))
        self.assertIsNotNone(self.engine.proactive(prefs))

    def test_restart_keeps_settings_only(self):
        self.command("Awareness project Alpha")
        self.command("Awareness disable emotional")
        self.command("Proactive frequency low")
        self.command("Proactive on")
        self.engine = self.restart()
        self.assertIn("emotional: disabled", self.command("Awareness modules"))
        self.assertIn("Proactive: on", self.command("Awareness status"))
        self.assertNotIn("Alpha", self.command("Awareness status"))
        self.assertEqual(self.settings["frequency"], "low")

    def test_temporary_state_expires(self):
        self.command("Awareness project Alpha")
        self.command("Awareness preference brief")
        self.message("I am frustrated")
        self.advance(1801)
        self.assertNotIn("Alpha", self.command("Awareness status"))
        self.assertEqual(self.engine.delivery_hint(), "")

    def test_memory_conflict_and_freshness_are_aggregate_only(self):
        rows = [{"category": "preferences", "key": "reply_length", "value": "brief", "updated": "2000-01-01"},
                {"category": "preferences", "key": "reply length", "value": "detailed", "updated": "2030-01-01"}]
        self.assertEqual(memory_health(rows, self.epoch), (1, 1))
        self.engine.observe_diagnostics("", rows)
        report = self.command("Awareness diagnostics")
        self.assertIn("1 potential conflicts", report)
        self.assertNotIn("detailed", report)

    def test_unavailable_tool_and_unverified_success(self):
        self.engine.set_inventory(["current_time"])
        self.engine.observe_tool("missing_tool", "Unknown tool: missing_tool")
        self.assertIn("Self: tool unavailable", self.command("Awareness status"))
        self.assertEqual(outcome("Finished successfully."), "reported")
        self.assertEqual(outcome({"status": "ok", "verified": False}), "reported")
        self.assertEqual(outcome({"status": "ok", "verified": True, "message": "Could not finish"}), "failed")
        self.assertEqual(outcome({"status": "ok", "verified": True}), "verified")

    def test_concurrent_events_are_bounded(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda n: self.engine.observe_task(n, "running", n % 4, ()), range(100)))
        self.assertLessEqual(len(self.engine._jobs), 24)
        self.assertEqual(sum(Counter(job[0] for job in self.engine._jobs.values()).values()), 24)

    def test_module_disable_takes_effect_immediately(self):
        self.message("I am frustrated")
        self.command("Awareness disable emotional")
        self.message("I am sad")
        self.assertNotIn("Emotion:", self.command("Awareness status"))
        self.assertEqual(len(MODULES), 20)

    def test_empty_idle_cycle_calls_no_model(self):
        self.activate_notice()
        with patch("core.speech_delivery.guidance_for_emotion") as provider:
            for _ in range(100):
                self.assertIsNone(self.engine.proactive({}))
            provider.assert_not_called()

    def test_visual_tools_and_permissions_are_outside_awareness(self):
        for name in ("screen_process", "camera_control", "click_at"):
            self.assertFalse(is_observable_tool(name))
            self.engine.observe_tool(name, {"status": "error", "message": "private frame"})
        self.assertEqual(self.engine._signals, {})
        self.assertIn("outside awareness", self.command("Awareness privacy status"))

    def test_sensitive_input_is_never_stored(self):
        value = "TEST-CREDENTIAL-123"
        self.message(f"my password is {value}")
        self.command(f"Awareness project password {value}")
        self.assertNotIn(value, repr(vars(self.engine)))
        self.assertNotIn(value, self.command("Awareness status"))

    def test_existing_learning_rollback_still_works(self):
        with TemporaryDirectory() as path:
            learning = Learning(Path(path) / "test.sqlite3")
            from memory.learning import _WORKER

            learning.observe("My project name is Atlas, not Flint.")
            learning.observe("Actually, we call our app Juniper now.")
            _WORKER.submit(lambda: None).result(timeout=3)
            older = json.loads(learning.command("learning list"))["records"][-1]["id"]
            self.assertIn("Restored", learning.command(f"learning rollback {older}"))
            self.assertEqual(learning.retrieve("What is our product called?")[0]["lesson"], "Atlas")

    def test_social_context_and_preference_change_actual_delivery(self):
        self.message("Please just listen, no advice")
        self.assertIn("avoid unsolicited advice", self.engine.delivery_hint())

    def test_cognitive_and_situational_sources_are_evidence_labelled(self):
        from core import cognitive_engine
        with patch.object(cognitive_engine, "screen_cognitive_biases", return_value=[{"bias": "anchoring"}]):
            self.message("Review the coding tests")
        report = self.command("Awareness status")
        self.assertIn("Cognitive: counter-check available", report)
        self.assertIn("external activity is unknown", report)
        self.assertIn("availability unconfirmed", report)

    def test_system_resources_and_temporal_session_status(self):
        self.engine.observe_tool("system_status", {"cpu_percent": 10, "ram_percent": 23})
        self.advance(7)
        report = self.command("Awareness status")
        self.assertIn("CPU 10% · memory 23%", report)
        self.assertIn("Session elapsed: 7s", report)

    def test_master_off_clears_temporary_state_and_proactive_off_persists(self):
        self.command("Awareness project Alpha")
        self.command("Proactive off")
        self.command("Awareness off")
        self.assertFalse(self.engine.legacy_proactive_allowed)
        self.assertFalse(self.engine.enabled)
        self.assertNotIn("Alpha", self.command("Awareness status"))

    def test_control_syntax_is_explicit(self):
        self.assertTrue(is_control("Sierra, awareness status."))
        self.assertFalse(is_control("Awareness on environmental issues is important"))
        self.assertIsNone(self.command("Proactive ideas are valuable"))


    def test_proactive_on_recovers_disabled_companion_settings_and_reports_focus(self):
        prefs = {"proactive_suggestions": False, "ambient_awareness": False, "focus_mode": True}
        reply = self.command("Sierra, turn on proactive mode.", preferences=prefs, save_preferences=prefs.update)
        self.assertIn("paused by Focus mode", reply)
        self.assertTrue(prefs["proactive_suggestions"])
        self.assertTrue(prefs["ambient_awareness"])
        self.assertIn("paused by Focus mode", self.command("Awareness status", preferences=prefs))
        self.command("Focus mode band karo", preferences=prefs, save_preferences=prefs.update)
        self.engine.observe_task(9, "failed", 0, ())
        self.assertIsNone(self.engine.proactive(prefs))
        self.advance(46)
        self.assertIsNotNone(self.engine.proactive(prefs))

    def test_spoken_mode_aliases_and_unrelated_statements(self):
        prefs = {}
        self.assertEqual(self.command("Sierra, switch to focus mode", preferences=prefs, save_preferences=prefs.update),
                         "Focus mode on.")
        self.assertEqual(self.command("Quit mode on", preferences=prefs, save_preferences=prefs.update),
                         "Quiet mode on.")
        self.assertTrue(prefs["focus_mode"] and prefs["silence_requested"])
        self.assertIsNone(self.command("I was thinking about focus mode on my phone"))


    def test_mixed_feelings_are_preserved_and_scoped_to_topic(self):
        self.message("I am happy but confused about Python coding.")
        self.assertIn("joy + confusion", self.command("Awareness status"))
        self.message("Show my calendar schedule")
        self.assertNotIn("Emotion:", self.command("Awareness status"))
        self.assertIn("Previous project topic: coding", self.command("Awareness status"))

    def test_unrelated_negation_does_not_correct_emotion(self):
        self.message("I feel happy. I am not using Python.")
        self.assertIn("possible joy", self.command("Awareness status"))

    def test_connection_health_and_tool_errors_are_independent(self):
        self.engine.observe_service("offline")
        self.engine.observe_tool("example", {"status": "error"})
        self.assertIn("System: offline", self.command("Awareness status"))
        self.engine.observe_service("online")
        self.assertIn("Connection restored", self.command("Awareness status"))

    def test_listening_takes_precedence_over_an_occupational_mention(self):
        self.message("My manager upset me. Please just listen.")
        self.assertIn("avoid unsolicited advice", self.engine.delivery_hint())
        self.message("What should I do?")
        self.assertIn("practical next step", self.engine.delivery_hint())

    def test_high_risk_is_visible_in_delivery_and_survives_moderate_cue(self):
        self.message("Delete my folder and review stale market data.")
        self.assertIn("possible data loss", self.command("Awareness status"))
        self.assertIn("Wait for required confirmation", self.engine.delivery_hint())

    def test_tool_status_distinguishes_reported_and_verified(self):
        self.engine.observe_tool("example", "Finished")
        self.assertIn("Last tool outcome: example: reported", self.command("Awareness status"))
        self.engine.observe_tool("example", {"status": "ok", "verified": True})
        self.assertIn("Last tool outcome: example: verified", self.command("Awareness status"))

    def test_activity_status_reports_queued_task_dependencies(self):
        self.engine.observe_task(1, "running", 0, ())
        self.engine.observe_task(2, "queued", 0, (1,))
        self.assertIn("Queued tasks with dependencies: 1", self.command("Awareness status"))

    def test_inactive_project_deadline_can_trigger_one_overdue_notice(self):
        self.activate_notice()
        self.command("Awareness project Atlas")
        due = datetime.fromtimestamp(self.epoch + 120).strftime("%Y-%m-%d %H:%M")
        self.command(f"Awareness deadline {due}")
        self.command("Awareness project Beta")
        self.advance(121)
        self.assertIn("just passed", self.engine.proactive({}).text)
        self.advance(180)
        self.assertIsNone(self.engine.proactive({}))

    def test_repeated_tool_failure_notice_respects_focus_and_deduplication(self):
        self.activate_notice()
        for _ in range(3):
            self.engine.observe_tool("example", {"status": "failed"})
        self.assertIsNone(self.engine.proactive({"focus_mode": True}))
        self.assertIn("failed repeatedly", self.engine.proactive({}).text)
        self.advance(181)
        self.assertIsNone(self.engine.proactive({}))


class AwarenessDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_control_cannot_use_stale_or_model_supplied_text(self):
        from types import SimpleNamespace
        from main import SierraLive

        instance = SierraLive.__new__(SierraLive)
        instance._awareness = Awareness(lambda: {}, lambda _: None)
        tool = SimpleNamespace(name="awareness_control", id="test")
        response = await instance._execute_tool(tool, learning_source="awareness off")
        self.assertIn("Say the awareness control", response.response["result"])
        self.assertTrue(instance._awareness.enabled)
        with patch("main.get_cognitive_preferences", return_value={}):
            response = await instance._execute_tool(tool, awareness_voice_text="awareness off")
        self.assertEqual(response.response["result"], "Awareness off.")
        self.assertFalse(instance._awareness.enabled)


    async def test_mode_commands_apply_once_without_model_tool_and_without_finished_flag(self):
        from types import SimpleNamespace
        import main
        from google.genai import types

        for transcript_finished in (False, True):
            with self.subTest(transcript_finished=transcript_finished):
                instance = main.SierraLive.__new__(main.SierraLive)
                instance._awareness = Awareness(lambda: {}, lambda _: None)
                instance.ui = SimpleNamespace(muted=False, write_log=Mock(), show_content=Mock())
                instance._input_blocked_by_secure_desktop = lambda: False
                instance._shutdown_if_requested = lambda _: False
                instance._sleep_if_requested = lambda _: False
                instance._interrupted = False
                instance._turn_done_event = None
                instance._session_log = []
                instance._tool_results_lock = Lock()
                instance._turn_tool_results = {}
                instance._execute_tool = AsyncMock()

                async def receive():
                    yield types.LiveServerMessage(server_content=types.LiveServerContent(
                        input_transcription=types.Transcription(
                            text="Sierra, quiet mode on.", finished=transcript_finished),
                    ))
                    yield types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=True))
                    raise asyncio.CancelledError

                instance.session = SimpleNamespace(receive=receive)
                with (patch("main.get_cognitive_preferences", return_value={}),
                      patch("memory.config_manager.save_cognitive_preferences") as save,
                      patch("main.apply_natural_companion_command") as legacy,
                      patch.object(main.local_data, "record_live"),
                      patch.object(main.learning, "observe")):
                    with self.assertRaises(asyncio.CancelledError):
                        await instance._receive_audio()
                save.assert_called_once()
                self.assertTrue(save.call_args.args[0]["silence_requested"])
                legacy.assert_not_called()
                instance._execute_tool.assert_not_awaited()
                instance.ui.show_content.assert_called_once_with("Awareness", "Quiet mode on.")


if __name__ == "__main__":
    unittest.main()
