"""Prepare and synthesize Sierra's optional local Piper voice."""

import io
from threading import Lock
import wave

import numpy as np

from core.local_data import DOWNLOADS_DIR
from memory.config_manager import get_plugin_setting, save_plugin_config

VOICE_NAME = "en_US-lessac-medium"
_VOICE_DIR = DOWNLOADS_DIR / "Piper"
_LOCK = Lock()
_voice = None


def enabled():
    return get_plugin_setting("piper_voice", "enabled", False) is True


def set_enabled(value):
    save_plugin_config("piper_voice", {"enabled": value})


def prepare():
    """Download the bundled voice only if its ONNX model or config is missing."""
    from piper_tts import PiperVoice
    from piper_tts.download_voices import download_voice

    global _voice
    with _LOCK:
        if _voice is not None:
            return
        voice_name = VOICE_NAME
        if not all((_VOICE_DIR / f"{voice_name}.onnx{suffix}").is_file() for suffix in ("", ".json")):
            _VOICE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
            voice_name = download_voice(voice_name, _VOICE_DIR) or voice_name
        _voice = PiperVoice.load(_VOICE_DIR / f"{voice_name}.onnx")


def synthesize(text):
    """Return PCM samples and sample rate without making a synthesis API call."""
    prepare()
    buffer = io.BytesIO()
    with _LOCK, wave.open(buffer, "wb") as output:
        _voice.synthesize_wav(text, output)
    buffer.seek(0)
    with wave.open(buffer, "rb") as audio:
        rate = audio.getframerate()
        samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2")
    return samples.astype(np.float32) / 32768.0, rate
