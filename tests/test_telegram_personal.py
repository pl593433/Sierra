import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from actions import telegram_personal as action
from core import telegram_personal as personal
from telethon.tl.types import Channel, User


class TelegramPersonalTests(unittest.TestCase):
    def setUp(self):
        self.peer = User(id=42, first_name="Test")
        self.client = Mock(send_message=AsyncMock(), delete_messages=AsyncMock())
        self.player = Mock()

    def run_operation(self, operation, *args, **kwargs):
        return asyncio.run(operation(self.client))

    def test_sign_in_allows_data_center_redirect_retries(self):
        async def build_clients():
            setup = personal.new_client(12345, "a" * 32, sign_in=True)
            runtime = personal.new_client(12345, "a" * 32)
            self.assertGreater(setup._request_retries, 0)
            self.assertEqual(runtime._request_retries, 0)
            self.assertTrue(setup._raise_last_call_error)
            self.assertEqual(setup.flood_sleep_threshold, 0)

        asyncio.run(build_clients())

    def test_invalid_phone_is_rejected_before_connecting(self):
        with patch("builtins.input", return_value="12345"), \
                patch.object(personal.getpass, "getpass", side_effect=["a" * 32, "missing country code"]), \
                patch.object(personal, "new_client") as client:
            with self.assertRaisesRegex(personal.PersonalError, "international phone number"):
                asyncio.run(personal.connect_account())
        client.assert_not_called()

    def test_send_waits_for_hud_and_binds_exact_target(self):
        with patch.object(personal, "resolve_peer", AsyncMock(return_value=self.peer)), \
                patch.object(personal.runtime, "call", side_effect=self.run_operation), \
                patch.object(action.confirm, "request", return_value="pending") as confirm:
            result = action.handle({"action": "send", "chat": "@test", "text": "नमस्ते"}, self.player)
            self.assertEqual(result, "pending")
            self.client.send_message.assert_not_awaited()
            self.assertIn("chat:42", confirm.call_args.args[2])
            confirm.call_args.args[3]()
            self.client.send_message.assert_awaited_once_with(
                self.peer, "नमस्ते", reply_to=None, parse_mode=None,
            )

    def test_history_content_only_reaches_hud(self):
        with patch.object(personal, "resolve_peer", AsyncMock(return_value=self.peer)), \
                patch.object(personal, "show_history", AsyncMock(return_value="private text")), \
                patch.object(personal.runtime, "call", side_effect=self.run_operation):
            result = action.handle({"action": "history", "chat": "Test"}, self.player)
        self.player.show_content.assert_called_once_with("Telegram Personal · history", "private text")
        self.assertNotIn("private text", result)

    def test_channel_history_prompts_native_open_without_fetching_history(self):
        channel = Channel(
            id=42, title="Test channel", broadcast=True, photo=None, date=None,
            username="testchannel",
        )
        with patch.object(personal, "resolve_peer", AsyncMock(return_value=channel)), \
                patch.object(personal, "show_history", AsyncMock()) as history, \
                patch.object(personal.runtime, "call", side_effect=self.run_operation), \
                patch.object(action.confirm, "request", return_value="pending") as confirm, \
                patch.object(action.webbrowser, "open", return_value=True) as launch:
            result = action.handle({"action": "history", "chat": "Test channel"}, self.player)
            self.assertEqual(result, "pending")
            launch.assert_not_called()
            history.assert_not_awaited()
            confirm.call_args.args[3]()
            launch.assert_called_once_with("tg://resolve?domain=testchannel")

    def test_message_id_must_belong_to_confirmed_chat(self):
        self.client.get_messages = AsyncMock(return_value=SimpleNamespace(id=7, chat_id=43))
        with self.assertRaisesRegex(personal.PersonalError, "not found"):
            asyncio.run(personal.message_at(self.client, self.peer, 7))

    def test_protected_messages_cannot_be_forwarded(self):
        message = SimpleNamespace(id=7, noforwards=True)
        with patch.object(personal, "resolve_peer", AsyncMock(return_value=self.peer)), \
                patch.object(personal, "message_at", AsyncMock(return_value=message)), \
                patch.object(personal.runtime, "call", side_effect=self.run_operation), \
                patch.object(action.confirm, "request") as confirm:
            result = action.handle(
                {"action": "forward", "chat": "Test", "message_id": 7, "to_chat": "me"}, self.player,
            )
        self.assertIn("restricts exporting", result)
        confirm.assert_not_called()

    def test_monitor_alert_never_includes_content(self):
        runtime = personal.Runtime()
        runtime._notify = Mock()
        asyncio.run(runtime._incoming(SimpleNamespace(raw_text="private text")))
        self.assertEqual(runtime._received, 1)
        self.assertNotIn("private text", str(runtime._notify.call_args))

    def test_flood_wait_blocks_followup_network_call(self):
        from telethon.errors import FloodWaitError

        runtime = personal.Runtime()
        runtime._operations = asyncio.Lock()
        runtime._connected = AsyncMock(return_value=self.client)
        operation = AsyncMock(side_effect=FloodWaitError(request=None, capture=30))

        async def exercise():
            with self.assertRaises(FloodWaitError):
                await runtime._execute(operation, 5, network=True)
            with self.assertRaisesRegex(personal.PersonalError, "requested a pause"):
                await runtime._execute(operation, 5, network=True)

        asyncio.run(exercise())
        operation.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
