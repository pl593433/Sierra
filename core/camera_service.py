"""Single-owner webcam lifecycle for Sierra."""
from __future__ import annotations

import json
import atexit
import sys
import threading
import time
from pathlib import Path
from typing import Callable

try:
    import cv2
except ImportError:  # pragma: no cover
    cv2 = None


def _config() -> dict:
    try:
        return json.loads((Path(__file__).resolve().parent.parent / "config" / "api_keys.json").read_text())
    except Exception:
        return {}


def _backend():
    if cv2 is None:
        return 0
    if sys.platform == "darwin":
        return cv2.CAP_AVFOUNDATION
    if sys.platform == "win32":
        return cv2.CAP_DSHOW
    return cv2.CAP_ANY


class CameraError(RuntimeError):
    """Recoverable camera, permission, or device error."""


class CameraService:
    """Own exactly one capture session and expose its most recent JPEG frame."""
    def __init__(self):
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._cap = None
        self._latest = None
        self._last_error = ""
        self._index = int(_config().get("camera_index", 0) or 0)
        self._callback: Callable[[bytes], None] | None = None

    @property
    def active(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive() and self._cap is not None

    @property
    def last_error(self) -> str:
        return self._last_error

    def set_callback(self, callback: Callable[[bytes], None] | None) -> None:
        self._callback = callback

    def discover(self, limit: int = 6) -> list[dict]:
        if cv2 is None:
            return []
        found = []
        for index in range(max(1, int(limit))):
            cap = cv2.VideoCapture(index, _backend())
            try:
                if cap.isOpened():
                    found.append({"index": index, "name": f"Camera {index}"})
            finally:
                cap.release()
        return found

    def start(self, index: int | None = None) -> None:
        if cv2 is None:
            raise CameraError("OpenCV is not installed")
        with self._lock:
            if self.active:
                return
            if index is not None:
                self._index = int(index)
            cap = cv2.VideoCapture(self._index, _backend())
            if not cap.isOpened():
                cap.release()
                raise CameraError("Camera could not be opened. Check macOS Camera permission and whether another app is using it.")
            self._cap = cap
            self._latest = None
            self._last_error = ""
            self._stop.clear()
            self._thread = threading.Thread(target=self._read_loop, daemon=True, name="sierra-camera")
            self._thread.start()

    def _read_loop(self) -> None:
        while not self._stop.wait(0.03):
            try:
                with self._lock:
                    cap = self._cap
                if cap is None:
                    return
                ok, frame = cap.read()
                if not ok or frame is None:
                    self._last_error = "Camera returned no frame"
                    continue
                ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if not ok:
                    continue
                data = encoded.tobytes()
                with self._lock:
                    self._latest = data
                if self._callback:
                    self._callback(data)
            except Exception as exc:
                self._last_error = str(exc)
                return

    def frame(self, timeout: float = 2.0) -> bytes:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if self._latest:
                    return self._latest
            time.sleep(0.02)
        raise CameraError(self._last_error or "Camera returned no usable frame")

    def stop(self) -> None:
        with self._lock:
            self._stop.set()
            cap, thread = self._cap, self._thread
            self._cap = None
            self._thread = None
            self._latest = None
        if thread and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass


camera_service = CameraService()
atexit.register(camera_service.stop)
