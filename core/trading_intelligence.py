"""Causal, read-only chart and personal strategy assessments."""
from datetime import datetime, time
from hashlib import sha256
import json
import math
from statistics import mean, median

from core.strategy_engine import causal_swings, compute_indicators, detect_market_regime, parse_bars
from core.trading_alerts import COMPARE, IST

TIMEFRAMES = {"1m": 60, "3m": 180, "5m": 300, "15m": 900}
BAR_FIELDS = {"open", "high", "low", "close", "volume"}
INDICATORS = {"ema": "ema", "sma": "sma", "rsi": "rsi_wilder", "adx": "adx_wilder",
              "macd": "macd_12_26", "macd_signal": "macd_signal_9",
              "vwap_proxy": "rolling_vwap_proxy", "bollinger_upper": "bollinger_upper",
              "bollinger_lower": "bollinger_lower"}
FEATURES = INDICATORS.keys() | BAR_FIELDS | {"prev_" + field for field in BAR_FIELDS} | {
    "body", "body_ratio", "closing_strength", "relative_volume", "support", "resistance", "atr", "oi", "oi_change", "oi_day_change",
    "price", "spread", "spread_pct", "iv", "delta", "gamma", "theta", "vega", "basis",
}
PRICE_FIELDS = {"price", "close", "support", "resistance", "open", "high", "low"}
ACTIVE = {"potential setup", "developing setup", "confirmation pending", "strategy confirmed"}


def number(value):
    if type(value) in (float, int) and abs(value) <= 1e14 and math.isfinite(value):
        return value
    return None


def completed(rows, timeframe, cutoff):
    """Provider candles are stamped at their interval start."""
    duration = TIMEFRAMES[timeframe]
    unique = {}
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) not in (6, 7):
            raise ValueError("Expected timestamp and OHLCV with optional open interest.")
        stamp = row[0]
        if type(stamp) is not int or stamp <= 0:
            raise ValueError("Expected positive integer candle timestamps.")
        if stamp + duration > cutoff:
            continue
        if any(number(value) is None for value in row[:6]):
            raise ValueError("Completed candle has missing or invalid OHLCV.")
        normalized = list(row[:6])
        if len(row) == 7:
            oi = number(row[6])
            normalized.append(oi if oi is not None and oi >= 0 else None)
        if stamp in unique and normalized != unique[stamp]:
            raise ValueError("Provider returned conflicting candles for one timestamp.")
        unique[stamp] = normalized
    result = [unique[stamp] for stamp in sorted(unique)]
    parse_bars([row[:6] for row in result])
    if any(row[3] > min(row[1], row[4]) or row[2] < max(row[1], row[4]) for row in result):
        raise ValueError("Completed candle high/low does not contain its open and close.")
    return result


