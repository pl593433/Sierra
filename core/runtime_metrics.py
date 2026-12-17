"""Bounded, in-memory operational counters, token/cache stats, and resource diagnostics."""

from collections import defaultdict, deque
from enum import Enum
import os
from threading import Lock


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    return ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) / 2.0


class Metric(Enum):
    GEMINI_OK = "Gemini attempts completed"
    GEMINI_FAILED = "Gemini attempts failed"
    GEMINI_SKIPPED = "Gemini attempts skipped by cooldown"
    MODEL_CACHE_HIT = "Model cache hits"
    MODEL_CACHE_MISS = "Model cache misses"
    MODEL_DEDUP = "Duplicate model calls coalesced"
    LOCAL_COMMAND = "Local commands answered"
    TOOL_CALL = "Tool calls observed"
    TASK_DONE = "Background tasks completed"
    AGENT_SCHEDULE = "Agent steps scheduled"
    AGENT_DONE = "Agent runs completed"
    AGENT_UNFINISHED = "Agent runs failed or cancelled"
    AGENT_DENIED = "Agent permission denials"
    RESEARCH_QUERY = "Research pipelines completed"
    MCP_CALL = "MCP tool calls"
    A2A_CALL = "A2A exchanges"
    TASK_UNFINISHED = "Background tasks failed, cancelled or incomplete"


_CAPACITY = 256
_samples = deque(maxlen=_CAPACITY)
_tokens: dict[str, dict[str, int]] = defaultdict(lambda: {"prompt": 0, "output": 0, "calls": 0})
_lock = Lock()


def record(kind: Metric, seconds: float = 0) -> None:
    with _lock:
        _samples.append((kind, max(0.0, float(seconds))))


def record_tokens(provider: str, prompt_tokens: int = 0, output_tokens: int = 0) -> None:
    name = str(provider or "unknown")[:40]
    with _lock:
        entry = _tokens[name]
        entry["prompt"] += max(0, int(prompt_tokens or 0))
        entry["output"] += max(0, int(output_tokens or 0))
        entry["calls"] += 1


def token_usage() -> dict[str, dict[str, int]]:
    with _lock:
        return {k: dict(v) for k, v in _tokens.items()}


def _p95(durations: list[float]) -> float:
    ordered = sorted(durations)
    idx = min(len(ordered) - 1, max(0, int(round(0.95 * (len(ordered) - 1)))))
    return ordered[idx]


def resource_snapshot() -> dict[str, float | int]:
    """Capture current process CPU/RSS/thread metrics safely."""
    import threading

    info: dict[str, float | int] = {"threads": threading.active_count(), "pid": os.getpid()}
    try:
        import psutil

        proc = psutil.Process(os.getpid())
        mem = proc.memory_info()
        info["rss_mb"] = round(mem.rss / (1024 * 1024), 2)
        info["cpu_percent"] = round(proc.cpu_percent(interval=None), 2)
    except Exception:
        pass
    return info


def summary() -> str:
    with _lock:
        samples = tuple(_samples)
        toks = {k: dict(v) for k, v in _tokens.items()}
    lines = [f"Recent runtime activity · {len(samples)} of {_CAPACITY} samples"]
    for kind in Metric:
        durations = [duration for source, duration in samples if source is kind]
        if durations:
            count = len(durations)
            timing = f" · median {_median(durations) * 1000:.1f} ms" if any(durations) else ""
            if len(durations) >= 5 and any(durations):
                timing += f" · p95 {_p95(durations) * 1000:.1f} ms"
            lines.append(f"{kind.value} · {count}{timing}")
    if not samples:
        lines.append("No activity recorded yet.")
    if toks:
        token_parts = [f"{prov}: {vals['prompt']}+{vals['output']} tok ({vals['calls']} calls)"
                       for prov, vals in sorted(toks.items())]
        lines.append("Tokens · " + " | ".join(token_parts))
    return "\n".join(lines)


def detailed_summary() -> str:
    snap = resource_snapshot()
    parts = [summary()]
    res_line = f"Process · threads {snap['threads']}"
    if "rss_mb" in snap:
        res_line += f" · RSS {snap['rss_mb']} MB · CPU {snap['cpu_percent']}%"
    parts.append(res_line)
    return "\n".join(parts)


async def observe_event(event):
    """Include deliveries in the existing runtime status diagnostics."""
    from core.runtime_events import EventKind

    if event.kind is EventKind.PERMISSION and event.state == "denied":
        record(Metric.AGENT_DENIED)
    elif event.kind is EventKind.RUN and event.state in ("done", "failed", "cancelled"):
        record(Metric.AGENT_DONE if event.state == "done" else Metric.AGENT_UNFINISHED)
    elif event.kind is EventKind.TOOL and event.state == "done":
        record(Metric.TOOL_CALL)
    elif event.kind is EventKind.RESEARCH and event.state == "done":
        record(Metric.RESEARCH_QUERY)
    elif event.kind is EventKind.MODEL and event.state == "cache_hit":
        record(Metric.MODEL_CACHE_HIT)
