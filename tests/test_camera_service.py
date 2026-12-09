import time
import unittest
from unittest.mock import patch

import core.camera_service as camera


class _FakeCap:
    def __init__(self, *_args):
        self.released = False

    def isOpened(self):
        return True

    def read(self):
        return True, object()

    def release(self):
        self.released = True


class _FakeCV2:
    CAP_ANY = 0
    CAP_AVFOUNDATION = 1
    CAP_DSHOW = 2
    IMWRITE_JPEG_QUALITY = 3

    def __init__(self):
        self.opens = 0

    def VideoCapture(self, *_args):
        self.opens += 1
        return _FakeCap()

    def imencode(self, *_args):
        return True, type("Encoded", (), {"tobytes": lambda self: b"jpeg"})()


class CameraServiceTests(unittest.TestCase):
    def test_single_owner_reuses_session_and_releases_buffers(self):
        fake = _FakeCV2()
        service = camera.CameraService()
        with patch.object(camera, "cv2", fake):
            service.start()
            self.assertTrue(service.active)
            first = service.frame(timeout=1)
            service.start()  # duplicate start is intentionally a no-op
            self.assertEqual(fake.opens, 1)
            self.assertEqual(first, b"jpeg")
            service.stop()
            self.assertFalse(service.active)
            with self.assertRaises(camera.CameraError):
                service.frame(timeout=0.05)


if __name__ == "__main__":
    unittest.main()
