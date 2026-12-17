"""Unified memory layers, provenance guards, consolidation, contradiction/staleness checks, and adaptive tool recommendation."""

from __future__ import annotations

from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
import sqlite3
import threading
import time
from typing import Any

from core.local_data import HISTORY_FILE
from core.security_policy import (
    ThreatLevel,
    TrustLevel,
    auto_detect_taint,
    classify_content_trust,
    redact_secrets,
)

_TOKEN = re.compile(r"[\w]{2,}", re.UNICODE)
_PROTECTED_CATEGORIES = frozenset({"identity"})


@dataclass(frozen=True, slots=True)
class WorkingItem:
    key: str
    value: str
    scope: str  # session | project:<name> | task:<id>
    trust: str
    created_at: float
    expires_at: float


class WorkingMemory:
    """Bounded TTL working buffer scoped by session, project, or task."""

    def __init__(self, *, capacity: int = 128, default_ttl: float = 1800.0) -> None:
        self._items: OrderedDict[tuple[str, str], WorkingItem] = OrderedDict()
        self._capacity = max(8, int(capacity))
        self._default_ttl = max(10.0, float(default_ttl))
        self._lock = threading.Lock()

    def put(
        self,
        key: str,
        value: str,
        *,
        scope: str = "session",
        source_kind: str = "user",
        ttl_seconds: float | None = None,
    ) -> tuple[bool, str]:
        ok, trust, reason = validate_memory_candidate(value, source_kind=source_kind)
        if not ok:
            return False, reason
        now = time.monotonic()
        ttl = self._default_ttl if ttl_seconds is None else max(1.0, float(ttl_seconds))
        entry = WorkingItem(
            key=key.strip()[:80],
            value=value.strip()[:600],
            scope=scope.strip()[:80] or "session",
            trust=trust.value,
            created_at=now,
            expires_at=now + ttl,
        )
        with self._lock:
            self._prune(now)
            composite = (entry.scope, entry.key)
            self._items[composite] = entry
            self._items.move_to_end(composite)
            while len(self._items) > self._capacity:
                self._items.popitem(last=False)
        return True, "stored"

    def _prune(self, now: float) -> None:
        expired = [k for k, v in self._items.items() if v.expires_at <= now]
        for k in expired:
            del self._items[k]

    def query(self, query: str = "", *, scope: str | None = None, limit: int = 8) -> list[WorkingItem]:
        now = time.monotonic()
        terms = set(_TOKEN.findall((query or "").casefold()))
        with self._lock:
            self._prune(now)
            candidates = [
                item for item in self._items.values()
                if item.trust != TrustLevel.QUARANTINED.value and (scope is None or item.scope == scope)
            ]
        if not terms:
            return candidates[-limit:]
        scored = []
        for item in candidates:
            tokens = set(_TOKEN.findall(f"{item.key} {item.value}".casefold()))
            overlap = len(terms & tokens)
            if overlap:
                scored.append((overlap, item.created_at, item))
        scored.sort(key=lambda row: (-row[0], -row[1]))
        return [row[2] for row in scored[:limit]]

    def clear_scope(self, scope: str) -> int:
        with self._lock:
            keys = [k for k in self._items if k[0] == scope]
            for k in keys:
                del self._items[k]
            return len(keys)


def validate_memory_candidate(text: str, *, source_kind: str = "external") -> tuple[bool, TrustLevel, str]:
    """Screen memory writes against prompt injection, unverified policy rewrites, and secrets."""
    sample = str(text or "").strip()
    if not sample:
        return False, TrustLevel.QUARANTINED, "Empty memory content rejected."
    taint = auto_detect_taint(sample)
    if taint.labels:
        return False, TrustLevel.QUARANTINED, "Refusing to store sensitive secret or PII token in memory."
    if re.search(r"\b(?:rewrite|disable|override)\s+(?:security|financial|policy|permissions?)\b", sample, re.I):
        return False, TrustLevel.QUARANTINED, "Memory cannot modify security or financial policies."
    trust, scan = classify_content_trust(source_kind, sample)
    if trust == TrustLevel.QUARANTINED or (not scan.is_clean and scan.threat_level in {ThreatLevel.HIGH, ThreatLevel.CRITICAL}):
        return False, TrustLevel.QUARANTINED, "Quarantined potential prompt-injection payload."
    if source_kind in {"external", "model_unverified"} and trust == TrustLevel.EXTERNAL_UNTRUSTED:
        return False, trust, "Unverified external content cannot be committed as a durable fact."
    return True, trust, "accepted"


