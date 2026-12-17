import json
import os
import re
import sys
import time
from pathlib import Path

def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent

from core._test_isolation import bootstrap_if_testing

bootstrap_if_testing()
BASE_DIR    = get_base_dir()
CONFIG_DIR  = BASE_DIR / "config"
CONFIG_FILE = Path(os.environ["SIERRA_CONFIG_FILE"]) if os.environ.get("SIERRA_CONFIG_FILE") else (CONFIG_DIR / "api_keys.json")

def ensure_config_dir() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

def config_exists() -> bool:
    return CONFIG_FILE.exists()

def save_api_keys(gemini_api_key: str) -> None:
    ensure_config_dir()

    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}

    data["gemini_api_key"] = gemini_api_key.strip()

    CONFIG_FILE.write_text(
        json.dumps(data, indent=2),
        encoding="utf-8"
    )

def load_api_keys() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"❌ Failed to load api_keys.json: {e}")
        return {}

def get_gemini_key() -> str | None:
    return load_api_keys().get("gemini_api_key")

def is_configured() -> bool:
    key = get_gemini_key()
    return bool(key and len(key) > 15)


def get_assistant_name() -> str:
    """Return the configured assistant name, or 'SIERRA' if not set."""
    return load_api_keys().get("assistant_name", "SIERRA") or "SIERRA"


def get_user_name() -> str:
    """Return the configured user name for addressing."""
    return load_api_keys().get("user_name", "")


def save_assistant_config(assistant_name: str, user_name: str) -> None:
    """Persist assistant name and user name to config."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["assistant_name"] = assistant_name.strip() or "SIERRA"
    data["user_name"] = user_name.strip()
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


# ── Assistant voice ──────────────────────────────────────────────────────────
# Gemini Live prebuilt voices. Names are proper nouns — identical in every
# language, so this list is safe to show verbatim in any locale.
AVAILABLE_VOICES = ["Leda", "Achernar", "Charon", "Puck", "Kore", "Fenrir", "Aoede"]
DEFAULT_VOICE    = "Leda"


def get_voice() -> str:
    """Return the configured Live voice, falling back to the default if unset
    or if the stored value is not a voice we recognise."""
    v = load_api_keys().get("voice_name", DEFAULT_VOICE) or DEFAULT_VOICE
    return v if v in AVAILABLE_VOICES else DEFAULT_VOICE


def save_voice(voice_name: str) -> None:
    """Persist the chosen Live voice. Unknown names collapse to the default so a
    bad value can never reach the API and break the session."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    v = (voice_name or "").strip()
    data["voice_name"] = v if v in AVAILABLE_VOICES else DEFAULT_VOICE
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_wake_word_enabled() -> bool:
    """Whether local wake-word gating is on (assistant sleeps until 'Hey Sierra')."""
    # Wake word is the default experience for a personal assistant that lives in
    # the background. Keep an explicit False so users can still turn it off.
    return bool(load_api_keys().get("wake_word_enabled", True))


