"""Causal intrabar replay with a ledger isolated from production and scoring on a held-out tail."""
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from core import trading_evidence as evidence, trading_intrabar as intrabar
from core.trading_intelligence import TIMEFRAMES, chart, completed, number
from core.trading_stream import Point


def replay(payload, strategy):
    frame, symbol, source, end = (payload[key] for key in ("timeframe", "symbol", "source", "as_of"))
    if frame not in TIMEFRAMES or type(end) is not int or not isinstance(source, str) or not source.strip():
        raise ValueError("Supply exact replay provenance, timeframe and UTC cutoff.")
    duration = TIMEFRAMES[frame]
    bars = payload["bars"]
    samples = payload["samples"]
    if not isinstance(bars, list) or not isinstance(samples, list) or len(bars) > 5000 or len(samples) > 75000:
        raise ValueError("Replay supports at most 5,000 bars and 75,000 observations.")
    # Each completed observation carries its point-in-time availability explicitly.
    if any(not isinstance(item, dict) or set(item) != {"known_at", "bar"}
           or type(item["known_at"]) is not int or not isinstance(item["bar"], list) or len(item["bar"]) not in (6, 7)
           or type(item["bar"][0]) is not int or item["known_at"] < item["bar"][0]+duration for item in bars):
        raise ValueError("Every closed bar needs known_at and a sound completion timestamp.")
    entries = sorted((item for item in bars if item["known_at"] <= end), key=lambda item: item["known_at"])
    if len({item["bar"][0] for item in entries}) != len(entries):
        raise ValueError("Replay requires one point-in-time version of each closed bar.")
    starts = sorted(item["bar"][0] for item in entries)
    completed([item["bar"] for item in entries], frame, end)
    grouped = defaultdict(list)
    for observation in samples:
        if (not isinstance(observation, list) or len(observation) != 4
                or any(type(observation[i]) is not int for i in (0, 1))):
            raise ValueError("Each sample requires [exchange_epoch, known_at, price, cumulative_volume_or_null].")
        stamp, known, price, volume = observation
        if (not 0 < stamp <= known or number(price) is None or price <= 0
                or volume is not None and (number(volume) is None or volume < 0)):
            raise ValueError("A sample has invalid time, price or volume.")
        i = bisect_right(starts, stamp) - 1
        if i >= 0 and stamp < starts[i]+duration and known <= end:
            grouped[starts[i]].append((known, Point(stamp, price, volume)))
    # Build a deterministic chronological schedule from the supplied timestamps only.
    split = starts[int(len(starts)*.7)]
    holdout = []
    seen_outcomes = {}
    cursor = 0
    with TemporaryDirectory(prefix="sierra_intrabar_replay_") as folder, closing(
            evidence.connect(Path(folder)/"replay.sqlite3")) as db:
        for start in starts:
            checkpoint = start + int(duration*.5)
            while cursor < len(entries) and entries[cursor]["known_at"] <= checkpoint:
                item = entries[cursor]
                seen_outcomes[item["bar"][0]] = item["bar"]
                cursor += 1
            data = sorted(seen_outcomes.values())[-160:]
            if len(data) < 20 or data[-1][0]+duration != start:
                continue
            # Preserve arrival order within a connection, omitting duplicate updates. A late event
            # cannot become historical input to a previously issued prediction.
            points = []
            for known, point in sorted(grouped[start], key=lambda item: item[0]):
                if known > checkpoint:
                    break
                if points and (point.stamp < points[-1].stamp or point == points[-1]):
                    continue
                points.append(point)
            closed = chart(data[-160:])
            report = {"watch": "isolated replay", "symbol": symbol, "timeframe": frame, "chart": closed}
            evidence.resolve_predictions(db, report["watch"], data, {}, start, checkpoint)
            facts = closed["facts"]
            closed["facts"] = {**facts, "support": min(row[3] for row in data[-20:]),
                               "resistance": max(row[2] for row in data[-20:])}
            developing = intrabar.develop(points, frame, checkpoint, anchor=start, source="FYERS Data Socket samples",
                                          average_volume=sum(row[5] for row in data[-20:])/20, atr=facts["atr"])
            if not developing:
                continue
            setup = intrabar.anticipate(strategy, developing, closed, points, timeframe=frame)
            selected = intrabar.forecast_events(strategy, setup, developing)
            issued = evidence.intrabar_forecasts(db, report, setup, developing, selected, checkpoint)
            if issued and start >= split:
                holdout.append(start)
        for item in entries[cursor:]:
            row = item["bar"]
            seen_outcomes[row[0]] = row
        evidence.resolve_predictions(db, "isolated replay", sorted(seen_outcomes.values()), {}, end, end)
        result = evidence.prospective_validation(db, "isolated replay", end+1, issued_after=split)
        issued_total, scored, censored = db.execute("SELECT COUNT(*),COUNT(outcome),"
            "SUM(CASE WHEN resolved IS NOT NULL AND outcome IS NULL THEN 1 ELSE 0 END) "
            "FROM trading_predictions WHERE issued>=?", (split,)).fetchone()
    return {"status": "isolated historical intrabar replay", "source": source,
            "timeframe": frame, "symbol": symbol, "cutoff": end, "holdout_start": split,
            "holdout_forecast_candles": len(holdout), "holdout_issued": issued_total,
            "holdout_resolved_binary": scored, "holdout_censored": censored or 0,
            "results": result,
            "limitation": "Caller-supplied feed availability and fixed rule provenance require independent verification."}
