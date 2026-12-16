"""Bounded, local awareness derived from existing SIERRA events.

No background worker, network, permissions, transcript store or action executor.
Consumers use the existing dispatcher and confirmation gates.
"""

from collections import Counter, OrderedDict
from dataclasses import dataclass
from datetime import datetime
import re
from threading import RLock
import time

MODULES = (
    "emotional", "contextual", "activity", "temporal", "system", "social", "risk",
    "self", "proactive", "goal", "preference", "memory", "cognitive", "situational",
    "priority", "privacy", "learning", "uncertainty", "resource", "conversation",
)
TTL = 1800
_NAMESPACE = "awareness"
_SAFE_LABEL = re.compile(r"[\w -]{1,48}\Z", re.UNICODE)
_SECRET = re.compile(r"password|passphrase|secret|credential|token|api.?key|otp|private.?key|"
                     r"bearer|\b\d{8,}\b|\b(?:sk-|ya29|ghp_)", re.I)
_TOPICS = {
    "trading": r"\b(?:trading|nifty|fyers|portfolio|backtest|trade|market data)\b|ट्रेड",
    "coding": r"\b(?:code|coding|debug|bug|python|compile|tests?|error|crash)\b|कोड",
    "research": r"\b(?:research|evidence|findings|sources|paper)\b",
    "planning": r"\b(?:plan|deadline|milestone|schedule|priority)\b",
    "professional": r"\b(?:client|colleague|manager|professional|meeting)\b",
    "personal": r"\b(?:family|friend|personally)\b",
}
_CUES = {
    "frustration": r"frustrated|frustrating|annoyed|irritated|pareshan|परेशान|chidh",
    "sadness": r"\bsad\b|udaas|उदास",
    "joy": r"\bhappy\b|\bkhush\b|खुश",
    "excitement": r"\bexcited\b|उत्साहित",
    "confusion": r"\bconfused\b|samajh nahi|समझ नहीं",
    "stress": r"\bstressed\b|stressful|tension|तनाव",
    "disappointment": r"\bdisappointed\b|निराश",
    "boredom": r"\bbored\b|bore ho|बोर",
    "curiosity": r"\bcurious\b|जिज्ञासा",
    "amusement": r"\b(?:just kidding|only joking|mazaak tha)\b|मज़ाक था",
}
_BUSY = {"running", "cancelling"}
_TASK_STATES = _BUSY | {"queued", "paused", "done", "failed", "cancelled"}
_FAIL = re.compile(r"^(?:could not|failed|permission denied|access denied|unknown tool|error\b|no results)", re.I)
_FAILURES = {"error", "failed", "denied", "unavailable", "blocked", "not_found"}
_SAFE_TOOL = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_EXPOSED_SOURCES = ("User messages, completed transcripts, task metadata, tool outcomes, settings, "
                    "and local clock. Diagnostics use local resource and existing memory metadata.")
_LIMITS = "Availability and mood are estimates. Camera, screen, OS input history, and application contents are outside awareness."


@dataclass(frozen=True)
class Signal:
    category: str
    value: str
    source: str
    evidence: str
    updated: float
    expires: float
    observed: bool = True
    confidence: str = "observed"
    corrected: bool = False
    sensitivity: str = "derived-local"
    project: str = ""
    created: float = 0


@dataclass(frozen=True)
class Suggestion:
    key: str
    text: str
    evidence: str
    urgency: int
    relevance: int


_WAKE_PREFIX = re.compile(r"^(?:(?:hey\s+)?(?:sierra|सिएरा)[, ]+)", re.I)
_CONTROL = re.compile(
    r"(?:awareness (?:status|on|off|modules|explain|reset session|privacy status|diagnostics|dismiss"
    r"|(?:enable|disable|project|preference|deadline) .+)"
    r"|proactive (?:on|off|voice (?:on|off)|frequency \w+)|(?:focus|quiet) mode (?:on|off))", re.I,
)


_MODE_NAME = r"(?P<mode>proactive(?: mode)?|focus mode|quiet mode|quit mode|do not disturb(?: mode)?)"
_MODE_SWITCH = (
    (re.compile(rf"{_MODE_NAME} (?:on|enable|start|chalu|shuru)(?: (?:karo|kar do))?", re.I), True),
    (re.compile(rf"{_MODE_NAME} (?:off|disable|stop|band)(?: (?:karo|kar do))?", re.I), False),
    (re.compile(rf"(?:turn on|enable|activate|start|switch to|go into) {_MODE_NAME}", re.I), True),
    (re.compile(rf"(?:turn off|disable|deactivate|stop|exit) {_MODE_NAME}", re.I), False),
)


