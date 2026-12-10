"""Follow the Core Audio default output even after a headset is plugged in."""

import ctypes
import struct
import subprocess
import sys
from functools import lru_cache
from threading import RLock


class _Property(ctypes.Structure):
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32),
                ("element", ctypes.c_uint32)]


@lru_cache(maxsize=1)
def _core_audio():
    core = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    return core.AudioObjectGetPropertyData


def default_output_id():
    """Read the current Core Audio route, independent of PortAudio's cache."""
    address = _Property(int.from_bytes(b"dOut"), int.from_bytes(b"glob"), 0)
    value = ctypes.c_uint32()
    size = ctypes.c_uint32(ctypes.sizeof(value))
    result = _core_audio()(
        1, ctypes.byref(address), 0, None, ctypes.byref(size), ctypes.byref(value)
    )
    return value.value if result == 0 else None


class SystemOutput:
    """Open a fresh PortAudio context per route without touching the mic."""

    def __init__(self, rate, channels, blocksize):
        self._settings = (rate, channels, blocksize)
        self._lock = RLock()
        self._worker = None
        self._route = None
        self.latency = 0.0
        self._open(default_output_id())

    def _open(self, route):
        self.close()
        self._worker = subprocess.Popen(
            [sys.executable, "-u", "-m", "core.mac_audio_output",
             *(str(setting) for setting in self._settings)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        )
        try:
            line = self._worker.stdout.readline()
            self.latency = float(line)
        except (ValueError, OSError):
            self.close()
            raise OSError("Could not open the current macOS sound output.") from None
        self._route = route

    def write(self, pcm):
        with self._lock:
            if self._worker is None:
                return
            route = default_output_id()
            if route is not None and route != self._route:
                self._open(route)
            self._worker.stdin.write(struct.pack("!I", len(pcm)))
            self._worker.stdin.write(pcm)
            self._worker.stdin.flush()
            status = self._worker.stdout.read(1)
            if status not in {b"\x01", b"\x02"}:
                raise OSError("macOS audio output stopped.")
            return status == b"\x02"

    def stop(self):
        self.close()

    def close(self):
        with self._lock:
            worker = self._worker
            if worker is None:
                return
            self._worker = None
            try:
                worker.stdin.close()
            except BrokenPipeError:
                pass
            try:
                worker.wait(timeout=1)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()
            worker.stdout.close()


def _play():
    import sounddevice as sd

    rate, channels, blocksize = map(int, sys.argv[1:])
    with sd.RawOutputStream(samplerate=rate, channels=channels, dtype="int16",
                            blocksize=blocksize) as stream:
        print(stream.latency, flush=True)
        incoming, outgoing = sys.stdin.buffer, sys.stdout.buffer
        while header := incoming.read(4):
            size = struct.unpack("!I", header)[0]
            pcm = incoming.read(size)
            if len(pcm) != size:
                return
            underflowed = stream.write(pcm)
            outgoing.write(b"\x02" if underflowed else b"\x01")
            outgoing.flush()


if __name__ == "__main__":
    _play()
