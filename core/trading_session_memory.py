"""Active Trading Session Memory with SQLite persistence and provenance separation.

Stores structured session state only (never raw screenshots or credential blobs)
across separated provenance categories: user_reported, screen_observed,
broker_verified, market_data, inferred, and unknown. On restart, restores
same-day continuity while marking prior open positions as requiring verification,
and never assumes yesterday's position is still open today.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

from core.trading_alerts import IST
from core.trading_storage import STRATEGY_ALERTS_DIR

SESSION_DB = STRATEGY_ALERTS_DIR / "trading_session_memory.sqlite3"

PROVENANCE_CATEGORIES = (
    "user_reported",
    "screen_observed",
    "broker_verified",
    "market_data",
    "inferred",
    "unknown",
)


def _ist_date_str(epoch: int | None = None) -> str:
    dt = datetime.fromtimestamp(time.time() if epoch is None else epoch, IST)
    return dt.strftime("%Y-%m-%d")


def _empty_session(session_date: str, now: int) -> dict[str, Any]:
    return {
        "session_id": f"session-{session_date}-{now}",
        "session_date": session_date,
        "started_at": now,
        "updated_at": now,
        "observed_instruments": {},
        "chart_registry": [],
        "positions": [],
        "user_actions": [],
        "verified_events": [],
        "current_strategy": None,
        "setup_conditions": {},
        "market_observations": {},
        "recent_warnings": [],
        "previous_analyses": {},
        "pending_uncertainties": [],
        "conversation_references": [],
        "corrections": [],
        "provenance": {cat: [] for cat in PROVENANCE_CATEGORIES},
        "source_timestamps": {},
    }


class TradingSessionMemory:
    """Structured active-session persistence using local SQLite."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else SESSION_DB
        self._state: dict[str, Any] = _empty_session(_ist_date_str(), int(time.time()))
        self._restored_from_restart = False
        self._db_lock = threading.RLock()
        self._dirty = False
        self._critical_dirty = False
        self._last_saved_monotonic = 0.0
        self._min_noncritical_save_interval = 15.0

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.db_path, timeout=3.0)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.Error:
            pass
        db.execute(
            """CREATE TABLE IF NOT EXISTS trading_sessions (
                session_date TEXT PRIMARY KEY,
                updated_at INTEGER NOT NULL,
                payload TEXT NOT NULL
            )"""
        )
        return db

    def load_or_restore(self, *, now: int | None = None) -> dict[str, Any]:
        """Restore same-day trading session; never carry yesterday's positions as open today."""
        stamp = int(time.time()) if now is None else int(now)
        today = _ist_date_str(stamp)
        try:
            if not self.db_path.is_file():
                self._state = _empty_session(today, stamp)
                return self._state
            with closing(self._connect()) as db:
                row = db.execute(
                    "SELECT payload FROM trading_sessions WHERE session_date = ?",
                    (today,),
                ).fetchone()
        except (OSError, sqlite3.Error, ValueError):
            self._state = _empty_session(today, stamp)
            return self._state

        if row:
            try:
                loaded = json.loads(row[0])
                if isinstance(loaded, dict) and loaded.get("session_date") == today:
                    self._state = {**_empty_session(today, stamp), **loaded}
                    # Mark previously open positions as requiring fresh verification after restart
                    for pos in self._state.get("positions", []):
                        if pos.get("is_open") or pos.get("status") in {
                            "ENTRY_REPORTED",
                            "ENTRY_PENDING_VERIFICATION",
                            "POSITION_OPEN",
                            "POSITION_INCREASED",
                            "POSITION_REDUCED",
                            "PARTIALLY_CLOSED",
                            "EXIT_PENDING",
                        }:
                            pos["needs_verification"] = True
                            if pos.get("verification_confidence") == "confirmed":
                                pos["verification_confidence"] = "stale_pending_reverification"
                    self._restored_from_restart = True
                    return self._state
            except (ValueError, TypeError):
                pass

        # Previous-day session exists or no entry for today -> start clean today without yesterday's open trades!
        self._state = _empty_session(today, stamp)
        self._restored_from_restart = False
        return self._state

    def save(self, *, now: int | None = None, force: bool = True) -> bool:
        with self._db_lock:
            now_mono = time.monotonic()
            if not force and not self._critical_dirty:
                if not self._dirty:
                    return True
                if (now_mono - self._last_saved_monotonic) < self._min_noncritical_save_interval:
                    return True
            stamp = int(time.time()) if now is None else int(now)
            today = _ist_date_str(stamp)
            if self._state.get("session_date") != today:
                self._state = _empty_session(today, stamp)
            self._state["updated_at"] = stamp
            try:
                payload = json.dumps(self._state, ensure_ascii=False, allow_nan=False)
                with closing(self._connect()) as db, db:
                    db.execute(
                        "INSERT OR REPLACE INTO trading_sessions(session_date, updated_at, payload) VALUES (?, ?, ?)",
                        (today, stamp, payload),
                    )
                self._dirty = False
                self._critical_dirty = False
                self._last_saved_monotonic = now_mono
                return True
            except (OSError, sqlite3.Error, ValueError, TypeError):
                return False

    @property
    def state(self) -> dict[str, Any]:
        return self._state

    @property
    def restored_from_restart(self) -> bool:
        return self._restored_from_restart

    def ensure_today(self, *, now: int | None = None) -> None:
        stamp = int(time.time()) if now is None else int(now)
        today = _ist_date_str(stamp)
        if self._state.get("session_date") != today:
            self._state = _empty_session(today, stamp)

    def add_provenance_item(self, category: str, summary: str, *, source_ts: int | None = None, meta: dict[str, Any] | None = None) -> None:
        if category not in PROVENANCE_CATEGORIES:
            category = "unknown"
        ts = int(time.time()) if source_ts is None else int(source_ts)
        self.ensure_today(now=ts)
        bucket = self._state["provenance"].setdefault(category, [])
        if bucket and bucket[-1].get("summary") == summary[:220] and (ts - int(bucket[-1].get("at") or 0)) < 15:
            self._state["source_timestamps"][category] = ts
            self._dirty = True
            return
        bucket.append({"at": ts, "summary": summary[:220], **({"meta": meta} if meta else {})})
        if len(bucket) > 40:
            del bucket[:-40]
        self._state["source_timestamps"][category] = ts
        self._dirty = True

    def record_instrument(self, instrument: str, details: dict[str, Any], *, observed_at: int | None = None) -> None:
        ts = int(time.time()) if observed_at is None else int(observed_at)
        self.ensure_today(now=ts)
        prev = self._state["observed_instruments"].get(instrument)
        if prev and prev.get("symbol") == details.get("symbol") and prev.get("type") == details.get("type"):
            prev["last_seen"] = ts
            self._dirty = True
            return
        self._state["observed_instruments"][instrument] = {**details, "last_seen": ts}
        self._dirty = True
        self._critical_dirty = True

    def update_charts(self, charts_snapshot: list[dict[str, Any]], *, observed_at: int | None = None) -> None:
        ts = int(time.time()) if observed_at is None else int(observed_at)
        self.ensure_today(now=ts)
        prev_sig = [(c.get("chart_id"), c.get("instrument"), c.get("timeframe"), c.get("spatial_location"), c.get("identity_status")) for c in self._state.get("chart_registry") or []]
        new_sig = [(c.get("chart_id"), c.get("instrument"), c.get("timeframe"), c.get("spatial_location"), c.get("identity_status")) for c in charts_snapshot]
        self._state["chart_registry"] = list(charts_snapshot)
        self._state["source_timestamps"]["screen_observed"] = ts
        self._dirty = True
        if prev_sig != new_sig:
            self._critical_dirty = True

    def update_positions(self, positions_snapshot: list[dict[str, Any]], *, observed_at: int | None = None) -> None:
        ts = int(time.time()) if observed_at is None else int(observed_at)
        self.ensure_today(now=ts)
        prev_sig = [(p.get("position_id"), p.get("status"), p.get("remaining_quantity"), p.get("current_stop_loss"), p.get("target"), p.get("realized_pnl")) for p in self._state.get("positions") or []]
        new_sig = [(p.get("position_id"), p.get("status"), p.get("remaining_quantity"), p.get("current_stop_loss"), p.get("target"), p.get("realized_pnl")) for p in positions_snapshot]
        self._state["positions"] = list(positions_snapshot)
        self._dirty = True
        if prev_sig != new_sig:
            self._critical_dirty = True

    def record_event(self, event: dict[str, Any], *, verified: bool = False) -> None:
        ts = int(event.get("timestamp") or time.time())
        self.ensure_today(now=ts)
        target_list = self._state["verified_events"] if verified else self._state["user_actions"]
        target_list.append(event)
        if len(target_list) > 80:
            del target_list[:-80]
        cat = "broker_verified" if verified else "user_reported"
        self.add_provenance_item(cat, event.get("summary") or event.get("event_type", ""), source_ts=ts)
        self._dirty = True
        self._critical_dirty = True

    def record_analysis(self, instrument: str, analysis_summary: dict[str, Any], *, observed_at: int | None = None) -> None:
        ts = int(time.time()) if observed_at is None else int(observed_at)
        self.ensure_today(now=ts)
        self._state["previous_analyses"][instrument] = {**analysis_summary, "observed_at": ts}
        self._dirty = True

    def record_warning(self, kind: str, message: str, *, observed_at: int | None = None) -> None:
        ts = int(time.time()) if observed_at is None else int(observed_at)
        self.ensure_today(now=ts)
        self._state["recent_warnings"].append({"at": ts, "kind": kind, "message": message[:240]})
        if len(self._state["recent_warnings"]) > 30:
            del self._state["recent_warnings"][:-30]
        self._dirty = True

    def set_uncertainties(self, items: list[str]) -> None:
        deduped = list(dict.fromkeys(items))[:20]
        if self._state.get("pending_uncertainties") != deduped:
            self._state["pending_uncertainties"] = deduped
            self._dirty = True

    def record_conversation_ref(self, speaker: str, note: str, *, observed_at: int | None = None) -> None:
        ts = int(time.time()) if observed_at is None else int(observed_at)
        self.ensure_today(now=ts)
        self._state["conversation_references"].append({"at": ts, "speaker": speaker, "note": note[:200]})
        if len(self._state["conversation_references"]) > 30:
            del self._state["conversation_references"][:-30]
        self._dirty = True

    def record_correction(self, detail: str, *, observed_at: int | None = None) -> None:
        ts = int(time.time()) if observed_at is None else int(observed_at)
        self.ensure_today(now=ts)
        self._state["corrections"].append({"at": ts, "detail": detail[:220]})
        if len(self._state["corrections"]) > 20:
            del self._state["corrections"][:-20]
        self._dirty = True
        self._critical_dirty = True

    def has_open_or_reported_position(self) -> bool:
        return any(
            p.get("is_open") or p.get("status") in {
                "ENTRY_REPORTED", "ENTRY_PENDING_VERIFICATION", "POSITION_OPEN",
                "POSITION_INCREASED", "POSITION_REDUCED", "PARTIALLY_CLOSED", "EXIT_PENDING",
            }
            for p in self._state.get("positions", [])
        )
