"""Component health, failure classification, crash recovery, idempotency, and graceful shutdown."""

from __future__ import annotations

from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass
from enum import StrEnum
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Callable

from core.security_policy import redact_secrets


class FailureKind(StrEnum):
    TRANSIENT = "transient"
    QUOTA = "quota"
    AUTH = "auth"
    CONFIG = "config"
    CORRUPT = "corrupt"
    TIMEOUT = "timeout"
    PERMISSION = "permission"
    UNKNOWN = "unknown"


def classify_failure(error: BaseException | str) -> FailureKind:
    if isinstance(error, (TimeoutError,)):
        return FailureKind.TIMEOUT
    if isinstance(error, PermissionError):
        return FailureKind.PERMISSION
    if isinstance(error, (ConnectionError, OSError)):
        return FailureKind.TRANSIENT
    msg = str(error or "").lower()
    if any(k in msg for k in ("429", "quota", "resource_exhausted", "rate limit")):
        return FailureKind.QUOTA
    if any(k in msg for k in ("401", "403", "unauthenticated", "api key not valid", "unauthorized")):
        return FailureKind.AUTH
    if any(k in msg for k in ("timeout", "timed out", "deadline")):
        return FailureKind.TIMEOUT
    if any(k in msg for k in ("corrupt", "malformed", "database disk image")):
        return FailureKind.CORRUPT
    if any(k in msg for k in ("config", "missing", "invalid json", "not configured")):
        return FailureKind.CONFIG
    if any(k in msg for k in ("permission", "denied", "blocked")):
        return FailureKind.PERMISSION
    if any(k in msg for k in ("500", "502", "503", "504", "unavailable", "connection")):
        return FailureKind.TRANSIENT
    return FailureKind.UNKNOWN


@dataclass(slots=True)
class ComponentHealth:
    name: str
    status: str = "healthy"  # healthy | degraded | unavailable
    failures: int = 0
    last_failure_kind: str = ""
    last_error: str = ""
    updated_at: float = 0.0
    recovery_attempts: int = 0


class ComponentHealthRegistry:
    """Tracks subsystem availability and performs bounded automatic recovery."""

    def __init__(self, *, max_recovery_attempts: int = 3, cooldown_seconds: float = 30.0) -> None:
        self._lock = threading.RLock()
        self._components: dict[str, ComponentHealth] = {}
        self._recoverers: dict[str, Callable[[], bool]] = {}
        self._last_recovery: dict[str, float] = {}
        self._max_recovery = max(1, int(max_recovery_attempts))
        self._cooldown = max(1.0, float(cooldown_seconds))

    def register(self, name: str, recover: Callable[[], bool] | None = None, *, initial: str = "healthy") -> None:
        with self._lock:
            self._components.setdefault(name, ComponentHealth(name=name, status=initial, updated_at=time.monotonic()))
            if recover is not None:
                self._recoverers[name] = recover

    def report_healthy(self, name: str) -> None:
        with self._lock:
            comp = self._components.setdefault(name, ComponentHealth(name=name))
            comp.status = "healthy"
            comp.failures = 0
            comp.last_failure_kind = ""
            comp.last_error = ""
            comp.recovery_attempts = 0
            comp.updated_at = time.monotonic()

    def report_failure(self, name: str, error: BaseException | str) -> ComponentHealth:
        kind = classify_failure(error)
        with self._lock:
            comp = self._components.setdefault(name, ComponentHealth(name=name))
            comp.failures += 1
            comp.last_failure_kind = kind.value
            comp.last_error = redact_secrets(str(error))[:160]
            comp.status = "unavailable" if comp.failures >= 3 or kind in {FailureKind.AUTH, FailureKind.CORRUPT} else "degraded"
            comp.updated_at = time.monotonic()
            return ComponentHealth(
                name=comp.name, status=comp.status, failures=comp.failures,
                last_failure_kind=comp.last_failure_kind, last_error=comp.last_error,
                updated_at=comp.updated_at, recovery_attempts=comp.recovery_attempts,
            )

    def attempt_recovery(self, name: str) -> bool:
        with self._lock:
            comp = self._components.get(name)
            recover = self._recoverers.get(name)
            if comp is None or recover is None:
                return False
            now = time.monotonic()
            if comp.recovery_attempts >= self._max_recovery:
                return False
            if now - self._last_recovery.get(name, 0.0) < self._cooldown:
                return False
            comp.recovery_attempts += 1
            self._last_recovery[name] = now
        try:
            ok = bool(recover())
        except Exception as exc:
            self.report_failure(name, exc)
            return False
        if ok:
            self.report_healthy(name)
        return ok

    def summary(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                name: {
                    "status": c.status,
                    "failures": c.failures,
                    "last_failure_kind": c.last_failure_kind,
                    "recovery_attempts": c.recovery_attempts,
                }
                for name, c in sorted(self._components.items())
            }


