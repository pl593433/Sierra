"""Causal fitting and descriptive event studies on supplied aligned returns."""

from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import math

from core.financial_analysis import number
from core.financial_validation import _bounded_int, _iso, _timestamp


@dataclass(frozen=True)
class AlignedReturn:
    start: datetime
    end: datetime
    known: datetime
    asset: float
    benchmark: float


@dataclass(frozen=True)
class Event:
    identifier: str
    at: datetime
    kind: str


@dataclass(frozen=True)
class Window:
    estimation: range
    before: range
    after: range
    fit_cutoff: datetime
    straddlers: int


def _returns(records):
    if not isinstance(records, list) or not 6 <= len(records) <= 5000:
        raise ValueError("Supply 6–5,000 chronologically aligned asset and benchmark returns.")
    required = {"period_start", "period_end", "known_at", "asset_return", "benchmark_return"}
    rows = []
    for record in records:
        if not isinstance(record, dict) or set(record) != required:
            raise ValueError("Each return needs period_start, period_end, known_at, asset_return and benchmark_return.")
        start = _timestamp(record["period_start"], "Period start")
        end = _timestamp(record["period_end"], "Period end")
        known = _timestamp(record["known_at"], "Return availability")
        if not start < end <= known or (rows and start < rows[-1].end):
            raise ValueError("Periods must be ordered and nonoverlapping, with start < end ≤ availability.")
        asset = number(record["asset_return"], "Asset return")
        benchmark = number(record["benchmark_return"], "Benchmark return")
        if not (-1 < asset <= 100 and -1 < benchmark <= 100):
            raise ValueError("Supply consistent simple decimal returns greater than -1 and no higher than 100.")
        rows.append(AlignedReturn(start, end, known, asset, benchmark))
    return rows


def _events(records):
    if not isinstance(records, list) or not 1 <= len(records) <= 100:
        raise ValueError("Supply 1–100 explicit event records.")
    rows = {}
    for record in records:
        if (not isinstance(record, dict) or not {"event_id", "event_at"} <= record.keys()
                or set(record) - {"event_id", "event_at", "kind"}):
            raise ValueError("Each event needs event_id and event_at, with an optional kind.")
        identifier = record["event_id"]
        if (not isinstance(identifier, str) or not 1 <= len(identifier) <= 80
                or identifier.strip() != identifier or not identifier.isprintable() or identifier in rows):
            raise ValueError("Event IDs must be unique non-empty text of at most 80 characters.")
        kind = record.get("kind", "event")
        if kind not in ("event", "earnings", "economic_release"):
            raise ValueError("Choose event, earnings or economic_release as the event kind.")
        rows[identifier] = Event(identifier, _timestamp(record["event_at"], "Event time"), kind)
    return sorted(rows.values(), key=lambda item: (item.at, item.identifier))


def _window(rows, starts, ends, event, estimation, before, after, gap):
    pre_end = bisect_right(ends, event.at)
    first_after = bisect_left(starts, event.at)
    fit_stop = pre_end - before - gap
    pre_start = max(0, pre_end - before)
    cutoff = rows[pre_start].start if pre_end > pre_start else event.at
    return Window(range(max(0, fit_stop - estimation), max(0, fit_stop)), range(pre_start, pre_end),
                  range(first_after, min(first_after + after, len(rows))), cutoff, first_after - pre_end)


def _fit(records, method):
    n = len(records)
    mean_asset = math.fsum(row.asset for row in records) / n
    if method == "market_adjusted":
        alpha, beta, fitted = 0.0, 1.0, 0
    elif method == "mean_adjusted":
        alpha, beta, fitted = mean_asset, 0.0, 1
    else:
        mean_benchmark = math.fsum(row.benchmark for row in records) / n
        offsets = [row.benchmark - mean_benchmark for row in records]
        if min(row.benchmark for row in records) == max(row.benchmark for row in records):
            return None
        # Computing on normalized offsets prevents denominator underflow.
        scale = max(abs(value) for value in offsets)
        if scale == 0:
            return None
        standardized = [value / scale for value in offsets]
        denominator = math.fsum(value * value for value in standardized)
        centered_assets = [row.asset - mean_asset for row in records]
        beta = math.fsum(x * y for x, y in zip(standardized, centered_assets)) / denominator / scale
        alpha, fitted = mean_asset - beta * mean_benchmark, 2
    residuals = [row.asset - (alpha + beta * row.benchmark) for row in records]
    if not all(math.isfinite(value) for value in (alpha, beta, *residuals)):
        return None
    # hypot scales the norm without overflowing when the inputs vary greatly.
    dispersion = math.hypot(*residuals) / math.sqrt(n - fitted)
    return (alpha, beta, dispersion) if math.isfinite(dispersion) else None


