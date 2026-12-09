"""
Speech-to-Text engines for MARK XL.

Whisper  – offline transcription via faster-whisper (VAD-buffered)
Vosk     – offline streaming transcription (lighter)
"""
import json
from pathlib import Path
from threading import Lock
import numpy as np


class WhisperSTT:
    """Offline transcription using faster-whisper."""

    def __init__(self, model_name: str = "base", language: str | None = None, *, download_root=None):
        from faster_whisper import WhisperModel
        from faster_whisper.utils import download_model
        from huggingface_hub.errors import LocalEntryNotFoundError
        print(f"[STT] Loading Whisper '{model_name}'…")
        try:
            import torch
            device  = "cuda" if torch.cuda.is_available() else "cpu"
            compute = "float16" if device == "cuda" else "int8"
        except Exception:
            device, compute = "cpu", "int8"

        model_path = Path(model_name)
        if not model_path.is_dir():
            options = {"cache_dir": download_root, "use_auth_token": False}
            try:
                cached = Path(download_model(model_name, local_files_only=True, **options))
            except LocalEntryNotFoundError:
                cached = None
            if cached is None or not all((cached / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json")):
                print(f"[STT] Downloading the public Whisper '{model_name}' model…")
                try:
                    cached = Path(download_model(model_name, **options))
                except Exception as error:
                    raise RuntimeError("Whisper could not download its model. Connect to the internet and retry.") from error
            model_path = cached
        self._model = WhisperModel(str(model_path), device=device, compute_type=compute, local_files_only=True)

        self._language = None if (not language or language.strip().lower() == "auto") else language.strip().lower()
        print(f"[STT] Whisper '{model_name}' ready ({device})")

    def transcribe(self, audio: np.ndarray) -> str:
        """Transcribe a float32 mono 16 kHz numpy array. Returns transcript string."""
        try:
            segments, _ = self._model.transcribe(
                audio,
                language=self._language,
                beam_size=1,                       # greedy — 2-3x faster
                best_of=1,
                condition_on_previous_text=False,  # no hallucinations, faster
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 300},
            )
            return " ".join(s.text for s in segments).strip()
        except Exception as e:
            print(f"[STT] Transcription error: {e}")
            raise

    def transcribe_file(self, path, *, language=None) -> str:
        segments, _ = self._model.transcribe(
            str(path), language=language, beam_size=3, vad_filter=True,
        )
        return "\n".join(segment.text.strip() for segment in segments if segment.text.strip())


_whisper_lock = Lock()
_whisper_model = None


def transcribe_media(path, *, language=None) -> str:
    """Transcribe a local audio or video file without sending its contents online."""
    from core.local_data import DOWNLOADS_DIR

    global _whisper_model
    with _whisper_lock:
        if _whisper_model is None:
            _whisper_model = WhisperSTT("base", download_root=str(DOWNLOADS_DIR / "Whisper"))
        return _whisper_model.transcribe_file(path, language=language)


class VoskSTT:
    """Streaming transcription using Vosk."""

    def __init__(self, model_path: str | None = None, language: str = "en-us"):
        from vosk import Model, KaldiRecognizer
        print("[STT] Loading Vosk model…")
        if model_path:
            model = Model(model_path)
        else:
            lang  = language.strip().lower() if language and language.strip().lower() != "auto" else "en-us"
            model = Model(lang=lang)
        self._rec = KaldiRecognizer(model, 16000)
        print("[STT] Vosk ready.")

    def process_chunk(self, audio_bytes: bytes) -> tuple[str, bool]:
        """Feed raw int16 LE PCM bytes. Returns (text, is_final)."""
        if self._rec.AcceptWaveform(audio_bytes):
            result = json.loads(self._rec.Result())
            return result.get("text", ""), True
        partial = json.loads(self._rec.PartialResult())
        return partial.get("partial", ""), False
