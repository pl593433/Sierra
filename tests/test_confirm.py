import threading
import unittest
from unittest.mock import Mock, patch

from core import confirm


class VoiceConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.reset = patch.multiple(
            confirm, _pending=None, _show_cb=Mock(), _hide_cb=Mock(), _log_cb=Mock(),
        )
        self.reset.start()
        self.addCleanup(self.reset.stop)

    def test_only_fresh_armed_yes_runs_action_once(self):
        ran = threading.Event()
        self.assertIn("Do not tell the user how to answer", confirm.request("send", "Send message", "", ran.set))
        ticket = confirm.pending_ticket()
        self.assertFalse(confirm.resolve_reply("yes", ticket))
        confirm.arm_voice(ticket)
        self.assertFalse(confirm.resolve_reply("yes and send another", ticket))
        self.assertTrue(confirm.resolve_reply("Haan.", ticket))
        self.assertTrue(ran.wait(1))
        self.assertFalse(confirm.resolve_reply("yes", ticket))

    def test_no_cancels_without_running_action(self):
        action = Mock()
        confirm.request("send", "Send message", "", action)
        ticket = confirm.pending_ticket()
        confirm.arm_voice(ticket)
        self.assertTrue(confirm.resolve_reply("नहीं।", ticket))
        self.assertIsNone(confirm.pending_ticket())
        action.assert_not_called()

    def test_old_voice_answer_cannot_confirm_new_action(self):
        confirm.request("one", "First action", "", Mock())
        first = confirm.pending_ticket()
        confirm.arm_voice(first)
        self.assertTrue(confirm.resolve(False))
        second_action = Mock()
        confirm.request("two", "Second action", "", second_action)
        second = confirm.pending_ticket()
        confirm.arm_voice(second)
        self.assertFalse(confirm.resolve_reply("yes", first))
        self.assertEqual(confirm.pending_ticket(), second)
        second_action.assert_not_called()

    def test_expired_confirmation_rejects_voice(self):
        action = Mock()
        with patch.object(confirm.time, "monotonic", return_value=10):
            confirm.request("send", "Send message", "", action)
            ticket = confirm.pending_ticket()
            confirm.arm_voice(ticket)
        with patch.object(confirm.time, "monotonic", return_value=101):
            self.assertFalse(confirm.resolve_reply("yes", ticket))
        action.assert_not_called()


if __name__ == "__main__":
    unittest.main()
