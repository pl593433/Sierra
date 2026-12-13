"""Developing observations and conditional setup hypotheses from timestamped samples."""
from statistics import StatisticsError, correlation

from core.trading_intelligence import TIMEFRAMES, number, personal

MODEL_VERSION = "intrabar-checkpoint-v1"
EVENTS = {
    "close_beyond": "The next authoritative close satisfies the frozen confirmation comparison",
    "continuation": "After an observed breakout attempt, the close extends past the issue-time price and holds the boundary",
    "intrabar_false_breakout": "After an observed breakout attempt, the close returns to or inside the frozen boundary",
    "successful_retest": "After an observed cross, revisit and rebound, the close holds beyond the boundary",
    "invalidation": "The authoritative close crosses the configured stop in the invalidating direction",
}


def develop(points, frame, now, *, anchor=0, source, average_volume=None, atr=None):
    duration = TIMEFRAMES[frame]
    start = anchor + (now-anchor)//duration*duration
    rows = [point for point in points if start <= point.stamp <= now]
    if not rows:
        return None
    prices = [point.price for point in rows]
    first, last = rows[0], rows[-1]
    opening, high, low, close = prices[0], max(prices), min(prices), prices[-1]
    elapsed = now - start
    gaps = [right.stamp-left.stamp for left, right in zip(rows, rows[1:])]
    widest = max([first.stamp-start, now-last.stamp, *gaps])
    from_socket = source == "FYERS Data Socket samples"
    # Continuous *observed* coverage. The standard socket does not certify receipt of every trade.
    continuous = from_socket and len(rows) >= 4 and widest <= min(12, duration // 5)
    differences = [right-left for left, right in zip(prices, prices[1:]) if right != left]
    upticks = sum(value > 0 for value in differences)
    volumes = [point.volume for point in rows]
    volume_delta = (volumes[-1]-volumes[0] if from_socket and len(rows) > 1
                    and all(value is not None for value in volumes)
                    and all(b >= a for a, b in zip(volumes, volumes[1:])) else None)
    relative = (volume_delta/average_volume if volume_delta is not None and continuous and average_volume else None)
    volume_pace = relative*duration/elapsed if relative is not None and elapsed >= duration*.2 else None
    seconds = last.stamp-first.stamp
    velocity = (close-opening)/seconds if seconds else None
    acceleration = None
    if seconds >= 4:
        middle = next((point for point in rows if point.stamp >= first.stamp + seconds/2), last)
        left, right = middle.stamp-first.stamp, last.stamp-middle.stamp
        if left and right:
            acceleration = ((close-middle.price)/right - (middle.price-opening)/left) / (seconds/2)
    midpoint = (last.bid+last.ask)/2 if last.bid is not None and last.ask is not None else None
    spread = last.ask-last.bid if midpoint is not None else None
    return {
        "status": "developing", "source": source, "start": start, "ends": start+duration,
        "observed_at": last.stamp, "first_sample_at": first.stamp, "seconds_remaining": duration-elapsed, "elapsed_fraction": elapsed/duration,
        "observed_ohlc": {"open": opening, "high": high, "low": low, "close": close},
        "body": abs(close-opening), "upper_wick": high-max(opening, close), "lower_wick": min(opening, close)-low,
        "relative_body": abs(close-opening)/(high-low) if high > low else None,
        "momentum_pct": 100*(close/opening-1), "velocity_per_second": velocity, "acceleration_per_second2": acceleration,
        "uptick_share": upticks/len(differences) if differences else None,
        "trade_relative_to_quote_midpoint": close-midpoint if midpoint is not None else None,
        "observed_volume_delta": volume_delta, "relative_volume_so_far": relative, "relative_volume_linear_pace": volume_pace,
        "observed_range_to_closed_atr": (high-low)/atr if atr else None, "closed_atr": atr,
        "range_state": ("expanding" if high-low >= atr else "compressed so far" if elapsed >= duration*.5 and high-low < atr*.5
                        else "within trailing ATR") if atr else "unavailable",
        "sample_count": len(rows), "max_gap_seconds": widest, "stream_coverage_pass": continuous, "spread": spread,
        "coverage": "timestamped socket samples" if continuous else "partial sampled path",
        "limitation": "Open/high/low represent observed samples. Upticks and quote midpoint are pressure proxies.",
    }


def _sequence(points, candle, level, direction, atr):
    ordered = [row for row in points if candle["start"] <= row.stamp <= candle["observed_at"]]
    # Order within the same provider second is ambiguous without exchange sequence IDs.
    distinct = {}
    for row in ordered:
        distinct.setdefault(row.stamp, set()).add(row.price)
    if any(len(prices) > 1 for prices in distinct.values()):
        return False, False, False, True
    first_cross = None
    revisit = None
    rejected = False
    margin = (atr or abs(level)*.001)*.15
    rebound = False
    prior_inside = False
    for stamp, values in distinct.items():
        value = direction*(next(iter(values))-level)
        if value <= 0:
            prior_inside = True
        if first_cross is None and prior_inside and value > 0:
            first_cross = stamp
        elif first_cross is not None and stamp > first_cross and value <= margin:
            revisit = stamp
            rejected |= value <= 0
        elif revisit is not None and stamp > revisit and value > margin:
            rebound = True
    return first_cross is not None, rebound, rejected, False


def anticipate(strategy, candle, chart, points, *, timeframe):
    baseline = chart["facts"]
    assumed = candle["observed_ohlc"]
    regime = chart["regime"]
    # Only explicitly known or hypothetical fields enter the provisional rule check.
    facts = {**assumed, "price": assumed["close"], "spread": candle["spread"], "support": baseline["support"],
             "resistance": baseline["resistance"], "atr": baseline.get("atr"),
             "relative_volume": candle["relative_volume_so_far"], "volume": None,
             "prev_close": baseline["close"], "prev_open": baseline["open"], "prev_high": baseline["high"],
             "prev_low": baseline["low"], "prev_volume": baseline["volume"],
             "body": candle["body"], "body_ratio": candle["relative_body"],
             "closing_strength": ((assumed["close"]-assumed["low"])/(assumed["high"]-assumed["low"])
                                  if assumed["high"] > assumed["low"] else None)}
    scenario = personal(strategy, facts, regime, candle["ends"], usable=True, timeframe=timeframe)
    close, atr = assumed["close"], baseline.get("atr")
    lines = []
    for check in scenario["conditions"]:
        level = check["reference"]
        if (check["field"] != "close" or not check.get("required", True) or level is None
                or check["op"] not in (">", ">=", "<", "<=")):
            continue
        direction = 1 if check["op"] in (">", ">=") else -1
        crossed, retest, rejected, ambiguous = _sequence(points, candle, level, direction, atr)
        lines.append({"level": level, "op": check["op"], "direction": direction, "distance": direction*(level-close),
                      "cross_observed": crossed, "retest_observed": retest, "rejection_observed": rejected,
                      "sequence_ambiguous": ambiguous,
                      "rejection_with_volume_proxy": rejected and (candle["relative_volume_linear_pace"] or 0) >= 1.5})
    mandatory = [row for row in scenario["conditions"] if row.get("required", True)]
    near = any(abs(row["distance"]) <= (atr or close*.002)*.5 for row in lines)
    blocked = (not scenario["eligible_regime"] or not scenario["in_time_window"] or
               any(rule["result"] == "pass" for rule in scenario["no_trade"]))
    invalidation = any(rule["result"] == "pass" for rule in scenario["invalidation_rules"])
    stop_at_risk = close <= strategy["stop"] if strategy["side"] == "long" else close >= strategy["stop"]
    state = ("outside configured setup" if blocked else "provisional invalidation" if invalidation or stop_at_risk
             else "provisional risk exceeded" if near and not scenario["risk"]["passes"]
             else "approaching confirmation" if near or any(item["cross_observed"] for item in lines)
             else "developing conditions" if any(rule["result"] == "pass" for rule in mandatory)
             else "watching")
    return {"strategy": scenario["name"], "version": scenario["version"], "state": state,
            "confirmation_status": "awaiting authoritative candle close", "next_check_at": candle["ends"],
            "conditions": scenario["conditions"], "pending": scenario["pending_conditions"],
            "confirmation_levels": lines, "risk_if_closed_here": scenario["risk"], "stop": strategy["stop"],
            "invalidation_rules": scenario["invalidation_rules"], "no_trade": scenario["no_trade"],
            "supporting": scenario["supporting_evidence"], "contradictory": scenario["opposing_evidence"],
            "scenarios": ["A close on the required side still needs all mandatory rules and risk checks.",
                          "A close back through the boundary can weaken the setup.",
                          "A revisit and rebound require the observed price sequence and a close holding the level."]}


def forecast_events(strategy, setup, candle):
    if (not candle["stream_coverage_pass"] or not .40 <= candle["elapsed_fraction"] < .70
            or setup["state"] == "outside configured setup"):
        return {}
    # One frozen checkpoint per event/strategy/candle. Repeated ticks do not increase the cohort.
    line = next((item for item in setup["confirmation_levels"] if not item["sequence_ambiguous"]), None)
    if not line:
        return {}
    close = candle["observed_ohlc"]["close"]
    def hypothesis(details):
        scale = candle["closed_atr"] or close*.002
        distance = abs(close-details["level"])/scale
        return {**details, "issue_price": close,
                "distance_bucket": "within half ATR" if distance <= .5 else "within ATR" if distance <= 1 else "beyond ATR",
                "checkpoint": "early" if candle["elapsed_fraction"] < .55 else "late"}
    events = {"close_beyond": hypothesis(line)}
    if line["cross_observed"]:
        events["continuation"] = hypothesis(line)
        events["intrabar_false_breakout"] = hypothesis(line)
    if line["retest_observed"] and line["direction"]*(close-line["level"]) > 0:
        events["successful_retest"] = hypothesis(line)
    direction = -1 if strategy["side"] == "long" else 1
    events["invalidation"] = hypothesis({**line, "level": strategy["stop"], "direction": direction,
                                         "op": "<=" if direction == -1 else ">="})
    return events


def cross_market(config, candles, collection):
    primary = config["symbol"]
    relationships = []
    for symbol, role in config.get("watchlist", {}).items():
        one = candles.get(primary, {}).get(config["timeframes"][0])
        two = candles.get(symbol, {}).get(config["timeframes"][0])
        if (not one or not two or one["start"] != two["start"] or abs(one["observed_at"]-two["observed_at"]) > 8
                or abs(one["first_sample_at"]-two["first_sample_at"]) > 8
                or one["source"] != two["source"] or one["sample_count"] < 2 or two["sample_count"] < 2
                or abs(one["max_gap_seconds"]-two["max_gap_seconds"]) > 12):
            relationships.append({"symbol": symbol, "role": role, "status": "aligned observations unavailable"})
            continue
        a, b = one["momentum_pct"], two["momentum_pct"]
        values = []
        if one["stream_coverage_pass"] and two["stream_coverage_pass"]:
            first = {row.stamp: row.price for row in collection[primary][1] if row.stamp >= one["start"]}
            second = {row.stamp: row.price for row in collection[symbol][1] if row.stamp >= two["start"]}
            common = sorted(first.keys() & second.keys())
            values = [(first[after]/first[before]-1, second[after]/second[before]-1)
                      for before, after in zip(common, common[1:]) if after-before <= 12]
        relationship = None
        if len(values) >= 8:
            try:
                relationship = correlation(*zip(*values))
            except StatisticsError:
                pass
        relationships.append({"symbol": symbol, "role": role, "status": "sampled co-movement",
                              "paired_returns": len(values), "descriptive_correlation": relationship,
                              "watch_return_pct": a, "reference_return_pct": b,
                              "relative_return_pct_points": b-a, "moves_same_direction": a*b > 0 if a and b else None,
                              "quote_basis_points": (two["observed_ohlc"]["close"]-one["observed_ohlc"]["close"]
                                                     if role == "futures" and symbol == config.get("basis_symbol") else None),
                              "reference_spread": two["spread"],
                              "limitation": "Sampled returns are descriptive and do not establish causation."})
    return relationships
