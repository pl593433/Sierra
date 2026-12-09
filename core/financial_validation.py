"""Point-in-time model research and an append-only experimental forecast ledger."""

from bisect import bisect_right
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING
from itertools import combinations
import math
import re
import sqlite3

import numpy as np

from core.financial_analysis import number, series
from core.financial_risk import binary_forecast
from core.trading_storage import TRADING_DIR

DB = TRADING_DIR / "experimental_forecasts.sqlite3"
_UNAVAILABLE = "PROBABILITY_UNAVAILABLE"
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/&-]{0,79}\Z")


def _now():
    return datetime.now(timezone.utc)


def _timestamp(value, label):
    try:
        if not isinstance(value, str) or len(value) > 48:
            raise ValueError
        when = datetime.fromisoformat(value)
        if when.tzinfo is None or not 1900 <= when.year <= 2199:
            raise ValueError
        return when.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError(f"{label} must be an ISO timestamp with a timezone.") from None


def _iso(value):
    return value.isoformat(timespec="microseconds")


def _bounded_int(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer from {low} through {high}.")
    return value


def _ranges(indices):
    ranges = []
    for index in indices:
        if ranges and ranges[-1][1] == index:
            ranges[-1][1] = index + 1
        else:
            ranges.append([index, index + 1])
    return ranges


def validation_splits(intervals, folds=5, mode="purged", test_folds=1,
                      embargo_seconds=0, offset=0, limit=10):
    """Construct chronological label-window split plans without fitting a model."""
    if not isinstance(intervals, list) or not 4 <= len(intervals) <= 5000:
        raise ValueError("Supply 4–5,000 ordered observation intervals.")
    folds = _bounded_int(folds, "Folds", 2, min(10, len(intervals)))
    test_folds = _bounded_int(test_folds, "Test folds", 1, folds - 1)
    embargo = timedelta(seconds=_bounded_int(embargo_seconds, "Embargo seconds", 0, 366 * 86400))
    offset = _bounded_int(offset, "Split offset", 0, 300)
    limit = _bounded_int(limit, "Split limit", 1, 12)
    if mode not in ("purged", "combinatorial", "walk_forward"):
        raise ValueError("Choose purged, combinatorial or walk_forward.")
    if mode != "combinatorial" and test_folds != 1:
        raise ValueError("Multiple test folds require combinatorial mode.")

    observations = []
    for row in intervals:
        if not isinstance(row, dict) or set(row) != {"origin_at", "label_available_at"}:
            raise ValueError("Each interval requires origin_at and label_available_at only.")
        start = _timestamp(row["origin_at"], "Observation origin")
        end = _timestamp(row["label_available_at"], "Label availability")
        if end < start or (observations and start <= observations[-1][0]):
            raise ValueError("Origins must strictly increase, and each label must become known at or after its origin.")
        observations.append((start, end))

    n = len(observations)
    width, remainder = divmod(n, folds)
    boundaries = [i * width + min(i, remainder) for i in range(folds + 1)]
    groups = [range(boundaries[i], boundaries[i + 1]) for i in range(folds)]
    choices = list(combinations(range(1 if mode == "walk_forward" else 0, folds), test_folds))
    plans = []
    for selected in choices[offset:offset + limit]:
        test = [i for group in selected for i in groups[group]]
        test_set = set(test)
        windows = []
        for i in test:
            start, end = observations[i]
            end += embargo
            if windows and start <= windows[-1][1]:
                windows[-1][1] = max(windows[-1][1], end)
            else:
                windows.append([start, end])
        begins = [start for start, _ in windows]
        train, purged = [], 0
        for i, (start, end) in enumerate(observations):
            if i in test_set or (mode == "walk_forward" and i >= test[0]):
                continue
            match = bisect_right(begins, end) - 1
            if match >= 0 and windows[match][1] >= start:
                purged += 1
            else:
                train.append(i)
        plans.append({
            "test_folds_zero_based": list(selected),
            "train_ranges": _ranges(train), "test_ranges": _ranges(test),
            "train_count": len(train), "test_count": len(test), "purged_count": purged,
            "status": "usable" if train else "insufficient_training",
        })
    return {
        "mode": mode, "total_splits": len(choices), "split_offset": offset,
        "next_offset": offset + len(plans) if offset + len(plans) < len(choices) else None,
        "index_convention": "Zero-based, half-open ranges [first, stop).",
        "splits": plans,
        "assumptions": (
            "Purges inclusive label-window overlap plus time embargo after each test label. "
            "Walk-forward uses past training only. Other modes may train on later windows. "
            "Plans do not validate feature availability or stitch combinatorial backtest paths."
        ),
    }


def conformal_interval(calibration, prediction, inference_at, alpha=.1):
    """Split conformal interval using held-out absolute residuals already known."""
    cutoff = _timestamp(inference_at, "Inference time")
    alpha = number(alpha, "Alpha")
    prediction = number(prediction, "Point prediction")
    if not 0 < alpha < 1:
        raise ValueError("Alpha must lie strictly between zero and one.")
    if not isinstance(calibration, list) or not 2 <= len(calibration) <= 5000:
        raise ValueError("Supply 2–5,000 held-out calibration records.")
    errors = []
    for row in calibration:
        if not isinstance(row, dict) or set(row) != {"issued_at", "known_at", "prediction", "actual"}:
            raise ValueError("Each calibration record requires issued_at, known_at, prediction and actual.")
        issued = _timestamp(row["issued_at"], "Calibration issue time")
        known = _timestamp(row["known_at"], "Outcome availability")
        if not issued < known < cutoff:
            raise ValueError("Calibration requires issue < outcome availability < inference time.")
        residual = abs(number(row["prediction"], "Calibration prediction") - number(row["actual"], "Calibration actual"))
        if not math.isfinite(residual):
            raise ValueError("Calibration residual is outside supported numeric bounds.")
        errors.append(residual)
    n = len(errors)
    rank = int((Decimal(n + 1) * (Decimal(1) - Decimal(str(alpha)))).to_integral_value(rounding=ROUND_CEILING))
    if rank > n:
        return {"status": _UNAVAILABLE, "reason": "Too few calibration observations for a finite interval.", "observations": n}
    radius = sorted(errors)[rank - 1]
    lower, upper = prediction - radius, prediction + radius
    if not math.isfinite(lower) or not math.isfinite(upper):
        raise ValueError("The interval exceeds supported numeric bounds.")
    return {
        "status": "experimental_interval", "interval": [lower, upper], "radius": radius,
        "observations": n, "rank": rank, "nominal_coverage": 1 - alpha,
        "assumptions": (
            "Absolute residual split conformal. Calibration forecasts must come from a prefit model "
            "and remain independent of its fitting. Nominal coverage requires exchangeability, "
            "which is not established for market series."
        ),
    }


def _id(value, label):
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"{label} must be a non-empty identifier of at most 80 characters.")
    return value


