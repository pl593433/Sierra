"""Regression tests for wake-word reliability, sleep-state preservation, and latency tuning."""

from __future__ import annotations

import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import main
from core import wake_word
from memory import config_manager


class WakeAndLatencyTests(unittest.TestCase):
    def test_wake_variants_include_primary_phrases_and_offset_stream(self) -> None:
        self.assertIn("WAKE UP", wake_word._WAKE_VARIANTS)
        self.assertIn("TURN ON", wake_word._WAKE_VARIANTS)
        self.assertGreaterEqual(main.WAKE_SLEEP_TIMEOUT, 900)

    def test_wake_detector_builds_primary_and_offset_streams(self) -> None:
        if not wake_word.is_ready():
            self.skipTest("Local wake-word model files are not installed")
        det = wake_word.WakeWordDetector(on_detect=lambda: None)
        started = det.start()
        try:
            self.assertTrue(started)
            self.assertIsNotNone(det._stream)
            self.assertIsNotNone(det._offset_stream)
        finally:
            det.stop()

    def test_responsive_turn_tuning_and_proactive_audio_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "api_keys.json"
            cfg.write_text("{}", encoding="utf-8")
            with patch.object(config_manager, "CONFIG_FILE", cfg):
                turn = config_manager.get_turn_tuning()
                self.assertTrue(turn["enabled"])
                self.assertLessEqual(turn["silence_ms"], 550)
                self.assertEqual(turn["end_sensitivity"], "high")
                self.assertEqual(turn["start_sensitivity"], "high")
                self.assertFalse(config_manager.get_proactive_audio_enabled())

                # User overrides remain respected
                cfg.write_text(json.dumps({"proactive_audio": True, "turn_tuning": {"enabled": False}}), encoding="utf-8")
                self.assertTrue(config_manager.get_proactive_audio_enabled())
                self.assertFalse(config_manager.get_turn_tuning()["enabled"])

    def test_compact_describe_tools_avoids_prompt_duplication(self) -> None:
        sample = [
            {"name": "tool_a", "description": "X" * 150},
            {"name": "tool_b", "description": "Y" * 150},
        ]
        summary = main._describe_tools(sample)
        self.assertEqual(summary, "tool_a, tool_b")


class TransientDisconnectAndOfflineTurnTests(unittest.IsolatedAsyncioTestCase):
    async def test_transient_offline_turn_preserves_awake_when_back_online(self) -> None:
        sierra = main.SierraLive.__new__(main.SierraLive)
        sierra.ui = MagicMock(muted=False)
        sierra._awake = True
        sierra._wake_enabled = True
        sierra._wake_capture_stream = None
        sierra._wake_preroll_lock = main.threading.Lock()
        sierra._wake_preroll = main.deque(maxlen=16)
        sierra._wake_audio_queue = main.queue.Queue()
        sierra._wake_capture_event = main.threading.Event()
        sierra._last_user_speech = 0.0
        sierra._offline_recognizer = MagicMock()
        sierra._offline_recognizer.listen_command.return_value = ""
        sierra._stop_wake_capture = Mock()

        with patch.object(main, "is_online", return_value=True):
            await sierra._run_offline_turn(acknowledge=False)

        self.assertTrue(sierra._awake)
        sierra.ui.set_state.assert_called_with("LISTENING")

    async def test_offline_wake_sleeps_when_actually_offline_and_silent(self) -> None:
        sierra = main.SierraLive.__new__(main.SierraLive)
        sierra.ui = MagicMock(muted=False)
        sierra._awake = True
        sierra._wake_enabled = True
        sierra._wake_capture_stream = None
        sierra._wake_preroll_lock = main.threading.Lock()
        sierra._wake_preroll = main.deque(maxlen=16)
        sierra._wake_audio_queue = main.queue.Queue()
        sierra._wake_capture_event = main.threading.Event()
        sierra._last_user_speech = 0.0
        sierra._offline_recognizer = MagicMock()
        sierra._offline_recognizer.listen_command.return_value = ""
        sierra._speak_offline = Mock()
        sierra._stop_wake_capture = Mock()

        with patch.object(main, "is_online", return_value=False):
            await sierra._run_offline_turn(acknowledge=True)

        self.assertFalse(sierra._awake)
        sierra.ui.set_state.assert_called_with("SLEEPING")


if __name__ == "__main__":
    unittest.main()
