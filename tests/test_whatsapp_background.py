from contextlib import nullcontext
import threading
import unittest
from unittest.mock import Mock, patch

from actions import whatsapp_personal as wa
from core import confirm
from core.background_tasks import BackgroundTasks
from core.whatsapp_desktop import Desktop, WhatsAppError


class WhatsAppTests(unittest.TestCase):
    def test_background_send_never_requests_focus(self):
        with patch.object(wa, "settings", return_value={"mode": "background"}), patch.object(wa.confirm, "request") as approval:
            response = wa.handle({"action": "send", "chat": "Example", "text": "Hello"}, Mock())
        self.assertEqual(response["capability"], wa.FOREGROUND)
        self.assertEqual(response["status"], "unavailable")
        approval.assert_not_called()

    def test_send_types_in_whatsapp_before_approval(self):
        player, desktop = Mock(), Mock()
        order = []

        def approval(*args, **kwargs):
            order.append("approval")
            return "[CONFIRMATION_PENDING]"

        desktop.prepare_message.side_effect = lambda *args: order.append("typed")
        with patch.object(wa, "settings", return_value={"mode": "hybrid"}), patch.object(
            wa.confirm, "request", side_effect=approval,
        ) as request, patch.object(wa, "foreground_session", side_effect=lambda **_: nullcontext(desktop)):
            self.assertEqual(wa.request_send("Example", "Hello", player)["status"], "confirmation_pending")
            self.assertEqual(order, ["typed", "approval"])
            desktop.prepare_message.assert_called_once_with("Example", "Hello")
            desktop.send_prepared.assert_not_called()
            request.call_args.args[3]()
            desktop.send_prepared.assert_called_once_with("Example", "Hello")
            player.whatsapp_tasks.submit.assert_not_called()

    def test_open_chat_and_starred_run_directly(self):
        player, desktop = Mock(), Mock()
        desktop.open_starred.return_value = "WhatsApp Starred is open."
        with patch.object(wa, "settings", return_value={"mode": "hybrid"}), patch.object(
            wa.confirm, "request",
        ) as approval, patch.object(wa, "foreground_session", side_effect=lambda **_: nullcontext(desktop)):
            for args in ({"action": "open_chat", "chat": "Example"}, {"action": "open_starred"}):
                response = wa.handle(args, player)
                self.assertEqual(response["status"], "ok")
                self.assertEqual(response["capability"], wa.FOREGROUND)
                self.assertTrue(response["verified"])
        desktop.open_chat.assert_called_once_with("Example")
        desktop.open_starred.assert_called_once()
        approval.assert_not_called()
        player.whatsapp_tasks.submit.assert_not_called()

    def test_background_read_never_returns_private_content(self):
        player, fake = Mock(), Mock()
        fake.selected_name.return_value = "Example"
        fake.messages.return_value = ["private message"]
        with patch.object(wa, "settings", return_value={"mode": "hybrid"}), patch.object(wa, "Desktop", return_value=fake) as desktop:
            response = wa.handle({"action": "read_recent", "chat": "Example"}, player)
        self.assertEqual(response["status"], "ok")
        self.assertNotIn("private message", str(response))
        player.show_content.assert_called_once_with("WhatsApp · read recent", "private message")
        player.whatsapp_tasks.submit.assert_not_called()
        desktop.assert_called_once_with()

    def test_starred_click_targets_exact_sidebar_control(self):
        desktop = Desktop.__new__(Desktop)
        desktop.walk = lambda: iter(("chat row", "starred button"))
        desktop.label = lambda node: {"chat row": "Starred group", "starred button": "Starred"}[node]
        desktop.attr = lambda node, key: {"AXRole": "AXButton", "AXSelected": node == "starred button"}.get(key)
        desktop.click = Mock()
        self.assertEqual(desktop.open_starred(), "WhatsApp Starred is open.")
        desktop.click.assert_called_once_with("starred button")

    def test_changed_composer_cannot_send(self):
        desktop = Desktop.__new__(Desktop)
        desktop.chat_ready = Mock(return_value=object())
        desktop.draft = Mock(return_value="different text")
        desktop.click = Mock()
        with self.assertRaises(WhatsAppError):
            desktop.send_prepared("Example", "Approved text")
        desktop.click.assert_not_called()

    def test_background_connector_refuses_input(self):
        desktop = Desktop.__new__(Desktop)
        desktop.authorized_foreground = False
        for action in (lambda: desktop.click(None), lambda: desktop.key(0), lambda: desktop.open_chat("Example")):
            with self.assertRaises(WhatsAppError):
                action()

    def test_stale_confirmation_after_postpone(self):
        callback = Mock()
        with patch.multiple(confirm, _pending=None, _waiting=[], _parked=[], _show_cb=Mock(), _hide_cb=Mock(), _log_cb=Mock()):
            confirm.request("whatsapp-test", "WhatsApp · test", "", callback, queue=True)
            ticket = confirm.pending_ticket()
            self.assertTrue(confirm.postpone(ticket))
            self.assertIn("CONFIRMATION_PENDING", confirm.whatsapp_pending(resume=True))
            self.assertFalse(confirm.resolve(True, ticket=ticket))
            confirm.whatsapp_pending(cancel=True)
        callback.assert_not_called()

    def test_lanes_run_independently(self):
        release = threading.Event()
        second_ran = threading.Event()
        manager = BackgroundTasks(lambda job: None)

        def first():
            release.wait(2)
            return "done"

        def second():
            second_ran.set()
            return "done"

        try:
            manager.submit("test", "first", first, lane="first")
            manager.submit("test", "second", second, lane="second")
            self.assertTrue(second_ran.wait(1))
        finally:
            release.set()

    def test_duplicate_job_is_not_enqueued(self):
        manager = BackgroundTasks(lambda job: None)
        callback = Mock(return_value="done")
        manager.submit("test", "scheduled", callback, delay=30, intent="same")
        self.assertIn("identical", manager.submit("test", "scheduled", callback, delay=30, intent="same"))
        manager.command("cancel", 1)
        callback.assert_not_called()

    def test_pause_cancel_scheduled_job(self):
        manager = BackgroundTasks(lambda job: None)
        callback = Mock(return_value="done")
        manager.submit("test", "scheduled", callback, delay=30)
        self.assertIn("paused", manager.command("pause", 1))
        self.assertIn("cancelled", manager.command("cancel", 1))
        callback.assert_not_called()
