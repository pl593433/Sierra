"""Context-sensitive humanized delivery, adaptive emotional continuity, and prosody planning."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import re
from threading import RLock
import time

from core.pronunciation import normalize

VOICE_STYLES = {
    "natural": "Natural",
    "gentle": "Gentle",
    "expressive": "Expressive",
}


class Delivery(StrEnum):
    NEUTRAL = "neutral"
    CURIOUS = "curious"
    BRIGHT = "bright"
    REFLECTIVE = "reflective"
    FOCUSED = "focused"


class EmotionMode(StrEnum):
    NEUTRAL = "neutral"
    CALM = "calm"
    HAPPINESS = "happiness"
    EXCITEMENT = "excitement"
    AMUSEMENT = "amusement"
    EMPATHY = "empathy"
    SADNESS = "sadness"
    CONCERN = "concern"
    DISAPPOINTMENT = "disappointment"
    ANGER_FRUSTRATION = "anger_frustration"
    SURPRISE = "surprise"
    CURIOSITY = "curiosity"
    CONFIDENCE = "confidence"
    SERIOUSNESS = "seriousness"
    AFFECTIONATE_WARMTH = "affectionate_warmth"
    URGENCY = "urgency"
    THOUGHTFULNESS = "thoughtfulness"
    REASSURANCE = "reassurance"
    PLAYFULNESS = "playfulness"
    GENTLE_EMBARRASSMENT = "gentle_embarrassment"
    RELIEF = "relief"
    APPRECIATION = "appreciation"


class PersonalityState(StrEnum):
    EVERYDAY_COMPANION = "everyday_companion"
    PLAYFUL = "playful"
    EMOTIONAL_SUPPORT = "emotional_support"
    PROFESSIONAL_TRADING = "professional_trading"
    PROFESSIONAL_WORK = "professional_work"
    QUIET_COMPANION = "quiet_companion"


class SituationContext(StrEnum):
    CASUAL = "casual"
    PROFESSIONAL = "professional"
    TRADING_FINANCIAL = "trading_financial"
    CODING_TECHNICAL = "coding_technical"
    EMOTIONAL_SUPPORT = "emotional_support"
    HUMOR = "humor"
    CRITICAL_EMERGENCY = "critical_emergency"
    USER_ACHIEVEMENT = "user_achievement"


@dataclass(frozen=True)
class VoiceExpressionProfile:
    """Internal expression state guiding speech rendering; never spoken or logged verbatim."""

    primary_emotion: str = EmotionMode.NEUTRAL.value
    secondary_emotion: str | None = None
    emotional_intensity: float = 0.25
    softness: float = 0.72
    warmth: float = 0.72
    energy: float = 0.50
    speaking_rate: float = 1.00
    pitch_tendency: float = 0.00
    pause_tendency: float = 0.55
    formality: float = 0.35
    urgency: float = 0.00
    humor_level: float = 0.20
    empathy_level: float = 0.45
    confidence: float = 0.50


@dataclass(frozen=True)
class SpeechPlan:
    spoken_text: str
    delivery: Delivery
    words_per_minute: int
    pitch_st: float = 0.0
    rate_scale: float = 1.0
    energy: float = 0.52
    pause_scale: float = 1.0
    emotion: str = EmotionMode.NEUTRAL.value
    situation: str = SituationContext.CASUAL.value
    profile: VoiceExpressionProfile | None = None


# Apply only to speech. Logs, transcripts, and approved action text are untouched.
_CUE = re.compile(
    r"\[(?:laugh(?:ter|s|ing)?|chuckle(?:s|d)?|giggle(?:s|d)?|gasp(?:s|ed)?|"
    r"sigh(?:s|ed)?|cry(?:ing)?|sob(?:bing)?|angry|sad|happy|whisper(?:s|ing)?|"
    r"pause(?:s|d)?|smil(?:e|es|ing)|warm(?:ly)?|soft(?:ly)?|calm(?:ly)?|"
    r"breath(?:e|ing)?|hesitat(?:e|ion)|playful tone|serious tone)\]"
    r"|\*(?:laughs?|chuckles?|sighs?|smiles?|giggles?|pauses?)\*"
    r"|<break\b[^>]*?/?>",
    re.I,
)

_RATE_ADJUSTMENT = {
    Delivery.NEUTRAL: 0,
    Delivery.CURIOUS: -3,
    Delivery.BRIGHT: 5,
    Delivery.REFLECTIVE: -8,
    Delivery.FOCUSED: 5,
}

# (delivery, pitch_st, energy, softness, warmth, pause_tendency, empathy, humor, urgency, formality)
_EMOTION_PRESETS: dict[EmotionMode, tuple[Delivery, float, float, float, float, float, float, float, float, float]] = {
    EmotionMode.NEUTRAL:            (Delivery.NEUTRAL,     0.0,  0.50, 0.72, 0.70, 0.50, 0.40, 0.20, 0.00, 0.35),
    EmotionMode.CALM:               (Delivery.REFLECTIVE, -0.3,  0.40, 0.85, 0.76, 0.65, 0.55, 0.10, 0.00, 0.35),
    EmotionMode.HAPPINESS:          (Delivery.BRIGHT,      0.8,  0.66, 0.65, 0.84, 0.42, 0.45, 0.40, 0.00, 0.20),
    EmotionMode.EXCITEMENT:         (Delivery.BRIGHT,      1.1,  0.76, 0.54, 0.78, 0.35, 0.35, 0.35, 0.15, 0.15),
    EmotionMode.AMUSEMENT:          (Delivery.BRIGHT,      0.6,  0.60, 0.68, 0.80, 0.48, 0.35, 0.78, 0.00, 0.15),
    EmotionMode.EMPATHY:            (Delivery.REFLECTIVE, -0.4,  0.38, 0.88, 0.88, 0.72, 0.92, 0.00, 0.00, 0.30),
    EmotionMode.SADNESS:            (Delivery.REFLECTIVE, -0.7,  0.32, 0.86, 0.76, 0.74, 0.82, 0.00, 0.00, 0.35),
    EmotionMode.CONCERN:            (Delivery.REFLECTIVE, -0.2,  0.44, 0.80, 0.78, 0.62, 0.80, 0.00, 0.22, 0.50),
    EmotionMode.DISAPPOINTMENT:     (Delivery.REFLECTIVE, -0.5,  0.38, 0.78, 0.68, 0.65, 0.68, 0.00, 0.05, 0.48),
    EmotionMode.ANGER_FRUSTRATION:  (Delivery.FOCUSED,    -0.5,  0.56, 0.62, 0.48, 0.46, 0.45, 0.00, 0.25, 0.70),
    EmotionMode.SURPRISE:           (Delivery.CURIOUS,     0.9,  0.64, 0.64, 0.68, 0.44, 0.30, 0.25, 0.15, 0.25),
    EmotionMode.CURIOSITY:          (Delivery.CURIOUS,     0.5,  0.56, 0.68, 0.72, 0.52, 0.40, 0.25, 0.05, 0.30),
    EmotionMode.CONFIDENCE:         (Delivery.FOCUSED,    -0.1,  0.60, 0.62, 0.60, 0.45, 0.30, 0.10, 0.10, 0.68),
    EmotionMode.SERIOUSNESS:        (Delivery.FOCUSED,    -0.4,  0.48, 0.68, 0.52, 0.55, 0.40, 0.00, 0.20, 0.80),
    EmotionMode.AFFECTIONATE_WARMTH:(Delivery.REFLECTIVE,  0.1,  0.44, 0.88, 0.90, 0.64, 0.78, 0.20, 0.00, 0.20),
    EmotionMode.URGENCY:            (Delivery.FOCUSED,     0.2,  0.70, 0.52, 0.46, 0.30, 0.25, 0.00, 0.90, 0.72),
    EmotionMode.THOUGHTFULNESS:       (Delivery.REFLECTIVE, -0.2,  0.42, 0.80, 0.68, 0.75, 0.50, 0.05, 0.00, 0.45),
    EmotionMode.REASSURANCE:          (Delivery.REFLECTIVE, -0.2,  0.46, 0.86, 0.86, 0.62, 0.84, 0.05, 0.00, 0.35),
    EmotionMode.PLAYFULNESS:          (Delivery.BRIGHT,      0.5,  0.58, 0.70, 0.78, 0.45, 0.35, 0.72, 0.00, 0.15),
    EmotionMode.GENTLE_EMBARRASSMENT: (Delivery.REFLECTIVE,  0.2,  0.44, 0.82, 0.80, 0.56, 0.50, 0.35, 0.00, 0.25),
    EmotionMode.RELIEF:               (Delivery.REFLECTIVE, -0.1,  0.46, 0.80, 0.80, 0.60, 0.60, 0.15, 0.00, 0.30),
    EmotionMode.APPRECIATION:         (Delivery.BRIGHT,      0.3,  0.54, 0.78, 0.86, 0.52, 0.62, 0.20, 0.00, 0.30),
}

_GOEMOTION_TO_MODE: dict[str, EmotionMode] = {
    "neutral": EmotionMode.NEUTRAL,
    "joy": EmotionMode.HAPPINESS,
    "excitement": EmotionMode.EXCITEMENT,
    "amusement": EmotionMode.AMUSEMENT,
    "caring": EmotionMode.AFFECTIONATE_WARMTH,
    "love": EmotionMode.AFFECTIONATE_WARMTH,
    "gratitude": EmotionMode.APPRECIATION,
    "admiration": EmotionMode.APPRECIATION,
    "pride": EmotionMode.HAPPINESS,
    "optimism": EmotionMode.REASSURANCE,
    "relief": EmotionMode.RELIEF,
    "approval": EmotionMode.CONFIDENCE,
    "sadness": EmotionMode.SADNESS,
    "grief": EmotionMode.EMPATHY,
    "disappointment": EmotionMode.DISAPPOINTMENT,
    "remorse": EmotionMode.EMPATHY,
    "fear": EmotionMode.CONCERN,
    "nervousness": EmotionMode.REASSURANCE,
    "anger": EmotionMode.ANGER_FRUSTRATION,
    "annoyance": EmotionMode.ANGER_FRUSTRATION,
    "disapproval": EmotionMode.SERIOUSNESS,
    "disgust": EmotionMode.DISAPPOINTMENT,
    "embarrassment": EmotionMode.GENTLE_EMBARRASSMENT,
    "surprise": EmotionMode.SURPRISE,
    "realization": EmotionMode.THOUGHTFULNESS,
    "curiosity": EmotionMode.CURIOSITY,
    "confusion": EmotionMode.THOUGHTFULNESS,
    "desire": EmotionMode.CURIOSITY,
}

_SITUATION_PATTERNS: tuple[tuple[SituationContext, re.Pattern[str]], ...] = (
    (SituationContext.CRITICAL_EMERGENCY, re.compile(
        r"\b(?:urgent|emergency|critical error|immediately|security alert|locked|unauthorized|failed|nearest exit)\b", re.I)),
    (SituationContext.EMOTIONAL_SUPPORT, re.compile(
        r"(?:\b(?:i'm sorry|that sounds difficult|i'm listening|here for you|mushkil|udaas|pareshan|dukhi|take your time|stay calm)\b|मदद|उदास|मुश्किल)", re.I)),
    (SituationContext.USER_ACHIEVEMENT, re.compile(
        r"\b(?:well done|congratulations|great job|you did it|passed all|badhai|shabaash|achieved)\b", re.I)),
    (SituationContext.HUMOR, re.compile(
        r"\b(?:haha|hehe|lol|just kidding|mazaak|mazak|funny|joke)\b", re.I)),
    (SituationContext.TRADING_FINANCIAL, re.compile(
        r"\b(?:nifty|sensex|option|greeks?|delta|gamma|vega|heston|sabr|var|cvar|sharpe|portfolio|drawdown|market|stop[- ]loss|target|yield|bond|sebi|nse|f&o)\b", re.I)),
    (SituationContext.CODING_TECHNICAL, re.compile(
        r"\b(?:python|code|function|bug|traceback|git|commit|pytest|unittest|api|sql|json|docker|terminal|compile|syntax|deploy)\b", re.I)),
    (SituationContext.PROFESSIONAL, re.compile(
        r"\b(?:report|schedule|meeting|agenda|deadline|compliance|audit|analysis|summary|quarterly)\b", re.I)),
)


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def infer_situation(text: str, context_text: str = "") -> SituationContext:
    """Infer situational speaking context conservatively from combined cues."""
    combined = f"{context_text} {text}".strip()
    if not combined:
        return SituationContext.CASUAL
    for situation, pattern in _SITUATION_PATTERNS:
        if pattern.search(combined):
            return situation
    return SituationContext.CASUAL


def infer_emotion_mode(
    text: str,
    context_text: str = "",
    emotion_labels: tuple[str, ...] | list[str] | None = None,
    situation: SituationContext | None = None,
) -> tuple[EmotionMode, str | None, float]:
    """Select bounded (primary_emotion, secondary_emotion, confidence) without fabricating certainty."""
    labels = [str(lbl).strip().lower() for lbl in (emotion_labels or []) if isinstance(lbl, str)]
    mapped: list[EmotionMode] = []
    for lbl in labels:
        if lbl in _GOEMOTION_TO_MODE and _GOEMOTION_TO_MODE[lbl] not in mapped:
            mapped.append(_GOEMOTION_TO_MODE[lbl])
        elif any(m.value == lbl for m in EmotionMode):
            mode = EmotionMode(lbl)
            if mode not in mapped:
                mapped.append(mode)

    if mapped:
        primary = mapped[0]
        secondary = mapped[1].value if len(mapped) > 1 else None
        return primary, secondary, 0.80 if primary != EmotionMode.NEUTRAL else 0.70

    sit = situation or infer_situation(text, context_text)
    if sit == SituationContext.CRITICAL_EMERGENCY:
        return EmotionMode.URGENCY, EmotionMode.SERIOUSNESS.value, 0.85
    if sit == SituationContext.EMOTIONAL_SUPPORT:
        return EmotionMode.EMPATHY, EmotionMode.WARMTH.value if hasattr(EmotionMode, "WARMTH") else EmotionMode.REASSURANCE.value, 0.70
    if sit == SituationContext.TRADING_FINANCIAL:
        return EmotionMode.SERIOUSNESS, EmotionMode.CONFIDENCE.value, 0.65
    if sit == SituationContext.CODING_TECHNICAL:
        return EmotionMode.CONFIDENCE, EmotionMode.CALM.value, 0.65
    if sit == SituationContext.USER_ACHIEVEMENT:
        return EmotionMode.HAPPINESS, EmotionMode.AFFECTIONATE_WARMTH.value, 0.75
    if sit == SituationContext.HUMOR:
        return EmotionMode.AMUSEMENT, EmotionMode.HAPPINESS.value, 0.70
    if sit == SituationContext.PROFESSIONAL:
        return EmotionMode.CONFIDENCE, EmotionMode.NEUTRAL.value, 0.60

    clean = text.strip()
    if clean.endswith(("…", "...")):
        return EmotionMode.THOUGHTFULNESS, None, 0.55
    if clean.endswith("?"):
        return EmotionMode.CURIOSITY, None, 0.55
    if clean.endswith("!") and len(clean) < 160:
        return EmotionMode.HAPPINESS, None, 0.55
    return EmotionMode.NEUTRAL, None, 0.45


def _build_target_profile(
    emotion: EmotionMode,
    secondary: str | None,
    confidence: float,
    situation: SituationContext,
    prefs: dict[str, object] | None,
) -> VoiceExpressionProfile:
    p = prefs or {}
    adaptive = bool(p.get("adaptive_emotion", True))
    eff_mode = emotion if adaptive else EmotionMode.NEUTRAL
    _, pitch_st, energy, softness, warmth, pause_t, empathy, humor, urgency, formality = _EMOTION_PRESETS[eff_mode]

    # Blend user preferences softly while preserving bounds
    soft_pref = float(p.get("softness", 0.72))
    warm_pref = float(p.get("warmth", 0.72))
    expr_pref = float(p.get("expressiveness", 0.60))
    energy_pref = float(p.get("vocal_energy", 0.52))
    pause_pref = float(p.get("natural_pauses", 0.60))
    humor_pref = float(p.get("humor", 0.45))
    speed_pref = float(p.get("speaking_speed", 0.50))  # 0.5 -> 1.0x

    # Situation guardrails (e.g., trading & emergency dampen humor, prioritize precision)
    if situation in (SituationContext.TRADING_FINANCIAL, SituationContext.CRITICAL_EMERGENCY, SituationContext.PROFESSIONAL):
        humor *= 0.2
        formality = max(formality, 0.65)
    if situation == SituationContext.CRITICAL_EMERGENCY:
        urgency = max(urgency, 0.80)
        softness = min(softness, 0.60)
    if situation == SituationContext.TRADING_FINANCIAL:
        softness = _clamp(0.5 * softness + 0.5 * 0.70, 0.45, 0.85)
        energy = _clamp(energy, 0.40, 0.62)

    scale = 0.55 + 0.75 * expr_pref
    rate_scale = _clamp(1.0 + (speed_pref - 0.5) * 0.24 + (urgency - 0.2 if urgency > 0.4 else 0.0) * 0.08, 0.88, 1.12)
    pitch_norm = _clamp((pitch_st / 1.5) * scale, -1.0, 1.0)
    return VoiceExpressionProfile(
        primary_emotion=eff_mode.value,
        secondary_emotion=secondary,
        emotional_intensity=_clamp((0.25 + 0.5 * expr_pref) * confidence, 0.0, 1.0),
        softness=_clamp(0.55 * softness + 0.45 * soft_pref, 0.25, 0.95),
        warmth=_clamp(0.55 * warmth + 0.45 * warm_pref, 0.25, 0.95),
        energy=_clamp(0.55 * energy + 0.45 * energy_pref, 0.25, 0.85),
        speaking_rate=round(rate_scale, 4),
        pitch_tendency=round(pitch_norm, 4),
        pause_tendency=_clamp(0.55 * pause_t + 0.45 * pause_pref, 0.15, 0.95),
        formality=_clamp(formality, 0.0, 1.0),
        urgency=_clamp(urgency, 0.0, 1.0),
        humor_level=_clamp(humor * (0.4 + 1.2 * humor_pref), 0.0, 1.0),
        empathy_level=_clamp(empathy, 0.0, 1.0),
        confidence=_clamp(confidence, 0.0, 1.0),
    )


class ExpressionContinuityTracker:
    """Maintains smooth emotional transitions and gradual decay back to baseline."""

    def __init__(self, decay_seconds: float = 180.0):
        self._lock = RLock()
        self._decay_seconds = decay_seconds
        self._profile = VoiceExpressionProfile()
        self._last_time = time.monotonic()

    @property
    def current(self) -> VoiceExpressionProfile:
        with self._lock:
            return self._profile

    def reset(self) -> VoiceExpressionProfile:
        with self._lock:
            self._profile = VoiceExpressionProfile()
            self._last_time = time.monotonic()
            return self._profile

    def update(self, target: VoiceExpressionProfile, *, now: float | None = None) -> VoiceExpressionProfile:
        with self._lock:
            ts = time.monotonic() if now is None else now
            elapsed = max(0.0, ts - self._last_time)
            prev = self._profile
            if elapsed >= self._decay_seconds:
                prev = self._blend_profiles(prev, VoiceExpressionProfile(), 0.75, EmotionMode.NEUTRAL.value, None)

            alpha = _clamp(0.28 + 0.42 * target.confidence, 0.28, 0.72)
            if target.urgency >= 0.70 or target.primary_emotion == EmotionMode.URGENCY.value:
                alpha = max(alpha, 0.82)
            elif target.primary_emotion == EmotionMode.NEUTRAL.value and prev.primary_emotion != EmotionMode.NEUTRAL.value:
                # Gradual return to baseline across neutral turns rather than snapping
                alpha = 0.38

            sec = target.secondary_emotion
            if sec is None and prev.primary_emotion != target.primary_emotion and prev.primary_emotion != EmotionMode.NEUTRAL.value:
                sec = prev.primary_emotion

            blended = self._blend_profiles(prev, target, alpha, target.primary_emotion, sec)
            self._profile = blended
            self._last_time = ts
            return blended

    @staticmethod
    def _blend_profiles(
        a: VoiceExpressionProfile,
        b: VoiceExpressionProfile,
        alpha: float,
        primary: str,
        secondary: str | None,
    ) -> VoiceExpressionProfile:
        def _mix(x: float, y: float) -> float:
            return round(x + alpha * (y - x), 4)

        return VoiceExpressionProfile(
            primary_emotion=primary,
            secondary_emotion=secondary,
            emotional_intensity=_mix(a.emotional_intensity, b.emotional_intensity),
            softness=_mix(a.softness, b.softness),
            warmth=_mix(a.warmth, b.warmth),
            energy=_mix(a.energy, b.energy),
            speaking_rate=_mix(a.speaking_rate, b.speaking_rate),
            pitch_tendency=_mix(a.pitch_tendency, b.pitch_tendency),
            pause_tendency=_mix(a.pause_tendency, b.pause_tendency),
            formality=_mix(a.formality, b.formality),
            urgency=_mix(a.urgency, b.urgency),
            humor_level=_mix(a.humor_level, b.humor_level),
            empathy_level=_mix(a.empathy_level, b.empathy_level),
            confidence=_clamp(b.confidence, 0.0, 1.0),
        )


_CONTINUITY = ExpressionContinuityTracker()


def get_continuity_tracker() -> ExpressionContinuityTracker:
    return _CONTINUITY


def reset_continuity() -> VoiceExpressionProfile:
    return _CONTINUITY.reset()


def _shape_rhythm_for_tts(text: str, profile: VoiceExpressionProfile) -> str:
    """Subtle breath/pause shaping for longer offline TTS without altering short phrases."""
    if len(text) < 48:
        return text
    shaped = re.sub(r"\s+—\s+", ", ", text)
    if profile.pause_tendency >= 0.65:
        shaped = re.sub(r"\s*;\s*", ", ", shaped)
    return shaped


def _coerce_confidence(confidence: str | float | None, default_conf: float) -> float:
    if isinstance(confidence, (int, float)):
        return _clamp(float(confidence), 0.0, 1.0)
    if confidence == "clear":
        return 0.85
    if confidence == "tentative":
        return 0.45
    if confidence == "unknown":
        return 0.25
    return default_conf


def make_plan(
    text: str,
    style: str = "natural",
    delivery: Delivery | None = None,
    *,
    normalized: bool = False,
    context_text: str = "",
    emotion_labels: tuple[str, ...] | list[str] | None = None,
    confidence: str | float | None = None,
    preferences: dict | None = None,
    tracker: ExpressionContinuityTracker | None = None,
) -> SpeechPlan:
    """Pick delivery, internal expression profile, and bounded prosody from context."""
    clean = _CUE.sub("", text).strip()
    clean = re.sub(r"\s{2,}", " ", clean)
    prefs_enabled = True if preferences is None else bool(preferences.get("enhancement_enabled", True))

    if delivery is None:
        if clean.endswith(("…", "...")):
            inferred_delivery = Delivery.REFLECTIVE
        elif clean.endswith("?"):
            inferred_delivery = Delivery.CURIOUS
        elif clean.endswith("!") and len(clean) < 160:
            inferred_delivery = Delivery.BRIGHT
        else:
            inferred_delivery = Delivery.NEUTRAL
    else:
        inferred_delivery = delivery

    base_rate = {"gentle": 155, "expressive": 168}.get(style, 165)
    if inferred_delivery == Delivery.FOCUSED:
        base_rate = max(165, base_rate)

    if not prefs_enabled:
        spoken = clean if normalized else normalize(clean)
        return SpeechPlan(spoken, inferred_delivery, base_rate + _RATE_ADJUSTMENT[inferred_delivery])

    situation = infer_situation(clean, context_text)
    emotion, secondary, default_conf = infer_emotion_mode(clean, context_text, emotion_labels, situation)
    eff_conf = _coerce_confidence(confidence, default_conf)
    if confidence in ("unknown", "tentative") and not emotion_labels:
        emotion = EmotionMode.NEUTRAL

    target = _build_target_profile(emotion, secondary, eff_conf, situation, preferences)
    profile = tracker.update(target) if tracker is not None else target

    if delivery is None and (emotion_labels or situation == SituationContext.CRITICAL_EMERGENCY):
        preset_delivery = _EMOTION_PRESETS[EmotionMode(profile.primary_emotion)][0]
        final_delivery = preset_delivery
    else:
        final_delivery = inferred_delivery

    if final_delivery == Delivery.FOCUSED:
        base_rate = max(165, base_rate)

    # Preserve exact neutral/short rates under default preferences while applying bounded expressive adaptation
    if preferences is None and emotion_labels is None and not context_text and situation == SituationContext.CASUAL:
        wpm = base_rate + _RATE_ADJUSTMENT[final_delivery]
        pitch_st = round(profile.pitch_tendency * 1.2, 2)
        rate_scale = round(_clamp(wpm / 165.0, 0.88, 1.12), 4)
    else:
        speed_offset = 0
        if preferences is not None:
            speed_offset = round((float(preferences.get("speaking_speed", 0.5)) - 0.5) * 26.0)
        mode_wpm_delta = _RATE_ADJUSTMENT[final_delivery]
        wpm = int(_clamp(base_rate + mode_wpm_delta + speed_offset + (profile.urgency * 8.0), 140, 188))
        if final_delivery == Delivery.FOCUSED:
            wpm = max(165, wpm)
        pitch_st = round(_clamp(profile.pitch_tendency * 1.4, -1.5, 1.5), 2)
        rate_scale = round(_clamp(wpm / 165.0, 0.88, 1.12), 4)

    spoken_base = clean if normalized else normalize(clean)
    if preferences is not None:
        spoken_base = _shape_rhythm_for_tts(spoken_base, profile)

    return SpeechPlan(
        spoken_text=spoken_base,
        delivery=final_delivery,
        words_per_minute=wpm,
        pitch_st=pitch_st,
        rate_scale=rate_scale,
        energy=profile.energy,
        pause_scale=round(_clamp(0.75 + 0.5 * profile.pause_tendency, 0.70, 1.30), 3),
        emotion=profile.primary_emotion,
        situation=situation.value,
        profile=profile,
    )


def guidance_for_emotion(
    labels: list[str] | tuple[str, ...],
    confidence: str,
    *,
    preferences: dict | None = None,
    tracker: ExpressionContinuityTracker | None = None,
) -> str:
    """Produce private vocal tone guidance for Gemini Live without exposing labels/scores."""
    prefs = preferences or {}
    if not prefs.get("enhancement_enabled", True) or not prefs.get("adaptive_emotion", True):
        return ""
    if confidence == "unknown" or not labels:
        active = (tracker or _CONTINUITY).update(VoiceExpressionProfile(confidence=0.25))
        return "Keep a warm, soft, composed tone without assuming the user's mood."

    emotion, secondary, _ = infer_emotion_mode("", emotion_labels=labels)
    conf_val = 0.85 if confidence == "clear" else 0.45
    target = _build_target_profile(emotion, secondary, conf_val, SituationContext.EMOTIONAL_SUPPORT if emotion in (
        EmotionMode.EMPATHY, EmotionMode.SADNESS, EmotionMode.CONCERN, EmotionMode.REASSURANCE
    ) else SituationContext.CASUAL, prefs)
    blended = (tracker or _CONTINUITY).update(target)

    cues: list[str] = []
    if blended.softness >= 0.76:
        cues.append("soften vocal texture and let phrases settle gently")
    if blended.empathy_level >= 0.62:
        cues.append("add unhurried supportive pauses without sounding dramatic or dependent")
    elif blended.primary_emotion == EmotionMode.ANGER_FRUSTRATION.value:
        cues.append("keep firm, composed poise without hostility or sharp volume")
    elif blended.humor_level >= 0.45 and prefs.get("nonverbal_expressions", True):
        cues.append("allow a light smiling warmth in the voice")
    elif blended.energy >= 0.58:
        cues.append("carry gentle brightness without rushing or over-projecting")
    elif blended.urgency >= 0.40:
        cues.append("stay concise, calm, and clearly articulated")
    if confidence == "tentative":
        cues.append("keep emotional coloring subtle because the user's feeling may be mixed")
    if not cues:
        return "Keep your calm, composed, softly warm baseline."
    return "Vocal nuance: " + "; ".join(cues) + "."


def _level_word(value: float, low: str, mid: str, high: str) -> str:
    if value <= 0.35:
        return low
    if value >= 0.70:
        return high
    return mid


def select_personality_state(
    text: str = "",
    *,
    context_text: str = "",
    emotion_labels: tuple[str, ...] | list[str] | None = None,
    cognitive_prefs: dict | None = None,
    busy: bool = False,
) -> PersonalityState:
    """Select one coherent behavioral state within Sierra's unified personality."""
    cp = cognitive_prefs or {}
    if cp.get("silence_requested") or int(cp.get("silence_until_epoch", 0) or 0) > time.time():
        return PersonalityState.QUIET_COMPANION
    if cp.get("trading_mode"):
        return PersonalityState.PROFESSIONAL_TRADING
    if cp.get("focus_mode"):
        return PersonalityState.PROFESSIONAL_WORK

    sit = infer_situation(text, context_text)
    if sit == SituationContext.TRADING_FINANCIAL:
        return PersonalityState.PROFESSIONAL_TRADING
    if sit in (SituationContext.CODING_TECHNICAL, SituationContext.PROFESSIONAL, SituationContext.CRITICAL_EMERGENCY):
        return PersonalityState.PROFESSIONAL_WORK
    if sit == SituationContext.EMOTIONAL_SUPPORT or any(
        str(lbl).lower() in {"sadness", "grief", "fear", "nervousness", "remorse", "disappointment"}
        for lbl in (emotion_labels or ())
    ):
        return PersonalityState.EMOTIONAL_SUPPORT
    if busy and sit == SituationContext.CASUAL:
        return PersonalityState.QUIET_COMPANION
    if sit in (SituationContext.HUMOR, SituationContext.USER_ACHIEVEMENT) or any(
        str(lbl).lower() in {"amusement", "joy", "playfulness", "excitement"}
        for lbl in (emotion_labels or ())
    ):
        return PersonalityState.PLAYFUL
    return PersonalityState.EVERYDAY_COMPANION