def chart(rows, old_regime=None):
    bars = parse_bars([row[:6] for row in rows])
    _, o, h, low, c, v = rows[-1][:6]
    _, po, ph, pl, pc, pv = rows[-2][:6]
    baseline = rows[max(0, len(rows) - 21):-1]
    resistance = max(row[2] for row in baseline)
    support = min(row[3] for row in baseline)
    previous_volume = mean(row[5] for row in baseline)
    relative_volume = v / previous_volume if previous_volume > 0 and v > 0 else None
    swings = causal_swings(bars.highs, bars.lows)
    indicators = compute_indicators(bars) if len(rows) >= 15 else {}
    last_indicators = {key: number(float(indicators[name][-1])) if name in indicators else None
                       for key, name in INDICATORS.items()}
    regime = detect_market_regime(bars, indicators=indicators) if len(rows) >= 20 else {
        "trend": "unknown", "volatility": "unknown", "atr": None, "squeeze": None,
    }
    regime["transition"] = None if old_regime is None else old_regime["trend"] != regime["trend"]
    regime["reversal_candidate"] = bool(regime["transition"] and
                                        {old_regime["trend"], regime["trend"]} == {"up", "down"})
    upper, lower, body = h - max(o, c), min(o, c) - low, abs(c - o)
    pattern = "doji" if h > low and body <= .1 * (h - low) else None
    if body > 0 and lower >= 2 * body and upper <= body:
        pattern = "long lower wick"
    elif body > 0 and upper >= 2 * body and lower <= body:
        pattern = "long upper wick"
    elif c > o and pc < po and c >= po and o <= pc:
        pattern = "bullish body engulfing"
    elif c < o and pc > po and c <= po and o >= pc:
        pattern = "bearish body engulfing"
    events = []
    if c > resistance:
        events.append("breakout")
    elif h > resistance and c <= resistance:
        events.append("upside rejection / false-breakout candidate")
    if c < support:
        events.append("breakdown")
    elif low < support and c >= support:
        events.append("downside rejection / false-breakout candidate")
    if len(baseline) >= 2:
        older = baseline[:-1]
        prior_high, prior_low = max(row[2] for row in older), min(row[3] for row in older)
        if pc > prior_high and low <= prior_high:
            events.append("upside retest held" if c > prior_high else "upside breakout failed")
        if pc < prior_low and h >= prior_low:
            events.append("downside retest held" if c < prior_low else "downside breakdown failed")
    oi = number(rows[-1][6]) if len(rows[-1]) == 7 else None
    prior_oi = number(rows[-2][6]) if len(rows[-2]) == 7 else None
    return {
        "facts": {"open": o, "high": h, "low": low, "close": c, "volume": v, "prev_open": po,
                  "prev_high": ph, "prev_low": pl, "prev_close": pc, "prev_volume": pv,
                  "support": support, "resistance": resistance, "relative_volume": relative_volume,
                  "atr": regime["atr"], "oi": oi, **last_indicators,
                  "body": body, "body_ratio": body/(h-low) if h > low else None,
                  "closing_strength": (c-low)/(h-low) if h > low else None,
                  "oi_change": oi - prior_oi if oi is not None and prior_oi is not None else None},
        "sample_size": len(rows), "regime": regime, "pattern": pattern, "structure": _structure(swings, len(rows)-1),
        "events": events, "liquidity_candidates": {"recent_swing_highs": swings["highs"][-3:],
                                                     "recent_swing_lows": swings["lows"][-3:]},
        "body": body, "upper_wick": upper, "lower_wick": lower,
        "closing_strength": (c - low) / (h - low) if h > low else None,
        "opening_gap": o - pc, "prior_range_gap": low - ph if low > ph else h - pl if h < pl else 0,
    }


def _structure(swings, current):
    result = {}
    for side in ("highs", "lows"):
        points = swings[side][-2:]
        result[side] = {"pivots": points, "direction": None, "slope_per_bar": None, "projected_level": None}
        if len(points) == 2:
            before, after = points
            slope = (after["price"] - before["price"]) / (after["index"] - before["index"])
            result[side].update(direction="higher" if slope > 0 else "lower" if slope < 0 else "equal",
                                slope_per_bar=slope, projected_level=after["price"] + slope * (current - after["index"]))
    return result


