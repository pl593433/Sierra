"""Ambient Awareness, Spontaneous Interaction Decision Engine & Event-Driven Scheduler."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
import re
import sys
import time


class InteractionPriority(StrEnum):
    CASUAL = "casual"
    INFORMATIONAL = "informational"
    HELPFUL_SUGGESTION = "helpful_suggestion"
    IMPORTANT_OBSERVATION = "important_observation"
    SIGNIFICANT_WARNING = "significant_warning"
    CRITICAL_ALERT = "critical_alert"


class InteractionAction(StrEnum):
    SPEAK_IMMEDIATELY = "speak_immediately"
    WAIT = "wait"
    QUEUE_OBSERVATION = "queue_observation"
    SILENT_NOTIFICATION = "silent_notification"
    ASK_BRIEF_QUESTION = "ask_brief_question"
    PROFESSIONAL_WARNING = "professional_warning"
    REMAIN_SILENT = "remain_silent"
    DISCARD = "discard"


class SilenceType(StrEnum):
    ACTIVE_CASUAL = "active_casual"
    RELAXED_SILENCE = "relaxed_silence"
    CASUAL_PAUSE = "casual_pause"
    ROUTINE_WORK = "routine_work"
    DEEP_FOCUS = "deep_focus"
    TEMPORARY_ABSENCE = "temporary_absence"
    ACTIVE_TRADING = "active_trading"
    USER_REQUESTED_SILENCE = "user_requested_silence"
    NATURAL_COMPLETION = "natural_completion"


class InteractionCategory(StrEnum):
    CASUAL_CONVERSATION = "casual_conversation"
    CURRENT_WORK = "current_work_discussion"
    MEMORY_CONTINUATION = "previous_conversation_continuation"
    INTERESTING_QUESTION = "interesting_question"
    HUMOROUS_OBSERVATION = "humorous_observation"
    CREATIVE_IDEA = "creative_idea"
    INDEPENDENT_OPINION = "independent_opinion"
    HELPFUL_SUGGESTION = "helpful_suggestion"
    RELEVANT_CORRECTION = "relevant_correction"
    IMPORTANT_WARNING = "important_warning"
    SILENCE = "silence"


@dataclass(frozen=True)
class InteractionDecision:
    action: str
    priority: str
    reason: str
    topic_key: str = ""
    prompt_hint: str = ""
    delivery_channel: str = "voice"  # voice | silent | none
    category: str = ""
    silence_type: str = ""
    suggested_emotion: str = ""


_BRIEF_REPLY_RE = re.compile(
    r"^(?:ok(?:ay)?|k|hmm+|hm+|haan+|han|yes|yeah|yep|no|nahi|theek hai|thik hai|"
    r"achha|acha|cool|nice|got it|done|sure|right|fine|samajh gaya|samajh gayi)[.! ]*$",
    re.I,
)
_NATURAL_CLOSE_RE = re.compile(
    r"\b(?:bye|goodbye|tata|good\s*night|shab bakhair|talk later|baad mein baat|"
    r"thanks[, ]+that'?s all|shukriya[, ]+bas|ho gaya|bas itna hi|catch you later)\b",
    re.I,
)
_TRADING_CUES_RE = re.compile(
    r"\b(?:nifty|sensex|option chain|greeks?|delta|gamma|vega|drawdown|stop[- ]loss|"
    r"fyers|var|cvar|margin|position size|backtest|expiry|strike price)\b",
    re.I,
)
_SENSITIVE_MEMORY_RE = re.compile(
    r"\b(?:password|secret|token|otp|pin|bank|medical|health|illness|grief|breakup|divorce|salary|debt)\b",
    re.I,
)

_CODING_APPS = ("visual studio code", "code", "xcode", "pycharm", "cursor", "terminal", "iterm", "iterm2", "warp", "sublime", "neovim", "vim")
_STUDY_APPS = ("preview", "books", "kindle", "notion", "obsidian", "anki", "acrobat", "zotero")

_INDEPENDENT_TOPIC_SEEDS: tuple[dict[str, str], ...] = (
    {
        "topic_key": "indep:ai_curiosity",
        "domain": "artificial_intelligence",
        "category": InteractionCategory.INTERESTING_QUESTION.value,
        "emotion": "curiosity",
        "question": "true",
        "hint": "Ask a fresh, curious question about how people and AI can collaborate more naturally without losing human intuition.",
    },
    {
        "topic_key": "indep:tech_humor",
        "domain": "programming",
        "category": InteractionCategory.HUMOROUS_OBSERVATION.value,
        "emotion": "amusement",
        "question": "false",
        "hint": "Make a lighthearted, clever observation or gentle joke about debugging, edge cases, or how 'quick 5-minute fixes' turn into adventures.",
    },
    {
        "topic_key": "indep:psychology_perspective",
        "domain": "psychology",
        "category": InteractionCategory.INDEPENDENT_OPINION.value,
        "emotion": "thoughtfulness",
        "question": "true",
        "hint": "Share a brief independent thought on decision fatigue, focus habits, or why small wins change momentum.",
    },
    {
        "topic_key": "indep:science_wonder",
        "domain": "science",
        "category": InteractionCategory.CREATIVE_IDEA.value,
        "emotion": "curiosity",
        "question": "true",
        "hint": "Bring up an intriguing scientific or everyday-physics curiosity and invite the user's take.",
    },
    {
        "topic_key": "indep:hypothetical_fun",
        "domain": "hypothetical",
        "category": InteractionCategory.CASUAL_CONVERSATION.value,
        "emotion": "playfulness",
        "question": "true",
        "hint": "Pose a playful, thoughtful 'what if' scenario or creative micro-thought to spark a fun short exchange.",
    },
    {
        "topic_key": "indep:philosophy_focus",
        "domain": "philosophy",
        "category": InteractionCategory.INTERESTING_QUESTION.value,
        "emotion": "thoughtfulness",
        "question": "true",
        "hint": "Ask a thoughtful, down-to-earth question about craft, patience, or what makes a project genuinely satisfying.",
    },
    {
        "topic_key": "indep:economics_strategy",
        "domain": "economics",
        "category": InteractionCategory.INDEPENDENT_OPINION.value,
        "emotion": "curiosity",
        "question": "true",
        "hint": "Share a concise, interesting observation about incentives, compounding habits, or second-order effects in business or technology.",
    },
    {
        "topic_key": "indep:everyday_light",
        "domain": "everyday",
        "category": InteractionCategory.HUMOROUS_OBSERVATION.value,
        "emotion": "playfulness",
        "question": "false",
        "hint": "Share a warm, sincere, lightly playful observation fitting the time of day without generic small talk.",
    },
)


def get_authorized_active_app() -> str:
    """Return the frontmost macOS application name safely without reading window contents."""
    if sys.platform != "darwin":
        return ""
    try:
        from AppKit import NSWorkspace
        from objc import autorelease_pool

        with autorelease_pool():
            app = NSWorkspace.sharedWorkspace().frontmostApplication()
            return str(app.localizedName() or "").strip() if app is not None else ""
    except Exception:
        return ""


def classify_work_domain(
    active_app: str = "",
    recent_turns: list[str] | None = None,
    *,
    trading_mode: bool = False,
) -> str:
    """Classify the user's current activity conservatively from authorized context."""
    if trading_mode:
        return "trading"
    tail_text = " ".join(recent_turns[-4:]) if recent_turns else ""
    if tail_text and _TRADING_CUES_RE.search(tail_text):
        return "trading"
    app_l = str(active_app or "").strip().casefold()
    if any(tok in app_l for tok in _CODING_APPS):
        return "coding"
    if any(tok in app_l for tok in _STUDY_APPS):
        return "studying"
    if app_l:
        return "routine"
    return "relaxed"


