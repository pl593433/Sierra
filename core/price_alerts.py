"""Persistent, one-shot FYERS index price alerts based on completed candles."""

from contextlib import contextmanager
from datetime import datetime
import sqlite3

from core.trading_alerts import AlertUnavailable, FyersMarketData, IST, _number, _request
from core.trading_storage import PRICE_ALERTS_DIR

DATABASE = PRICE_ALERTS_DIR / "price-alerts.sqlite3"
NIFTY = "NSE:NIFTY50-INDEX"
DIRECTIONS = {"above", "below"}


@contextmanager
def _database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS levels (
                    id INTEGER PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    level REAL NOT NULL,
                    first_candle INTEGER NOT NULL,
                    session_end INTEGER NOT NULL,
                    checked INTEGER,
                    triggered INTEGER,
                    price REAL,
                    cancelled INTEGER NOT NULL DEFAULT 0,
                    announced INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(symbol, direction, level, session_end)
                )
            """)
            yield db
    finally:
        db.close()


def _session(now):
    local = now.astimezone(IST)
    start = local.replace(hour=9, minute=15, second=0, microsecond=0)
    end = local.replace(hour=15, minute=30, second=0, microsecond=0)
    return int(start.timestamp()), int(end.timestamp())


def save_levels(conditions, now=None):
    local = (now or datetime.now(IST)).astimezone(IST)
    start, end = _session(local)
    first = max(start, int(local.timestamp()) // 60 * 60)
    if local.weekday() >= 5 or first >= end:
        raise AlertUnavailable("Nifty price alerts are for the current regular trading session. The session has ended.")
    normalized = []
    for direction, target in conditions:
        level = _number(target)
        if direction not in DIRECTIONS or level is None or level <= 0:
            raise AlertUnavailable("Specify a positive Nifty level and direction, above or below.")
        normalized.append((direction, level))
    saved = []
    with _database() as db:
        for direction, level in normalized:
            db.execute("""
                INSERT INTO levels(symbol, direction, level, first_candle, session_end) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(symbol, direction, level, session_end) DO UPDATE
                SET first_candle = excluded.first_candle, cancelled = 0, checked = NULL,
                    triggered = NULL, price = NULL, announced = 0
                WHERE levels.cancelled = 1
            """, (NIFTY, direction, level, first, end))
            row = db.execute("""
                SELECT * FROM levels WHERE symbol = ? AND direction = ? AND level = ? AND session_end = ?
            """, (NIFTY, direction, level, end)).fetchone()
            saved.append(row)
    return saved


def current_levels(now=None):
    _, end = _session(now or datetime.now(IST))
    with _database() as db:
        return db.execute("SELECT * FROM levels WHERE session_end = ? ORDER BY id", (end,)).fetchall()


def cancel_level(identifier):
    with _database() as db:
        updated = db.execute(
            "UPDATE levels SET cancelled = 1 WHERE id = ? AND triggered IS NULL AND cancelled = 0",
            (identifier,),
        ).rowcount
    return bool(updated)


def _candles(client, first, last):
    result = _request(client.history, {
        "symbol": NIFTY, "resolution": "1", "date_format": "0",
        "range_from": str(first), "range_to": str(last + 59), "cont_flag": "0",
    })
    rows = {}
    for row in result.get("candles", []):
        if isinstance(row, list) and len(row) >= 5 and type(row[0]) is int and first <= row[0] <= last:
            close = _number(row[4])
            if close is not None and close > 0:
                rows[row[0]] = close
    return rows


def check_levels(now=None, client=None):
    local = (now or datetime.now(IST)).astimezone(IST)
    start, end = _session(local)
    last = min(end - 60, (int(local.timestamp()) - 5) // 60 * 60 - 60)
    if local.weekday() >= 5 or last < start:
        return
    with _database() as db:
        alerts = db.execute("""
            SELECT * FROM levels WHERE session_end = ? AND cancelled = 0 AND triggered IS NULL
                AND first_candle <= ? AND (checked IS NULL OR checked < ?)
        """, (end, last, last)).fetchall()
    if not alerts:
        return

    starts = {row["id"]: row["checked"] + 60 if row["checked"] is not None else row["first_candle"]
              for row in alerts}
    candles = _candles(client if client is not None else FyersMarketData(), min(starts.values()), last)
    incomplete = False
    with _database() as db:
        for row in alerts:
            last_checked = row["checked"]
            triggered, price = None, None
            for stamp in range(starts[row["id"]], last + 1, 60):
                if stamp not in candles:
                    incomplete = True
                    break
                close = candles[stamp]
                last_checked = stamp
                matched = close > row["level"] if row["direction"] == "above" else close < row["level"]
                if matched:
                    triggered, price = stamp + 60, close
                    break
            db.execute("""
                UPDATE levels SET checked = ?, triggered = ?, price = ?
                WHERE id = ? AND first_candle = ? AND cancelled = 0 AND triggered IS NULL AND checked IS ?
            """, (last_checked, triggered, price, row["id"], row["first_candle"], row["checked"]))
    if incomplete:
        raise AlertUnavailable("FYERS has not returned all completed Nifty candles yet. Sierra will retry.")


def pending_notifications():
    with _database() as db:
        return db.execute(
            "SELECT * FROM levels WHERE triggered IS NOT NULL AND announced = 0 ORDER BY triggered, id"
        ).fetchall()


def mark_announced(identifier):
    with _database() as db:
        db.execute("UPDATE levels SET announced = 1 WHERE id = ?", (identifier,))


def clock(epoch):
    return datetime.fromtimestamp(epoch, IST).strftime("%H:%M IST")


def describe(row, now=None):
    label = f"#{row['id']} Nifty {row['direction']} {row['level']:,.2f}"
    if row["triggered"] is not None:
        return f"{label} · triggered at {clock(row['triggered'])}, one-minute close {row['price']:,.2f}"
    if row["cancelled"]:
        return f"{label} · cancelled"
    verified = f" · checked through {clock(row['checked'] + 60)}" if row["checked"] is not None else " · awaiting first FYERS check"
    status = "session ended" if (now or datetime.now(IST)).timestamp() >= row["session_end"] else "saved"
    return f"{label} · {status}{verified}"
