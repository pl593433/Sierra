"""Validate and persist historical FYERS candles in Sierra's Trading store."""
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time as clock, timedelta, timezone
import math
import re
import sqlite3

from core.financial_calendar import load_calendar
from core.trading_alerts import FyersMarketData, IST, _request
from core.trading_storage import TRADING_DIR

DB = TRADING_DIR / "historical_market_data.sqlite3"
_SYMBOLS = {"nifty": "NSE:NIFTY50-INDEX", "nifty 50": "NSE:NIFTY50-INDEX",
            "bank nifty": "NSE:NIFTYBANK-INDEX", "banknifty": "NSE:NIFTYBANK-INDEX",
            "sensex": "BSE:SENSEX-INDEX"}
_SYMBOL = re.compile(r"(NSE|BSE):[A-Z0-9&._-]{1,45}-(EQ|INDEX)\Z")


@dataclass(frozen=True)
class Instrument:
    original: str
    symbol: str
    exchange: str
    asset_class: str
    currency: str = "INR"


def resolve_instrument(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 64:
        raise ValueError("Supply a supported NSE or BSE cash symbol.")
    original = value.strip()
    symbol = _SYMBOLS.get(original.casefold(), original.upper())
    match = _SYMBOL.fullmatch(symbol)
    if not match:
        raise ValueError("Unknown instrument. Use an exact FYERS NSE/BSE EQ or INDEX symbol.")
    return Instrument(original, symbol, match[1], "index" if match[2] == "INDEX" else "equity")


def _period(start, end):
    start, end = date.fromisoformat(start), date.fromisoformat(end)
    if start > end or (end - start).days > 365:
        raise ValueError("Supply a range of at most 366 calendar dates.")
    if end >= datetime.now(IST).date():
        raise ValueError("Daily history ends before the current exchange date.")
    return start, end


def normalize(rows, start, end):
    if not isinstance(rows, list) or not rows:
        raise ValueError("Provider returned no historical candles.")
    accepted = {}
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 6:
            raise ValueError("Invalid OHLCV row.")
        stamp, *fields = row
        if type(stamp) is not int or not 0 < stamp <= 4102444800:
            raise ValueError("Invalid provider timestamp.")
        if not start <= datetime.fromtimestamp(stamp, IST).date() <= end:
            raise ValueError("Provider returned a timestamp outside the requested range.")
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in fields):
            raise ValueError("Missing or invalid OHLCV field.")
        opening, high, low, close, volume = fields
        if not 0 < low <= min(opening, close) <= max(opening, close) <= high or volume < 0:
            raise ValueError("Invalid OHLCV range.")
        record = tuple(fields)
        if stamp in accepted and accepted[stamp] != record:
            raise ValueError("Provider returned conflicting duplicate candles.")
        accepted[stamp] = record
    return [(stamp, *accepted[stamp]) for stamp in sorted(accepted)]


def _utc_cutoff(value):
    if value is None:
        return None
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("Provide as_of as an ISO timestamp with a timezone.")
    return stamp.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _write_revisions(db_path, symbol, rows, received=None):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        received = received or datetime.now(timezone.utc).isoformat(timespec="microseconds")
        if not _has_table(db, "candle_revision"):
            db.execute("""CREATE TABLE candle_revision (
                symbol TEXT NOT NULL, stamp INTEGER NOT NULL, open REAL, high REAL,
                low REAL, close REAL, volume REAL, ingested_at TEXT NOT NULL,
                PRIMARY KEY(symbol, stamp, ingested_at))""")
            if _has_table(db, "candle"):
                # The original cache only knew the last retained version. Seed
                # that observation with its original ingestion time.
                db.execute("""INSERT INTO candle_revision
                    SELECT symbol,stamp,open,high,low,close,volume,ingested_at FROM candle""")
        for stamp, *values in rows:
            previous = db.execute("""SELECT open,high,low,close,volume
                FROM candle_revision WHERE symbol=? AND stamp=?
                ORDER BY ingested_at DESC LIMIT 1""", (symbol, stamp)).fetchone()
            if previous != tuple(values):
                db.execute("INSERT INTO candle_revision VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                           (symbol, stamp, *values, received))


def _read_revisions(db, symbol, floor, ceiling, cutoff):
    # Legacy databases remain readable without writes. Once a refresh migrates
    # the cache, earlier versions are selected by the ingestion timestamp.
    table = "candle_revision" if _has_table(db, "candle_revision") else "candle"
    if not _has_table(db, table):
        return []
    return db.execute(f"""SELECT stamp,open,high,low,close,volume,ingested_at FROM (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY stamp ORDER BY ingested_at DESC) AS position
            FROM {table} WHERE symbol=? AND stamp>=? AND stamp<?
            AND (? IS NULL OR ingested_at <= ?)
        ) WHERE position=1 ORDER BY stamp""", (symbol, floor, ceiling, cutoff, cutoff)).fetchall()


def daily(symbol, start, end, *, refresh=False, as_of=None, calendar_file=None, db_path=DB, client=None):
    instrument = resolve_instrument(symbol)
    start, end = _period(start, end)
    cutoff = _utc_cutoff(as_of)
    schedule = load_calendar(calendar_file) if calendar_file is not None else None
    if schedule is not None and (
        schedule.exchange.upper() != instrument.exchange
        or schedule.segment.casefold() != "cash"
        or schedule.zone.key != "Asia/Kolkata"
    ):
        raise ValueError("Use a matching NSE/BSE cash calendar in Asia/Kolkata.")
    if refresh and cutoff is not None:
        raise ValueError("Point-in-time queries read the cache. Refresh separately to record new data.")
    floor = int(datetime.combine(start, clock.min, IST).timestamp())
    ceiling = int(datetime.combine(end + timedelta(days=1), clock.min, IST).timestamp())
    if refresh:
        api = client if client is not None else FyersMarketData()
        reply = _request(api.history, {"symbol": instrument.symbol, "resolution": "D",
                         "date_format": "1", "range_from": start.isoformat(),
                         "range_to": end.isoformat(), "cont_flag": "0"})
        rows = normalize(reply.get("candles"), start, end)
        _write_revisions(db_path, instrument.symbol, rows)
    if not db_path.is_file():
        raise ValueError("No cached observations. Request an explicit historical refresh.")
    with closing(sqlite3.connect(db_path)) as db:
        rows = _read_revisions(db, instrument.symbol, floor, ceiling, cutoff)
    if not rows:
        raise ValueError("No cached observations for this instrument, period, and cutoff.")
    coverage = "Market sessions and corporate-action adjustments are not verified."
    if schedule is not None:
        coverage = schedule.coverage(
            (datetime.fromtimestamp(row[0], IST).date() for row in rows), start, end,
        )
        coverage["corporate_actions_verified"] = False
    return {"provider": "FYERS", "source": "FYERS market-data history",
            "original_symbol": instrument.original, "symbol": instrument.symbol,
            "exchange": instrument.exchange, "asset_class": instrument.asset_class,
            "currency": instrument.currency, "frequency": "daily", "status": "historical",
            "as_of_ingestion_utc": cutoff,
            "version_basis": "Versions observed locally only; not a reconstruction of older provider vintages.",
            "validation": "timestamp_range_ohlcv_and_duplicate_checks",
            "latest_observation_utc": datetime.fromtimestamp(rows[-1][0], timezone.utc).isoformat(),
            "latest_observation_age_seconds": int(datetime.now(timezone.utc).timestamp() - rows[-1][0]),
            "coverage": coverage,
            "columns": ["timestamp_utc_epoch", "open", "high", "low", "close", "volume", "ingested_at_utc"],
            "candles": rows}