def version(strategy):
    payload = json.dumps(strategy, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(payload.encode()).hexdigest()[:20]


def validate_strategy(strategy):
    allowed = {"name", "side", "rules", "invalidate", "no_trade", "stop", "target",
               "min_rr", "max_risk_pct", "regimes", "entry_min", "entry_max",
               "start", "end", "expiry_bars", "outcome_bars",
               "quantity", "account_equity", "max_position_risk_pct"}
    if not isinstance(strategy, dict) or strategy.keys() - allowed:
        raise ValueError("Unknown personal strategy field.")
    if not isinstance(strategy.get("name"), str) or not strategy["name"].strip() or len(strategy["name"]) > 80:
        raise ValueError("Use a strategy name of up to 80 characters.")
    if strategy.get("side") not in ("long", "short"):
        raise ValueError("Strategy side must be long or short.")
    for key in ("stop", "target", "min_rr", "max_risk_pct", "entry_min", "entry_max",
                "quantity", "account_equity", "max_position_risk_pct"):
        if key in strategy and (number(strategy[key]) is None or strategy[key] <= 0):
            raise ValueError(f"{key} must be a positive number.")
    if not all(key in strategy for key in ("stop", "target", "min_rr", "max_risk_pct")):
        raise ValueError("Set stop, target, min_rr and max_risk_pct explicitly.")
    position = {"quantity", "account_equity", "max_position_risk_pct"}
    if strategy.keys() & position and not position <= strategy.keys():
        raise ValueError("Position risk requires quantity, account_equity and max_position_risk_pct.")
    stop, target = strategy["stop"], strategy["target"]
    if (target > stop) != (strategy["side"] == "long") or stop == target:
        raise ValueError("Stop and target are inconsistent with the strategy side.")
    if strategy.get("entry_min", 0) > strategy.get("entry_max", math.inf):
        raise ValueError("Entry limits are reversed.")
    for key in ("expiry_bars", "outcome_bars"):
        if key in strategy and (type(strategy[key]) is not int or not 1 <= strategy[key] <= 60):
            raise ValueError(f"{key} must be an integer from 1 to 60.")
    if "regimes" in strategy and (not isinstance(strategy["regimes"], list)
                                   or any(not isinstance(item, str) for item in strategy["regimes"])):
        raise ValueError("Use a list of exact regime labels in regimes.")
    start, end = (time.fromisoformat(strategy.get(key, default))
                  for key, default in (("start", "00:00"), ("end", "23:59:59")))
    if start.tzinfo or end.tzinfo or start >= end:
        raise ValueError("Set a same-day strategy window in IST.")
    for group in ("rules", "invalidate", "no_trade"):
        rules = strategy.get(group, [])
        if not isinstance(rules, list) or len(rules) > 64:
            raise ValueError("Use up to 64 rules per group.")
        for rule in rules:
            if (not isinstance(rule, dict) or set(rule) - {"field", "op", "value", "required"}
                    or rule.get("field") not in FEATURES or rule.get("op") not in COMPARE
                    or type(rule.get("required", True)) is not bool):
                raise ValueError("Use a supported rule field, operator and required flag.")
            value = rule.get("value")
            if number(value) is None and not (isinstance(value, str) and value in FEATURES):
                raise ValueError("Use a finite threshold or another supported field.")
            if group != "rules" and "required" in rule:
                raise ValueError("Invalidation and no-trade rules cannot be optional.")
    if not any(rule.get("required", True) for rule in strategy.get("rules", [])):
        raise ValueError("A personal strategy requires at least one mandatory rule.")


def checks(rules, facts):
    evaluated = []
    for rule in rules:
        actual = number(facts.get(rule["field"]))
        value = rule["value"]
        reference = number(facts.get(value)) if isinstance(value, str) else value
        result = ("unknown" if actual is None or reference is None
                  else "pass" if COMPARE[rule["op"]](actual, reference) else "fail")
        evaluated.append({**rule, "actual": actual, "reference": reference, "result": result})
    return evaluated


def personal(strategy, facts, regime, candle_close, *, usable, prior=None, timeframe="1m"):

    fingerprint = version(strategy)
    prior = prior if prior and prior["version"] == fingerprint else {}
    conditions = checks(strategy["rules"], facts)
    mandatory = [row for row in conditions if row.get("required", True)]
    complete = sum(row["result"] == "pass" for row in mandatory)
    unknown = any(row["result"] == "unknown" for row in mandatory)
    prohibitions = checks(strategy.get("no_trade", []), facts)
    invalidators = checks(strategy.get("invalidate", []), facts)
    close_time = datetime.fromtimestamp(candle_close, IST).time()
    start = time.fromisoformat(strategy.get("start", "00:00"))
    end = time.fromisoformat(strategy.get("end", "23:59:59"))
    in_window = start <= close_time <= end
    same_day = (not prior or datetime.fromtimestamp(prior["candle"], IST).date()
                == datetime.fromtimestamp(candle_close, IST).date())
    eligible = not strategy.get("regimes") or regime.get("label") in strategy["regimes"]
    close = facts["close"]
    sign = 1 if strategy["side"] == "long" else -1
    stop, target = strategy["stop"], strategy["target"]
    distance, reward = sign * (close - stop), sign * (target - close)
    rr = reward / distance if distance > 0 else None
    loss_pct = 100 * distance / close
    position_pct = (100 * max(0, distance) * strategy["quantity"] / strategy["account_equity"]
                    if "quantity" in strategy else None)
    risk_ok = (rr is not None and rr >= strategy["min_rr"] and loss_pct <= strategy["max_risk_pct"]
               and (position_pct is None or position_pct <= strategy["max_position_risk_pct"]))
    in_zone = strategy.get("entry_min", 0) <= close <= strategy.get("entry_max", math.inf)
    opened = prior.get("opened") if prior.get("state") in ACTIVE else None
    expired = opened is not None and (
        not same_day or candle_close >= opened + strategy.get("expiry_bars", 10) * TIMEFRAMES[timeframe])
    if not usable:
        state = "confirmation pending" if complete or unknown else "no setup"
    elif prior.get("state") in {"missed setup", "invalidated", "expired", "outcome recorded"} and complete == len(mandatory) and same_day:
        state = prior["state"]
    elif any(row["result"] == "pass" for row in invalidators) or distance <= 0 and opened is not None:
        state = "invalidated"
    elif opened is not None and (not in_window or expired):
        state = "expired"
    elif not in_window or not eligible or any(row["result"] == "pass" for row in prohibitions):
        state = "no setup"
    elif unknown or any(row["result"] == "unknown" for row in prohibitions + invalidators):
        state = "confirmation pending"
    elif complete == len(mandatory):
        state = "risk rejected" if not risk_ok else "strategy confirmed" if in_zone else "missed setup"
    elif complete:
        state = "developing setup"
    elif any(row["field"] == "close" and row["reference"] is not None and
             abs(close - row["reference"]) <= (facts.get("atr") or 0) for row in mandatory):
        state = "potential setup"
    else:
        state = "no setup"
    return {
        "name": strategy["name"], "version": fingerprint, "state": state, "candle": candle_close,
        "opened": (opened or candle_close) if state in ACTIVE else None,
        "conditions": conditions, "pending_conditions": [row for row in mandatory if row["result"] != "pass"],
        "condition_completion_pct": 100 * complete / len(mandatory), "no_trade": prohibitions,
        "invalidation_rules": invalidators, "eligible_regime": eligible, "in_time_window": in_window,
        "supporting_evidence": [row for row in conditions if row["result"] == "pass"],
        "opposing_evidence": [row for row in mandatory if row["result"] == "fail"],
        "confirmation_levels": [row["reference"] for row in mandatory
                                if row["field"] == "close" and row["reference"] is not None],
        "stop": stop, "target": target, "risk": {"rr": rr, "price_risk_pct": max(0, loss_pct),
                                                  "passes": risk_ok, "in_entry_zone": in_zone,
                                                  "reference_close": close, "position_risk_pct": position_pct,
                                                  "scope": "price risk before costs"},
    }


def scenarios(analysis, strategy=None):
    facts = analysis["facts"]
    support, resistance = facts["support"], facts["resistance"]
    relative = facts["relative_volume"]
    volume = "Relative volume unavailable" if relative is None else f"Observed relative volume {relative:.2f}×"
    items = [
        ("bullish breakout", f"Close above {resistance:g}", f"Close back at or below {resistance:g}",
         facts["close"] > resistance, "Failed follow-through above resistance"),
        ("bearish breakdown", f"Close below {support:g}", f"Close back at or above {support:g}",
         facts["close"] < support, "Failed follow-through below support"),
        ("sideways", f"Closes remain within {support:g}–{resistance:g}", "Sustained close outside the range",
         support <= facts["close"] <= resistance, "Expansion beyond the recent range"),
        ("rejection / false breakout", "Trade beyond a boundary and close back inside",
         "A later close holds outside the range", any("rejection" in event for event in analysis["events"]),
         "Price holds outside the broken boundary"),
        ("retest", "A broken boundary is revisited and the close holds on the breakout side",
         "Close crosses back through the retested level", any("retest held" in event for event in analysis["events"]),
         "A failed retest can turn into a reversal"),
        ("volatility expansion", "Closed range expands after compression", "Closed ranges stay compressed",
         bool(analysis["regime"]["squeeze"]), "Compression can persist or resolve in either direction"),
    ]
    return [{
        "scenario": name, "required": requirement, "invalidation": invalidation,
        "supporting": [volume, "The latest completed bar or regime supports monitoring this condition"] if supports else [volume],
        "opposing": [] if supports else ["No matching evidence on the latest completed bar or regime"],
        "risk": risk, "probability": None,
        "potential_strategy_status": "Recheck all mandatory rules and risk after a completed bar" if strategy else "No personal strategy selected",
    } for name, requirement, invalidation, supports, risk in items]


def decide_outcome(rows, forecast):
    """Use later completed bars only; ambiguous intrabar hits are censored."""
    horizon = forecast["horizon"]
    duration = TIMEFRAMES[forecast["timeframe"]]
    first = forecast.get("first_bar", forecast["candle"])
    future = [row for row in rows if row[0] >= first][:horizon]
    for index, row in enumerate(future):
        if row[0] != first + index * duration:
            return "coverage gap", None
        if forecast["side"] == "long":
            stop_hit, target_hit = row[3] <= forecast["stop"], row[2] >= forecast["target"]
        else:
            stop_hit, target_hit = row[2] >= forecast["stop"], row[3] <= forecast["target"]
        if stop_hit and target_hit:
            return "ambiguous", None
        if stop_hit or target_hit:
            return ("target", 1) if target_hit else ("stop", 0)
    return ("timed out", 0) if len(future) >= horizon else (None, None)


def summarize_risk(records):
    observed = [row["rr"] for row in records if number(row.get("rr")) is not None]
    return {"minimum": min(observed), "median": median(observed), "maximum": max(observed)} if observed else None