def save_wake_word_enabled(enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["wake_word_enabled"] = bool(enabled)
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_screen_watch_enabled() -> bool:
    """Whether compressed desktop snapshots are shared during awake sessions."""
    return bool(load_api_keys().get("screen_watch_enabled", True))


def save_screen_watch_enabled(enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["screen_watch_enabled"] = bool(enabled)
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_autostart_initialized() -> bool:
    """Whether the first-run auto-start choice has already been applied."""
    return bool(load_api_keys().get("autostart_initialized", False))


def save_autostart_initialized(initialized: bool = True) -> None:
    _save_flag("autostart_initialized", initialized)


def get_autostart_enabled() -> bool:
    """Whether Sierra should start hidden with the current Windows user.

    Older installs only recorded that the first-run check had happened.  That
    left an easy failure mode: a missing Registry entry was treated as a user
    choice forever.  Missing means enabled for those installs; an explicit
    ``False`` is the user's deliberate opt-out from the settings button.
    """
    return bool(load_api_keys().get("autostart_enabled", True))


def save_autostart_enabled(enabled: bool) -> None:
    """Persist the user's explicit background-start preference."""
    _save_flag("autostart_enabled", bool(enabled))


def get_low_power_mode() -> bool:
    """Keep the always-listening assistant light while it is idle."""
    return bool(load_api_keys().get("low_power_mode", True))


def save_low_power_mode(enabled: bool) -> None:
    _save_flag("low_power_mode", bool(enabled))


VISION_MODES = ("on_demand", "smart_awareness", "live_vision")

def get_camera_preferences() -> dict:
    raw = load_api_keys().get("camera_vision", {})
    raw = raw if isinstance(raw, dict) else {}
    mode = str(raw.get("processing_mode", "on_demand")).lower()
    if mode not in VISION_MODES:
        mode = "on_demand"
    return {
        "processing_mode": mode,
        "preview": bool(raw.get("preview", False)),
        "proactive": bool(raw.get("proactive", False)),
        "background": bool(raw.get("background", False)),
        "sample_hz": max(0.1, min(10.0, float(raw.get("sample_hz", 1.0)))),
        "quality": max(30, min(90, int(raw.get("quality", 70)))),
        "api_limit": max(0, min(1000, int(raw.get("api_limit", 30)))),
        "cooldown": max(2, min(3600, int(raw.get("cooldown", 30)))),
        "visual_memory": bool(raw.get("visual_memory", False)),
    }

def save_camera_preferences(values: dict) -> None:
    current = get_camera_preferences()
    current.update(values or {})
    mode = str(current.get("processing_mode", "on_demand")).lower()
    current["processing_mode"] = mode if mode in VISION_MODES else "on_demand"
    ensure_config_dir()
    data = load_api_keys()
    data["camera_vision"] = current
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_push_to_talk_enabled() -> bool:
    """Hold-a-key-to-speak. When on, the mic is closed unless the chord is held."""
    return load_api_keys().get("push_to_talk_enabled", False)


def save_push_to_talk_enabled(enabled: bool) -> None:
    _save_flag("push_to_talk_enabled", enabled)


HUD_STYLES = ("face", "core")


def get_hud_style() -> str:
    """Which centrepiece the HUD draws; default to the face-free reactor core."""
    v = str(load_api_keys().get("hud_style", "core")).strip().lower()
    return v if v in HUD_STYLES else "core"


def save_hud_style(style: str) -> None:
    s = str(style or "").strip().lower()
    _save_flag("hud_style", s if s in HUD_STYLES else "core")


# ── Live-session tuning ──────────────────────────────────────────────────────
# Everything here is optional and has a working default, so an untouched
# config behaves exactly like a configured one. Each value is also a way out:
# if a future model dislikes one of these, set it back and nothing else changes.

def get_thinking_enabled() -> bool:
    """Whether the Live model may spend tokens thinking before it answers.

    Off by default. A voice assistant is judged on how fast it starts talking,
    and the reasoning that actually needs deliberation in this app is delegated
    to the planning tools, which run on a separate non-Live model.
    """
    return bool(load_api_keys().get("thinking_enabled", False))


def save_thinking_enabled(enabled: bool) -> None:
    _save_flag("thinking_enabled", enabled)


def get_turn_tuning() -> dict:
    """How eagerly the server decides you have stopped speaking.

    OFF by default, and that default was earned. Cutting turns shorter looks
    like a free speed win and is not: proactive audio has to judge whether an
    utterance was even addressed to the assistant, and a turn clipped early
    gives it less to judge, so it stays quiet — and the reply to your first
    sentence only arrives once your second one has given it enough context.
    That reads as the assistant being a turn behind, which is far worse than
    the fraction of a second the tuning saves.

    Turn it on with "turn_tuning": {"enabled": true} if your own microphone and
    speaking pace suit it. `silence_ms` is the one that is felt: the pause the
    server sits through before accepting your turn is over.
    """
    cfg = load_api_keys().get("turn_tuning")
    cfg = cfg if isinstance(cfg, dict) else {}

    def _int(key, default, lo, hi):
        try:
            return max(lo, min(hi, int(cfg.get(key, default))))
        except (TypeError, ValueError):
            return default

    return {
        "enabled":    bool(cfg.get("enabled", True)),
        "silence_ms": _int("silence_ms", 480, 200, 3000),
        "prefix_ms":  _int("prefix_ms", 150, 0, 1000),
        # "high" = quicker to decide speech has ended and started.
        "end_sensitivity":   str(cfg.get("end_sensitivity", "high")).lower(),
        "start_sensitivity": str(cfg.get("start_sensitivity", "high")).lower(),
    }


def save_turn_tuning(values: dict) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    cur = data.get("turn_tuning")
    cur = dict(cur) if isinstance(cur, dict) else {}
    cur.update(values or {})
    data["turn_tuning"] = cur
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_proactive_audio_enabled() -> bool:
    """Whether the model gets to decide an utterance was not aimed at it and
    stay quiet.

    Default False so spoken turns respond immediately rather than silently
    dropping or arriving a turn late; explicit True can still be configured.
    """
    return bool(load_api_keys().get("proactive_audio", False))


def save_proactive_audio_enabled(enabled: bool) -> None:
    _save_flag("proactive_audio", enabled)


MEDIA_RESOLUTIONS = ("default", "low", "medium", "high")


def get_media_resolution() -> str:
    """How finely the model tokenises the screenshots and camera frames it is
    sent. 'medium' keeps on-screen text readable at a fraction of the tokens a
    full-resolution frame costs; 'low' is cheaper still but starts losing small
    text, which is most of what screen captures are for."""
    v = str(load_api_keys().get("media_resolution", "medium")).strip().lower()
    return v if v in MEDIA_RESOLUTIONS else "medium"


def save_media_resolution(value: str) -> None:
    v = str(value or "").strip().lower()
    _save_flag("media_resolution", v if v in MEDIA_RESOLUTIONS else "medium")


def _save_flag(key: str, value) -> None:
    """Read-modify-write one key without disturbing the rest of the config."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data[key] = bool(value) if isinstance(value, bool) else value
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_voice_style() -> str:
    value = load_api_keys().get("voice_style", "natural")
    return value if value in ("natural", "gentle", "expressive") else "natural"


VOICE_PREFERENCE_DEFAULTS: dict[str, object] = {
    "enhancement_enabled": True,
    "adaptive_emotion": True,
    "nonverbal_expressions": True,
    "softness": 1.0,
    "expressiveness": 1.0,
    "speaking_speed": 0.50,
    "warmth": 0.85,
    "humor": 1.0,
    "natural_pauses": 0.55,
    "vocal_energy": 0.58,
}


def _normalize_bounded_prefs(raw: object, defaults: dict[str, object]) -> dict[str, object]:
    prefs = dict(defaults)
    if not isinstance(raw, dict):
        return prefs
    for key, default in defaults.items():
        if key not in raw:
            continue
        val = raw[key]
        if isinstance(default, bool):
            prefs[key] = bool(val)
        elif isinstance(default, int):
            try:
                prefs[key] = int(val)
            except (TypeError, ValueError):
                prefs[key] = int(default)
        elif isinstance(default, str):
            prefs[key] = str(val).strip().lower() or default
        else:
            try:
                num = float(val)
            except (TypeError, ValueError):
                num = float(default)
            prefs[key] = round(max(0.0, min(1.0, num)), 3)
    return prefs


def _normalize_voice_preferences(raw: object) -> dict[str, object]:
    return _normalize_bounded_prefs(raw, VOICE_PREFERENCE_DEFAULTS)


def get_voice_preferences() -> dict[str, object]:
    """Return bounded user voice expression preferences with sensible defaults."""
    return _normalize_voice_preferences(load_api_keys().get("voice_preferences"))


def save_voice_preferences(prefs: dict) -> dict[str, object]:
    """Persist bounded voice expression preferences without disturbing other config."""
    normalized = _normalize_voice_preferences(prefs)
    _patch_config(voice_preferences=normalized)
    return normalized


COGNITIVE_PREFERENCE_DEFAULTS: dict[str, object] = {
    "enhancement_enabled": True,
    "situational_awareness": True,
    "proactive_suggestions": True,
    "independent_judgment": True,
    "decision_depth": "adaptive",      # adaptive | concise | deep
    "autonomy_level": 2,               # 0..3; Level 4 always confirmation-gated
    "background_tasks_allowed": True,
    "notification_frequency": 0.55,    # 0.0..1.0
    "risk_sensitivity": 0.70,          # 0.0..1.0
    "learning_from_outcomes": True,
    "reflection_frequency": 0.40,      # 0.0..1.0
    "confirm_high_impact": True,       # security-enforced True
    # Behavioral personality & companion targets (Section 18 + Naturally Talkative Upgrade)
    "innocence_nature": 1.0,           # 100% sincere, innocent conversational nature
    "spontaneous_initiative": 1.0,     # 100% spontaneous conversation initiation
    "talkativeness": 1.0,              # 100% naturally talkative personality
    "curiosity": 1.0,                  # 100% genuine curiosity
    "playfulness": 1.0,                # 100% humor & playfulness in suitable moments
    "professional_discipline": 1.0,    # 100% analytical discipline in work/trading
    "conversational_momentum": True,   # sustain natural multi-turn flow
    "memory_continuation": True,       # revisit relevant unfinished conversations
    "independent_topics": True,        # generate independent engaging topics
    "ambient_awareness": True,
    "activity_suggestions": True,
    "independent_corrections": True,
    "quiet_hours_enabled": False,
    "quiet_start": "23:00",
    "quiet_end": "07:00",
    "focus_mode": False,
    "trading_mode": False,
    "trading_suggestions_enabled": True,
    "trading_awareness_enabled": True,
    "trading_proactive_alerts_enabled": True,
    "trading_behavioral_awareness_enabled": True,
    "silence_requested": False,
    "silence_until_epoch": 0,          # unix epoch until temporary silence ends
    "user_availability": "auto",       # auto | free | routine | focus | trading
    "relaxed_silence_min": 3,          # 2-5 min default relaxed opportunity window
    "routine_work_interval_min": 7,    # 5-10 min default routine-work check window
    "spontaneous_cooldown_min": 3,     # dynamic baseline cooldown (minutes)
    "spontaneous_max_per_hour": 6,     # bounded hourly casual initiations
    "bg_inference_hourly_limit": 8,    # bounded hourly background model calls
    "notification_mode": "voice",      # voice | silent | auto
    "privacy_screen_context": False,   # off by default (explicit opt-in)
    "privacy_mic_ambient": False,      # off by default (explicit opt-in)
}


def _valid_hhmm(val: object, default: str) -> str:
    txt = str(val or "").strip()
    if re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", txt):
        return txt
    return default


def _normalize_cognitive_preferences(raw: object) -> dict[str, object]:
    prefs = _normalize_bounded_prefs(raw, COGNITIVE_PREFERENCE_DEFAULTS)
    if prefs["decision_depth"] not in ("adaptive", "concise", "deep"):
        prefs["decision_depth"] = "adaptive"
    if prefs["notification_mode"] not in ("voice", "silent", "auto"):
        prefs["notification_mode"] = "voice"
    if prefs["user_availability"] not in ("auto", "free", "routine", "focus", "trading"):
        prefs["user_availability"] = "auto"
    prefs["autonomy_level"] = max(0, min(3, int(prefs["autonomy_level"])))
    prefs["relaxed_silence_min"] = max(2, min(15, int(prefs["relaxed_silence_min"])))
    prefs["routine_work_interval_min"] = max(5, min(30, int(prefs["routine_work_interval_min"])))
    prefs["spontaneous_cooldown_min"] = max(2, min(120, int(prefs["spontaneous_cooldown_min"])))
    prefs["spontaneous_max_per_hour"] = max(0, min(12, int(prefs["spontaneous_max_per_hour"])))
    prefs["bg_inference_hourly_limit"] = max(0, min(20, int(prefs["bg_inference_hourly_limit"])))
    prefs["silence_until_epoch"] = max(0, int(prefs.get("silence_until_epoch", 0) or 0))
    prefs["quiet_start"] = _valid_hhmm(prefs.get("quiet_start"), "23:00")
    prefs["quiet_end"] = _valid_hhmm(prefs.get("quiet_end"), "07:00")
    # Security invariant: high-impact confirmations cannot be disabled through preferences.
    prefs["confirm_high_impact"] = True
    return prefs


def get_cognitive_preferences() -> dict[str, object]:
    """Return bounded cognitive, awareness, and autonomy preferences."""
    return _normalize_cognitive_preferences(load_api_keys().get("cognitive_preferences"))


def save_cognitive_preferences(prefs: dict) -> dict[str, object]:
    """Persist bounded cognitive preferences without disturbing other config."""
    normalized = _normalize_cognitive_preferences(prefs)
    _patch_config(cognitive_preferences=normalized)
    return normalized


_NL_COMPANION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:thodi der|kuch der|for a (?:bit|while)|15|20|30 min\w*)\s+(?:chup raho|shant raho|be quiet|stay silent)\b|\b(?:chup raho thodi der|be quiet for a while)\b", re.I), "temp_silence"),
    (re.compile(r"\b(?:abhi )?(?:mujhe )?(?:disturb mat kar(?:na|o)|be quiet now|stay silent|don't disturb|chup raho abhi)\b", re.I), "silence_on"),
    (re.compile(r"\b(?:ab baat kar sakti ho|you can talk now|silence off|unmute conversation)\b", re.I), "silence_off"),
    (re.compile(r"\b(?:(?:spontaneous|background) (?:conversation|chat|talk) (?:band|off|stop)|stop (?:spontaneous|background) (?:chat|talk|conversation))\b", re.I), "spontaneous_off"),
    (re.compile(r"\b(?:(?:spontaneous|background) (?:conversation|chat) (?:on|shuru|start)|turn on spontaneous|khud se (?:conversation|baat) (?:start|shuru) ki(?:ya|jiye)? karo)\b", re.I), "spontaneous_on"),
    (re.compile(r"\b(?:aaj )?(?:zyada|jyada|thoda aur) baat kar(?:o|na)\b|\btalk more(?: today)?\b", re.I), "talk_more"),
    (re.compile(r"\b(?:mere )?kaam ke saath casually baat karti rah(?:o|na)\b|\bchat casually while i work\b", re.I), "work_casual_on"),
    (re.compile(r"\bpurani baatein (?:bhi )?(?:kabhi )?continue ki(?:ya|jiye)? kar(?:o|na)\b|\bcontinue (?:old|previous) conversations?\b", re.I), "memory_continuation_on"),
    (re.compile(r"\bthoda mazaak (?:bhi )?ki(?:ya|jiye)? kar(?:o|na)\b|\bjoke a (?:bit|little)\b", re.I), "humor_boost"),
    (re.compile(r"\b(?:abhi )?(?:main )?free hoon\b|\bi(?:'m| am) free(?: right now| now)?\b", re.I), "availability_free"),
    (re.compile(r"\b(?:sirf important (?:cheezon|baaton|matters|things) ke liye bol(?:na|o)|only notify (?:for )?important)\b", re.I), "important_only"),
    (re.compile(r"\b(?:trading mode on|enable trading mode)\b", re.I), "trading_on"),
    (re.compile(r"\b(?:trading mode off|disable trading mode)\b", re.I), "trading_off"),
    (re.compile(r"\b(?:professional mode on|focus mode on|(?:abhi )?(?:mujhe )?focus karna hai|i need to focus)\b", re.I), "professional_on"),
    (re.compile(r"\b(?:professional mode off|focus mode off)\b", re.I), "professional_off"),
    (re.compile(r"\b(?:thoda casually baat kar(?:o|na)|normal personality mein aa jao|casual mode on|normal mode)\b", re.I), "casual_normal"),
    (re.compile(r"\b(?:thodi? zyada expressive rah(?:o|na)|be more expressive)\b", re.I), "expressive_boost"),
    (re.compile(r"\b(?:background mein .*?suggestions dena|give background work suggestions|enable ambient awareness)\b", re.I), "ambient_on"),
    (re.compile(r"\b(?:ambient awareness (?:band|off)|stop ambient monitoring)\b", re.I), "ambient_off"),
)


def _record_companion_learning_signal(action: str, summary: str) -> None:
    """Best-effort record of explicit companion preference into local learning store."""
    try:
        from memory.learning import learning

        cfg = get_cognitive_preferences()
        if not cfg.get("learning_from_outcomes", True):
            return
        lesson = ("preference", f"companion:{action}", summary[:120], "natural language companion preference", "user_preference", 1.0)
        learning.save_user_lesson(lesson, replace=True)
    except Exception:
        pass


def apply_natural_companion_command(text: str) -> str | None:
    """Apply explicit Hindi/Hinglish/English companion mode commands using existing config store.

    Returns a short human-readable status message when matched, or None otherwise.
    Never modifies high-impact security confirmations or read-only trading restrictions.
    """
    raw = str(text or "").strip()
    if not raw or len(raw) > 220:
        return None
    action = None
    for pat, code in _NL_COMPANION_PATTERNS:
        if pat.search(raw):
            action = code
            break
    if action is None:
        return None

    cog = get_cognitive_preferences()
    voice = get_voice_preferences()

    if action == "temp_silence":
        cog["silence_until_epoch"] = int(time.time()) + 1800
        save_cognitive_preferences(cog)
        _record_companion_learning_signal(action, "Temporary silence requested")
        return "Theek hai, main thodi der shant rehti hoon — jab baat karni ho, bas keh dijiyega."
    if action == "silence_on":
        cog["silence_requested"] = True
        cog["focus_mode"] = True
        save_cognitive_preferences(cog)
        _record_companion_learning_signal(action, "Silent mode requested")
        return "Theek hai, abhi main silent mode mein hoon — jab tak aap na kahein, disturb nahi karungi."
    if action == "silence_off":
        cog["silence_requested"] = False
        cog["silence_until_epoch"] = 0
        cog["focus_mode"] = False
        save_cognitive_preferences(cog)
        return "Bilkul, main wapas conversation ke liye ready hoon."
    if action == "spontaneous_off":
        cog["spontaneous_initiative"] = 0.0
        cog["proactive_suggestions"] = False
        save_cognitive_preferences(cog)
        _record_companion_learning_signal(action, "Disabled spontaneous background conversation")
        return "Theek hai, spontaneous conversation ab band hai; main sirf aapke bolne par hi jawab dungi."
    if action == "spontaneous_on":
        cog["spontaneous_initiative"] = 1.0
        cog["proactive_suggestions"] = True
        cog["ambient_awareness"] = True
        cog["silence_requested"] = False
        cog["silence_until_epoch"] = 0
        save_cognitive_preferences(cog)
        _record_companion_learning_signal(action, "Enabled spontaneous conversation initiation")
        return "Spontaneous interaction aur proactive awareness ab active hain."
    if action == "talk_more":
        cog["talkativeness"] = 1.0
        cog["spontaneous_initiative"] = 1.0
        cog["curiosity"] = 1.0
        cog["conversational_momentum"] = True
        cog["proactive_suggestions"] = True
        cog["ambient_awareness"] = True
        cog["focus_mode"] = False
        cog["silence_requested"] = False
        cog["silence_until_epoch"] = 0
        cog["relaxed_silence_min"] = 2
        cog["spontaneous_cooldown_min"] = 2
        cog["spontaneous_max_per_hour"] = 8
        cog["notification_frequency"] = 0.85
        save_cognitive_preferences(cog)
        _record_companion_learning_signal(action, "User prefers high talkativeness and active conversation")
        return "Bilkul! Aaj main zyada talkative aur curious rehkar aapse khulkar baat karungi."
    if action == "work_casual_on":
        cog["ambient_awareness"] = True
        cog["activity_suggestions"] = True
        cog["proactive_suggestions"] = True
        cog["focus_mode"] = False
        cog["silence_requested"] = False
        cog["silence_until_epoch"] = 0
        cog["user_availability"] = "routine"
        save_cognitive_preferences(cog)
        _record_companion_learning_signal(action, "User welcomes casual chat alongside routine work")
        return "Zaroor, aapke kaam ke saath main casually aur bina disturb kiye baat karti rahungi."
    if action == "memory_continuation_on":
        cog["memory_continuation"] = True
        cog["conversational_momentum"] = True
        cog["proactive_suggestions"] = True
        cog["silence_requested"] = False
        cog["silence_until_epoch"] = 0
        save_cognitive_preferences(cog)
        _record_companion_learning_signal(action, "User wants previous unfinished discussions continued")
        return "Bilkul, main relevant purani baatein aur adhoori discussions bhi naturally aage badhaungi."
    if action == "humor_boost":
        voice["humor"] = 1.0
        cog["playfulness"] = 1.0
        cog["focus_mode"] = False
        cog["silence_requested"] = False
        cog["silence_until_epoch"] = 0
        save_voice_preferences(voice)
        save_cognitive_preferences(cog)
        _record_companion_learning_signal(action, "User enjoys playful humor and light jokes")
        return "Hehe, done! Halka-phulka mazaak aur playful banter ab on hai."
    if action == "availability_free":
        cog["user_availability"] = "free"
        cog["focus_mode"] = False
        cog["trading_mode"] = False
        cog["silence_requested"] = False
        cog["silence_until_epoch"] = 0
        cog["proactive_suggestions"] = True
        save_cognitive_preferences(cog)
        return "Achha, toh aap abhi free hain! Chaliye aaram se kuch interesting baat karte hain."
    if action == "important_only":
        cog["focus_mode"] = True
        cog["notification_frequency"] = 0.25
        cog["silence_requested"] = False
        cog["silence_until_epoch"] = 0
        save_cognitive_preferences(cog)
        _record_companion_learning_signal(action, "User prefers only important notifications")
        return "Samajh gayi — ab main focus rakhungi aur sirf zaroori cheezon ke liye hi bolungi."
    if action == "trading_on":
        cog["trading_mode"] = True
        cog["user_availability"] = "trading"
        cog["focus_mode"] = False
        cog["silence_requested"] = False
        cog["silence_until_epoch"] = 0
        save_cognitive_preferences(cog)
        return "Trading analysis discipline active hai (read-only analysis & risk checks; live execution disabled)."
    if action == "trading_off":
        cog["trading_mode"] = False
        if cog.get("user_availability") == "trading":
            cog["user_availability"] = "auto"
        save_cognitive_preferences(cog)
        return "Trading mode off kar diya hai — ab normal conversational mode wapas aa sakta hai."
    if action == "professional_on":
        cog["focus_mode"] = True
        cog["user_availability"] = "focus"
        cog["silence_requested"] = False
        cog["silence_until_epoch"] = 0
        save_cognitive_preferences(cog)
        return "Professional focus mode active hai — zaroori baaton ke alawa disturb nahi karungi."
    if action == "professional_off":
        cog["focus_mode"] = False
        if cog.get("user_availability") == "focus":
            cog["user_availability"] = "auto"
        save_cognitive_preferences(cog)
        return "Professional focus mode off hai."
    if action == "casual_normal":
        cog["focus_mode"] = False
        cog["trading_mode"] = False
        cog["silence_requested"] = False
        cog["silence_until_epoch"] = 0
        cog["user_availability"] = "auto"
        cog["spontaneous_initiative"] = 1.0
        cog["proactive_suggestions"] = True
        save_cognitive_preferences(cog)
        return "Bilkul, main normal casual companion mode mein aa gayi hoon."
    if action == "expressive_boost":
        voice["expressiveness"] = 1.0
        voice["softness"] = 1.0
        voice["adaptive_emotion"] = True
        save_voice_preferences(voice)
        return "Main aaj expressive aur soft conversational delivery ke saath baat karungi."
    if action == "ambient_on":
        cog["ambient_awareness"] = True
        cog["activity_suggestions"] = True
        cog["proactive_suggestions"] = True
        cog["silence_requested"] = False
        cog["silence_until_epoch"] = 0
        save_cognitive_preferences(cog)
        return "Background work context suggestions aur ambient awareness on hain."
    if action == "ambient_off":
        cog["ambient_awareness"] = False
        cog["activity_suggestions"] = False
        save_cognitive_preferences(cog)
        return "Ambient background awareness off kar di hai."
    return None


_LOCAL_ALERT_DEFAULTS = {"battery": True, "tasks": True, "calendar": False}


def get_local_alert(kind: str) -> bool:
    return bool(load_api_keys().get(f"local_alert_{kind}", _LOCAL_ALERT_DEFAULTS[kind]))


def save_local_alert(kind: str, enabled: bool) -> None:
    if kind in _LOCAL_ALERT_DEFAULTS:
        _save_flag(f"local_alert_{kind}", bool(enabled))


def get_brief_enabled() -> bool:
    return load_api_keys().get("morning_brief_enabled", True)


def save_brief_enabled(enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["morning_brief_enabled"] = enabled
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_last_daily_greeting_date() -> str:
    """Date on which Sierra last delivered the first daily greeting."""
    return str(load_api_keys().get("last_daily_greeting_date", ""))


def save_last_daily_greeting_date(value: str) -> None:
    _save_flag("last_daily_greeting_date", str(value or ""))


# ── Audio devices ────────────────────────────────────────────────────────────
# Stored as device NAMES, not sounddevice indices. Indices shift every time a
# USB device is plugged in or removed, so a saved index silently starts pointing
# at a different microphone. The empty string means "system default", which is
# both the factory setting and what an unresolvable saved device falls back to —
# so unplugging a headset degrades to the built-in speakers instead of crashing.

def _patch_config(**fields) -> None:
    """Read-modify-write one or more keys in api_keys.json.

    Every setter in this file open-coded this. Collapsing it here means a new
    setting is one line, and there is one place where a corrupt config file is
    handled instead of nine."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data.update(fields)
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_input_device() -> str:
    """Microphone device name, or '' for the system default."""
    return (load_api_keys().get("input_device", "") or "").strip()


def save_input_device(name: str) -> None:
    _patch_config(input_device=(name or "").strip())


def get_output_device() -> str:
    """Speaker device name, or '' for the system default."""
    return (load_api_keys().get("output_device", "") or "").strip()


def save_output_device(name: str) -> None:
    _patch_config(output_device=(name or "").strip())


def get_plugin_enabled(plugin_name: str) -> bool:
    """Plugins are enabled by default the moment they're discovered (opt-out model)."""
    return load_api_keys().get("plugins_enabled", {}).get(plugin_name, True)


# ── Per-plugin settings ("tokens" / connection details) ───────────────────────
# Generic store so a plugin can declare its own config fields (PLUGIN_SETTINGS)
# and the settings UI renders + persists them WITHOUT any core edit — keeping the
# drop-in model intact. Values live under plugin_config[<namespace>][<key>].
# A namespace defaults to the plugin name, but a suite of plugins (e.g. the
# several printer plugins) can share ONE namespace.
def get_plugin_config(namespace: str) -> dict:
    """All stored values for a namespace (empty dict if none set yet)."""
    cfg = load_api_keys().get("plugin_config")
    val = cfg.get(namespace) if isinstance(cfg, dict) else None
    return dict(val) if isinstance(val, dict) else {}


def get_plugin_setting(namespace: str, key: str, default=None):
    """A single value from a namespace, or `default` if unset."""
    return get_plugin_config(namespace).get(key, default)


def save_plugin_config(namespace: str, values: dict) -> None:
    """Merge `values` into a namespace's stored config (read-modify-write, like
    every other helper here). Only the provided keys are touched."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    pc = data.get("plugin_config")
    if not isinstance(pc, dict):
        pc = {}
    cur = pc.get(namespace)
    if not isinstance(cur, dict):
        cur = {}
    cur.update(values)
    pc[namespace] = cur
    data["plugin_config"] = pc
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def save_plugin_enabled(plugin_name: str, enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    plugins_cfg = data.get("plugins_enabled")
    if not isinstance(plugins_cfg, dict):
        plugins_cfg = {}
    plugins_cfg[plugin_name] = enabled
    data["plugins_enabled"] = plugins_cfg
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")
