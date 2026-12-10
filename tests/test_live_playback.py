import asyncio
import io
import struct
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from core.live_playback import collect_audio_batch
from core.mac_audio_output import SystemOutput


class PlaybackBufferTests(unittest.IsolatedAsyncioTestCase):
    async def test_startup_collects_delayed_chunk(self):
        queue = asyncio.Queue()
        asyncio.get_running_loop().call_later(0.03, queue.put_nowait, (b"cd", None))
        output = await collect_audio_batch(
            queue, (b"ab", 1.0), target_bytes=4, wait_seconds=0.12,
            turn_done=asyncio.Event(), interrupted=lambda: False,
        )
        self.assertEqual(output, (b"abcd", 1.0))

    async def test_running_batch_and_short_finished_turn_do_not_wait(self):
        with patch("core.live_playback.asyncio.sleep", side_effect=AssertionError("unexpected wait")):
            for finished, wait_seconds in ((False, 0), (True, 0.12)):
                done = asyncio.Event()
                if finished:
                    done.set()
                batch, _ = await collect_audio_batch(
                    asyncio.Queue(), (b"ab", None), target_bytes=4,
                    wait_seconds=wait_seconds, turn_done=done, interrupted=lambda: False,
                )
                self.assertEqual(batch, b"ab")

    async def test_interruption_discards_old_batch_and_preserves_new_audio(self):
        queue = asyncio.Queue()
        generation_changed = asyncio.Event()

        def new_turn():
            generation_changed.set()
            queue.put_nowait((b"new", 2.0))

        asyncio.get_running_loop().call_later(0.01, new_turn)
        result = await collect_audio_batch(
            queue, (b"old", None), target_bytes=6, wait_seconds=0.12,
            turn_done=None, interrupted=generation_changed.is_set,
        )
        self.assertIsNone(result)
        self.assertEqual(queue.get_nowait(), (b"new", 2.0))


class MacAudioOutputTests(unittest.TestCase):
    def test_worker_ack_indicates_underrun_without_dropping_pcm(self):
        worker = MagicMock()
        worker.stdout = io.BytesIO(b"0.05\n\x02\x01")
        worker.stdin = io.BytesIO()
        with (patch("core.mac_audio_output.default_output_id", return_value=1),
              patch("core.mac_audio_output.subprocess.Popen", return_value=worker)):
            output = SystemOutput(24000, 1, 1024)
            try:
                self.assertTrue(output.write(b"ab"))
                self.assertFalse(output.write(b"cd"))
                self.assertEqual(worker.stdin.getvalue(), struct.pack("!I", 2) + b"ab" +
                                 struct.pack("!I", 2) + b"cd")
            finally:
                output.close()


class SierraPlaybackTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_reply_keeps_playing_under_background_load_and_underrun(self):
        import main

        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
        busy = threading.Event()
        release = threading.Event()

        def background_work():
            busy.set()
            release.wait(5)

        background = loop.run_in_executor(None, background_work)
        writes = asyncio.Queue()
        buffer_waits = []

        def speaker_write(audio):
            loop.call_soon_threadsafe(writes.put_nowait, audio)
            return True  # PortAudio reports an underrun.

        async def collect(*args, **kwargs):
            buffer_waits.append(kwargs["wait_seconds"])
            return await collect_audio_batch(*args, **kwargs)

        stream = Mock(latency=0.08, write=Mock(side_effect=speaker_write))
        sierra = main.SierraLive.__new__(main.SierraLive)
        sierra.ui = SimpleNamespace(muted=False, set_state=Mock())
        sierra._playback_generation = 0
        sierra._interrupted = sierra._is_speaking = False
        sierra._speaking_lock = threading.Lock()
        sierra._visemes = Mock()
        sierra._echo = Mock()
        sierra._market_speech_idle = asyncio.Event()
        sierra._market_speech_idle.set()
        sierra._turn_done_event = asyncio.Event()
        sierra._confirmation_after_playback = None
        sierra.audio_in_queue = asyncio.Queue()
        sierra.audio_in_queue.put_nowait((bytes(4800), None))

        with (patch.object(main, "get_output_device", return_value="Test speakers"),
              patch.object(main.audio_devices, "resolve", return_value=1),
              patch.object(main.sd, "RawOutputStream", return_value=stream),
              patch("core.live_playback.collect_audio_batch", side_effect=collect)):
            task = asyncio.create_task(sierra._play_audio())
            try:
                await asyncio.wait_for(writes.get(), 1)
                self.assertTrue(busy.is_set())
                self.assertFalse(background.done())
                # Exercise both the queue's idle timeout and the device's
                # underrun result during the same speaking turn.
                await asyncio.sleep(0.13)
                for _ in range(2):
                    sierra.audio_in_queue.put_nowait((bytes(2400), None))
                    await asyncio.wait_for(writes.get(), 1)
                self.assertEqual(buffer_waits, [0.07, 0, 0])
            finally:
                task.cancel()
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                await background
        stream.close.assert_called_once()