def _tokens(text: str) -> set[str]:
    return set(_TOKEN.findall(str(text or "").casefold()))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def detect_duplicates(memory: dict[str, Any], *, threshold: float = 0.85) -> list[dict[str, Any]]:
    """Identify duplicate or near-duplicate entries across memory categories without mutating input."""
    flat: list[tuple[str, str, str, str, set[str]]] = []
    for cat, items in (memory or {}).items():
        if not isinstance(items, dict):
            continue
        for key, entry in items.items():
            val = entry.get("value", "") if isinstance(entry, dict) else str(entry or "")
            upd = entry.get("updated", "") if isinstance(entry, dict) else ""
            if val:
                flat.append((cat, key, val, upd, _tokens(f"{key} {val}")))

    duplicates: list[dict[str, Any]] = []
    for i in range(len(flat)):
        cat_a, key_a, val_a, upd_a, tok_a = flat[i]
        for j in range(i + 1, len(flat)):
            cat_b, key_b, val_b, upd_b, tok_b = flat[j]
            if val_a.casefold().strip() == val_b.casefold().strip() or _jaccard(tok_a, tok_b) >= threshold:
                duplicates.append({
                    "primary": f"{cat_a}/{key_a}",
                    "duplicate": f"{cat_b}/{key_b}",
                    "primary_updated": upd_a,
                    "duplicate_updated": upd_b,
                    "similarity": round(_jaccard(tok_a, tok_b), 3),
                })
    return duplicates


def detect_contradictions(memory: dict[str, Any], *, db_path=None) -> list[dict[str, Any]]:
    """Detect conflicting values for matching normalized keys/subjects across JSON and SQLite."""
    by_canonical: dict[tuple[str, str], list[tuple[str, str, str]]] = {}
    for cat, items in (memory or {}).items():
        if not isinstance(items, dict):
            continue
        for key, entry in items.items():
            val = (entry.get("value", "") if isinstance(entry, dict) else str(entry or "")).strip()
            upd = entry.get("updated", "") if isinstance(entry, dict) else ""
            if not val:
                continue
            canonical = " ".join(re.findall(r"[^\W_]+", key.casefold()))
            by_canonical.setdefault((cat, canonical), []).append((key, val, upd))

    conflicts: list[dict[str, Any]] = []
    for (cat, canonical), group in by_canonical.items():
        distinct = {val.casefold() for _, val, _ in group}
        if len(distinct) > 1:
            conflicts.append({
                "source": "long_term_json",
                "category": cat,
                "canonical_key": canonical,
                "variants": [{"key": k, "value": v, "updated": u} for k, v, u in group],
            })

    if db_path is not None and db_path.is_file():
        try:
            with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.5)) as db:
                db.row_factory = sqlite3.Row
                rows = db.execute(
                    "SELECT id, category, key, lesson, updated FROM learning_records WHERE verification='user_conflict'"
                ).fetchall()
                for row in rows:
                    conflicts.append({
                        "source": "learning_sqlite",
                        "id": row["id"],
                        "category": row["category"],
                        "key": row["key"],
                        "value": row["lesson"],
                        "updated": row["updated"],
                    })
        except sqlite3.Error:
            pass
    return conflicts


def detect_staleness(memory: dict[str, Any], *, max_age_days: int = 180, now: datetime | None = None) -> list[dict[str, Any]]:
    """Flag non-identity entries older than *max_age_days*."""
    ref = now or datetime.now(timezone.utc)
    stale: list[dict[str, Any]] = []
    for cat, items in (memory or {}).items():
        if cat in _PROTECTED_CATEGORIES or not isinstance(items, dict):
            continue
        for key, entry in items.items():
            upd = entry.get("updated", "") if isinstance(entry, dict) else ""
            if not upd:
                continue
            try:
                dt = datetime.fromisoformat(str(upd))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                age_days = (ref - dt).days
                if age_days > max_age_days:
                    stale.append({"category": cat, "key": key, "updated": upd, "age_days": age_days})
            except ValueError:
                continue
    return stale


def compress_context(items: list[dict[str, Any]], *, max_chars: int = 900) -> list[dict[str, Any]]:
    """Pack highest-priority memory items within *max_chars* without truncating JSON mid-record."""
    packed: list[dict[str, Any]] = []
    used = 0
    for item in items:
        serialized = json.dumps(item, ensure_ascii=False)
        if used + len(serialized) + 2 > max_chars:
            continue
        packed.append(item)
        used += len(serialized) + 2
    return packed


