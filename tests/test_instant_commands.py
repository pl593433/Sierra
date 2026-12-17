import asyncio
import unittest
from unittest.mock import Mock, patch

from core import instant_commands
from tests._ci_stubs import ensure_main_imports_available


class InstantCommandTests(unittest.TestCase):
    def test_matches_complete_english_hindi_and_hinglish_commands(self):
        for text in ("Sierra, what time is it?", "abhi kitne baje hain", "अभी कितने बजे हैं।"):
            with self.subTest(text=text):
                self.assertEqual(instant_commands.classify(text).tool, "current_time")
        self.assertEqual(instant_commands.classify("task status #12").args, {"action": "status", "task_id": 12})
        self.assertEqual(instant_commands.classify("system ka status batao").tool, "system_status")

    def test_compound_quoted_and_sensitive_requests_are_not_executed(self):
        for text in ("change the time", "open Clock", "what time is it in Delhi",
                     'my note says "task status #4"', "time and read my email", "cancel task #1",
                     "task status #0", "task status #012", "task status #1000000000"):
            with self.subTest(text=text):
                self.assertIsNone(instant_commands.classify(text))

    def test_dispatch_uses_registered_action_and_denies_mutation(self):
        actions = Mock()
        queue = Mock()
        clock = instant_commands.classify("current time")
        self.assertIs(instant_commands.run(clock, "current time", actions=actions, background=queue,
                                           system_status=Mock()), actions.run.return_value)
        actions.run.assert_called_once_with("current_time", {})
        task = instant_commands.classify("task status 2")
        with patch("core.financial_policy.denial", return_value="Denied") as policy:
            self.assertEqual(instant_commands.run(task, "task status 2", actions=actions, background=queue,
                                                  system_status=Mock()), "Denied")
            policy.assert_called_once_with("background_task", task.args, "task status 2")
        queue.command.assert_not_called()
        unsafe = instant_commands.InstantCommand("background_task", {"action": "cancel"}, "Cancel")
        with self.assertRaises(ValueError):
            instant_commands.run(unsafe, "cancel", actions=actions, background=queue, system_status=Mock())
        queue.command.assert_not_called()

    def test_typed_entry_uses_existing_wake_and_confirmation_gates(self):
        ensure_main_imports_available()
        import main

        owner = main.SierraLive.__new__(main.SierraLive)
        owner.ui = Mock()
        owner._loop = Mock()
        owner._awake = True
        owner._wake_enabled = True
        owner.session = Mock()
        owner._shutdown_if_requested = Mock(return_value=False)
        owner._sleep_if_requested = Mock(return_value=False)
        owner._awareness_command = Mock(return_value=None)
        owner._observe_awareness_message = Mock()
        owner._observe_trading_message = Mock(return_value=None)
        owner._background = Mock()
        owner._action_registry = Mock()
        owner._action_registry.run.return_value = "Local clock"
        with (patch.object(main.learning, "observe"),
              patch.object(main.local_data, "record"),
              patch.object(main.confirm_gate, "pending_ticket", return_value=None) as pending,
              patch.object(main, "apply_natural_companion_command", return_value=None),
              patch.object(asyncio, "run_coroutine_threadsafe") as cloud):
            owner._on_text_command("what time is it?", manual=True)
            owner.ui.show_content.assert_called_once_with("Local time and date", "Local clock")
            owner._action_registry.run.assert_called_once_with("current_time", {})
            cloud.assert_not_called()
            owner._awake = False
            owner._on_text_command("what time is it?", manual=True)
            owner._action_registry.run.assert_called_once()
            owner._awake = True
            pending.return_value = 12.0
            with patch.object(main.confirm_gate, "resolve", return_value=True) as confirm:
                owner._on_text_command("yes", manual=True)
                confirm.assert_called_once()
            owner._action_registry.run.assert_called_once()
            cloud.assert_not_called()

    def test_public_request_does_not_route_camera_text_to_camera(self):
        ensure_main_imports_available()
        import main

        owner = main.SierraLive.__new__(main.SierraLive)
        owner.ui = Mock()
        owner._loop = Mock()
        owner._awake = True
        owner._wake_enabled = True
        owner._shutdown_if_requested = Mock(return_value=False)
        owner._sleep_if_requested = Mock(return_value=False)
        owner._awareness_command = Mock(return_value=None)
        with (patch.object(main.confirm_gate, "pending_ticket", return_value=None) as pending,
              patch("core.camera_vision.camera_intent") as camera,
              patch("core.public_model_request.answer", return_value="Public reply") as route):
            owner._on_text_command("/ask public what do you see on my camera?", manual=True)
            owner.ui.show_content.assert_called_once_with("Public model reply", "Public reply")
            route.assert_called_once_with("what do you see on my camera?")
            camera.assert_not_called()
            pending.return_value = 12.0
            owner._on_text_command("/ask public explain taxonomy", manual=True)
            route.assert_called_once()
            camera.assert_not_called()

    def test_rollback_switch(self):
        with patch.dict("os.environ", {"SIERRA_INSTANT_COMMANDS": "0"}):
            self.assertIsNone(instant_commands.classify("what time is it?"))