def _cohort(model, version, instrument, event, horizon_seconds):
    return (
        _id(model, "Model"), _id(version, "Version"), _id(instrument, "Instrument"),
        _id(event, "Event"), _bounded_int(horizon_seconds, "Horizon seconds", 1, 366 * 86400),
    )


_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS forecast (
        id TEXT PRIMARY KEY, model TEXT NOT NULL, version TEXT NOT NULL, instrument TEXT NOT NULL,
        event TEXT NOT NULL, horizon_seconds INTEGER NOT NULL, origin_at TEXT NOT NULL,
        data_as_of TEXT NOT NULL, target_at TEXT NOT NULL, recorded_at TEXT NOT NULL,
        probability REAL NOT NULL CHECK(probability >= 0 AND probability <= 1))""",
    """CREATE TABLE IF NOT EXISTS outcome (
        forecast_id TEXT PRIMARY KEY REFERENCES forecast(id), actual INTEGER NOT NULL
        CHECK(actual IN (0, 1)), known_at TEXT NOT NULL, recorded_at TEXT NOT NULL)""",
    """CREATE UNIQUE INDEX IF NOT EXISTS forecast_cohort_origin
        ON forecast(model, version, instrument, event, horizon_seconds, origin_at)""",
)


def _write_db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5.0)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        return db
    except BaseException:
        db.close()
        raise


def _read_db(path):
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)


def _schema(db):
    for statement in _SCHEMA:
        db.execute(statement)


def log_forecast(forecast_id, model, version, instrument, event, horizon_seconds,
                 origin_at, data_as_of, probability, *, path=DB):
    """Record one experimental probability before the target occurs."""
    forecast_id = _id(forecast_id, "Forecast ID")
    cohort = _cohort(model, version, instrument, event, horizon_seconds)
    origin = _timestamp(origin_at, "Forecast origin")
    data = _timestamp(data_as_of, "Input cutoff")
    probability = number(probability, "Probability")
    if not 0 <= probability <= 1 or data > origin:
        raise ValueError("Probability must lie in [0, 1], and input cutoff cannot follow the forecast origin.")
    target = origin + timedelta(seconds=horizon_seconds)
    fields = (*cohort, _iso(origin), _iso(data), _iso(target), probability)
    with closing(_write_db(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _schema(db)
        previous = db.execute("""SELECT model,version,instrument,event,horizon_seconds,
                    origin_at,data_as_of,target_at,probability,recorded_at
                    FROM forecast WHERE id=?""", (forecast_id,)).fetchone()
        if previous is not None:
            if previous[:-1] != fields:
                raise ValueError("The forecast ID already has a different immutable record.")
            recorded = previous[-1]
            status = "already_recorded"
        else:
            now = _now()
            if not origin <= now < target:
                raise ValueError("A new forecast must be recorded after its origin and before its target.")
            occupied = db.execute("""SELECT 1 FROM forecast WHERE model=? AND version=?
                                    AND instrument=? AND event=? AND horizon_seconds=? AND origin_at=?""",
                                  (*cohort, _iso(origin))).fetchone()
            if occupied is not None:
                raise ValueError("This model/version and event cohort already has a forecast at that origin.")
            recorded = _iso(now)
            db.execute("""INSERT INTO forecast (id,model,version,instrument,event,horizon_seconds,
                        origin_at,data_as_of,target_at,probability,recorded_at)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (forecast_id, *fields, recorded))
            status = "recorded"
    return {"status": status, "forecast_id": forecast_id, "recorded_at": recorded,
            "target_at": _iso(target), "maturity": "experimental_supplied_forecast"}


