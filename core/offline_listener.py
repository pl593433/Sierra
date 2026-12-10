"""Robust Speech Listener for SIERRA Desktop.

Captures microphone audio locally using sounddevice.
- Offline: Uses local Vosk model with noise-adaptive VAD, echo-drain, and continuous decoding.
- Online: Falls back to Google ASR (hi-IN / en-IN) via SpeechRecognition when internet is available.
"""

from __future__ import annotations

import json
import os
import queue
import time
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import sounddevice as sd

SAMPLE_RATE = 16000
BLOCK_SIZE = 2000  # 125ms frames for fast response


class OfflineSpeechRecognizer:
    """Intelligent speech-to-text listener with local Vosk and online fallback."""

    _model = None
    _hindi_model = None
    _hindi_path = Path.home() / ".cache" / "vosk" / "vosk-model-small-hi-0.22"

    @classmethod
    def get_model(cls):
        if cls._model is None:
            import vosk
            cache_path = os.path.expanduser("~/.cache/vosk/vosk-model-small-en-us-0.15")
            if os.path.isdir(cache_path):
                print(f"[STT] Loading local Vosk model from {cache_path}...")
                cls._model = vosk.Model(cache_path)
            else:
                print("[STT] Loading Vosk en-us model...")
                cls._model = vosk.Model(lang="en-us")
        return cls._model

    def __init__(self, logger: Callable[[str], None] = print):
        self._logger = logger

    @staticmethod
    def _decode(model, chunks: list[bytes]) -> tuple[str, float]:
        import vosk

        recognizer = vosk.KaldiRecognizer(model, SAMPLE_RATE)
        recognizer.SetWords(True)
        results = []
        for chunk in chunks:
            if recognizer.AcceptWaveform(chunk):
                results.append(json.loads(recognizer.Result()))
        results.append(json.loads(recognizer.FinalResult()))
        transcript = " ".join(part.get("text", "") for part in results).strip()
        scores = [word["conf"] for part in results for word in part.get("result", [])]
        return transcript, sum(scores) / len(scores) if scores else 0.0

    def transcribe_local(self, chunks: list[bytes]) -> str:
        """Compare locally decoded English and Hindi candidates for one turn."""
        if not chunks:
            return ""
        english, english_score = self._decode(self.get_model(), chunks)
        if not self._hindi_path.is_dir():
            return english

        try:
            import vosk

            cls = type(self)
            if cls._hindi_model is None:
                cls._hindi_model = vosk.Model(str(self._hindi_path))
            hindi, hindi_score = self._decode(cls._hindi_model, chunks)
        except Exception as exc:
            self._logger(f"[STT] Local Hindi model unavailable: {exc}")
            return english

        hindi_word_count = sum(any("\u0900" <= char <= "\u097f" for char in word) for word in hindi.split())
        # Scores from separately trained models are only a heuristic. Prefer
        # the established English path unless Hindi has sufficient evidence.
        if hindi_word_count >= (2 if english else 1) and hindi_score >= 0.58 and (
            not english or hindi_score >= english_score + 0.06
        ):
            return hindi
        return english

    def listen_command(
        self,
        timeout_sec: float = 8.0,
        silence_sec: float = 1.8,
        initial_audio: list[bytes] | None = None,
        *,
        local_only: bool = False,
    ) -> str:
        """Listen to the microphone until user finishes speaking or timeout.
        Returns the recognized transcript string.
        """
        initial_audio = initial_audio or []
        # Leave a short echo guard only for manual wake, where there is no
        # buffered user speech that needs to be preserved.
        if not initial_audio:
            time.sleep(0.25)

        q: queue.Queue = queue.Queue()
        for chunk in initial_audio:
            if chunk:
                q.put(chunk)

        def _audio_callback(indata, frames, time_info, status):
            q.put(bytes(indata))

        speech_started = False
        silence_start: Optional[float] = None
        start_time = time.monotonic()
        noise_floor = 120.0
        calibration_frames = 3 if initial_audio else 0
        all_pcm: list[bytes] = []

        try:
            with sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                blocksize=BLOCK_SIZE,
                dtype="int16",
                channels=1,
                callback=_audio_callback,
            ):
                self._logger("[STT] 🎙️ Listening for command...")

                while time.monotonic() - start_time < timeout_sec:
                    try:
                        data = q.get(timeout=0.2)
                    except queue.Empty:
                        continue

                    all_pcm.append(data)
                    audio_arr = np.frombuffer(data, dtype=np.int16).astype(np.float32)
                    rms = float(np.sqrt(np.mean(audio_arr ** 2))) if len(audio_arr) > 0 else 0.0

                    # Noise floor calibration in first 300ms
                    if calibration_frames < 3:
                        noise_floor = max(noise_floor, rms)
                        calibration_frames += 1
                        continue

                    speech_threshold = max(180.0, noise_floor * 1.4)

                    if rms > speech_threshold:
                        speech_started = True
                        silence_start = None
                    elif speech_started:
                        if silence_start is None:
                            silence_start = time.monotonic()
                        elif time.monotonic() - silence_start >= silence_sec:
                            # User naturally finished their sentence
                            break

        except Exception as e:
            self._logger(f"[STT] Microphone capture error: {e}")

        text_result = self.transcribe_local(all_pcm)

        # If online, try Google Speech Recognition for high-precision Hindi/English
        from core.offline_agent import is_online
        if not local_only and all_pcm and is_online():
            try:
                import speech_recognition as sr
                recognizer = sr.Recognizer()
                full_bytes = b"".join(all_pcm)
                audio_data = sr.AudioData(full_bytes, SAMPLE_RATE, 2)
                online_text = ""
                try:
                    online_text = recognizer.recognize_google(audio_data, language="hi-IN")
                except Exception:
                    try:
                        online_text = recognizer.recognize_google(audio_data, language="en-IN")
                    except Exception:
                        pass
                if online_text:
                    self._logger(f"[STT] Online ASR recognized: '{online_text}'")
                    return online_text
            except Exception:
                pass

        self._logger(f"[STT] Transcribed: '{text_result}'")
        return text_result