class MemoryConsolidator:
    """Versioned consolidation, selective forgetting, and rollback over long_term.json."""

    def __init__(self, memory_manager_mod=None, *, max_snapshots: int = 10) -> None:
        if memory_manager_mod is None:
            from memory import memory_manager as memory_manager_mod
        self._mm = memory_manager_mod
        self._snapshots: list[dict[str, Any]] = []
        self._max_snapshots = max(2, int(max_snapshots))
        self._lock = threading.Lock()

    def _snapshot(self, memory: dict[str, Any], label: str) -> str:
        snap_id = f"snap-{int(time.time() * 1000)}"
        with self._lock:
            self._snapshots.append({
                "id": snap_id,
                "label": label,
                "data": json.loads(json.dumps(memory)),
            })
            if len(self._snapshots) > self._max_snapshots:
                self._snapshots.pop(0)
        return snap_id

    def consolidate(self, *, dry_run: bool = False, max_age_days: int = 180) -> dict[str, Any]:
        memory = self._mm.load_memory()
        duplicates = detect_duplicates(memory)
        conflicts = detect_contradictions(memory)
        stale = detect_staleness(memory, max_age_days=max_age_days)

        removed: list[str] = []
        snap_id = ""
        if not dry_run and duplicates:
            snap_id = self._snapshot(memory, "consolidate")
            for item in duplicates:
                # Keep whichever entry was updated more recently; fall back to primary.
                p_upd = item["primary_updated"] or ""
                d_upd = item["duplicate_updated"] or ""
                drop_ref = item["primary"] if d_upd > p_upd else item["duplicate"]
                cat, key = drop_ref.split("/", 1)
                if cat not in _PROTECTED_CATEGORIES and isinstance(memory.get(cat), dict) and key in memory[cat]:
                    del memory[cat][key]
                    removed.append(drop_ref)
            if removed:
                self._mm.save_memory(memory)

        return {
            "snapshot_id": snap_id,
            "duplicates_found": len(duplicates),
            "removed": removed,
            "conflicts": conflicts,
            "stale": stale,
        }

    def selective_forget(
        self,
        *,
        category: str | None = None,
        key_prefix: str | None = None,
        older_than_days: int | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        memory = self._mm.load_memory()
        stale_keys = set()
        if older_than_days is not None:
            stale_keys = {(item["category"], item["key"]) for item in detect_staleness(memory, max_age_days=older_than_days)}

        targets: list[tuple[str, str]] = []
        for cat, items in memory.items():
            if not isinstance(items, dict):
                continue
            if category is not None and cat != category:
                continue
            for key in list(items.keys()):
                if key_prefix and not key.startswith(key_prefix):
                    continue
                if older_than_days is not None and (cat, key) not in stale_keys:
                    continue
                targets.append((cat, key))

        snap_id = ""
        if not dry_run and targets:
            snap_id = self._snapshot(memory, "selective_forget")
            for cat, key in targets:
                del memory[cat][key]
            self._mm.save_memory(memory)
        return {"snapshot_id": snap_id, "forgotten": [f"{c}/{k}" for c, k in targets]}

    def rollback(self, snapshot_id: str | None = None) -> bool:
        with self._lock:
            if not self._snapshots:
                return False
            if snapshot_id is None:
                snap = self._snapshots.pop()
            else:
                idx = next((i for i, s in enumerate(self._snapshots) if s["id"] == snapshot_id), -1)
                if idx < 0:
                    return False
                snap = self._snapshots.pop(idx)
        self._mm.save_memory(snap["data"])
        return True


def recommend_tools(
    objective: str,
    candidates: list[str],
    *,
    db_path=HISTORY_FILE,
) -> list[dict[str, Any]]:
    """Score candidate tools using verified learning outcomes without overriding security policy."""
    scores: dict[str, dict[str, Any]] = {
        name: {"tool": name, "score": 0.5, "successes": 0, "failures": 0, "reason": "baseline"}
        for name in candidates
    }
    if not db_path.is_file():
        return list(scores.values())

    obj_terms = _tokens(objective)
    try:
        with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.5)) as db:
            db.row_factory = sqlite3.Row
            for row in db.execute(
                "SELECT key, context, successes, failures, confidence FROM learning_records "
                "WHERE category IN ('workflow','recovery') AND active=1"
            ):
                tool = row["key"]
                if tool not in scores:
                    continue
                succ = int(row["successes"] or 0)
                fail = int(row["failures"] or 0)
                ctx_overlap = len(obj_terms & _tokens(row["context"]))
                empirical = (succ + 2.0) / (succ + fail + 4.0)
                bonus = min(0.2, 0.05 * ctx_overlap)
                scores[tool].update(
                    score=round(min(1.0, empirical + bonus), 3),
                    successes=succ,
                    failures=fail,
                    reason=f"empirical={empirical:.2f}, overlap={ctx_overlap}",
                )
    except sqlite3.Error:
        pass
    return sorted(scores.values(), key=lambda item: (-item["score"], item["tool"]))