def validate_runtime_config(config_path: Path) -> dict[str, Any]:
    """Read-only configuration sanity check; never alters or resets existing files."""
    if not config_path.exists():
        return {"status": "missing", "warnings": ["Configuration file does not exist yet."]}
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"status": "invalid", "warnings": [f"Configuration is unreadable or invalid JSON: {type(exc).__name__}"]}
    if not isinstance(raw, dict):
        return {"status": "invalid", "warnings": ["Configuration root must be a JSON object."]}
    warnings: list[str] = []
    if "gemini_secondary_models" in raw and not isinstance(raw["gemini_secondary_models"], dict):
        warnings.append("gemini_secondary_models should be an object mapping tier to model list.")
    if "public_model_fallback" in raw and not isinstance(raw["public_model_fallback"], list):
        warnings.append("public_model_fallback should be a list of provider names.")
    if "model_token_budget" in raw and (type(raw["model_token_budget"]) is not int or raw["model_token_budget"] < 0):
        warnings.append("model_token_budget should be a non-negative integer.")
    if "mcp_servers" in raw and not isinstance(raw["mcp_servers"], (list, dict)):
        warnings.append("mcp_servers should be a list or mapping.")
    return {"status": "degraded" if warnings else "ok", "warnings": warnings}


def check_sqlite_integrity(paths: list[Path]) -> dict[str, str]:
    """Run read-only PRAGMA quick_check on existing SQLite databases."""
    results: dict[str, str] = {}
    for db_path in paths:
        if not db_path.is_file():
            results[db_path.name] = "absent"
            continue
        try:
            with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.0)) as conn:
                row = conn.execute("PRAGMA quick_check(1)").fetchone()
                results[db_path.name] = "ok" if row and row[0] == "ok" else str(row)
        except sqlite3.Error as exc:
            results[db_path.name] = f"error:{type(exc).__name__}"
    return results


def recover_interrupted_agent_runs(runs_dir: Path) -> list[str]:
    """Mark unowned 'running'/'queued' checkpoints as 'failed' after an unclean shutdown.

    Never replays side-effecting steps automatically; prepares safe explicit resume.
    """
    if os.name != "posix" or not runs_dir.is_dir():
        return []
    import fcntl
    from core.agent_checkpoints import AgentJournal

    journal = AgentJournal(runs_dir)
    recovered: list[str] = []
    for candidate in sorted(runs_dir.glob("*.json")):
        identifier = candidate.stem
        if len(identifier) != 24:
            continue
        lock_path = runs_dir / f"{identifier}.lock"
        try:
            # Test non-blocking lock without modifying live active runs.
            fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            finally:
                os.close(fd)
            data = journal.load(identifier)
            if data.get("state") in {"running", "queued"}:
                data["state"] = "failed"
                for step_id, step_info in list(data.get("steps", {}).items()):
                    if isinstance(step_info, dict) and step_info.get("state") == "running":
                        step_info["state"] = "failed"
                        step_info["reason"] = "Interrupted by process shutdown before completion."
                journal.save(identifier, data)
                recovered.append(identifier)
        except (OSError, ValueError):
            continue
    return recovered


class IdempotencyLedger:
    """Prevent duplicate execution of externally visible or irreversible actions on retry."""

    def __init__(self, *, capacity: int = 512, ttl_seconds: float = 3600.0) -> None:
        self._entries: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._capacity = max(16, int(capacity))
        self._ttl = max(1.0, float(ttl_seconds))
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        expired = [k for k, (ts, _) in self._entries.items() if now - ts > self._ttl]
        for k in expired:
            del self._entries[k]
        while len(self._entries) > self._capacity:
            self._entries.popitem(last=False)

    def seen(self, key: str) -> str | None:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            item = self._entries.get(key)
            return item[1] if item is not None else None

    def record(self, key: str, outcome_summary: str = "done") -> None:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            self._entries[key] = (now, str(outcome_summary)[:240])
            self._entries.move_to_end(key)


class ShutdownManager:
    """Ordered graceful shutdown and resource cleanup registry."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hooks: list[tuple[str, Callable[[], Any]]] = []
        self._ran = False

    def register(self, name: str, callback: Callable[[], Any]) -> None:
        with self._lock:
            self._hooks.append((name, callback))

    def shutdown(self) -> list[tuple[str, bool]]:
        with self._lock:
            if self._ran:
                return []
            self._ran = True
            hooks = list(reversed(self._hooks))
        outcomes: list[tuple[str, bool]] = []
        for name, cb in hooks:
            try:
                cb()
                outcomes.append((name, True))
            except Exception:
                outcomes.append((name, False))
        return outcomes


__all__ = [
    "ComponentHealth",
    "ComponentHealthRegistry",
    "FailureKind",
    "IdempotencyLedger",
    "ShutdownManager",
    "check_sqlite_integrity",
    "classify_failure",
    "recover_interrupted_agent_runs",
    "validate_runtime_config",
]
