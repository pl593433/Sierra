"""Build point-in-time cross-sectional datasets from supplied revisions."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import numpy as np

from core.financial_analysis import number
from core.financial_statistics import _ranks
from core.financial_validation import _iso, _timestamp

_TRANSFORMS = {"raw", "zscore", "rank", "winsorize"}
_MAX_CELLS = 6000


@dataclass(frozen=True)
class Feature:
    name: str
    unit: str
    transform: str
    max_age: timedelta | None
    winsor_tail: float
    min_group_size: int


@dataclass(frozen=True)
class Membership:
    instrument: str
    start: datetime
    end: datetime | None
    known: datetime


@dataclass(frozen=True)
class Observation:
    instrument: str
    feature: str
    observed: datetime
    known: datetime
    value: float | None
    source: str | None


@dataclass(frozen=True)
class Label:
    instrument: str
    name: str
    origin: datetime
    target: datetime
    known: datetime
    unit: str
    value: float | None
    source: str | None


def _list(values, label, maximum, *, empty=False):
    if not isinstance(values, list) or len(values) > maximum or not (values or empty):
        raise ValueError(f"Supply {'0' if empty else '1'}–{maximum} {label}.")
    return values


def _record(row, label, required, optional=()):
    if not isinstance(row, dict) or not set(required) <= row.keys() or set(row) - set(required + optional):
        raise ValueError(f"Invalid {label} fields. Required: {', '.join(required)}.")
    return row


def _key(value, label, limit=80):
    if (not isinstance(value, str) or not 1 <= len(value) <= limit
            or value.strip() != value or not value.isprintable()):
        raise ValueError(f"{label} must be non-empty text of at most {limit} characters.")
    return value


def _source(row):
    value = row.get("source")
    return _key(value, "Source", 160) if value is not None else None


def _revision(rows, key, value, label):
    if key in rows and rows[key] != value:
        raise ValueError(f"Conflicting {label} revisions at the same knowledge timestamp.")
    rows[key] = value


def _feature_schema(rows):
    result = {}
    for raw in _list(rows, "feature definitions", 24):
        row = _record(raw, "feature definition", ("feature", "unit"),
                      ("transform", "max_age_seconds", "winsor_tail", "min_group_size"))
        name = _key(row["feature"], "Feature name")
        unit = _key(row["unit"], "Feature unit")
        transform = row.get("transform", "raw")
        if name in result:
            raise ValueError("Each feature definition requires a unique name.")
        if not isinstance(transform, str) or transform not in _TRANSFORMS:
            raise ValueError("Choose raw, zscore, rank or winsorize.")
        age = row.get("max_age_seconds")
        if age is not None and (type(age) is not int or not 0 <= age <= 100 * 366 * 86400):
            raise ValueError("Maximum age must be a non-negative number of seconds.")
        if transform != "winsorize" and "winsor_tail" in row:
            raise ValueError("winsor_tail is available only for winsorize.")
        tail = number(row.get("winsor_tail", .05), "Winsor tail")
        if not 0 <= tail < .5:
            raise ValueError("Winsor tail must be in [0, 0.5).")
        minimum = row.get("min_group_size", 2)
        if type(minimum) is not int or not 2 <= minimum <= 1024:
            raise ValueError("Minimum comparable group size must be 2–1,024.")
        result[name] = Feature(name, unit, transform, timedelta(seconds=age) if age is not None else None,
                               tail, minimum)
    return result


def _membership_events(rows):
    result = {}
    for raw in _list(rows, "membership records", 10_000):
        row = _record(raw, "membership record", ("instrument", "effective_from", "known_at"),
                      ("effective_until",))
        instrument = _key(row["instrument"], "Instrument")
        start = _timestamp(row["effective_from"], "Membership start")
        known = _timestamp(row["known_at"], "Membership knowledge time")
        end_value = row.get("effective_until")
        end = _timestamp(end_value, "Membership end") if end_value is not None else None
        if end is not None and end < start:
            raise ValueError("Membership end cannot precede its start.")
        entry = Membership(instrument, start, end, known)
        _revision(result, (instrument, start, known), entry, "membership")
    return sorted(result.values(), key=lambda entry: entry.known)


def _observation_events(rows, specs):
    result = {}
    for raw in _list(rows, "observations", 25_000, empty=True):
        row = _record(raw, "feature observation", ("instrument", "feature", "observed_at", "known_at", "unit", "value"),
                      ("source",))
        instrument, feature = _key(row["instrument"], "Instrument"), _key(row["feature"], "Feature name")
        spec = specs.get(feature)
        if spec is None or row["unit"] != spec.unit:
            raise ValueError("Use an explicit feature definition with the observation's exact unit.")
        observed = _timestamp(row["observed_at"], "Observation time")
        known = _timestamp(row["known_at"], "Observation knowledge time")
        if observed > known:
            raise ValueError("An observation cannot become known before its observation time.")
        value = number(row["value"], "Feature value") if row["value"] is not None else None
        entry = Observation(instrument, feature, observed, known, value, _source(row))
        _revision(result, (instrument, feature, observed, known), entry, "feature")
    return sorted(result.values(), key=lambda entry: entry.known)


def _cell(observation, spec, snapshot):
    unit = "dimensionless" if spec.transform in {"rank", "zscore"} else spec.unit
    item = {"feature": spec.name, "unit": unit, "transform": spec.transform, "value": None}
    if observation is None:
        item["status"] = "no_observation"
        return item
    item.update(observed_at=_iso(observation.observed), known_at=_iso(observation.known), source=observation.source)
    if observation.value is None:
        item["status"] = "explicit_missing"
    elif spec.max_age is not None and snapshot - observation.observed > spec.max_age:
        item["status"] = "stale"
    else:
        item.update(status="available", value=observation.value)
        if spec.transform != "raw":
            item.update(raw_value=observation.value, raw_unit=spec.unit)
    return item


def _transform_group(cells, spec, observed_date):
    values = np.asarray([cell["value"] for cell in cells], dtype=np.float64)
    count = len(values)
    for cell in cells:
        cell.update(comparison_date_utc=observed_date.isoformat(), comparison_count=count)
    if count < spec.min_group_size:
        for cell in cells:
            cell.update(value=None, status="insufficient_comparable_observations")
        return
    if spec.transform == "rank":
        transformed = (_ranks(values) - 1) / (count - 1)
    else:
        # With a mixed-sign range, scaling before subtracting avoids overflow.
        # For a same-sign z-score, translating first preserves tiny differences
        # between large, nearly equal observations.
        if spec.transform == "zscore" and (values.min() >= 0 or values.max() <= 0):
            values = values - values[0]
        scale = max(abs(float(values.min())), abs(float(values.max())))
        scaled = values / scale if scale else values
        if spec.transform == "winsorize":
            lower, upper = np.quantile(scaled, [spec.winsor_tail, 1 - spec.winsor_tail])
            transformed = np.clip(scaled, lower, upper) * scale
        else:
            centered = scaled - scaled.mean()
            deviation = float(np.sqrt(np.mean(centered * centered)))
            if deviation == 0:
                for cell in cells:
                    cell.update(value=None, status="constant_comparable_observations")
                return
            transformed = centered / deviation
    for cell, value in zip(cells, transformed):
        cell["value"] = float(value)


def _label_rows(rows, cutoff, snapshots, eligible):
    revisions = {}
    for raw in _list(rows, "forward labels", 6000, empty=True):
        row = _record(raw, "forward label", ("instrument", "label", "origin_at", "target_at", "known_at", "unit", "value"),
                      ("source",))
        instrument = _key(row["instrument"], "Instrument")
        name, unit = _key(row["label"], "Label name"), _key(row["unit"], "Label unit")
        origin = _timestamp(row["origin_at"], "Label origin")
        target = _timestamp(row["target_at"], "Label target")
        known = _timestamp(row["known_at"], "Label knowledge time")
        if not origin < target <= known:
            raise ValueError("Forward labels require origin < target ≤ knowledge time.")
        if origin not in snapshots:
            raise ValueError("Every label origin must match a requested snapshot.")
        value = number(row["value"], "Forward label value") if row["value"] is not None else None
        entry = Label(instrument, name, origin, target, known, unit, value, _source(row))
        _revision(revisions, (instrument, name, origin, target, known), entry, "label")
    latest = {}
    for row in sorted(revisions.values(), key=lambda entry: entry.known):
        if row.known > cutoff or (row.origin, row.instrument) not in eligible:
            continue
        key = (row.origin, row.instrument, row.name, row.target)
        if key in latest and latest[key].unit != row.unit:
            raise ValueError("A label's unit cannot change across eligible revisions.")
        latest[key] = row
    return [
        {"as_of": _iso(row.origin), "instrument": row.instrument, "label": row.name, "target_at": _iso(row.target),
         "known_at": _iso(row.known), "unit": row.unit, "value": row.value, "source": row.source}
        for _, row in sorted(latest.items())
    ]


def build_feature_panel(snapshots, memberships, observations, features, forward_labels=None, label_cutoff=None):
    """Align supplied features to a historical universe and attach labels separately."""
    moments = [_timestamp(value, "Snapshot") for value in _list(snapshots, "snapshots", 250)]
    if any(left >= right for left, right in zip(moments, moments[1:])):
        raise ValueError("Snapshots must strictly increase after timezone normalization.")
    if (forward_labels is None) != (label_cutoff is None):
        raise ValueError("Supply forward labels and an explicit label_cutoff together.")
    cutoff = _timestamp(label_cutoff, "Label cutoff") if label_cutoff is not None else None
    if cutoff is not None and cutoff > datetime.now(timezone.utc):
        raise ValueError("Label cutoff cannot be in the future.")

    specs = _feature_schema(features)
    universe = iter(_membership_events(memberships))
    incoming = iter(_observation_events(observations, specs))
    next_member, next_observation = next(universe, None), next(incoming, None)
    intervals = defaultdict(dict)
    values = {}
    eligible = set()
    result = []
    for at in moments:
        while next_member is not None and next_member.known <= at:
            intervals[next_member.instrument][next_member.start] = next_member
            next_member = next(universe, None)
        while next_observation is not None and next_observation.known <= at:
            key = (next_observation.instrument, next_observation.feature)
            previous = values.get(key)
            if previous is None or next_observation.observed >= previous.observed:
                values[key] = next_observation
            next_observation = next(incoming, None)

        comparable = defaultdict(list)
        for instrument, versions in sorted(intervals.items()):
            active = [entry for entry in versions.values()
                      if entry.start <= at and (entry.end is None or at < entry.end)]
            if len(active) > 1:
                raise ValueError(f"Overlapping known membership intervals for {instrument}.")
            if not active:
                continue
            if (len(result) + 1) * len(specs) > _MAX_CELLS:
                raise ValueError(f"Panel exceeds {_MAX_CELLS:,} feature cells. Request a smaller window or universe.")
            member = active[0]
            eligible.add((at, instrument))
            cells = []
            for spec in specs.values():
                observation = values.get((instrument, spec.name))
                cell = _cell(observation, spec, at)
                if cell["status"] == "available" and spec.transform != "raw":
                    comparable[(spec.name, observation.observed.date())].append(cell)
                cells.append(cell)
            result.append({
                "as_of": _iso(at), "instrument": instrument,
                "membership": {"effective_from": _iso(member.start), "known_at": _iso(member.known),
                               "effective_until": _iso(member.end) if member.end is not None else None},
                "features": cells,
            })
        for (name, observed_date), cells in comparable.items():
            _transform_group(cells, specs[name], observed_date)

    return {
        "panel": result,
        "forward_labels": _label_rows(forward_labels, cutoff, set(moments), eligible) if cutoff is not None else [],
        "label_cutoff": _iso(cutoff) if cutoff is not None else None,
        "assumptions": (
            "Membership is [effective_from, effective_until) as known on each snapshot; equal bounds "
            "revoke that interval. Use complete supplied membership history including exits. "
            "Features use the latest observation and revision already known; missing or stale "
            "values are not replaced. Transforms compare active members with the same declared unit "
            "and same observation UTC date within one snapshot. Forward labels use a separate cutoff "
            "and are not inputs to normalization."
        ),
    }