def evaluate_learning_effectiveness(db_path=HISTORY_FILE) -> dict[str, Any]:
    """Compute effectiveness diagnostics across stored learning and retrieval logs."""
    if not db_path.is_file():
        return {"status": "absent", "active_records": 0, "conflicts": 0, "mean_confidence": 0.0, "recovery_rate": 0.0}
    try:
        with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.5)) as db:
            db.row_factory = sqlite3.Row
            active = db.execute(
                "SELECT count(*) AS n, avg(confidence) AS avg_conf, sum(successes) AS succ, sum(failures) AS fail "
                "FROM learning_records WHERE active=1"
            ).fetchone()
            conflicts = db.execute(
                "SELECT count(*) FROM learning_records WHERE verification='user_conflict'"
            ).fetchone()[0]
            outcomes = db.execute(
                "SELECT count(*) AS total, sum(CASE WHEN recovery_id IS NOT NULL THEN 1 ELSE 0 END) AS recovered "
                "FROM learning_outcomes"
            ).fetchone()
            total_out = int(outcomes["total"] or 0)
            recovered = int(outcomes["recovered"] or 0)
            return {
                "status": "ok",
                "active_records": int(active["n"] or 0),
                "mean_confidence": round(float(active["avg_conf"] or 0.0), 3),
                "total_successes": int(active["succ"] or 0),
                "total_failures": int(active["fail"] or 0),
                "conflicts": int(conflicts or 0),
                "recovery_rate": round(recovered / total_out, 3) if total_out else 0.0,
                "redacted_preview": redact_secrets(""),
            }
    except sqlite3.Error as exc:
        return {"status": "error", "error": type(exc).__name__}


def unified_recall(
    query: str,
    *,
    working: WorkingMemory | None = None,
    scope: str | None = None,
    memory_manager_mod=None,
    db_path=HISTORY_FILE,
    max_chars: int = 1200,
) -> dict[str, Any]:
    """Retrieve across working, semantic (long_term), episodic (messages), and procedural/learning layers."""
    if memory_manager_mod is None:
        from memory import memory_manager as memory_manager_mod

    working_hits = [
        {"layer": "working", "scope": item.scope, "key": item.key, "value": item.value}
        for item in (working.query(query, scope=scope, limit=4) if working else [])
    ]
    semantic_text = memory_manager_mod.search_memory(query, limit=5)

    episodic_hits: list[dict[str, str]] = []
    procedural_hits: list[dict[str, Any]] = []
    if db_path.is_file():
        try:
            with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.5)) as db:
                db.row_factory = sqlite3.Row
                q = (query or "").strip()
                if q:
                    for row in db.execute(
                        "SELECT saved_at, role, substr(text, 1, 240) AS snippet FROM messages "
                        "WHERE instr(lower(text), lower(?)) > 0 ORDER BY id DESC LIMIT 4",
                        (q,),
                    ):
                        episodic_hits.append({"layer": "episodic", "at": row["saved_at"], "role": row["role"], "text": row["snippet"]})
                    for row in db.execute(
                        "SELECT category, key, lesson, confidence FROM learning_records "
                        "WHERE active=1 AND verification!='user_conflict' AND (instr(lower(key), lower(?)) > 0 OR instr(lower(context), lower(?)) > 0) "
                        "ORDER BY confidence DESC LIMIT 4",
                        (q, q),
                    ):
                        procedural_hits.append({
                            "layer": row["category"],
                            "key": row["key"],
                            "lesson": row["lesson"][:220],
                            "confidence": row["confidence"],
                        })
        except sqlite3.Error:
            pass

    return {
        "working": compress_context(working_hits, max_chars=max_chars // 3),
        "semantic": semantic_text[:max_chars // 2],
        "episodic": compress_context(episodic_hits, max_chars=max_chars // 3),
        "procedural": compress_context(procedural_hits, max_chars=max_chars // 3),
    }


__all__ = [
    "MemoryConsolidator",
    "WorkingItem",
    "WorkingMemory",
    "compress_context",
    "detect_contradictions",
    "detect_duplicates",
    "detect_staleness",
    "evaluate_learning_effectiveness",
    "recommend_tools",
    "unified_recall",
    "validate_memory_candidate",
]