def _event_returns(rows, window, fit):
    alpha, beta, dispersion = fit
    selected = [rows[i] for i in (*window.before, *window.after)]
    slices = []
    cumulative = 0.0
    for offset, row in enumerate(selected, start=-len(window.before)):
        expected = alpha + beta * row.benchmark
        abnormal = row.asset - expected
        cumulative += abnormal
        if not all(math.isfinite(value) for value in (expected, abnormal, cumulative)):
            return None
        slices.append({"relative_period": offset, "period_start": _iso(row.start), "period_end": _iso(row.end),
                       "known_at": _iso(row.known), "asset_return": row.asset, "benchmark_return": row.benchmark,
                       "expected_return": expected, "abnormal_return": abnormal, "cumulative_abnormal_return": cumulative})
    return {
        "status": "evaluated", "estimation_count": len(window.estimation),
        "estimation_start": _iso(rows[window.estimation.start].start),
        "estimation_end": _iso(rows[window.estimation.stop-1].end),
        "fit_cutoff": _iso(window.fit_cutoff), "straddling_periods_omitted": window.straddlers,
        "anchor_period_start": _iso(rows[window.after.start].start),
        "alpha_per_period": alpha, "beta": beta, "estimation_residual_rms": dispersion,
        "cumulative_abnormal_return": cumulative,
        "compounded_asset_minus_benchmark": (
            math.expm1(math.fsum(math.log1p(row.asset) for row in selected))
            - math.expm1(math.fsum(math.log1p(row.benchmark) for row in selected))
        ),
        "periods": slices,
    }


def _aggregate(events):
    used = [event for event in events if event["status"] == "evaluated"]
    if not used:
        return {"evaluated_events": 0, "mean_event_car": None, "averages": []}
    count = len(used)
    averages = []
    for group in zip(*(event["periods"] for event in used)):
        aar = math.fsum(row["abnormal_return"] / count for row in group)
        caar = math.fsum(row["cumulative_abnormal_return"] / count for row in group)
        averages.append({"relative_period": group[0]["relative_period"],
                         "mean_abnormal_return": aar, "mean_cumulative_abnormal_return": caar})
    return {"evaluated_events": count, "mean_event_car": averages[-1]["mean_cumulative_abnormal_return"],
            "averages": averages}


def event_study(returns, events, as_of, estimation_periods=60, pre_event_periods=0,
                post_event_periods=5, gap_periods=5, adjustment="market_model"):
    """Evaluate supplied historical events without producing trades or forecasts."""
    if adjustment not in ("market_model", "market_adjusted", "mean_adjusted"):
        raise ValueError("Choose market_model, market_adjusted or mean_adjusted.")
    cutoff = _timestamp(as_of, "Evaluation cutoff")
    if cutoff > datetime.now(timezone.utc):
        raise ValueError("Evaluation cutoff cannot be in the future.")
    estimation = _bounded_int(estimation_periods, "Estimation periods", 5, 500)
    before = _bounded_int(pre_event_periods, "Pre-event periods", 0, 30)
    after = _bounded_int(post_event_periods, "Post-event periods", 1, 30)
    gap = _bounded_int(gap_periods, "Gap periods", 0, 100)
    supplied = _events(events)
    if len(supplied) * (before + after) > 3000:
        raise ValueError("Use fewer event windows or periods; the event-study output is capped at 3,000 event periods.")
    rows = _returns(returns)
    starts = [row.start for row in rows]
    ends = [row.end for row in rows]
    plans = {
        event.identifier: _window(rows, starts, ends, event, estimation, before, after, gap)
        for event in supplied if event.at <= cutoff
    }
    event_membership = Counter(index for window in plans.values()
                               for index in (*window.before, *window.after))
    result = []
    for event in supplied:
        record = {"event_id": event.identifier, "kind": event.kind, "event_at": _iso(event.at)}
        window = plans.get(event.identifier)
        if event.at > cutoff:
            status = "event_after_cutoff"
        elif (len(window.estimation) != estimation or len(window.before) != before
              or len(window.after) != after):
            status = "insufficient_window"
        elif any(event_membership[i] > 1 for i in (*window.before, *window.after)):
            status = "overlapping_event_windows"
        elif any(event_membership[i] for i in window.estimation):
            status = "estimation_overlaps_event_window"
        elif any(rows[i].known > window.fit_cutoff or rows[i].known >= event.at for i in window.estimation):
            status = "estimation_not_known_at_fit_cutoff"
        elif any(rows[i].known > cutoff for i in (*window.before, *window.after)):
            status = "outcome_not_known_at_cutoff"
        else:
            fit = _fit([rows[i] for i in window.estimation], adjustment)
            evaluated = _event_returns(rows, window, fit) if fit is not None else None
            if evaluated is not None:
                result.append({**record, **evaluated})
                continue
            status = "degenerate_baseline_or_numeric_range"
        result.append({**record, "status": status})

    return {
        "as_of": _iso(cutoff), "adjustment": adjustment,
        "events": result, "descriptive_average": _aggregate(result),
        "assumptions": (
            "Relative period zero is the first complete period beginning at or after the supplied event instant. "
            "Negative periods are complete periods ending at or before it. A straddling period is omitted. "
            "Estimation uses only separately supplied periods known by the start of the pre-event window or, "
            "when that window is empty, strictly before the event instant. Gap counts are rows, not clock time. "
            "Event windows must be disjoint, and estimation windows cannot overlap an event window. "
            "CAR sums simple abnormal returns; compounded asset-minus-benchmark is a separate measure. "
            "No exchange calendar, economic causality, inferential independence, or tradability is certified."
        ),
    }