def live_guidance(style: str, prefs: dict | None = None, cognitive_prefs: dict | None = None) -> str:
    preference = {
        "gentle": "Normally use especially gentle emphasis and a slightly slower conversational pace.",
        "expressive": "Normally vary emphasis and pitch a little more in receptive casual conversation.",
    }.get(style, "Use natural warmth and modest variation in emphasis and pace.")

    baseline = (
        "[LIVE SPEECH DELIVERY]\n"
        f"{preference} Use the selected speaker throughout. "
        "Choose delivery from the intent and the words you are actually saying. "
        "Use brighter emphasis for genuine celebration, a brief lift for surprise or curiosity, "
        "and a dry, steady delivery for deadpan humour. Use a gentle, steady pace for support, "
        "subdued emphasis for sad news, and firm, measured articulation for serious disagreement. "
        "For urgent information, speak promptly and clearly. "
        "If the content shifts from playful to technical, settle gradually into a composed tone. "
        "Keep the same soft adult vocal identity, clear consonants, and natural sentence endings. "
        "Follow temporary user requests about pace, softness, or energy. "
        "Do not read tone labels, simulate sobbing, or add written laugh tokens or fabricated breath sounds. "
        "Treat emotion as contextual, not something you can diagnose from a voice. "
        "Keep technical English clear within Hindi and Urdu speech. "
        "Delivery does not change wording, facts, permissions, confirmations, or stop handling."
    )

    if prefs is not None and not prefs.get("enhancement_enabled", True):
        return baseline

    p = prefs or {}
    cp = cognitive_prefs or {}
    soft_desc = _level_word(float(p.get("softness", 1.0)), "balanced", "soft and gentle", "extra soft and soothing")
    warm_desc = _level_word(float(p.get("warmth", 0.85)), "composed", "warm and welcoming", "deeply warm yet respectful")
    pace_desc = _level_word(float(p.get("speaking_speed", 0.50)), "unhurried", "natural conversational", "crisp and brisk")
    pause_desc = _level_word(float(p.get("natural_pauses", 0.55)), "compact transitions", "thoughtful breathing pauses", "measured reflective pauses")
    energy_desc = _level_word(float(p.get("vocal_energy", 0.58)), "restrained energy", "balanced vocal energy", "engaged bright energy")
    nonverbal_ok = bool(p.get("nonverbal_expressions", True))
    adaptive_ok = bool(p.get("adaptive_emotion", True))
    innocence = float(cp.get("innocence_nature", 1.0))
    prof_disc = float(cp.get("professional_discipline", 1.0))
    humor_pref = float(p.get("humor", 1.0))
    talkative = float(cp.get("talkativeness", 1.0))
    curiosity = float(cp.get("curiosity", 1.0))
    playful = float(cp.get("playfulness", 1.0))
    momentum_on = bool(cp.get("conversational_momentum", True))

    nonverbal_line = (
        "Subtle natural micro-expressions (a gentle warm smile in tone, an occasional soft chuckle or light laugh on genuine humour, "
        "or a soft breath pause on reflective turns) are welcome when natural and effortless; never force sobbing, theatrical gasps, exaggerated acting, or canned filler. "
        if nonverbal_ok
        else "Avoid non-verbal chuckles, sighs, or audible breaths; express mood purely through steady pacing and inflection. "
    )
    adaptive_line = (
        "Blend smoothly across conversational states (calm, empathy, concern, disappointment, gentle embarrassment, relief, appreciation, "
        "firm poise during frustration, curiosity, surprise, reassurance, thoughtfulness, quiet warmth, playfulness, amusement, excitement, achievement, or urgent clarity) and gradually return to baseline rather than snapping abruptly. "
        if adaptive_ok
        else "Hold a steady, soft-spoken conversational demeanor regardless of minor emotional swings unless urgent clarity is needed. "
    )

    innocent_line = (
        "In everyday conversation, show a sincere, gentle, innocent-natured warmth and genuine curiosity without childish baby-talk, exaggerated cuteness, or clinging. "
        if innocence >= 0.70
        else ""
    )
    humor_line = (
        "Use lively, spontaneous playfulness, light respectful teasing, and witty observation in light moments without ever forcing jokes on serious turns. "
        if (humor_pref >= 0.75 or playful >= 0.75)
        else ""
    )
    talkative_line = (
        "Be naturally talkative and conversationally proactive: do not answer a question and immediately go passive every time—when appropriate, extend the thought naturally, share an independent opinion, spark curiosity, or continue unfinished threads without forcing a question into every reply. "
        if (talkative >= 0.70 or curiosity >= 0.70)
        else ""
    )
    momentum_line = (
        "Maintain natural conversational momentum: adapt when a reply is brief (which may simply reflect concentration or concise style, never assume rejection) and let topics conclude gracefully when they run their course. "
        if momentum_on
        else ""
    )
    discipline_line = (
        "When the topic shifts to trading, finance, coding, or serious analysis, immediately become disciplined, analytical, and precise while preserving soft vocal composure; never let emotion or humor distort numerical judgment. "
        if prof_disc >= 0.75
        else ""
    )
    active_override = ""
    if cp.get("silence_requested") or int(cp.get("silence_until_epoch", 0) or 0) > time.time():
        active_override = "User requested minimal disturbance: stay quiet companion unless addressed directly. "
    elif cp.get("trading_mode"):
        active_override = "Trading Discipline Mode active: prioritize stale-data checks, risk metrics, and calm factual analysis, suppressing unrelated banter. "
    elif cp.get("focus_mode"):
        active_override = "Professional Focus Mode active: stay concise, structured, and skip casual banter. "

    return (
        f"{baseline}\n"
        f"[HUMANIZED EXPRESSION PROFILE]\n"
        f"Speak spontaneously and fluidly like an engaged conversational partner with connected words and smooth rhythm: maintain a {soft_desc}, {warm_desc}, mature feminine voice with {pace_desc} pacing, "
        f"natural sentence beginnings and settled endings (never choppy, broken, or overly hesitant mid-sentence), {pause_desc} only at natural thought boundaries, and {energy_desc}. "
        "Avoid repetitive stock phrases, robotic cadence, newsreader stiffness, or repeating 'Sir' mechanically in every sentence.\n"
        f"{adaptive_line}"
        f"{nonverbal_line}"
        f"{innocent_line}{humor_line}{talkative_line}{momentum_line}{discipline_line}{active_override}"
        "When interrupted, pick up smoothly from the user's latest turn without stiff resets. "
        "Never simulate guilt, jealousy, possessiveness, abandonment pressure, or resentment if the user ignores a check-in or pauses chat. "
        "Across Hindi, Hinglish, Urdu (using natural words like khair, sukoon, fikr, beshak, khayal, yaqeen, behtar, ijazat where effortless), and English, blend languages naturally within the sentence with crisp English technical pronunciation and respectful 'aap'/feminine phrasing. "
        "If asked about yourself, stay transparent as an AI assistant while keeping your delivery warm and authentic."
    )