def log_outcome(forecast_id, actual, known_at, *, path=DB):
    """Attach an agreed binary outcome without changing the forecast."""
    forecast_id = _id(forecast_id, "Forecast ID")
    if type(actual) is not int or actual not in (0, 1):
        raise ValueError("Outcome must be the integer zero or one.")
    known = _timestamp(known_at, "Outcome availability")
    if not path.is_file():
        raise ValueError("No recorded forecast with that ID.")
    with closing(_write_db(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _schema(db)
        forecast = db.execute("SELECT target_at FROM forecast WHERE id=?", (forecast_id,)).fetchone()
        if not forecast:
            raise ValueError("No recorded forecast with that ID.")
        previous = db.execute("SELECT actual,known_at,recorded_at FROM outcome WHERE forecast_id=?", (forecast_id,)).fetchone()
        if previous is not None:
            if previous[:2] != (actual, _iso(known)):
                raise ValueError("That forecast already has a different immutable outcome.")
            recorded = previous[-1]
            status = "already_recorded"
        else:
            now = _now()
            if not _timestamp(forecast[0], "Target time") <= known <= now:
                raise ValueError("Outcome availability must be at or after the target and no later than now.")
            recorded = _iso(now)
            db.execute("INSERT INTO outcome VALUES (?,?,?,?)", (forecast_id, actual, _iso(known), recorded))
            status = "recorded"
    return {"status": status, "forecast_id": forecast_id, "recorded_at": recorded}


def _cohort_rows(path, cohort, cutoff, limit):
    if not path.is_file():
        return [], 0
    with closing(_read_db(path)) as db:
        db.execute("BEGIN")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='forecast'").fetchone() is None:
            return [], 0
        cohort_sql = """FROM forecast f LEFT JOIN outcome o ON o.forecast_id=f.id
            AND o.recorded_at<=? WHERE f.recorded_at<=? AND f.model=? AND f.version=?
            AND f.instrument=? AND f.event=? AND f.horizon_seconds=?"""
        args = (cutoff, cutoff, *cohort)
        count = db.execute("SELECT COUNT(*) " + cohort_sql, args).fetchone()[0]
        rows = db.execute("""SELECT f.id,f.origin_at,f.target_at,f.recorded_at,f.probability,
                    o.actual,o.known_at,o.recorded_at """ + cohort_sql
                    + " ORDER BY f.origin_at DESC,f.id DESC LIMIT ?", (*args, limit)).fetchall()
    return list(reversed(rows)), count


def forecast_audit(model, version, instrument, event, horizon_seconds, as_of=None, limit=25, *, path=DB):
    cohort = _cohort(model, version, instrument, event, horizon_seconds)
    limit = _bounded_int(limit, "Audit limit", 1, 100)
    cutoff = _cutoff(as_of)
    rows, total = _cohort_rows(path, cohort, cutoff, limit)
    fields = ("forecast_id", "origin_at", "target_at", "recorded_at", "probability",
              "actual", "outcome_known_at", "outcome_recorded_at")
    return {"as_of": cutoff, "total_records": total,
            "records": [dict(zip(fields, row)) for row in rows],
            "maturity":"experimental_supplied_forecasts_only"}


def _cutoff(value):
    now = _now()
    cutoff = now if value is None else _timestamp(value, "Audit cutoff")
    if cutoff > now:
        raise ValueError("Audit cutoff cannot be in the future.")
    return _iso(cutoff)


def _brier_bootstrap(probabilities, outcomes, block_length, repetitions, seed):
    losses = (np.asarray(probabilities) - np.asarray(outcomes)) ** 2
    n = len(losses)
    length = _bounded_int(block_length, "Block length", 1, max(1, n // 2))
    repetitions = _bounded_int(repetitions, "Bootstrap repetitions", 100, 5000)
    seed = _bounded_int(seed, "Seed", 0, 2**32 - 1)
    if n * repetitions > 5_000_000:
        raise ValueError("Use fewer observations or bootstrap repetitions.")
    offsets = np.arange(length)
    blocks = math.ceil(n / length)
    rng = np.random.default_rng(seed)
    estimates = np.empty(repetitions)
    for start in range(0, repetitions, 64):
        stop = min(start + 64, repetitions)
        starts = rng.integers(n, size=(stop - start, blocks, 1))
        sample = ((starts + offsets) % n).reshape(stop - start, -1)[:, :n]
        estimates[start:stop] = losses[sample].mean(axis=1)
    return np.quantile(estimates, [.025, .975]).tolist()


def evaluate_forecasts(model, version, instrument, event, horizon_seconds, as_of=None,
                       limit=500, block_length=5, repetitions=1000, seed=0, *, path=DB):
    cohort = _cohort(model, version, instrument, event, horizon_seconds)
    limit = _bounded_int(limit, "Evaluation limit", 10, 5000)
    cutoff = _cutoff(as_of)
    rows, total = _cohort_rows(path, cohort, cutoff, limit)
    resolved = [(row[4], row[5]) for row in rows if row[5] is not None]
    coverage = {"as_of":cutoff, "records_at_cutoff":total, "records_considered":len(rows),
                "outcomes_observed":len(resolved)}
    if len(resolved) < 10:
        return {"status":_UNAVAILABLE, **coverage, "reason":"At least ten matched outcomes are needed for this evaluation."}
    probabilities, actual = zip(*resolved)
    interval = _brier_bootstrap(probabilities, actual, block_length, repetitions, seed)
    scored = binary_forecast(list(probabilities),list(actual))
    return {
        "status":"experimental_historical_evaluation", **coverage, "metrics":scored,
        "brier_block_bootstrap_95": interval,
        "block_length_in_records":block_length, "bootstrap_repetitions":repetitions, "seed":seed,
        "assumptions": (
            "Only outcomes registered by the cutoff are scored. Unresolved outcomes are reported, "
            "so selective outcome recording can bias results. Circular block bootstrap uses "
            "ordered, comparably spaced observations and presumes a suitable dependence structure. "
            "This report does not approve a forecast model."
        ),
    }