def mode_control(text):
    """Normalize exact requests, including common speech-recognition variants."""
    clean = " ".join(_WAKE_PREFIX.sub("", text.strip()).rstrip(" .!?।").split())
    clean = re.sub(r"^please | please$", "", clean, flags=re.I)
    for pattern, enabled in _MODE_SWITCH:
        match = pattern.fullmatch(clean)
        if match:
            name = match["mode"].casefold()
            mode = "proactive" if name.startswith("proactive") else (
                "focus mode" if name == "focus mode" else "quiet mode")
            return f"{mode} {'on' if enabled else 'off'}"
    return None


def _control_text(text):
    return mode_control(text) or _WAKE_PREFIX.sub("", text.strip().rstrip(".!?।").strip())


def is_control(text):
    return bool(_CONTROL.fullmatch(_control_text(text)))


def is_observable_tool(name):
    return isinstance(name, str) and not any(word in name for word in ("camera", "screen", "click_at"))


def resource_snapshot():
    import psutil

    try:
        ram = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        battery = psutil.sensors_battery()
        battery_label = f" · battery {battery.percent:.0f}%" if battery else ""
        return f"Memory {ram.percent:.0f}% · disk free {disk.free // (1024 ** 3)} GiB{battery_label}"
    except (OSError, RuntimeError, NotImplementedError):
        return ""



def local_clock(now):
    current = datetime.fromtimestamp(now).astimezone()
    hour = current.hour
    period = "morning" if 5 <= hour < 12 else "afternoon" if 12 <= hour < 17 else "evening" if 17 <= hour < 22 else "night"
    return f"{current:%d %b %Y %H:%M %Z} · {period}"


def outcome(result):
    """Only explicit evidence earns 'verified'; successful-looking text never does."""
    text = result if isinstance(result, str) else ""
    if isinstance(result, dict):
        state = str(result.get("status", "")).casefold()
        message = result.get("message", "")
        text = message if isinstance(message, str) else ""
        if state in _FAILURES or result.get("ok") is False or result.get("success") is False or _FAIL.match(text):
            return "failed"
        if state in {"queued", "pending", "confirmation_pending", "cancelled"}:
            return state
        if result.get("verified") is True and state in {"ok", "success", "done"}:
            return "verified"
    if "CONFIRMATION_PENDING" in text:
        return "confirmation_pending"
    if _FAIL.match(text):
        return "failed"
    return "reported"


def memory_health(rows, now):
    """Look only at labels and dates; report aggregate counts, never values."""
    grouped = {}
    stale = 0
    for row in rows:
        category = row.get("category", "")
        if category not in {"preferences", "identity", "projects"}:
            continue
        key = str(row.get("key", "")).casefold().replace("_", " ").strip()
        grouped.setdefault((category, key), set()).add(str(row.get("value", "")).casefold().strip())
        try:
            timestamp = datetime.fromisoformat(str(row.get("updated", ""))).timestamp()
            stale += now - timestamp > 180 * 86400
        except ValueError:
            pass
    return sum(len(values) > 1 for values in grouped.values()), stale


