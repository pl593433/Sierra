"""Bounded, thread-safe event delivery, deduplication, and cancellation propagation."""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from enum import Enum
from threading import Event as ThreadEvent, Lock, RLock
from time import monotonic
from typing import Callable
from uuid import uuid4

_logger = logging.getLogger(__name__)


class CriticalEventOverflowError(RuntimeError):
    """Raised when critical event buffering exceeds capacity in strict mode."""

_CRITICAL_KINDS = frozenset({"run", "task", "permission"})
_CRITICAL_STATES = frozenset({
    "done", "completed", "failed", "error", "incomplete", "cancelled",
    "cancelling", "cancel-requested", "paused", "resumed", "denied",
    "blocked", "throttled", "quarantined", "checkpoint", "recovered", "timed_out",
})


def _is_critical_event(event: "Event") -> bool:
    if event.kind is EventKind.PROGRESS:
        return False
    if event.kind.value in _CRITICAL_KINDS:
        return True
    state = str(event.state or "").casefold()
    step = str(event.step or "").casefold()
    return state in _CRITICAL_STATES or "checkpoint" in step or "security" in state


class EventKind(Enum):
    TASK = "task"
    RUN = "run"
    STEP = "step"
    PERMISSION = "permission"
    PROGRESS = "progress"
    TOOL = "tool"
    AGENT = "agent"
    MODEL = "model"
    RESEARCH = "research"
    LEARNING = "learning"
    TRADING = "trading"
    INTEGRATION = "integration"


@dataclass(frozen=True, slots=True)
class Event:
    kind: EventKind
    correlation: str
    state: str
    step: str = ""
    percent: int = 0
    at: float = field(default_factory=monotonic)
    provenance: str = ""
    detail: str = ""
    dedup_key: str = ""
    event_id: str = field(default_factory=lambda: uuid4().hex[:12])


class CancellationToken:
    """Thread-safe hierarchical cancellation signal for runs, workflows, and agents."""

    def __init__(self, reason: str = "", *, parent: CancellationToken | None = None) -> None:
        self._signal = ThreadEvent()
        self._lock = RLock()
        self._reason = reason
        self._children: list[CancellationToken] = []
        self._callbacks: list[Callable[[str], None]] = []
        if parent is not None:
            parent.register_child(self)

    @property
    def is_cancelled(self) -> bool:
        return self._signal.is_set()

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    def register_child(self, child: CancellationToken) -> None:
        with self._lock:
            if self._signal.is_set():
                child.cancel(self._reason or "Parent cancelled")
                return
            self._children.append(child)

    def on_cancel(self, callback: Callable[[str], None]) -> Callable[[], None]:
        with self._lock:
            if self._signal.is_set():
                try:
                    callback(self._reason)
                except Exception:
                    pass
                return lambda: None
            self._callbacks.append(callback)

        def unregister() -> None:
            with self._lock:
                try:
                    self._callbacks.remove(callback)
                except ValueError:
                    pass

        return unregister

    def cancel(self, reason: str = "Cancelled") -> bool:
        with self._lock:
            if self._signal.is_set():
                return False
            self._reason = reason
            self._signal.set()
            children = list(self._children)
            callbacks = list(self._callbacks)
        for child in children:
            child.cancel(reason)
        for cb in callbacks:
            try:
                cb(reason)
            except Exception:
                pass
        return True

    def wait(self, timeout: float | None = None) -> bool:
        return self._signal.wait(timeout)


def _scrub_detail(text: str) -> str:
    if not text:
        return ""
    try:
        from core.security_policy import redact_secrets

        return redact_secrets(text)[:180]
    except Exception:
        return str(text)[:180]


