"""Lightweight stateful PCM audio smoothing, anti-click ramp, and soft peak limiting."""

from __future__ import annotations

import numpy as np


class AudioSoftener:
    """Zero-latency stateful conditioner for 16-bit mono PCM audio chunks.

    Applies a micro 1 ms onset anti-click ramp only on genuine turn starts
    (reset via ``reset()``), a gentle continuous 2-tap de-harshing filter
    across streamed chunks, and a smooth tanh soft limiter above 0.88 FS so
    bright consonants never clip. Never interrupts or fades mid-stream.
    When ``enabled=False``, falls back directly to the raw gain scaling.
    """

    def __init__(
        self,
        sample_rate: int = 24_000,
        *,
        enabled: bool = True,
        gain: float = 0.8,
        softness: float = 0.72,
    ):
        self.sample_rate = max(8_000, int(sample_rate))
        self.enabled = bool(enabled)
        self.gain = float(max(0.1, min(1.2, gain)))
        self.set_softness(softness)
        self._prev_x: float = 0.0
        self._samples_seen: int = 0
        self._fade_samples: int = max(1, int(0.001 * self.sample_rate))  # 1 ms (24 samples @ 24kHz)

    def set_softness(self, softness: float) -> None:
        s = float(max(0.0, min(1.0, softness)))
        self.softness = s
        # Subtle 2-tap HF blend (0.02..0.10) avoids digital glare without muffling or slurring
        self._hf_blend = 0.02 + 0.08 * s

    def update_preferences(self, prefs: dict | None) -> None:
        if not isinstance(prefs, dict):
            return
        self.enabled = bool(prefs.get("enhancement_enabled", True))
        if "softness" in prefs:
            try:
                self.set_softness(float(prefs["softness"]))
            except (TypeError, ValueError):
                pass

    def reset(self) -> None:
        """Reset turn state on turn completion or barge-in interruption."""
        self._prev_x = 0.0
        self._samples_seen = 0

    def process_int16(self, pcm: np.ndarray) -> np.ndarray:
        """Process signed 16-bit mono PCM array in-place and return it."""
        if pcm.size == 0:
            return pcm
        if not self.enabled:
            pcm[:] = np.clip(np.rint(pcm.astype(np.float32) * self.gain), -32768.0, 32767.0)
            return pcm

        x = pcm.astype(np.float32) * (self.gain / 32768.0)

        # Turn-start 1 ms anti-click ramp only at sample 0 of a fresh turn (never mid-stream)
        if self._samples_seen < self._fade_samples:
            rem = self._fade_samples - self._samples_seen
            count = min(rem, x.size)
            ramp = np.linspace(
                self._samples_seen / self._fade_samples,
                (self._samples_seen + count) / self._fade_samples,
                num=count,
                endpoint=False,
                dtype=np.float32,
            )
            x[:count] *= ramp
        self._samples_seen += x.size

        # Stateful causal 2-tap de-harsh filter (unity DC gain, zero boundary discontinuity)
        k = self._hf_blend
        if k > 0.0:
            x_prev = np.empty_like(x)
            x_prev[0] = self._prev_x
            if x.size > 1:
                x_prev[1:] = x[:-1]
            self._prev_x = float(x[-1])
            y = (1.0 - k) * x + k * x_prev
        else:
            self._prev_x = float(x[-1])
            y = x

        # Soft knee peak limiting above 0.88 FS prevents harsh digital clipping
        thresh = 0.88
        abs_y = np.abs(y)
        over = abs_y > thresh
        if np.any(over):
            headroom = 1.0 - thresh
            compressed = thresh + headroom * np.tanh((abs_y[over] - thresh) / headroom)
            y[over] = np.sign(y[over]) * compressed

        pcm[:] = np.clip(np.rint(y * 32767.0), -32768.0, 32767.0)
        return pcm
