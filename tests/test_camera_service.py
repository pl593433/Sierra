import asyncio
import base64
import io
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
import core.camera_service as camera
from core import confirm
from core.camera_vision import camera_intent


class _FakeCap:
    def __init__(self, *_args):
        self.released = False

    def isOpened(self):
        return True

    def read(self):
        return True, np.full((48, 64, 3), 120, dtype=np.uint8)

    def release(self):
        self.released = True


class _FakeCV2:
    CAP_ANY = 0
    CAP_AVFOUNDATION = 1
    CAP_DSHOW = 2

    def __init__(self):
        self.captures = []

    def VideoCapture(self, *_args):
        cap = _FakeCap()
        self.captures.append(cap)
        return cap


class CameraServiceTests(unittest.TestCase):
    def test_single_owner_reuses_session_and_releases_buffers(self):
        fake = _FakeCV2()
        service = camera.CameraService()
        with patch.dict("sys.modules", cv2=fake):
            self.assertFalse(service.active)
            with self.assertRaises(camera.CameraError):
                service.frame(None)
            self.assertEqual(fake.captures, [])
            service.enable_from_toggle()
            ticket = service.ticket()
            self.assertTrue(service.active)
            self.assertIsNotNone(service.frame(ticket))
            first, image = service.preview()
            self.assertEqual(image.shape, (48, 64, 3))
            service.frame(ticket)
            self.assertGreater(service.preview()[0], first)
            service.enable_from_toggle()
            self.assertEqual(len(fake.captures), 1)
            service.stop()
            self.assertFalse(service.active)
            self.assertIsNone(service.preview())
            self.assertTrue(fake.captures[0].released)
            service.enable_from_toggle()
            with self.assertRaises(camera.CameraError):
                service.frame(ticket)
            service.stop()

    def test_intent_separates_casual_detailed_and_explicit_share(self):
        for text in ("How should I decorate my room?", "What colour would look good on this wall?",
                     "Does this outfit look good?", "Sierra, camera mein kya dikh raha hai?",
                     "Sierra, meri shirt ka colour kya hai?", "Room ki lighting kaisi hai?",
                     "Is wall par kaunsa colour achha lagega?", "Mera outfit kaisa lag raha hai?"):
            self.assertEqual(camera_intent(text), "casual")
        self.assertEqual(camera_intent("Identify this component"), "detailed")
        self.assertEqual(camera_intent("Sierra, camera mein jo object dikh raha hai uski detailed information do."), "detailed")
        self.assertEqual(camera_intent("/camera share Identify this object"), "share")
        self.assertIsNone(camera_intent("Debug my setup"))
        self.assertIsNone(camera_intent("Explain market liquidity"))

    def test_local_observation_leads_with_tentative_object_category(self):
        from core.camera_vision import _likely_category, local_observation

        def label(name, score):
            return SimpleNamespace(identifier=lambda: name, confidence=lambda: score)

        self.assertEqual(_likely_category([label("coffee_mug", .54), label("bowl", .20)]), "coffee mug")
        self.assertIsNone(_likely_category([label("coffee_mug", .52), label("bowl", .49)]))
        self.assertEqual(camera_intent("Sierra, camera mein ye kya hai?"), "casual")
        self.assertIsNone(camera_intent("What is this?"))
        sample = np.full((240, 320, 3), (20, 110, 220), dtype=np.uint8)
        with (patch("core.camera_vision.hand_observation", return_value=None),
              patch("core.camera_vision._local_labels", return_value=["The center may contain a coffee mug."])):
            result = local_observation(sample)
        self.assertTrue(result.startswith("The center may contain a coffee mug."))
        self.assertIn("frame colors", result)

    def test_finger_count_uses_pose_and_abstains_when_a_joint_is_missing(self):
        from core.camera_vision import _raised_fingers

        points = {"Wrist": (0.5, 0.2), "ThumbCMC": (0.45, 0.29), "ThumbMP": (0.44, 0.37),
                  "ThumbIP": (0.49, 0.40), "ThumbTip": (0.54, 0.38)}
        for name, x, extended in (("Index", 0.42, True), ("Middle", 0.48, True),
                                  ("Ring", 0.54, False), ("Little", 0.60, False)):
            points[name + "MCP"] = (x, 0.43)
            points[name + "PIP"] = (x, 0.52)
            points[name + "DIP"] = (x, 0.58 if extended else 0.48)
            points[name + "Tip"] = (x, 0.63 if extended else 0.44)
        self.assertEqual(_raised_fingers(points), ["index", "middle"])
        self.assertEqual(_raised_fingers({key: (1 - x, y) for key, (x, y) in points.items()}),
                         ["index", "middle"])
        del points["LittleTip"]
        self.assertIsNone(_raised_fingers(points))
        for question in ("How many fingers am I showing?", "Kitni ungliyan dikh rahi hain?",
                         "मैं कितनी उंगलियां दिखा रहा हूँ?"):
            self.assertEqual(camera_intent(question), "hand")
        self.assertIsNone(camera_intent("Why do humans have five fingers?"))

    def test_preview_paints_latest_frame_and_clears_on_off(self):
        from PyQt6.QtWidgets import QApplication
        from ui import MainWindow

        app = QApplication.instance() or QApplication([])
        service = camera.CameraService()
        from core.screen_privacy import ScreenAccess
        screen_access = ScreenAccess()
        with (patch.dict("sys.modules", cv2=_FakeCV2()),
              patch.object(camera, "camera_service", service),
              patch("core.screen_privacy.access", screen_access),
              patch.object(MainWindow, "_check_config", return_value=True),
              patch("memory.config_manager.get_autostart_initialized", return_value=True)):
            window = MainWindow("face.png")
            try:
                window.show()
                app.processEvents()
                self.assertFalse(window._header_screen.isChecked())
                window._header_screen.click()
                self.assertIsNotNone(screen_access.ticket())
                window._header_screen.click()
                self.assertIsNone(screen_access.ticket())
                self.assertEqual(window._camera_stack.currentIndex(), 0)
                window._header_camera.click()
                service.frame(service.ticket())
                window._sync_camera_status()
                self.assertEqual(window._camera_stack.currentIndex(), 1)
                self.assertFalse(window._camera_image.pixmap().isNull())
                submitted = threading.Event()
                window.on_text_command = Mock(side_effect=lambda *args, **kwargs: submitted.set())
                window._camera_analyze_btn.click()
                self.assertTrue(submitted.wait(1))
                window.on_text_command.assert_called_once_with("/camera analyze", manual=True)
                window._header_camera.click()
                self.assertEqual(window._camera_stack.currentIndex(), 0)
                self.assertTrue(window._camera_image.pixmap().isNull())
            finally:
                window.stop_camera_stream()
                service.stop()
                window.hide()

    def test_corner_controls_toggle_dashboard_features_while_sleeping(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication, QMenu, QPushButton
        from core.screen_privacy import ScreenAccess
        from ui import MainWindow, MiniAssistantIcon

        app = QApplication.instance() or QApplication([])
        service = camera.CameraService()
        screen_access = ScreenAccess()
        with (patch.dict("sys.modules", cv2=_FakeCV2()),
              patch.object(camera, "camera_service", service),
              patch("core.screen_privacy.access", screen_access),
              patch.object(MainWindow, "_check_config", return_value=True),
              patch("memory.config_manager.get_autostart_initialized", return_value=True)):
            window = MainWindow("face.png")
            icon = MiniAssistantIcon(window)
            window._mini_icon = icon
            window.wake_get_state = lambda: {"enabled": True, "awake": False}
            icon.set_state("SLEEPING")
            app.processEvents()
            self.assertTrue(icon.isVisible())
            self.assertFalse(icon._logo.isNull())
            actions = {}

            def toggle(menu, _anchor):
                row = menu.actions()[0].defaultWidget()
                controls = row.findChildren(QPushButton)
                self.assertEqual(len(controls), 4)
                for control in controls:
                    self.assertEqual(control.text(), "")
                    self.assertFalse(control.icon().isNull())
                    if control.isCheckable():
                        actions[control.accessibleName()] = control.isChecked()
                        control.click()

            try:
                with patch.object(QMenu, "exec", new=toggle):
                    QTest.mouseClick(icon, Qt.MouseButton.LeftButton)
                    self.assertEqual(actions, {"Mute microphone": False, "Camera": False, "Screen sharing": False})
                    self.assertTrue(window._muted)
                    self.assertTrue(service.active)
                    self.assertIsNotNone(screen_access.ticket())
                    self.assertFalse(window.isVisible())

                    QTest.mouseClick(icon, Qt.MouseButton.LeftButton)
                    self.assertEqual(actions, {"Mute microphone": True, "Camera": True, "Screen sharing": True})
                    self.assertFalse(window._muted)
                    self.assertFalse(service.active)
                    self.assertIsNone(screen_access.ticket())
            finally:
                window.stop_camera_stream()
                icon.close()
                window.hide()

    def test_desktop_guard_excludes_preview_or_blocks_capture(self):
        from actions import screen_processor as screen
        from core.screen_privacy import ScreenAccess

        raw = Mock(return_value=b"desktop including preview")
        protected = Mock(return_value=b"desktop without Sierra window")
        access = ScreenAccess()
        access.set_from_dashboard(True)
        service = Mock()
        service.screenshot_state.return_value = (1, True)
        with (patch.object(camera, "camera_service", service), patch.object(screen, "access", access),
              patch.object(screen.sys, "platform", "darwin"),
              patch.object(screen, "_mac_grab_without_sierra", protected)):
            self.assertEqual(screen.desktop_grab(raw), b"desktop without Sierra window")
            protected.side_effect = RuntimeError
            with self.assertRaises(screen.PreviewProtectionError):
                screen.desktop_grab(raw)
            raw.assert_not_called()
            service.screenshot_state.side_effect = [(3, False), (4, True)]
            with self.assertRaises(screen.PreviewProtectionError):
                screen.desktop_grab(raw)


class CameraTransmissionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from main import SierraLive

        self.app = SierraLive.__new__(SierraLive)
        self.app.ui = Mock()
        self.app._camera_request = None
        self.app._loop = asyncio.get_running_loop()
        self.app.session = SimpleNamespace(send_client_content=AsyncMock(), send_realtime_input=AsyncMock())
        self.generate = AsyncMock(return_value=SimpleNamespace(text="A blue mug is visible."))
        client = AsyncMock()
        client.__aenter__.return_value = SimpleNamespace(models=SimpleNamespace(generate_content=self.generate))
        self.enterContext(patch("core.gemini.client", return_value=SimpleNamespace(aio=client)))
        self.enterContext(patch("main._get_api_key", return_value="synthetic-test-key"))
        self.service = self.enterContext(patch.object(camera, "camera_service"))
        self.service.permits.return_value = True
        self.enterContext(patch.multiple(confirm, _pending=None, _waiting=[], _parked=[],
                                         _show_cb=Mock(), _hide_cb=Mock(), _log_cb=None))

    def parts(self):
        return self.app.session.send_client_content.call_args.kwargs["turns"]["parts"]

    async def test_normal_visual_question_sends_one_frame_without_confirmation(self):
        with patch("core.camera_vision.encode_camera_frame", return_value=b"synthetic"):
            await self.app._submit_camera_request(self.app.session, 1, "casual", "How does this room look?")
        self.service.frame.assert_called_once_with(1)
        self.generate.assert_awaited_once()
        self.assertIsNone(confirm.pending_ticket())

    async def test_finger_question_reaches_gemini_with_image_and_question(self):
        question = "Kitni ungliyan dikh rahi hain?"
        with patch("core.camera_vision.encode_camera_frame", return_value=b"synthetic"):
            await self.app._submit_camera_request(self.app.session, 1, "hand", question)
        self.generate.assert_awaited_once()
        prompt, image = self.generate.await_args.kwargs["contents"]
        self.assertIn(question, prompt.text)
        self.assertEqual(image.inline_data.data, b"synthetic")

    async def test_voice_camera_waits_for_one_completed_request_and_sends_one_frame(self):
        import main
        from google.genai import types

        self.app.ui.muted = False
        self.app._interrupted = False
        self.app._visemes = Mock()
        self.app._turn_done_event = None
        self.app._session_log = []
        self.app._tool_results_lock = threading.Lock()
        self.app._turn_tool_results = {}
        self.app._pending_vision = None
        self.app.audio_in_queue = asyncio.Queue()
        self.app.session.send_tool_response = AsyncMock()
        self.service.ticket.return_value = 7

        async def receive():
            yield types.LiveServerMessage(server_content=types.LiveServerContent(
                input_transcription=types.Transcription(text="Sierra, kya dikh raha hai?", finished=False),
                model_turn=types.Content(parts=[
                    types.Part(inline_data=types.Blob(data=b"premature-answer", mime_type="audio/pcm")),
                ]),
            ))
            for angle in ("screen", "camera"):
                yield types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=[
                    types.FunctionCall(id=angle, name="screen_process", args={"angle": angle}),
                ]))
            self.generate.assert_not_awaited()
            yield types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=True))
            deadline = asyncio.get_running_loop().time() + 1
            while not self.app.session.send_client_content.await_count and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.01)
            raise asyncio.CancelledError

        self.app.session.receive = receive
        with (patch("core.camera_vision.encode_camera_frame", return_value=b"full-frame"),
              patch.object(main.local_data, "record_live"), patch.object(main.learning, "observe", Mock())):
            with self.assertRaises(asyncio.CancelledError):
                await self.app._receive_audio()
        self.service.frame.assert_called_once_with(7)
        self.assertTrue(self.app.audio_in_queue.empty())
        self.generate.assert_awaited_once()
        self.app.session.send_client_content.assert_awaited_once()
        for call in self.app.session.send_tool_response.await_args_list:
            result = call.kwargs["function_responses"][0].response["result"]
            self.assertIn("completed request", result)

    async def test_full_frame_with_text_reaches_sdk_after_share(self):
        import cv2

        frame = np.full((360, 640, 3), 240, dtype=np.uint8)
        frame[:, :24] = (0, 0, 255)
        cv2.putText(frame, "TEST OTP 123456", (40, 160), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2)
        self.service.frame.return_value = frame
        await self.app._submit_camera_request(self.app.session, 1, "share", "Read the visible text.")
        self.generate.assert_awaited_once()
        question, image = self.generate.call_args.kwargs["contents"]
        decoded = cv2.imdecode(np.frombuffer(image.inline_data.data, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(decoded.shape, frame.shape)
        self.assertGreater(decoded[40, 6, 2], 220)
        self.assertLess(decoded[40, 6, 0], 30)
        self.assertIn("Read the visible text.", question.text)
        self.app.ui.show_content.assert_called_with("Camera analysis", "A blue mug is visible.")
        self.assertIn("A blue mug is visible.", self.parts()[0]["text"])

    async def test_camera_request_surfaces_timeout_and_empty_reply(self):
        with patch("core.camera_vision.encode_camera_frame", return_value=b"synthetic-jpeg"):
            self.generate.side_effect = TimeoutError
            await self.app._submit_camera_request(self.app.session, 1, "share", "Identify this object.")
            self.assertIn("25 seconds", self.app.ui.show_content.call_args.args[1])
            self.generate.side_effect = None
            self.generate.return_value = SimpleNamespace(text="")
            await self.app._submit_camera_request(self.app.session, 1, "share", "Identify this object.")
            self.assertIn("no analysis", self.app.ui.show_content.call_args.args[1])
        self.app.session.send_client_content.assert_not_awaited()

    async def test_camera_answer_stays_visible_if_voice_relay_fails(self):
        self.app.session.send_client_content.side_effect = OSError
        with patch("core.camera_vision.encode_camera_frame", return_value=b"synthetic-jpeg"):
            await self.app._submit_camera_request(self.app.session, 1, "share", "Identify this object.")
        self.app.ui.show_content.assert_called_once_with("Camera analysis", "A blue mug is visible.")

    async def test_legacy_pending_camera_frame_cannot_reach_sdk(self):
        self.app._pending_vision = (b"old-frame", "image/jpeg", "inspect it", "camera")
        self.app._vision_busy = True
        self.assertFalse(await self.app._flush_pending_vision())
        self.app.session.send_client_content.assert_not_awaited()
        self.assertIsNone(self.app._pending_vision)

    async def test_screen_share_uses_protected_pixels_at_sdk_boundary(self):
        from PIL import Image
        from actions import screen_processor as screen
        from core.screen_privacy import ScreenAccess
        import main

        self.service.screenshot_state.return_value = (8, True)
        self.app.ui.telegram_private_visible.return_value = False
        self.app._input_blocked_by_secure_desktop = lambda: False
        self.app._screen_send_tasks = {}
        access = ScreenAccess()
        access.set_from_dashboard(True)
        ticket = access.ticket()
        display = {"left": -1280, "top": 0, "width": 1280, "height": 720}
        mss = Mock(monitors=[display, display])
        mss_context = unittest.mock.MagicMock()
        mss_context.__enter__.return_value = mss
        with (patch.object(screen.mss, "mss", return_value=mss_context),
              patch.object(screen, "access", access), patch.object(main, "screen_access", access),
              patch.object(screen.sys, "platform", "darwin"),
              patch.object(screen, "_mac_grab_without_sierra",
                           return_value=Image.new("RGB", (1280, 720), (0, 255, 0))) as exclude):
            image, mime = screen._capture_screen(ticket)
            self.app._pending_vision = (image, mime, "describe the desktop", "screen", ticket)
            self.assertTrue(await self.app._flush_pending_vision())
        exclude.assert_called_once_with((-1280, 0, 1280, 720))
        mss.grab.assert_not_called()
        payload = self.parts()[0]["inline_data"]["data"]
        with Image.open(io.BytesIO(base64.b64decode(payload))) as sent:
            red, green, blue = sent.getpixel((100, 100))
        self.assertGreater(green, 245)
        self.assertLess(max(red, blue), 10)

    async def test_off_blocks_share_before_capture(self):
        self.service.permits.return_value = False
        await self.app._submit_camera_request(self.app.session, None, "share", "Identify this object.")
        self.service.frame.assert_not_called()
        self.generate.assert_not_awaited()
        self.assertIn("Camera access is off", self.parts()[0]["text"])

    async def test_unsolicited_tools_cannot_touch_camera(self):
        for name, args in (("camera_control", {"enabled": True}),
                           ("close_camera", {}),
                           ("screen_process", {"angle": "camera", "text": "/camera share object"})):
            reply = await self.app._execute_tool_once(SimpleNamespace(id="test", name=name, args=args))
            self.assertIn("No camera action", reply.response["result"])
        self.assertEqual(self.service.mock_calls, [])

    async def test_revocation_or_reconnect_during_encoding_drops_image(self):
        original = self.app.session

        def revoke(frame):
            self.service.permits.return_value = False
            return b"synthetic-jpeg"

        def reconnect(frame):
            self.app.session = SimpleNamespace(send_client_content=AsyncMock())
            return b"synthetic-jpeg"

        for change in (revoke, reconnect):
            self.service.permits.return_value = True
            with patch("core.camera_vision.encode_camera_frame", side_effect=change):
                await self.app._submit_camera_request(original, 1, "share", "Identify this object.")
            original.send_client_content.assert_not_awaited()
            self.generate.assert_not_awaited()

    async def test_camera_off_cancels_pending_sdk_send(self):
        started = asyncio.Event()

        async def send(**kwargs):
            started.set()
            await asyncio.Future()

        self.generate.side_effect = send
        with patch("core.camera_vision.encode_camera_frame", return_value=b"synthetic-jpeg"):
            task = asyncio.create_task(
                self.app._submit_camera_request(self.app.session, 1, "share", "Identify this object.")
            )
            await asyncio.wait_for(started.wait(), 2)
            self.service.permits.return_value = False
            self.app._cancel_revoked_camera_request()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertIsNone(self.app._camera_request)
        self.app.ui.camera_upload_status.assert_called_with(False)


if __name__ == "__main__":
    unittest.main()