class Awareness:
    """Dispatch events to relevant modules under one short-lived state lock."""

    def __init__(self, load=None, save=None, *, clock=time.time, monotonic=time.monotonic):
        if load is None or save is None:
            from memory.config_manager import get_plugin_config, save_plugin_config
            load = load or (lambda: get_plugin_config(_NAMESPACE))
            save = save or (lambda values: save_plugin_config(_NAMESPACE, values))
        self._save = save
        self._clock, self._mono = clock, monotonic
        self._lock = RLock()
        self._settings = load()
        self._signals = OrderedDict()
        self._jobs = OrderedDict()
        self._failures = OrderedDict()
        self._notified = OrderedDict()
        self._last_interaction = self._mono()
        self._last_notice = None
        self._started = self._last_interaction
        self._last_evidence = "No awareness decision has been recorded."
        self._dismissed_until = 0
        self._project = ""
        self._last_source = ""
        self._inventory = set()
        self._trading_context = {}

    def observe_trading_context(self, summary):
        """Record bounded derived trading context labels (no screenshots or secrets)."""
        if not isinstance(summary, dict):
            return
        with self._lock:
            if not self.enabled:
                return
            open_pos = [p for p in (summary.get("positions") or []) if p.get("is_open")]
            charts = summary.get("charts") or []
            self._trading_context = {
                "open_positions": len(open_pos),
                "instruments": [p.get("instrument") for p in open_pos if p.get("instrument")][:6],
                "trailing_sl": any(p.get("sl_trail_mode") is not None for p in open_pos),
                "visible_charts": len(charts),
                "ambiguous_charts": sum(1 for c in charts if c.get("identity_status") in {"unknown", "ambiguous"}),
                "freshness": summary.get("overall_freshness", "unknown"),
            }
            if open_pos:
                names = ", ".join(self._trading_context["instruments"]) or "active trade"
                self._put("contextual", f"open_position:{names}", "trading context", "Active trading position tracked.", scope=self._project, ttl=TTL)
            if self._trading_context["ambiguous_charts"] > 0:
                self._put("uncertainty", "chart identity ambiguous", "trading visual", "One or more visible charts lack verified instrument identity.", scope=self._project, observed=False)

    @property
    def enabled(self):
        return self._settings.get("enabled", True) is not False

    @property
    def legacy_proactive_allowed(self):
        return self._settings.get("proactive") is not False

    @property
    def trading_delivery_allowed(self):
        with self._lock:
            return (self._active("proactive") and self.legacy_proactive_allowed
                    and self._clock() >= self._dismissed_until)

    @property
    def proactive_voice(self):
        return self._active("proactive") and self._settings.get("voice", False)

    def _active(self, module):
        return self.enabled and module not in self._settings.get("disabled", ())

    def _put(self, category, value, source, evidence, *, scope="", observed=True, corrected=False, ttl=TTL):
        if not self._active(category):
            return
        now = self._clock()
        key = (category, scope)
        previous = self._signals.get(key)
        if (category == "risk" and previous and now - previous.updated < 120
                and previous.value.startswith("high") and not value.startswith("high")):
            return
        created = previous.created if previous and previous.expires > now and previous.value == value else now
        self._signals[key] = Signal(category, value, source, evidence, now, now + ttl,
                                    observed, "observed" if observed else "tentative",
                                    corrected, project=scope, created=created)
        self._signals.move_to_end(key)
        if len(self._signals) > 96:
            self._signals.popitem(last=False)

    def _get(self, category, scope=""):
        item = self._signals.get((category, scope))
        return item if self._active(category) and item and item.expires > self._clock() else None

    def _remember_evidence(self, value):
        if self._active("privacy") or self.enabled:
            self._last_evidence = value

    def set_inventory(self, names):
        with self._lock:
            self._inventory = {name for name in names if isinstance(name, str) and _SAFE_TOOL.fullmatch(name)}

    def observe_message(self, text, source):
        """Consume finalized speech or a user message. Store labels, never the message."""
        with self._lock:
            if not self.enabled:
                return
            raw = text[:4000].strip().casefold()
            elapsed = max(0, int(self._mono() - self._last_interaction))
            source_changed = bool(self._last_source and self._last_source != source)
            self._last_interaction = self._mono()
            self._last_source = source
            kind = "resumed" if elapsed >= 180 or source_changed else "active"
            self._put("conversation", kind, source, f"User interaction after {elapsed}s", scope=":flow")
            if _SECRET.search(raw):
                self._put("privacy", "sensitive wording", source, "Credential-related wording was excluded from awareness.")
                self._put("risk", "high · possible credential exposure", source, "Credential-related wording detected.")
                return
            if self._project and not self._get("contextual", self._project):
                self._project = ""
            scope = self._project
            topic = next((name for name, pattern in _TOPICS.items() if re.search(pattern, raw)), "")
            if topic:
                before = self._get("conversation", scope)
                transition = "topic changed" if before and before.value != topic else "topic observed"
                self._put("conversation", topic, source, transition, scope=scope, observed=False)
                self._put("activity", topic, source, "Topic in conversation, not observed activity.",
                          scope=scope, observed=False)
                if before and before.value != topic:
                    self._put("contextual", before.value, source, "Previous topic in this project.",
                              scope=f":previous:{scope}", observed=False)
                    self._signals.pop(("emotional", scope), None)
                    self._signals.pop(("social", scope), None)
            if re.search(r"\b(?:earlier|previous|last time|same as before|pehle)\b|पहले", raw):
                before = self._get("contextual", scope)
                evidence = "Active project reference" if before else "No explicit project match"
                self._put("uncertainty", "reference needs grounding", source, evidence, scope=scope, observed=False)
            if re.search(r"\b(?:just venting|no advice|just listen|bas suno)\b", raw):
                self._put("social", "listen first", source, "Explicit request to listen.", scope=scope)
            elif re.search(r"\b(?:what should i do|any advice|suggest a next step|kya karun)\b", raw):
                self._put("social", "advice requested", source, "Explicit request for advice.", scope=scope, ttl=600)
            elif re.search(r"\b(?:client|colleague|manager|formal)\b", raw):
                self._put("social", "professional language", source, "Work relationship or tone cue.",
                          scope=scope, observed=False, ttl=600)
            self._observe_emotion(raw, topic, source, scope)
            if re.search(r"https?://[^/\s]+@", raw):
                self._put("risk", "moderate · ambiguous URL destination", source,
                          "A URL uses the account-at-host form; verify the destination before opening.")
            if topic == "trading" or re.search(r"\b(?:stale data|out of date|delete|overwrite|erase|wipe)\b", raw):
                if re.search(r"\b(?:delete|overwrite|erase|wipe)\b", raw):
                    self._put("risk", "high · possible data loss", source, "Destructive wording; existing action gates apply.")
                from core.cognitive_engine import assess_financial_context
                if assess_financial_context(raw):
                    self._put("risk", "moderate · verify financial evidence", source, "Existing financial risk checks flagged uncertainty.")
            if self._active("cognitive"):
                from core.cognitive_engine import detect_goal_conflicts, screen_cognitive_biases
                if detect_goal_conflicts(raw):
                    self._put("risk", "moderate · possible conflicting requirements", source,
                              "Existing goal constraint checks.", observed=False)
                if screen_cognitive_biases(raw):
                    self._put("cognitive", "counter-check available", source, "Existing bias heuristics.", observed=False)

    def _observe_emotion(self, raw, topic, source, scope):
        clauses = re.split(r"[.!?;,।]|\b(?:but|however|lekin|magar)\b", raw)
        labels = []
        rejected = False
        for clause in clauses:
            cues = [name for name, pattern in _CUES.items() if re.search(pattern, clause)]
            if re.search(r"\b(?:not|never|nahi|nahin)\b|नहीं", clause):
                rejected |= bool(cues and re.search(r"\b(?:i|main|mujhe)\b|मैं|मुझे", clause))
            else:
                labels.extend(cues)
        labels = list(dict.fromkeys(labels))
        if rejected and not labels:
            self._put("emotional", "no estimate", source, "User rejected an emotional interpretation.",
                      scope=scope, corrected=True, ttl=600)
            return
        repeated = sum(count for (project, _), (count, at) in self._failures.items()
                       if project == scope and self._mono() - at < TTL) >= 2
        if not labels and topic == "coding" and repeated and re.search(r"again|still|bar bar|फिर", raw):
            labels = ["frustration"]
        if labels:
            intensity = "strong" if re.search(r"\b(?:very|extremely|bahut)\b|बहुत", raw) else "moderate"
            self._put("emotional", f"{' + '.join(labels[:3])} · {intensity}", source,
                      "Conversational wording only.", scope=scope, observed=False, ttl=600)

    def observe_model_emotion(self, labels, source):
        if not source or _SECRET.search(source[:4000]) or not labels:
            return
        label = labels[0]
        if label not in {"joy", "sadness", "anger", "annoyance", "nervousness", "disappointment",
                          "confusion", "excitement", "curiosity", "amusement", "gratitude", "relief"}:
            return
        with self._lock:
            previous = self._get("emotional", self._project)
            if previous and (previous.corrected or
                             (previous.source != "existing voice emotion tool" and self._clock() - previous.updated < 90)):
                return
            self._put("emotional", f"{label} · moderate", "existing voice emotion tool",
                      "Tentative estimate from a finalized user turn.", scope=self._project, observed=False, ttl=600)

    def observe_tool(self, name, result, *, blocked=False):
        if not is_observable_tool(name) or not _SAFE_TOOL.fullmatch(name):
            return
        with self._lock:
            if not self.enabled:
                return
            state = "blocked" if blocked else outcome(result)
            scope = self._project
            failure_key = (scope, name)
            self._put("self", f"{name}: {state}", "tool dispatcher",
                      "Explicit verification is distinct from reported completion.", scope=f":execution:{scope}")
            if blocked:
                self._put("risk", "high · financial action blocked", "financial policy", "Existing read-only policy refused the action.")
                self._remember_evidence("Existing financial policy blocked a requested action.")
            if self._inventory and name not in self._inventory:
                self._put("self", "tool unavailable", "tool registry", "The requested tool is not registered.")
            if name == "system_status" and isinstance(result, dict):
                cpu, ram = result.get("cpu_percent"), result.get("ram_percent")
                if all(type(value) in (int, float) and 0 <= value <= 100 for value in (cpu, ram)):
                    self._put("resource", f"CPU {cpu:.0f}% · memory {ram:.0f}%",
                              "existing system status tool", "Sampled local resource use.", ttl=120)
            self._put("learning", state, "tool dispatcher", "Outcome classification only. Existing learning owns persistence.")
            if state not in {"verified", "pending", "queued", "confirmation_pending"}:
                self._put("uncertainty", state, "tool dispatcher", "A tool result alone may not verify completion.")
            if state == "failed" and self._active("system"):
                count, at = self._failures.get(failure_key, (0, 0))
                now = self._mono()
                self._failures[failure_key] = (count + 1 if now - at < TTL else 1, now)
                self._failures.move_to_end(failure_key)
                if len(self._failures) > 24:
                    self._failures.popitem(last=False)
                self._put("system", "tool error observed", "tool dispatcher", "A registered operation reported failure.")
                text = result.get("message", "") if isinstance(result, dict) else result
                if isinstance(text, str) and re.search(r"\b(?:429|quota|rate limit)\b", text[:512], re.I):
                    self._put("resource", "API rate limit", "tool dispatcher", "A tool reported rate limiting.")
            elif state == "verified":
                self._failures.pop(failure_key, None)

    def observe_task(self, identifier, status, priority, dependencies):
        with self._lock:
            if not self.enabled or status not in _TASK_STATES:
                return
            if not self._active("activity") and not self._active("priority"):
                return
            prior = self._jobs.get(identifier)
            now = self._mono()
            scope = prior[2] if prior else self._project
            started = prior[3] if prior else now
            self._jobs[identifier] = (status, priority, scope, started, now, len(dependencies))
            self._jobs.move_to_end(identifier)
            if len(self._jobs) > 24:
                self._jobs.popitem(last=False)
            if status == "failed":
                self._put("uncertainty", "background task failed", "background queue", "Terminal queue state was failure.")
            if status == "done":
                self._put("learning", "reported complete", "background queue", "No independent verification signal supplied.")

    def task_notification_delivered(self, identifier):
        with self._lock:
            self._notified[f"task:{identifier}"] = self._mono()
            if len(self._notified) > 96:
                self._notified.popitem(last=False)

    def observe_service(self, state):
        if state not in {"online", "offline", "rate limited", "service error"}:
            return
        with self._lock:
            previous = self._get("system", ":connection")
            evidence = "Observed connection state."
            if state == "online" and previous and previous.value != "online":
                evidence = "Connection restored after a reported disruption."
                self._put("system", "connection restored", "existing connection manager", evidence,
                          scope=":recovery", ttl=300)
            self._put("system", state, "existing connection manager", evidence, scope=":connection", ttl=3600)
            if state == "rate limited":
                self._put("resource", state, "existing connection manager", "The live API reported a rate or quota limit.")

    def observe_deadline(self, identifier, due):
        with self._lock:
            self._put("temporal", f"Reminder {identifier} is due", "existing reminder scheduler",
                      f"Due {local_clock(due)}.", ttl=300)

    def observe_diagnostics(self, metrics, memories):
        with self._lock:
            conflict, stale = memory_health(memories, self._clock())
            self._put("memory", f"{conflict} potential conflicts · {stale} older entries", "existing memory",
                      "Duplicate normalized identity/preference/project labels and entry timestamps.",
                      observed=False)
            if metrics:
                self._put("resource", metrics, "local OS metrics", "On-demand resource sample.", ttl=120)

    def delivery_hint(self):
        """Static guidance only. No private state values are transmitted."""
        with self._lock:
            if not self.enabled:
                return ""
            scope = self._project
            emotion = self._get("emotional", scope)
            preference = self._get("preference", scope)
            topic = self._get("conversation", scope)
            social = self._get("social", scope)
            hints = []
            if emotion and not emotion.corrected:
                from core.speech_delivery import guidance_for_emotion
                from memory.config_manager import get_voice_preferences
                labels = emotion.value.split(" · ", 1)[0].split(" + ")
                mapping = {"frustration": "annoyance", "stress": "nervousness"}
                hints.append(guidance_for_emotion([mapping.get(label, label) for label in labels], "tentative",
                                                  preferences=get_voice_preferences()))
                if len(labels) > 1:
                    hints.append("Allow for mixed feelings and avoid reducing the response to one mood.")
            if topic and topic.value == "trading":
                hints.append("Keep financial analysis concise and professional. Distinguish estimates from verified results.")
            if self._trading_context.get("open_positions"):
                insts = ", ".join(self._trading_context.get("instruments") or [])
                hints.append(f"Active open position tracked ({insts or 'reported'}); do not ask whether the trade was entered.")
            if self._trading_context.get("trailing_sl"):
                hints.append("Trailing stop-loss updates keep the position open; never treat SL trailing as trade closure or guaranteed profit.")
            if self._trading_context.get("ambiguous_charts"):
                hints.append("A visible chart has unverified identity; avoid assuming an option chart is an index.")
            if preference and preference.value == "brief":
                hints.append("Keep the response brief.")
            elif preference and preference.value == "detailed":
                hints.append("Provide a fuller explanation when relevant.")
            if social and social.value == "listen first":
                hints.append("Acknowledge the user and avoid unsolicited advice.")
            elif social and social.value == "advice requested":
                hints.append("Offer a practical next step and state any important assumption.")
            elif social and social.value == "professional language":
                hints.append("Use a tactful, professional tone without assuming anyone’s intentions.")
            reference = self._get("uncertainty", scope)
            if reference and reference.value == "reference needs grounding":
                hints.append("Use the existing conversation or relevant memory for references. Ask if the reference remains ambiguous.")
            if self._get("self", scope) or self._get("self"):
                hints.append("Explain unavailable tools plainly and use an already authorized alternative if appropriate.")
            if risk := self._get("risk"):
                if risk.value.startswith("high"):
                    hints.append("State the concrete risk briefly. Wait for required confirmation before sensitive actions.")
            return " ".join(filter(None, hints))

    def _proactive_pause(self, prefs, *, quiet_hours=False):
        if not self._active("proactive"):
            return "awareness or its proactive module is off"
        if not self._settings.get("proactive", False):
            return "turned off"
        if prefs.get("focus_mode") or prefs.get("user_availability") == "focus":
            return "Focus mode"
        if prefs.get("silence_requested") or prefs.get("silence_until_epoch", 0) > self._clock():
            return "Quiet mode"
        if prefs.get("trading_mode"):
            return "Trading mode"
        if prefs.get("quiet_hours_enabled"):
            from actions.proactive import _in_quiet_hours

            quiet_hours = quiet_hours or _in_quiet_hours(
                datetime.fromtimestamp(self._clock()).astimezone(),
                prefs.get("quiet_start", "23:00"), prefs.get("quiet_end", "07:00"),
            )
        if quiet_hours:
            return "scheduled quiet hours"
        if any(not prefs.get(key, True) for key in (
            "enhancement_enabled", "ambient_awareness", "proactive_suggestions",
        )):
            return "companion settings"
        if self._mono() < self._dismissed_until:
            return "recent dismissal"
        return None

    def proactive(self, preferences, *, busy=False, quiet_hours=False):
        """Choose a local, grounded notice; busy and privacy gates always win."""
        with self._lock:
            if busy or self._proactive_pause(preferences, quiet_hours=quiet_hours):
                return None
            now = self._mono()
            seconds = {"low": 900, "normal": 420, "high": 180}.get(self._settings.get("frequency"), 420)
            if now - self._last_interaction < 45 or (
                self._last_notice is not None and now - self._last_notice < seconds
            ):
                return None
            choices = []
            if self._active("temporal") and self._active("goal") and self._active("priority"):
                for (category, project), signal in self._signals.items():
                    if category != "priority" or not self._get("goal", project):
                        continue
                    due = float(signal.value)
                    remaining = due - self._clock()
                    if -300 < remaining <= 900:
                        overdue = remaining <= 0
                        message = "A project deadline just passed." if overdue else "A project deadline is within 15 minutes."
                        evidence = ("An explicitly entered project deadline passed." if overdue
                                    else "An explicitly entered project deadline is approaching.")
                        choices.append(Suggestion(f"deadline:{project}:{due}:{overdue}", message, evidence,
                                                  4 if overdue else 3, 3 if project == self._project else 2))
            if self._active("system"):
                recent = any(project == self._project and count >= 3 and now - at < 300
                             for (project, _), (count, at) in self._failures.items())
                if recent:
                    choices.append(Suggestion(f"tool-retries:{self._project}",
                                              "A tool failed repeatedly. Review its last result before retrying.",
                                              "At least three failures for one tool were observed in this project.", 1, 2))
            if self._active("activity"):
                for identifier, (state, priority, scope, _, at, _) in self._jobs.items():
                    if state == "failed" and now - at < TTL and scope == self._project:
                        choices.append(Suggestion(f"task:{identifier}", f"Background task {identifier} failed. Its task status is available.",
                                                  "The existing background queue reported a failure.", 2, 2 + int(priority > 0)))
            unseen = [choice for choice in choices if choice.key not in self._notified]
            if not unseen:
                return None
            choice = max(unseen, key=lambda item: (item.urgency, item.relevance))
            self._last_notice = now
            self._notified[choice.key] = now
            if len(self._notified) > 96:
                self._notified.popitem(last=False)
            self._remember_evidence(choice.evidence)
            return choice

    def _persist(self, **updates):
        # Keep runtime state consistent if the existing settings store cannot write.
        self._save(updates)
        self._settings.update(updates)

    def command(self, text, *, preferences=None, save_preferences=None):
        raw = _control_text(text)
        command = raw.casefold()
        if not is_control(text):
            return None
        with self._lock:
            try:
                return self._command(raw, command, preferences or {}, save_preferences)
            except (OSError, ValueError, RuntimeError):
                return "Awareness could not apply that command. Check the command and local settings."

    def _command(self, raw, command, preferences, save_preferences):
        words = command.split()
        if command in {"awareness on", "awareness off"}:
            enabled = words[-1] == "on"
            self._persist(enabled=enabled)
            if not enabled:
                self._reset()
            return f"Awareness {'on' if enabled else 'off'}."
        if command in {"proactive voice on", "proactive voice off"}:
            self._persist(voice=words[-1] == "on")
            return f"Proactive local voice {words[-1]} (available on macOS)."
        if command in {"proactive on", "proactive off"}:
            enabled = words[-1] == "on"
            if save_preferences is not None:
                updates = {**preferences, "proactive_suggestions": enabled}
                if enabled:
                    updates["ambient_awareness"] = True
                save_preferences(updates)
                preferences = updates
            self._persist(proactive=enabled)
            self._last_interaction = self._mono()
            pause = self._proactive_pause(preferences) if enabled else None
            return (f"Proactive on. Notices paused by {pause}." if pause else f"Proactive {words[-1]}.")
        if len(words) == 3 and words[:2] == ["proactive", "frequency"] and words[2] in {"low", "normal", "high"}:
            self._persist(frequency=words[2])
            return f"Proactive frequency set to {words[2]}."
        if command in {"focus mode on", "focus mode off", "quiet mode on", "quiet mode off"}:
            if save_preferences is not None:
                enabled = words[-1] == "on"
                updates = dict(preferences)
                if words[0] == "focus":
                    updates["focus_mode"] = enabled
                    if enabled or updates.get("user_availability") == "focus":
                        updates["user_availability"] = "focus" if enabled else "auto"
                else:
                    updates["silence_requested"] = enabled
                    if not enabled:
                        updates["silence_until_epoch"] = 0
                save_preferences(updates)
            self._last_interaction = self._mono()
            return f"{'Focus' if words[0] == 'focus' else 'Quiet'} mode {words[-1]}."
        if len(words) == 3 and words[:2] in (["awareness", "enable"], ["awareness", "disable"]):
            module = words[2]
            if module not in MODULES:
                return "Unknown module. Use Awareness modules for the list."
            disabled = set(self._settings.get("disabled", ()))
            if words[1] == "enable":
                disabled.discard(module)
            else:
                disabled.add(module)
                for key in [key for key in self._signals if key[0] == module]:
                    del self._signals[key]
                if module == "activity":
                    self._jobs.clear()
                if module == "system":
                    self._failures.clear()
                if module == "contextual":
                    self._project = ""
            self._persist(disabled=sorted(disabled))
            return f"Awareness module {module} {words[1]}d."
        if command == "awareness privacy status":
            return f"{_EXPOSED_SOURCES} Awareness stores derived signals in memory only. Only settings persist. {_LIMITS}"
        if command == "awareness modules":
            return "\n".join(f"{module}: {'enabled' if self._active(module) else 'disabled'}" for module in MODULES)
        if command == "awareness reset session":
            self._reset()
            return "Awareness session reset. Existing task, memory and learning records are unaffected."
        if command == "awareness dismiss":
            self._dismissed_until = self._mono() + 1800
            self._remember_evidence("User dismissed awareness suggestions for 30 minutes.")
            return "Awareness suggestions paused for 30 minutes."
        if command == "awareness explain":
            return self._last_evidence
        if command in {"awareness status", "awareness diagnostics"}:
            return self._report(preferences)
        if not self.enabled:
            return "Awareness is off. Use Awareness on first."
        if words[:2] == ["awareness", "project"] and self._active("contextual"):
            label = raw.split(maxsplit=2)[-1].strip()
            if not _SAFE_LABEL.fullmatch(label) or _SECRET.search(label):
                return "Use a short project name without private identifiers."
            self._project = label.casefold()
            self._put("contextual", label, "explicit user setting", "User selected the project.", scope=self._project)
            return f"Active awareness project: {label}."
        if len(words) == 3 and words[:2] == ["awareness", "preference"] and words[2] in {"brief", "detailed"}:
            if not self._active("preference"):
                return "Preference awareness is disabled."
            self._put("preference", words[2], "explicit user setting", "Temporary project response preference.",
                      scope=self._project, corrected=True)
            return f"Temporary response preference: {words[2]}."
        if words[:2] == ["awareness", "deadline"] and len(words) == 4:
            if not all(self._active(module) for module in ("goal", "temporal", "priority")):
                return "Goal, temporal and priority awareness are required."
            due = datetime.fromisoformat(" ".join(words[2:])).astimezone().timestamp()
            if due <= self._clock():
                return "Choose a future date and time."
            self._put("goal", "deliver by deadline", "explicit user setting", "User entered a project deadline.",
                      scope=self._project, ttl=due - self._clock() + 300)
            self._put("priority", str(due), "explicit user setting", "User entered a project deadline.",
                      scope=self._project, ttl=due - self._clock() + 300)
            return f"Session deadline tracked for {local_clock(due)}. Use reminders for durable alerts."
        return "Use Awareness status, Awareness modules, Awareness explain, or Awareness diagnostics."

    def _reset(self):
        self._signals.clear()
        self._jobs.clear()
        self._failures.clear()
        self._notified.clear()
        self._last_source = ""
        self._last_notice = None
        self._last_interaction = self._started = self._mono()
        self._dismissed_until = 0
        self._project = ""
        self._last_evidence = "No awareness decision has been recorded."

    def _report(self, prefs):
        scope = self._project
        project = self._get("contextual", scope)
        rows = [f"Awareness: {'on' if self.enabled else 'off'}",
                f"Proactive: {'on' if self._settings.get('proactive') and self._active('proactive') else 'off'} · "
                f"focus {'on' if prefs.get('focus_mode') else 'off'} · quiet {'on' if prefs.get('silence_requested') else 'off'}"]
        if self._settings.get("proactive") and (pause := self._proactive_pause(prefs)):
            rows.append(f"Proactive notices paused by {pause}.")
        if self._active("temporal"):
            rows += [local_clock(self._clock()), f"Session elapsed: {int(self._mono() - self._started)}s"]
        if project:
            rows.append(f"Project: {project.value}")
        if self._active("situational"):
            topic = self._get("activity", scope)
            interruption = self._mono() - self._last_interaction
            if topic:
                rows.append(f"Conversation suggests {topic.value}; external activity is unknown.")
            rows.append(f"Last user interaction: {int(interruption)}s ago; availability unconfirmed.")
        if emotion := self._get("emotional", scope):
            label = "user corrected estimate" if emotion.corrected else f"possible {emotion.value}"
            rows.append(f"Emotion: {label}")
        if prior_topic := self._get("contextual", f":previous:{scope}"):
            rows.append(f"Previous project topic: {prior_topic.value}")
        if deadline := self._get("priority", scope):
            due = float(deadline.value)
            remaining = due - self._clock()
            timing = f"in {max(1, int((remaining + 59) // 60))} min" if remaining > 0 else "passed"
            rows.append(f"Project deadline: {local_clock(due)} ({timing})")
        if online := self._get("system", ":connection"):
            rows.append(f"System: {online.value} · {online.evidence}")
        if self._active("activity"):
            scoped = [job for job in self._jobs.values() if job[2] == scope]
            counts = Counter(job[0] for job in scoped)
            active_elapsed = max((int(self._mono() - job[3]) for job in scoped if job[0] in _BUSY), default=0)
            if counts:
                rows.append("Tasks: " + ", ".join(f"{value} {key}" for key, value in sorted(counts.items())))
            if active_elapsed:
                rows.append(f"Longest active tracked task: {active_elapsed}s")
            waiting = sum(job[0] == "queued" and job[5] > 0 for job in scoped)
            if waiting:
                rows.append(f"Queued tasks with dependencies: {waiting}")
        if self._active("self"):
            rows.append(f"Declared tools: {len(self._inventory)} (declaration alone does not establish availability).")
            if execution := self._get("self", f":execution:{scope}"):
                rows.append(f"Last tool outcome: {execution.value}")
        for category in ("system", "resource", "risk", "memory", "uncertainty", "learning", "cognitive", "self", "privacy"):
            if signal := self._get(category, scope) or self._get(category):
                rows.append(f"{category.capitalize()}: {signal.value}")
        disabled = [module for module in MODULES if not self._active(module)]
        rows.append("Disabled modules: " + (", ".join(disabled) if disabled else "none"))
        rows.append(_EXPOSED_SOURCES)
        return "\n".join(rows)