class EventBus:
    def __init__(
        self,
        *,
        capacity=128,
        delivery_timeout=0.5,
        dedup_window_seconds=2.0,
        critical_capacity=None,
        raise_on_critical_overflow=False,
        on_critical_failure=None,
    ):
        if capacity < 1 or delivery_timeout <= 0:
            raise ValueError("Invalid event bus limits")
        resolved_critical = max(capacity * 16, 2048) if critical_capacity is None else int(critical_capacity)
        if resolved_critical < 1:
            raise ValueError("Invalid critical overflow capacity")
        self._pending = deque()
        # Bounded by self._critical_capacity; checked explicitly rather than via deque(maxlen=...)
        # so queued critical events are never silently evicted by newer arrivals.
        self._critical_overflow = deque()
        self._recent = deque(maxlen=max(capacity, 64))
        self._listeners = {}
        self._capacity = capacity
        self._critical_capacity = resolved_critical
        self._delivery_timeout = delivery_timeout
        self._dedup_window = max(0.0, float(dedup_window_seconds))
        self._seen_dedup: OrderedDict[str, float] = OrderedDict()
        self._tokens: dict[str, CancellationToken] = {}
        self._lock = Lock()
        self._loop = None
        self._dispatching = False
        self._task = None
        self._raise_on_critical_overflow = bool(raise_on_critical_overflow)
        self._on_critical_failure = on_critical_failure
        self._critical_failures: deque[dict[str, object]] = deque(maxlen=64)
        self.dropped = 0
        self.coalesced = 0
        self.deduplicated = 0
        self.critical_overflow = 0
        self.critical_rejected = 0
        self.listener_errors = 0
        self.published = 0
        self.high_watermark = 0

    def register_cancellation(self, correlation: str, token: CancellationToken) -> None:
        with self._lock:
            if len(self._tokens) >= 64:
                oldest = next(iter(self._tokens))
                self._tokens.pop(oldest, None)
            self._tokens[correlation] = token

    def cancel_correlation(self, correlation: str, reason: str = "Cancelled") -> bool:
        with self._lock:
            token = self._tokens.get(correlation)
        cancelled = token.cancel(reason) if token is not None else False
        self.publish(Event(
            EventKind.RUN, correlation, "cancelling" if cancelled else "cancel-requested",
            provenance="event_bus", detail=reason,
        ))
        return cancelled

    def attach(self, loop):
        with self._lock:
            if self._loop is not None and not self._loop.is_closed() and self._loop is not loop:
                raise RuntimeError("Event bus already has a running loop")
            if self._loop is not loop:
                self._dispatching = False
            self._loop = loop
            self._schedule()

    def subscribe(self, kind, listener):
        """Register an async listener. Invocation order follows delivery order."""
        if not asyncio.iscoroutinefunction(listener):
            raise TypeError("Event listeners must be asynchronous")
        token = object()
        with self._lock:
            if len(self._listeners) >= 32:
                raise RuntimeError("Event subscriber limit reached")
            self._listeners[token] = kind, listener

        def unsubscribe():
            with self._lock:
                self._listeners.pop(token, None)

        return unsubscribe

    def publish(self, event, *, strict: bool | None = None):
        overflow_message = ""
        callback = None
        raise_error = self._raise_on_critical_overflow if strict is None else bool(strict)
        with self._lock:
            if event.dedup_key and self._dedup_window > 0:
                now = event.at
                prev_at = self._seen_dedup.get(event.dedup_key)
                if prev_at is not None and (now - prev_at) < self._dedup_window:
                    self.deduplicated += 1
                    return False
                self._seen_dedup[event.dedup_key] = now
                self._seen_dedup.move_to_end(event.dedup_key)
                while len(self._seen_dedup) > 512:
                    self._seen_dedup.popitem(last=False)

            if event.kind is EventKind.PROGRESS:
                for index, previous in enumerate(self._pending):
                    if (previous.kind, previous.correlation, previous.step) == (
                        event.kind, event.correlation, event.step
                    ):
                        self._pending[index] = event
                        self.coalesced += 1
                        return True
            if len(self._pending) >= self._capacity or self._critical_overflow:
                if event.kind is EventKind.PROGRESS and len(self._pending) >= self._capacity:
                    self.dropped += 1
                    return False
                if len(self._pending) >= self._capacity:
                    index = next((i for i, item in enumerate(self._pending)
                                  if item.kind is EventKind.PROGRESS), None)
                    if index is not None:
                        del self._pending[index]
                        self.dropped += 1
                    else:
                        soft_idx = next((i for i, item in enumerate(self._pending)
                                         if not _is_critical_event(item)), None)
                        if soft_idx is not None:
                            del self._pending[soft_idx]
                            self.dropped += 1
                if len(self._pending) >= self._capacity or self._critical_overflow:
                    if not _is_critical_event(event):
                        self.dropped += 1
                        return False
                    if len(self._critical_overflow) >= self._critical_capacity:
                        self.dropped += 1
                        self.critical_rejected += 1
                        overflow_message = (
                            f"EventBus critical overflow capacity ({self._critical_capacity}) exceeded; "
                            f"rejected {event.kind.value} event for correlation={event.correlation!r} state={event.state!r}"
                        )
                        self._critical_failures.append({
                            "event_id": event.event_id,
                            "kind": event.kind.value,
                            "correlation": str(event.correlation)[:80],
                            "state": str(event.state)[:40],
                            "step": str(event.step)[:60],
                            "at": event.at,
                            "reason": "critical_overflow_capacity_reached",
                        })
                        callback = self._on_critical_failure
                    else:
                        self._critical_overflow.append(event)
                        self.critical_overflow += 1
                        self.published += 1
                        depth = len(self._pending) + len(self._critical_overflow)
                        if depth > self.high_watermark:
                            self.high_watermark = depth
                        self._schedule()
                        return True
            if not overflow_message:
                self._pending.append(event)
                self.published += 1
                depth = len(self._pending) + len(self._critical_overflow)
                if depth > self.high_watermark:
                    self.high_watermark = depth
                self._schedule()
                return True

        _logger.error(overflow_message)
        try:
            from core.security_policy import _DEFAULT_AUDIT

            _DEFAULT_AUDIT.record(
                subject="event_bus",
                action="critical_event_rejected",
                decision="deny",
                reason=overflow_message,
                resource=str(event.correlation)[:80],
            )
        except Exception:
            pass
        if callback is not None:
            try:
                callback(event, overflow_message)
            except Exception:
                pass
        if raise_error:
            raise CriticalEventOverflowError(overflow_message)
        return False

    def _schedule(self):
        if (not self._pending and not self._critical_overflow) or self._dispatching or self._loop is None or self._loop.is_closed():
            return
        self._dispatching = True
        try:
            self._loop.call_soon_threadsafe(self._launch, self._loop)
        except RuntimeError:
            self._dispatching = False

    def _launch(self, loop):
        self._task = loop.create_task(self._drain(loop))

    async def _drain(self, loop):
        try:
            while True:
                with self._lock:
                    if self._loop is not loop or (not self._pending and not self._critical_overflow):
                        return
                    if not self._pending and self._critical_overflow:
                        event = self._critical_overflow.popleft()
                    else:
                        event = self._pending.popleft()
                        if self._critical_overflow and len(self._pending) < self._capacity:
                            self._pending.append(self._critical_overflow.popleft())
                    self._recent.append(event)
                    listeners = tuple(listener for kind, listener in self._listeners.values()
                                      if kind is None or kind is event.kind)
                for listener in listeners:
                    try:
                        await asyncio.wait_for(listener(event), timeout=self._delivery_timeout)
                    except Exception:
                        with self._lock:
                            self.listener_errors += 1
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            with self._lock:
                if self._loop is loop:
                    self._loop = None
                    self._dispatching = False
                    self._task = None
            raise
        finally:
            with self._lock:
                if self._loop is loop:
                    self._dispatching = False
                    self._task = None
                    self._schedule()

    def critical_failures(self) -> list[dict[str, object]]:
        with self._lock:
            return list(self._critical_failures)

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return {
                "published": self.published,
                "pending": len(self._pending),
                "critical_pending": len(self._critical_overflow),
                "critical_capacity": self._critical_capacity,
                "critical_overflow": self.critical_overflow,
                "critical_rejected": self.critical_rejected,
                "high_watermark": self.high_watermark,
                "dropped": self.dropped,
                "coalesced": self.coalesced,
                "deduplicated": self.deduplicated,
                "listener_errors": self.listener_errors,
                "subscribers": len(self._listeners),
            }

    def report(self, correlation=""):
        with self._lock:
            events = [event for event in self._recent if not correlation or event.correlation == correlation][-25:]
            counters = f"Lost events {self.dropped} · Coalesced {self.coalesced} · Listener errors {self.listener_errors}"
            if self.critical_rejected:
                counters += f" · Critical rejected {self.critical_rejected}"
        lines = []
        for item in events:
            line = f"{item.correlation} · {item.kind.value} {item.step} · {item.state}"
            if item.kind is EventKind.PROGRESS:
                line += f" · {item.percent}%"
            if item.provenance:
                line += f" · [{item.provenance}]"
            if item.detail:
                line += f" · {_scrub_detail(item.detail)}"
            lines.append(line)
        return counters + "\n\n" + ("\n".join(lines) or "No delivered events.")
