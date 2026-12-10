import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from core.screen_privacy import ScreenAccess, ScreenCaptureBlocked


class ScreenPrivacyTests(unittest.IsolatedAsyncioTestCase):
    def test_never_grabs_when_off_and_discards_if_off_and_on_again(self):
        from actions import screen_processor as screen

        access = ScreenAccess()
        raw = Mock()
        with patch.object(screen, "access", access):
            with self.assertRaises(ScreenCaptureBlocked):
                screen.desktop_grab(raw)
            raw.assert_not_called()
            access.set_from_dashboard(True)
            old = access.ticket()
            access.set_from_dashboard(False)
            access.set_from_dashboard(True)
            with self.assertRaises(ScreenCaptureBlocked):
                screen.desktop_grab(raw, ticket=old)
            raw.assert_not_called()

    def test_capture_can_return_text_frame_without_local_filter(self):
        from actions import screen_processor as screen

        access = ScreenAccess()
        access.set_from_dashboard(True)
        display = {"left": 0, "top": 0, "width": 800, "height": 600}
        with (patch.object(screen, "access", access),
              patch.object(screen.mss, "mss", return_value=MagicMock()) as mss,
              patch.object(screen, "desktop_grab", return_value=b"synthetic-text-frame"),
              patch.object(screen, "_compress", return_value=(b"jpeg", "image/jpeg")) as compress):
            mss.return_value.__enter__.return_value.monitors = [display]
            self.assertEqual(screen._capture_screen(access.ticket()), (b"jpeg", "image/jpeg"))
            compress.assert_called_once_with(b"synthetic-text-frame", "PNG")

    async def test_off_drops_pending_screen_and_cancels_sdk_send(self):
        import main

        access = ScreenAccess()
        access.set_from_dashboard(True)
        ticket = access.ticket()
        app = main.SierraLive.__new__(main.SierraLive)
        app.ui = SimpleNamespace(telegram_private_visible=lambda: False)
        app._screen_send_tasks = {}
        app._pending_vision = (b"desktop", "image/jpeg", "question", "screen", ticket)
        app._vision_busy = True
        app.out_queue = asyncio.Queue()
        app.out_queue.put_nowait({"kind": "video", "generation": ticket})
        app.out_queue.put_nowait({"kind": "audio", "data": b"audio"})
        started = asyncio.Event()

        async def send(**kwargs):
            started.set()
            await asyncio.Future()

        with patch.object(main, "screen_access", access):
            upload = asyncio.create_task(app._send_approved_screen(ticket, send, video=b"fake"))
            await asyncio.wait_for(started.wait(), 1)
            access.set_from_dashboard(False)
            app._drop_revoked_screens()
            self.assertFalse(await upload)
            self.assertIsNone(app._pending_vision)
            self.assertFalse(app._vision_busy)
            self.assertEqual(app.out_queue.get_nowait()["kind"], "audio")
            sdk = AsyncMock()
            self.assertFalse(await app._send_approved_screen(ticket, sdk, video=b"fake"))
            sdk.assert_not_awaited()
