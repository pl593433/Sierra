"""One local camera producer shared by the dashboard and visual requests."""
from __future__ import annotations

import atexit
import sys
import threading
import time


class CameraError(RuntimeError):
    pass


class CameraService:
    def __init__(self):
        self._state = threading.Condition()
        self._thread = None
        self._generation = 0
        self._enabled = False
        self._latest = None
        self._error = ""
        self._preview_until = 0.0

    @property
    def active(self):
        return self.ticket() is not None

    @property
    def error(self):
        with self._state:
            return self._error

    def ticket(self):
        with self._state:
            return self._generation if self._enabled else None

    def permits(self, ticket):
        return ticket is not None and self.ticket() == ticket

    def screenshot_state(self):
        with self._state:
            return self._generation, self._enabled or time.monotonic() < self._preview_until

    def enable_from_toggle(self):
        """Called only by the local dashboard button."""
        with self._state:
            if self._enabled:
                return
            if self._thread is not None and self._thread.is_alive():
                raise CameraError("Camera is still releasing. Try again in a moment.")
            self._generation += 1
            self._enabled = True
            self._error = ""
            self._thread = threading.Thread(
                target=self._produce, args=(self._generation,), name="SierraCamera", daemon=True,
            )
            self._thread.start()

    def _produce(self, ticket):
        capture = None
        error = ""
        try:
            import cv2
            from memory.config_manager import load_api_keys

            if not self.permits(ticket):
                return
            index = int(load_api_keys().get("camera_index", 0) or 0)
            backend = {"darwin": cv2.CAP_AVFOUNDATION, "win32": cv2.CAP_DSHOW}
            capture = cv2.VideoCapture(index, backend.get(sys.platform, cv2.CAP_ANY))
            if not capture.isOpened():
                raise CameraError("Camera unavailable. Check camera permission and device selection.")
            last_good = time.monotonic()
            while self.permits(ticket):
                started = time.monotonic()
                ok, frame = capture.read()
                now = time.monotonic()
                with self._state:
                    if not self.permits(ticket):
                        return
                    if ok and frame is not None and frame.ndim == 3 and frame.size:
                        self._latest = (started, now, frame)
                        last_good = now
                        self._state.notify_all()
                    elif now - last_good >= 3.0:
                        raise CameraError("Camera opened, but no fresh frames are arriving.")
                    self._state.wait(timeout=max(0, 1 / 15 - (now - started)))
        except CameraError as exc:
            error = str(exc)
        except Exception:
            error = "Camera stopped responding. Check the device and try again."
        finally:
            try:
                if capture is not None:
                    capture.release()
            finally:
                with self._state:
                    if self._generation == ticket:
                        self._revoke()
                        self._error = error

    def preview(self):
        """Single-slot preview snapshot. Qt polls it without a frame queue."""
        with self._state:
            if self._enabled and self._latest and time.monotonic() - self._latest[1] < 0.65:
                return self._latest[1:]
        return None

    def frame(self, ticket, timeout=2.0):
        requested = time.monotonic()
        with self._state:
            while self.permits(ticket):
                if self._latest and self._latest[0] >= requested:
                    return self._latest[2]
                remaining = requested + timeout - time.monotonic()
                if remaining <= 0:
                    raise CameraError("The camera has no fresh frame yet. Try again when the preview is live.")
                self._state.wait(remaining)
        raise CameraError("Camera access is off. Enable it using the dashboard camera button.")

    def _revoke(self):
        self._generation += 1
        self._enabled = False
        self._latest = None
        # The window server may still be displaying the last rendered frame.
        self._preview_until = time.monotonic() + 1.0
        self._state.notify_all()

    def stop(self, on_revoked=None):
        with self._state:
            if self._enabled:
                self._revoke()
            thread = self._thread
        if on_revoked:
            on_revoked()
        elif thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)


camera_service = CameraService()
atexit.register(camera_service.stop)
