"""Align verified-label series without silently resampling or looking ahead."""
from dataclasses import dataclass
from datetime import datetime

from core.financial_analysis import number
from core.financial_calendar import utc_instant


@dataclass(frozen=True, slots=True)
class Vintage:
    known_at: datetime
    value: float


def align_observations(series, as_of, max_rows=100, period_start=None):
    """Join exact instants after taking last observed revision as of a cutoff."""
    cutoff = utc_instant(as_of)
    start = utc_instant(period_start) if period_start is not None else None
    if start is not None and start > cutoff:
        raise ValueError("Start must precede the observation cutoff.")
    if type(max_rows) is not int or not 1 <= max_rows <= 250:
        raise ValueError("Report from 1 to 250 aligned rows.")
    if not isinstance(series, list) or not 2 <= len(series) <= 8:
        raise ValueError("Supply 2–8 labelled series.")
    source_details, by_name = [], {}
    for entry in series:
        if not isinstance(entry, dict) or set(entry) != {"name", "source", "unit", "observations"}:
            raise ValueError("Each series needs a name, source, unit and observations.")
        name, source, unit = (entry[k] for k in ("name", "source", "unit"))
        if any(not isinstance(v, str) or not 1 <= len(v.strip()) <= 160 or not v.isprintable()
               for v in (name, source, unit)) or name.strip().casefold() in by_name:
            raise ValueError("Series require unique names and valid source and unit labels.")
        rows = entry["observations"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 5000:
            raise ValueError("Provide 1–5,000 observations per series.")
        eligible, seen = {}, {}
        for row in rows:
            if not isinstance(row, dict) or set(row) != {"period_at","known_at","value"}:
                raise ValueError("Each observation requires period_at, known_at and value.")
            period, known = utc_instant(row["period_at"]), utc_instant(row["known_at"])
            value = number(row["value"], "Observation")
            if known < period:
                raise ValueError("Observed values cannot be available before their period instant.")
            if known > cutoff or (start is not None and period < start):
                continue
            if seen.setdefault((period, known), value) != value:
                raise ValueError("Conflicting values share the same observed and available instant.")
            previous = eligible.get(period)
            if previous is None or known > previous.known_at:
                eligible[period] = Vintage(known, value)
        by_name[name.strip().casefold()] = eligible
        source_details.append({"name":name.strip(), "source":source.strip(), "unit":unit.strip(),
                               "eligible_periods":len(eligible)})
    panels = list(by_name.values())
    common = sorted(set(panels[0]).intersection(*panels[1:]))
    for detail in source_details:
        detail["unpaired_eligible_periods"] = detail["eligible_periods"] - len(common)
    return {"status":"ok" if common else "data_unavailable", "as_of_utc":cutoff.isoformat(),
            "series":source_details, "aligned_count":len(common),
            "omitted_oldest_aligned_rows":max(0,len(common)-max_rows),
            "observations":[{"period_utc":period.isoformat(),
                             "values":[panel[period].value for panel in panels],
                             "known_at_utc":[panel[period].known_at.isoformat() for panel in panels]}
                            for period in common[-max_rows:]],
            "limitation":"Exact timestamp intersection only. No forward fill, resampling, or unit conversion. Caller-supplied labels and availability times require independent provenance."}
