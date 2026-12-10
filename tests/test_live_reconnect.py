import asyncio
import socket
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch


class LiveReconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_expired_resume_is_dropped_and_quota_waits_for_another_wake(self):
        await self._run_wake_sequence(
            expires_at=time.time() + 3600,
            errors=[RuntimeError("1008 None. BidiGenerateContent session expired"), self._quota_error()],
            expected_handles=["previous-session", None],
            expected_log="Cloud retry paused",
        )

    async def test_wake_skips_a_handle_past_its_expiration(self):
        await self._run_wake_sequence(
            expires_at=time.time() - 1,
            errors=[self._quota_error()],
            expected_handles=[None],
            expected_log="Cloud retry paused",
        )

    async def test_macos_dns_error_switches_to_local_voice_until_network_retry(self):
        await self._run_wake_sequence(
            expires_at=time.time() + 3600,
            errors=[socket.gaierror(8, "nodename nor servname provided, or not known")],
            expected_handles=["previous-session"],
            expected_log="Gemini Live is unreachable",
        )

    async def test_wake_while_already_offline_never_opens_live_connection(self):
        await self._run_wake_sequence(
            expires_at=time.time() + 3600,
            errors=[],
            expected_handles=[],
            expected_log="Internet unavailable",
            startup_online=False,
        )

    @staticmethod
    def _quota_error():
        return ExceptionGroup("Live task failed", [RuntimeError("1011 None. You exceeded your current quota")])

    async def _run_wake_sequence(self, *, expires_at, errors, expected_handles, expected_log, startup_online=True):
        import main

        sierra = main.SierraLive.__new__(main.SierraLive)
        sierra.ui = Mock(muted=False)
        sierra.session = None
        sierra._wake_enabled = True
        sierra._awake = False
        sierra._enhanced_live = False
        sierra._resume_handle = "previous-session"
        sierra._resume_expires_at = expires_at
        sierra._camera_request = None
        sierra._session_log = []
        sierra._build_config = Mock(side_effect=lambda: sierra._resume_handle)
        sierra.set_speaking = Mock()
        for name in ("_refresh_knowledge", "_speak_market_alerts", "_run_local_alerts",
                     "_run_whatsapp_monitor", "_run_timed_reminders", "_run_trading_alerts",
                     "_run_price_alerts"):
            setattr(sierra, name, AsyncMock())

        attempts = []
        connection_errors = iter(errors)

        def connect(*, model, config):
            attempts.append(config)
            connection = MagicMock()
            connection.__aenter__.side_effect = next(connection_errors)
            return connection

        async def offline(*, acknowledge):
            self.assertFalse(acknowledge)
            self.assertEqual(attempts, expected_handles)
            sierra._awake = False

        async def wait_for_wake():
            # The second wake during the cooldown should stay entirely local.
            if sierra._run_offline_turn.await_count == 2:
                raise asyncio.CancelledError
            sierra._awake = True

        sierra._run_offline_turn = AsyncMock(side_effect=offline)
        sierra._wait_for_wake_word = AsyncMock(side_effect=wait_for_wake)
        fake_client = SimpleNamespace(aio=SimpleNamespace(live=SimpleNamespace(connect=connect)))
        with (patch.object(main.genai, "Client", return_value=fake_client),
              patch.object(main, "_get_api_key", return_value="test"),
              patch.object(main, "wake_is_ready", return_value=True),
              patch.object(main, "is_online", return_value=startup_online),
              patch.object(main.confirm_gate, "bind"),
              patch.object(main, "set_trim_notifier"),
              patch.object(main, "audio_devices")):
            async with asyncio.timeout(1):
                with self.assertRaises(asyncio.CancelledError):
                    await sierra.run()

        self.assertEqual(attempts, expected_handles)
        self.assertEqual(sierra._run_offline_turn.await_count, 2)
        matching_logs = [call.args[0] for call in sierra.ui.write_log.call_args_list if expected_log in call.args[0]]
        self.assertEqual(len(matching_logs), 1)