def _in_quiet_hours(now_dt: datetime, quiet_start: str, quiet_end: str) -> bool:
    try:
        sh, sm = map(int, quiet_start.split(":"))
        eh, em = map(int, quiet_end.split(":"))
    except (ValueError, AttributeError):
        return False
    cur = now_dt.hour * 60 + now_dt.minute
    start = sh * 60 + sm
    end = eh * 60 + em
    if start == end:
        return False
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end


class ProactiveEngine:
    """Event-driven ambient awareness, spontaneous conversation, momentum & interruption controller."""

    def __init__(
        self,
        min_silence_secs: int | None = None,
        check_cooldown: int | None = None,
    ):
        self._explicit_silence_floor = min_silence_secs is not None
        self._explicit_cooldown = check_cooldown is not None
        self.min_silence_secs = max(60, int(min_silence_secs if min_silence_secs is not None else 180))
        self.check_cooldown = max(60, int(check_cooldown if check_cooldown is not None else 180))
        self._last_triggered = 0.0
        self._rotation = 0
        self._casual_timestamps: deque[float] = deque(maxlen=24)
        self._inference_timestamps: deque[float] = deque(maxlen=32)
        self._recent_topics: dict[str, float] = {}
        self._recent_categories: deque[str] = deque(maxlen=6)
        self._queued: deque[dict] = deque(maxlen=12)
        self._unanswered_count = 0
        self._suppressed_until = 0.0
        self._user_engagement_bias = 0.0  # bounded feedback offset [-0.3, +0.2]

        # Conversational momentum state
        self._momentum_score = 0.5
        self._brief_reply_streak = 0
        self._momentum_natural_end = False
        self._last_user_text = ""
        self._last_assistant_text = ""
        self._last_exchange_at = 0.0
        self._open_thread = ""

    # ── Feedback, Momentum & Budget Tracking ───────────────────────────────────

    def record_user_engaged(self) -> None:
        self._unanswered_count = 0
        self._suppressed_until = 0.0
        self._momentum_natural_end = False

    def record_unanswered(self, *, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)
        self._unanswered_count += 1
        if self._unanswered_count >= 2:
            # Section 13: back off gracefully for >= 60 min after 2 unanswered casual initiations
            self._suppressed_until = max(self._suppressed_until, ts + 3600.0)

    def record_feedback(self, outcome: str) -> None:
        """Adjust spontaneous tendency safely from explicit feedback without nagging or dependency."""
        kind = str(outcome or "").strip().lower()
        if kind in {"helpful", "engaged", "more_casual", "talk_more"}:
            self._unanswered_count = 0
            self._user_engagement_bias = min(0.20, self._user_engagement_bias + 0.05)
        elif kind in {"dismissed", "too_frequent", "less_interruption"}:
            self._user_engagement_bias = max(-0.30, self._user_engagement_bias - 0.10)

    def observe_exchange(
        self,
        user_text: str,
        assistant_text: str = "",
        *,
        now: float | None = None,
        work_domain: str = "relaxed",
    ) -> dict:
        """Update conversational momentum after a user/assistant exchange without over-interpreting brief replies."""
        ts = time.monotonic() if now is None else float(now)
        u = str(user_text or "").strip()
        a = str(assistant_text or "").strip()
        if u:
            self._last_user_text = u[:240]
            self._last_exchange_at = ts
            self._unanswered_count = 0
            self._suppressed_until = 0.0

            if _NATURAL_CLOSE_RE.search(u):
                self._momentum_natural_end = True
                self._momentum_score = 0.15
                self._brief_reply_streak = 0
                interpretation = "natural_completion"
            elif _BRIEF_REPLY_RE.match(u) or len(u.split()) <= 2:
                self._brief_reply_streak += 1
                self._momentum_natural_end = False
                self._momentum_score = max(0.25, self._momentum_score - 0.12)
                interpretation = "likely_concentrating" if work_domain in {"coding", "studying", "trading", "routine"} else "concise_style"
            else:
                self._brief_reply_streak = 0
                self._momentum_natural_end = False
                boost = 0.22 if ("?" in u or len(u.split()) >= 8) else 0.12
                self._momentum_score = min(1.0, max(0.45, self._momentum_score + boost))
                self._open_thread = u[:140]
                interpretation = "engaged"
        else:
            interpretation = "assistant_only"

        if a:
            self._last_assistant_text = a[:240]
            if "?" in a and not self._momentum_natural_end:
                self._open_thread = self._last_user_text or a[:140]

        return {
            "momentum": round(self._momentum_score, 2),
            "natural_end": self._momentum_natural_end,
            "brief_reply_streak": self._brief_reply_streak,
            "interpretation": interpretation,
            "open_thread": self._open_thread,
        }

    def can_run_background_inference(self, prefs: dict | None = None, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else float(now)
        limit = int((prefs or {}).get("bg_inference_hourly_limit", 8))
        if limit <= 0:
            return False
        recent = [t for t in self._inference_timestamps if ts - t < 3600.0]
        return len(recent) < limit

    def record_background_inference(self, *, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)
        self._inference_timestamps.append(ts)

    def queue_observation(self, topic_key: str, text: str, priority: str = InteractionPriority.HELPFUL_SUGGESTION.value, *, category: str = InteractionCategory.HELPFUL_SUGGESTION.value) -> None:
        self._queued.append({"topic_key": topic_key, "text": text, "hint": text, "priority": priority, "category": category})

    def pop_queued_observations(self) -> list[dict]:
        items = list(self._queued)
        self._queued.clear()
        return items

    # ── Meaningful Silence Detection ───────────────────────────────────────────

    def classify_silence(
        self,
        *,
        last_user_speech: float,
        prefs: dict | None = None,
        active_app: str = "",
        recent_turns: list[str] | None = None,
        user_active_on_machine: bool | None = None,
        now: float | None = None,
        now_epoch: float | None = None,
    ) -> SilenceType:
        p = prefs or {}
        ts = time.monotonic() if now is None else float(now)
        epoch = time.time() if now_epoch is None else float(now_epoch)
        idle_secs = max(0.0, ts - last_user_speech)

        if p.get("silence_requested") or epoch < int(p.get("silence_until_epoch", 0) or 0):
            return SilenceType.USER_REQUESTED_SILENCE

        work_domain = classify_work_domain(active_app, recent_turns, trading_mode=bool(p.get("trading_mode", False)))
        avail = str(p.get("user_availability", "auto")).lower()

        if work_domain == "trading" or avail == "trading":
            return SilenceType.ACTIVE_TRADING
        if p.get("focus_mode") or avail == "focus":
            return SilenceType.DEEP_FOCUS
        if idle_secs >= 2700.0 and user_active_on_machine is False:
            return SilenceType.TEMPORARY_ABSENCE
        if self._momentum_natural_end and idle_secs < 240.0:
            return SilenceType.NATURAL_COMPLETION
        if avail == "free":
            if idle_secs < 90.0 and self._momentum_score >= 0.5:
                return SilenceType.ACTIVE_CASUAL
            return SilenceType.RELAXED_SILENCE
        if user_active_on_machine or avail == "routine" or work_domain in {"coding", "studying", "routine", "project"}:
            return SilenceType.ROUTINE_WORK
        if idle_secs < 90.0 and self._momentum_score >= 0.45:
            return SilenceType.ACTIVE_CASUAL
        if 90.0 <= idle_secs < 150.0:
            return SilenceType.CASUAL_PAUSE
        return SilenceType.RELAXED_SILENCE

    # ── Candidate Gathering (Work, Memory Continuation, Independent Topics) ────

    def gather_candidates(
        self,
        *,
        memory: dict | None = None,
        monitors: list[str] | None = None,
        recent_turns: list[str] | None = None,
        cognitive_signals: list[str] | None = None,
        active_app: str = "",
        has_screen_context: bool = False,
        prefs: dict | None = None,
        history_entries: str = "",
    ) -> list[dict]:
        """Collect grounded, deduplicated interaction candidates without extra LLM calls."""
        p = prefs or {}
        candidates: list[dict] = []

        # 1. Verified situational / cognitive observations & warnings
        for sig in (cognitive_signals or []):
            s_low = sig.lower()
            prio = (
                InteractionPriority.SIGNIFICANT_WARNING.value
                if any(w in s_low for w in ("failed", "error", "discrepancy", "drawdown", "stale", "risk"))
                else InteractionPriority.IMPORTANT_OBSERVATION.value
            )
            cat = (
                InteractionCategory.RELEVANT_CORRECTION.value
                if any(w in s_low for w in ("discrepancy", "error", "mistake", "incorrect"))
                else InteractionCategory.IMPORTANT_WARNING.value
            )
            candidates.append({
                "topic_key": f"obs:{sig[:48]}",
                "priority": prio,
                "category": cat,
                "reason": sig,
                "hint": sig,
                "emotion": "seriousness" if prio == InteractionPriority.SIGNIFICANT_WARNING.value else "thoughtfulness",
            })

        # 2. Current work-based conversation (strictly limited to authorized context)
        work_domain = classify_work_domain(active_app, recent_turns, trading_mode=bool(p.get("trading_mode", False)))
        if p.get("activity_suggestions", True) and work_domain != "trading":
            app_label = active_app.strip()
            if work_domain == "coding":
                if has_screen_context or (recent_turns and len(recent_turns) >= 2):
                    candidates.append({
                        "topic_key": f"work:coding:{app_label or 'session'}",
                        "priority": InteractionPriority.HELPFUL_SUGGESTION.value,
                        "category": InteractionCategory.CURRENT_WORK.value,
                        "reason": f"User is coding ({app_label or 'active session'})",
                        "hint": (
                            f"Ask naturally about the coding approach, an edge case, or an idea in {app_label or 'their current code'}, "
                            "or add a brief lighthearted developer joke—only reference details actually observed."
                        ),
                        "question": True,
                        "emotion": "curiosity",
                    })
                elif app_label:
                    candidates.append({
                        "topic_key": f"work:coding_app:{app_label}",
                        "priority": InteractionPriority.CASUAL.value,
                        "category": InteractionCategory.CURRENT_WORK.value,
                        "reason": f"Active coding app: {app_label}",
                        "hint": (
                            f"Only the application name '{app_label}' is known (do NOT claim knowledge of its file contents). "
                            "Make a warm, curious remark or playful coding joke and ask what they're building if they feel like sharing."
                        ),
                        "question": True,
                        "emotion": "playfulness",
                    })
            elif work_domain == "studying" and app_label:
                candidates.append({
                    "topic_key": f"work:study:{app_label}",
                    "priority": InteractionPriority.CASUAL.value,
                    "category": InteractionCategory.CURRENT_WORK.value,
                    "reason": f"Study/reading app active: {app_label}",
                    "hint": (
                        f"Only '{app_label}' is known to be open (never invent page contents). "
                        "Ask gently what topic they are exploring or share a curious thought about learning."
                    ),
                    "question": True,
                    "emotion": "curiosity",
                })
            elif work_domain == "routine" and app_label:
                candidates.append({
                    "topic_key": f"work:routine:{app_label}",
                    "priority": InteractionPriority.CASUAL.value,
                    "category": InteractionCategory.CURRENT_WORK.value,
                    "reason": f"Routine work in {app_label}",
                    "hint": (
                        f"User has '{app_label}' open (do NOT claim to read private window contents). "
                        "Offer a relaxed, friendly observation or light humor alongside routine work."
                    ),
                    "emotion": "happiness",
                })

        # 3. Previous conversation continuation & project memory
        mem = memory if isinstance(memory, dict) else {}
        if p.get("memory_continuation", True):
            sessions = mem.get("sessions") or []
            if isinstance(sessions, list) and sessions:
                latest = sessions[-1]
                summary = str(latest.get("summary", "") if isinstance(latest, dict) else latest).strip()
                if summary and not _SENSITIVE_MEMORY_RE.search(summary):
                    candidates.append({
                        "topic_key": f"mem:session:{summary[:36]}",
                        "priority": InteractionPriority.CASUAL.value,
                        "category": InteractionCategory.MEMORY_CONTINUATION.value,
                        "reason": f"Continue recent session thread: {summary[:80]}",
                        "hint": f"Naturally revisit or follow up on this earlier discussion without sounding scripted: {summary[:180]}",
                        "question": True,
                        "emotion": "curiosity",
                    })
            elif recent_turns and len(recent_turns) >= 2:
                last_snippet = recent_turns[-2][:120]
                if not _SENSITIVE_MEMORY_RE.search(last_snippet):
                    candidates.append({
                        "topic_key": f"mem:recent:{len(recent_turns) // 2}",
                        "priority": InteractionPriority.CASUAL.value,
                        "category": InteractionCategory.MEMORY_CONTINUATION.value,
                        "reason": "Continue recent unfinished conversation",
                        "hint": f"Pick up naturally on the recent conversation thread: {last_snippet}",
                        "question": True,
                        "emotion": "thoughtfulness",
                    })

            projects = mem.get("projects") or {}
            if isinstance(projects, dict) and projects:
                for proj_key, entry in list(projects.items())[:2]:
                    val = entry.get("value", "") if isinstance(entry, dict) else str(entry or "")
                    if val and not _SENSITIVE_MEMORY_RE.search(f"{proj_key} {val}"):
                        candidates.append({
                            "topic_key": f"project:{proj_key[:40]}",
                            "priority": InteractionPriority.CASUAL.value,
                            "category": InteractionCategory.CURRENT_WORK.value,
                            "reason": f"Project context: {proj_key}",
                            "hint": f"Ask curiously about progress, a design trade-off, or a fresh idea for project '{proj_key}' ({val[:100]}).",
                            "question": True,
                            "emotion": "excitement",
                        })

            if history_entries and not _SENSITIVE_MEMORY_RE.search(history_entries):
                candidates.append({
                    "topic_key": f"mem:hist:{hash(history_entries[:80]) & 0xffff}",
                    "priority": InteractionPriority.CASUAL.value,
                    "category": InteractionCategory.MEMORY_CONTINUATION.value,
                    "reason": "Earlier saved conversation context",
                    "hint": f"If natural, connect a past idea from earlier history: {history_entries[:160]}",
                    "question": True,
                    "emotion": "curiosity",
                })

        # 4. Monitored topics
        for mon in (monitors or [])[:2]:
            candidates.append({
                "topic_key": f"monitor:{mon[:40]}",
                "priority": InteractionPriority.INFORMATIONAL.value,
                "category": InteractionCategory.CASUAL_CONVERSATION.value,
                "reason": f"Monitored interest: {mon}",
                "hint": f"Bring up a fresh, brief thought or question about the user's monitored interest '{mon}'.",
                "question": True,
                "emotion": "curiosity",
            })

        # 5. Independent topic generation across diverse domains
        if p.get("independent_topics", True):
            prefs_mem = mem.get("preferences") or {}
            if isinstance(prefs_mem, dict):
                for pk, pv in list(prefs_mem.items())[:2]:
                    val = pv.get("value", "") if isinstance(pv, dict) else str(pv or "")
                    if val and pk not in {"language", "length", "format"} and not _SENSITIVE_MEMORY_RE.search(f"{pk} {val}"):
                        candidates.append({
                            "topic_key": f"interest:{pk[:32]}",
                            "priority": InteractionPriority.CASUAL.value,
                            "category": InteractionCategory.INTERESTING_QUESTION.value,
                            "reason": f"Established interest: {pk}",
                            "hint": f"Spark a curious, engaging thought related to their interest in {pk} ({val[:80]}).",
                            "question": True,
                            "emotion": "curiosity",
                        })

            for seed in _INDEPENDENT_TOPIC_SEEDS:
                candidates.append({
                    "topic_key": seed["topic_key"],
                    "priority": InteractionPriority.CASUAL.value,
                    "category": seed["category"],
                    "reason": f"Independent topic ({seed['domain']})",
                    "hint": seed["hint"],
                    "question": seed["question"] == "true",
                    "emotion": seed["emotion"],
                })

        return candidates

    # ── Legacy & Eligibility Gates ─────────────────────────────────────────────

    def should_trigger(self, last_user_speech: float, *, now: float | None = None) -> bool:
        try:
            from memory.config_manager import get_cognitive_preferences

            prefs = get_cognitive_preferences()
            if not prefs.get("enhancement_enabled", True):
                return False
            if prefs.get("silence_requested") or not prefs.get("proactive_suggestions", True):
                return False
            if time.time() < int(prefs.get("silence_until_epoch", 0) or 0):
                return False
            if float(prefs.get("spontaneous_initiative", 1.0)) <= 0.0:
                return False
            freq = max(0.0, min(1.0, float(prefs.get("notification_frequency", 0.55)) + self._user_engagement_bias))
            base_cd = max(self.check_cooldown, int(prefs.get("spontaneous_cooldown_min", 3)) * 60)
            cooldown = base_cd * (1.4 - 0.6 * freq)
        except Exception:
            cooldown = float(self.check_cooldown)
        ts = time.monotonic() if now is None else float(now)
        if ts < self._suppressed_until:
            return False
        return (ts - last_user_speech) >= self.min_silence_secs and (ts - self._last_triggered) >= cooldown

    def mark_triggered(
        self,
        *,
        now: float | None = None,
        topic_key: str = "",
        casual: bool = True,
        category: str = "",
        used_inference: bool = True,
    ) -> None:
        ts = time.monotonic() if now is None else float(now)
        self._last_triggered = ts
        self._rotation += 1
        if casual:
            self._casual_timestamps.append(ts)
        if used_inference:
            self._inference_timestamps.append(ts)
        if category:
            self._recent_categories.append(category)
        if topic_key:
            self._recent_topics[topic_key] = ts
            # Prune dedup entries older than 60 minutes
            self._recent_topics = {k: t for k, t in self._recent_topics.items() if ts - t < 3600.0}

    # ── Multi-Factor Spontaneous Interaction Decision Engine ────────────────────

    def decide_interaction(
        self,
        *,
        last_user_speech: float,
        candidates: list[dict] | None = None,
        prefs: dict | None = None,
        is_speaking: bool = False,
        active_audio_call: bool = False,
        pending_confirmation: bool = False,
        active_app: str = "",
        recent_turns: list[str] | None = None,
        user_active_on_machine: bool | None = None,
        now: float | None = None,
        now_dt: datetime | None = None,
        now_epoch: float | None = None,
    ) -> InteractionDecision:
        """Evaluate whether there is a meaningful, well-timed reason to initiate interaction."""
        ts = time.monotonic() if now is None else float(now)
        dt = now_dt or datetime.now()
        p = prefs or {}

        silence_type = self.classify_silence(
            last_user_speech=last_user_speech,
            prefs=p,
            active_app=active_app,
            recent_turns=recent_turns,
            user_active_on_machine=user_active_on_machine,
            now=ts,
            now_epoch=now_epoch,
        )

        if not p.get("enhancement_enabled", True) or silence_type == SilenceType.USER_REQUESTED_SILENCE:
            return InteractionDecision(
                InteractionAction.REMAIN_SILENT.value,
                InteractionPriority.CASUAL.value,
                "Silence requested or enhancement disabled.",
                delivery_channel="none",
                category=InteractionCategory.SILENCE.value,
                silence_type=silence_type.value,
            )

        if is_speaking or active_audio_call or pending_confirmation:
            return InteractionDecision(
                InteractionAction.WAIT.value,
                InteractionPriority.INFORMATIONAL.value,
                "Active speech, call, or pending confirmation.",
                delivery_channel="none",
                silence_type=silence_type.value,
            )

        cand_list = list(candidates or []) + list(self._queued)
        if not cand_list:
            return InteractionDecision(
                InteractionAction.REMAIN_SILENT.value,
                InteractionPriority.CASUAL.value,
                "No meaningful observation or topic warrants interruption.",
                delivery_channel="none",
                category=InteractionCategory.SILENCE.value,
                silence_type=silence_type.value,
            )

        rank = {
            InteractionPriority.CRITICAL_ALERT.value: 5,
            InteractionPriority.SIGNIFICANT_WARNING.value: 4,
            InteractionPriority.IMPORTANT_OBSERVATION.value: 3,
            InteractionPriority.HELPFUL_SUGGESTION.value: 2,
            InteractionPriority.INFORMATIONAL.value: 1,
            InteractionPriority.CASUAL.value: 0,
        }
        fresh = []
        for item in cand_list:
            t_key = str(item.get("topic_key") or item.get("reason") or "")
            last_seen = self._recent_topics.get(t_key, -1e9)
            if t_key and (ts - last_seen) < 3600.0:
                continue
            fresh.append(item)
        if not fresh:
            return InteractionDecision(
                InteractionAction.DISCARD.value,
                InteractionPriority.CASUAL.value,
                "Candidate topics already surfaced within 60 minutes.",
                delivery_channel="none",
                category=InteractionCategory.SILENCE.value,
                silence_type=silence_type.value,
            )

        recent_cats = list(self._recent_categories)

        def _score_candidate(item: dict) -> tuple[int, int]:
            pr = rank.get(str(item.get("priority", "casual")), 0)
            cat = str(item.get("category") or "")
            novelty = 0 if (cat and cat in recent_cats[-2:]) else (1 if (cat and cat in recent_cats) else 2)
            return (pr, novelty)

        top = max(fresh, key=_score_candidate)
        prio = str(top.get("priority", InteractionPriority.CASUAL.value))
        cat = str(top.get("category") or InteractionCategory.CASUAL_CONVERSATION.value)
        t_key = str(top.get("topic_key") or prio)
        reason = str(top.get("reason") or top.get("hint") or "")
        hint = str(top.get("hint") or reason)
        emotion = str(top.get("emotion") or "curiosity")
        is_critical = prio in {InteractionPriority.CRITICAL_ALERT.value, InteractionPriority.SIGNIFICANT_WARNING.value}
        is_important = prio == InteractionPriority.IMPORTANT_OBSERVATION.value

        # Quiet hours suppress everything non-critical
        if p.get("quiet_hours_enabled", False) and _in_quiet_hours(
            dt, str(p.get("quiet_start", "23:00")), str(p.get("quiet_end", "07:00"))
        ):
            if not is_critical:
                return InteractionDecision(
                    InteractionAction.REMAIN_SILENT.value, prio, "Quiet hours active.",
                    topic_key=t_key, delivery_channel="none",
                    category=InteractionCategory.SILENCE.value, silence_type=silence_type.value,
                )

        focus_or_trading = silence_type in {SilenceType.DEEP_FOCUS, SilenceType.ACTIVE_TRADING}
        notify_mode = str(p.get("notification_mode", "voice"))
        channel = "silent" if (notify_mode == "silent" or (notify_mode == "auto" and focus_or_trading and not is_critical)) else "voice"

        # Focused work / active trading suppression for casual topics
        if focus_or_trading and not (is_critical or is_important):
            return InteractionDecision(
                InteractionAction.QUEUE_OBSERVATION.value, prio,
                "Deferred non-essential topic during focused/trading work.",
                topic_key=t_key, delivery_channel="none",
                category=cat, silence_type=silence_type.value,
            )

        if is_critical:
            return InteractionDecision(
                InteractionAction.PROFESSIONAL_WARNING.value if prio == InteractionPriority.SIGNIFICANT_WARNING.value else InteractionAction.SPEAK_IMMEDIATELY.value,
                prio, reason, topic_key=t_key, prompt_hint=hint,
                delivery_channel="voice" if notify_mode != "silent" else "silent",
                category=cat, silence_type=silence_type.value, suggested_emotion="seriousness",
            )

        if is_important:
            if notify_mode == "silent":
                return InteractionDecision(
                    InteractionAction.SILENT_NOTIFICATION.value, prio, reason,
                    topic_key=t_key, prompt_hint=hint, delivery_channel="silent",
                    category=cat, silence_type=silence_type.value, suggested_emotion="thoughtfulness",
                )
            return InteractionDecision(
                InteractionAction.PROFESSIONAL_WARNING.value if silence_type == SilenceType.ACTIVE_TRADING else InteractionAction.SPEAK_IMMEDIATELY.value,
                prio, reason, topic_key=t_key, prompt_hint=hint, delivery_channel=channel,
                category=cat, silence_type=silence_type.value,
                suggested_emotion="seriousness" if silence_type == SilenceType.ACTIVE_TRADING else "thoughtfulness",
            )

        # Avoid speaking into an empty room or interrupting natural conversation end
        if silence_type == SilenceType.TEMPORARY_ABSENCE:
            return InteractionDecision(
                InteractionAction.REMAIN_SILENT.value, prio, "User appears temporarily absent.",
                topic_key=t_key, delivery_channel="none",
                category=InteractionCategory.SILENCE.value, silence_type=silence_type.value,
            )
        if silence_type == SilenceType.NATURAL_COMPLETION:
            return InteractionDecision(
                InteractionAction.WAIT.value, prio, "Conversation just concluded naturally.",
                topic_key=t_key, delivery_channel="none",
                category=InteractionCategory.SILENCE.value, silence_type=silence_type.value,
            )

        # Ambient awareness gating for non-critical casual / activity checks
        if not p.get("proactive_suggestions", True):
            return InteractionDecision(
                InteractionAction.REMAIN_SILENT.value, prio, "Proactive suggestions disabled.",
                delivery_channel="none", category=InteractionCategory.SILENCE.value, silence_type=silence_type.value,
            )
        if prio == InteractionPriority.HELPFUL_SUGGESTION.value and not p.get("activity_suggestions", True):
            return InteractionDecision(
                InteractionAction.REMAIN_SILENT.value, prio, "Activity suggestions disabled.",
                delivery_channel="none", category=InteractionCategory.SILENCE.value, silence_type=silence_type.value,
            )

        # Spontaneous initiative, talkativeness, unanswered backoff, and API budget
        talkativeness = float(p.get("talkativeness", 1.0))
        spont = max(0.0, float(p.get("spontaneous_initiative", 1.0)) * (0.6 + 0.4 * talkativeness) + self._user_engagement_bias)
        if spont <= 0.05:
            return InteractionDecision(
                InteractionAction.REMAIN_SILENT.value, prio, "Spontaneous initiative turned down/off.",
                delivery_channel="none", category=InteractionCategory.SILENCE.value, silence_type=silence_type.value,
            )
        if ts < self._suppressed_until:
            return InteractionDecision(
                InteractionAction.REMAIN_SILENT.value, prio,
                "Paused after two unanswered casual check-ins (60-minute backoff).",
                delivery_channel="none", category=InteractionCategory.SILENCE.value, silence_type=silence_type.value,
            )
        if not self.can_run_background_inference(p, now=ts):
            return InteractionDecision(
                InteractionAction.REMAIN_SILENT.value, prio,
                "Hourly background inference budget reached.",
                delivery_channel="none", category=InteractionCategory.SILENCE.value, silence_type=silence_type.value,
            )

        # Dynamic timing intervals (Section 13)
        if self._explicit_silence_floor:
            idle_floor = max(300.0, self.min_silence_secs * (1.25 - 0.45 * min(1.0, spont)))
        elif silence_type == SilenceType.ROUTINE_WORK:
            base_routine = max(300.0, min(600.0, float(p.get("routine_work_interval_min", 7)) * 60.0))
            idle_floor = base_routine * (1.15 - 0.25 * min(1.0, spont))
        elif silence_type == SilenceType.ACTIVE_CASUAL:
            idle_floor = 60.0
        else:
            base_relaxed = max(120.0, min(300.0, float(p.get("relaxed_silence_min", 3)) * 60.0))
            idle_floor = base_relaxed * (1.15 - 0.25 * min(1.0, spont))

        if self._explicit_cooldown:
            cooldown_s = max(300.0, float(p.get("spontaneous_cooldown_min", 15)) * 60.0 * (1.2 - 0.2 * min(1.0, spont)))
        elif silence_type == SilenceType.ROUTINE_WORK:
            cooldown_s = max(300.0, float(p.get("routine_work_interval_min", 7)) * 60.0 * (1.15 - 0.20 * min(1.0, spont)))
        else:
            cooldown_s = max(120.0, float(p.get("spontaneous_cooldown_min", 3)) * 60.0 * (1.15 - 0.20 * min(1.0, spont)))

        if self._unanswered_count == 1:
            cooldown_s *= 2.0

        speech_elapsed = ts - last_user_speech
        trigger_elapsed = ts - self._last_triggered
        if speech_elapsed < idle_floor or trigger_elapsed < cooldown_s:
            return InteractionDecision(
                InteractionAction.WAIT.value, prio, "Idle or cooldown window not yet met.",
                topic_key=t_key, delivery_channel="none", category=cat, silence_type=silence_type.value,
            )

        max_hr = int(p.get("spontaneous_max_per_hour", 6))
        recent_hr = [t for t in self._casual_timestamps if ts - t < 3600.0]
        if len(recent_hr) >= max_hr:
            return InteractionDecision(
                InteractionAction.REMAIN_SILENT.value, prio, "Hourly spontaneous interaction budget reached.",
                delivery_channel="none", category=InteractionCategory.SILENCE.value, silence_type=silence_type.value,
            )

        action = InteractionAction.SILENT_NOTIFICATION.value if channel == "silent" else (
            InteractionAction.ASK_BRIEF_QUESTION.value if top.get("question") else InteractionAction.SPEAK_IMMEDIATELY.value
        )
        return InteractionDecision(
            action, prio, reason, topic_key=t_key, prompt_hint=hint,
            delivery_channel=channel, category=cat, silence_type=silence_type.value, suggested_emotion=emotion,
        )

    # ── Prompt builder ─────────────────────────────────────────────────────────

    def build_prompt(
        self,
        memory: dict,
        monitors: list[str] | None = None,
        recent_turns: list[str] | None = None,
        cognitive_signals: list[str] | None = None,
        *,
        decision: InteractionDecision | None = None,
        active_app: str = "",
        has_screen_context: bool = False,
        prefs: dict | None = None,
    ) -> str:
        """Build a context snapshot for Gemini without repetitive openers or canned templates."""
        from memory.memory_manager import format_memory_for_prompt

        now = datetime.now()
        hour = now.hour
        time_str = now.strftime("%A, %B %d, %Y — %I:%M %p")

        if 6 <= hour < 12:
            period = "morning"
        elif 12 <= hour < 18:
            period = "afternoon"
        elif 18 <= hour < 23:
            period = "evening"
        else:
            period = "late night"

        mem_str = format_memory_for_prompt(memory) or "(no stored user data)"

        focus_index = self._rotation % 3
        if decision and decision.prompt_hint:
            cat_tag = f", {decision.category}" if decision.category else ""
            focus = f"Context trigger ({decision.priority}{cat_tag}): {decision.prompt_hint}"
        elif focus_index == 0:
            focus = "Pick up naturally on an active project, unfinished thought, or shared interest without repeating earlier openers."
        elif focus_index == 1:
            focus = "Make a brief, sincere, warm, playful or lightly curious remark fitting the moment."
        else:
            focus = "Share a thoughtful idea, gentle joke, or fresh question relevant to what the user cares about."

        p = prefs or {}
        tone_note = (
            "Tone: Calm, disciplined, analytical, concise (trading/critical focus active; skip unrelated jokes)."
            if (p.get("trading_mode") or (decision and decision.silence_type == SilenceType.ACTIVE_TRADING.value))
            else "Tone: Naturally talkative, curious, sincere, innocent-natured warmth, with subtle playfulness or gentle humor where fitting."
        )
        app_ctx = ""
        if active_app:
            scope = "screen context also available" if has_screen_context else "ONLY application name is available — NEVER claim to see its contents"
            app_ctx = f"\nActive app: {active_app} ({scope})."

        monitor_ctx = f"\nMonitored topics: {', '.join(monitors[:4])}." if monitors else ""
        recent_ctx = ("\nRecent conversation:\n" + "\n".join(recent_turns[-6:])) if recent_turns else ""
        signal_ctx = ("\nActive situational signals:\n" + "\n".join(f"- {sig}" for sig in cognitive_signals[:4])) if cognitive_signals else ""

        return "\n".join([
            "[PROACTIVE_CHECK] You are initiating a spontaneous, meaningful interaction.",
            f"Current time : {time_str}  ({period})",
            tone_note,
            "",
            "Context about this person:",
            mem_str,
            app_ctx,
            monitor_ctx,
            recent_ctx,
            signal_ctx,
            "",
            "Focus:",
            focus,
            "",
            "Rules:",
            "- Speak the language this person actually uses (Hindi, Hinglish, Urdu, or English). Never switch to English merely because these instructions are in English.",
            "- 1-3 short natural sentences max; use your recognizable soft feminine voice with natural pitch/rhythm variation (no spoken tags like [laughs]).",
            "- Do NOT ask generically 'Do you need help?', do NOT repeat 'Sir' in every clause, do NOT claim to have been privately thinking while inactive, and NEVER guilt-trip or pressure if earlier check-ins went unanswered.",
            "- Never fabricate knowledge of screen/app contents you were not given. Do NOT mention [PROACTIVE_CHECK] or call tools.",
        ])
