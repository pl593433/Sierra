"""Point-in-time split prices and cash total returns for supplied raw equity bars."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
import math
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from core.financial_analysis import number
from core.financial_calendar import iso_day, utc_instant


def _label(value, what, limit=200):
    if not isinstance(value, str) or not 0 < len(value) <= limit or value != value.strip() or not value.isprintable():
        raise ValueError(f"Supply a printable {what} of at most {limit} characters.")
    return value


def _fields(row, names, label):
    if not isinstance(row, dict) or row.keys() != set(names.split()):
        raise ValueError(f"{label} requires fields {names}.")


def _positive(value, label, *, allow_zero=False):
    value = number(value, label)
    if not (1e-12 <= value <= 1e12 or allow_zero and value == 0):
        raise ValueError(f"{label} is outside the supported range.")
    return value


@dataclass(frozen=True, slots=True)
class Bar:
    known_at: datetime
    prices: tuple
    volume: float


@dataclass(frozen=True, slots=True)
class Event:
    ex_date: date
    known_at: datetime
    event_type: str
    status: str
    value: float
    source: str


def _select(history, key, revision, available):
    previous = history.get(key)
    if previous is None or revision.known_at > previous.known_at:
        history[key] = revision
    elif revision.known_at == previous.known_at and revision != previous:
        raise ValueError(f"Conflicting {available} at the same availability timestamp.")


def _bars_as_of(rows, cutoff, zone):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 3000:
        raise ValueError("Supply 1–3,000 unadjusted bar observations including revisions.")
    by_day, by_version = {}, {}
    for row in rows:
        _fields(row, "session_date known_at open high low close volume", "Bar")
        day, known = iso_day(row["session_date"]), utc_instant(row["known_at"])
        if known.astimezone(zone).date() < day:
            raise ValueError("A bar cannot be known before its exchange-local session date.")
        if known > cutoff:
            continue
        opening, high, low, close = (_positive(row[key], "Bar price")
                                     for key in ("open", "high", "low", "close"))
        volume = _positive(row["volume"], "Volume", allow_zero=True)
        if not low <= min(opening, close) <= max(opening, close) <= high:
            raise ValueError("Invalid bar high or low.")
        record = Bar(known, (opening, high, low, close), volume)
        _select(by_version, (day, known), record, "bar data")
        _select(by_day, day, record, "bar data")
    if not 1 <= len(by_day) <= 366:
        raise ValueError("The cutoff must contain 1–366 distinct bar sessions.")
    return by_day


def _events_as_of(log, cutoff, first, last):
    start, end = iso_day(log["covered_from"]), iso_day(log["covered_through"])
    if not start <= first <= last <= end or utc_instant(log["coverage_known_at"]) > cutoff:
        raise ValueError("The supplied action coverage is unavailable at the cutoff for the full bar range.")
    rows = log["events"]
    if not isinstance(rows, list) or len(rows) > 2000:
        raise ValueError("Supply up to 2,000 action records including revisions.")
    by_id, by_version = {}, {}
    for row in rows:
        _fields(row, "event_id ex_date known_at type status value source", "Event")
        key = _label(row["event_id"], "event ID", 100)
        known = utc_instant(row["known_at"])
        if known > cutoff:
            continue
        ex_date = iso_day(row["ex_date"])
        if not start <= ex_date <= end:
            raise ValueError("Corporate-action ex-date lies outside its stated coverage.")
        kind, status = row["type"], row["status"]
        if kind not in ("split", "cash_dividend") or status not in ("active", "cancelled"):
            raise ValueError("Only active or cancelled splits and cash dividends are supported.")
        source = _label(row["source"], "event source")
        value = _positive(row["value"], "Event value", allow_zero=status == "cancelled")
        if status == "cancelled" and value != 0:
            raise ValueError("A cancelled event must carry zero value.")
        record = Event(ex_date, known, kind, status, value, source)
        _select(by_version, (key, known), record, "events")
        _select(by_id, key, record, "events")
    return {key: event for key, event in by_id.items()
            if event.status == "active" and first <= event.ex_date <= last}


def adjust_supplied(instrument, raw_source, bar_price_basis, bars, action_log, as_of, calendar=None):
    """Return explicit raw and split-adjusted fields with an observed-session total return."""
    _fields(instrument, "instrument_id symbol exchange currency timezone", "Instrument")
    for key in instrument:
        _label(instrument[key], key, 80)
    currency = instrument["currency"]
    if len(currency) != 3 or not currency.isascii() or not currency.isupper() or not currency.isalpha():
        raise ValueError("Currency must be a three-letter uppercase code.")
    source = _label(raw_source, "raw bar source")
    if bar_price_basis != "unadjusted":
        raise ValueError("Supply only candles explicitly identified as unadjusted in the source.")
    try:
        zone = ZoneInfo(instrument["timezone"])
    except ZoneInfoNotFoundError as error:
        raise ValueError("Unknown instrument time zone.") from error
    cutoff = utc_instant(as_of)
    _fields(action_log, "instrument_id symbol exchange currency source covered_from covered_through coverage_known_at events", "Action log")
    if any(action_log[key] != instrument[key] for key in ("instrument_id", "symbol", "exchange", "currency")):
        raise ValueError("Corporate-action log identity does not match the raw bar instrument.")
    actions_source = _label(action_log["source"], "coverage source")
    by_day = _bars_as_of(bars, cutoff, zone)
    days = sorted(by_day)
    calendar_coverage = None
    if calendar is not None:
        if calendar.exchange != instrument["exchange"] or calendar.zone.key != zone.key or calendar.segment.casefold() != "cash":
            raise ValueError("Use a matching cash exchange calendar and time zone.")
        calendar_coverage = calendar.coverage(days, days[0], days[-1])
        if (not calendar_coverage["full_requested_range_covered"]
                or calendar_coverage["missing_sessions_in_coverage"] or calendar_coverage["unexpected_dates_in_coverage"]):
            raise ValueError("Bar sessions do not exactly match the supplied calendar coverage.")
        if any(by_day[session.label].known_at < session.closes for session in calendar.sessions
               if session.label in by_day):
            raise ValueError("A bar availability timestamp precedes its scheduled session close.")
    events = _events_as_of(action_log, cutoff, days[0], days[-1])
    by_event_day = defaultdict(list)
    for key, event in sorted(events.items()):
        if event.ex_date not in by_day:
            raise ValueError("An applicable ex-date lacks a raw candle. Supply the missing session before adjusting.")
        by_event_day[event.ex_date].append((key, event))
    split_after, index = 1.0, 100.0
    reversed_rows = []
    for day in reversed(days):
        bar = by_day[day]
        action_rows = by_event_day[day]
        split = math.prod(event.value for _, event in action_rows if event.event_type == "split")
        dividend = math.fsum(event.value for _, event in action_rows if event.event_type == "cash_dividend")
        if not (1e-15 <= split <= 1e15 and 1e-15 <= split_after <= 1e15):
            raise ValueError("Combined split ratio exceeds the supported numeric range.")
        reversed_rows.append({
            "session_date": day.isoformat(), "known_at_utc": bar.known_at.isoformat(),
            "raw_ohlc": bar.prices, "raw_volume": bar.volume,
            "split_adjusted_ohlc": [price / split_after for price in bar.prices],
            "split_adjusted_volume": bar.volume * split_after,
            "split_ratio_effective_today": split, "cash_dividend_per_post_split_share": dividend,
            "event_ids": [key for key, _ in action_rows],
        })
        split_after *= split
    output_rows = reversed_rows[::-1]
    prior_close = None
    for row in output_rows:
        close = row["raw_ohlc"][-1]
        split = row["split_ratio_effective_today"]
        dividend = row["cash_dividend_per_post_split_share"]
        if prior_close is None:
            row.update(raw_price_return=None, split_adjusted_price_return=None, cash_total_return=None)
        else:
            gross_total = split * (close + dividend) / prior_close
            index *= gross_total
            if not math.isfinite(index) or index <= 0:
                raise ValueError("The compounded total return exceeds the supported range.")
            row.update(raw_price_return=close / prior_close - 1,
                       split_adjusted_price_return=split * close / prior_close - 1,
                       cash_total_return=gross_total - 1)
        row["gross_cash_total_return_index"] = index
        prior_close = close
    return {
        "status": "caller_supplied_point_in_time_research", "instrument": dict(instrument),
        "as_of_utc": cutoff.isoformat(), "raw_source": source, "action_source": actions_source,
        "coverage_known_at": utc_instant(action_log["coverage_known_at"]).isoformat(),
        "covered_from": action_log["covered_from"], "covered_through": action_log["covered_through"],
        "calendar_coverage": calendar_coverage, "bars": output_rows,
        "applied_events": [{"event_id": key, "ex_date": event.ex_date.isoformat(),
                            "known_at_utc": event.known_at.isoformat(), "type": event.event_type,
                            "source": event.source, "value": event.value} for key, event in sorted(events.items())],
        "limit": "Supplied raw basis, availability and source completeness require upstream verification. Returns are between observed sessions. Split adjustment anchors to the last included bar. Gross cash total return assumes ex-date reinvestment and no taxes; dividends use post-split shares. Unsupported events include rights, spinoffs and delistings.",
    }
