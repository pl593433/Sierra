"""Local trading observations, predictions and chronologically resolved outcomes."""
import json
import sqlite3

from core.financial_analysis import beta_update, conditional_probability
from core.financial_risk import binary_forecast
from core.trading_intrabar import EVENTS, MODEL_VERSION
from core.trading_alerts import COMPARE
from core.trading_intelligence import TIMEFRAMES, decide_outcome, summarize_risk
from core.trading_storage import STRATEGY_ALERTS_DIR

DB = STRATEGY_ALERTS_DIR / "intelligence.sqlite3"
MIN_SAMPLE = 30


def connect(path=DB):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS trading_bars (
            symbol TEXT, timeframe TEXT, stamp INTEGER, retrieved INTEGER, bar TEXT,
            PRIMARY KEY(symbol, timeframe, stamp)
        );
        CREATE TABLE IF NOT EXISTS trading_assessments (
            watch TEXT PRIMARY KEY, observed INTEGER, payload TEXT
        );
        CREATE TABLE IF NOT EXISTS trading_predictions (
            watch TEXT, strategy TEXT, instrument TEXT, timeframe TEXT, regime TEXT,
            kind TEXT, candle INTEGER, issued INTEGER, payload TEXT,
            resolved INTEGER, outcome INTEGER, disposition TEXT,
            PRIMARY KEY(watch, strategy, kind, candle)
        );
        CREATE INDEX IF NOT EXISTS trading_prediction_cohort
            ON trading_predictions(watch,strategy,kind,regime,resolved);
        CREATE TABLE IF NOT EXISTS trading_corrections (
            watch TEXT, candle INTEGER, kind TEXT, recorded INTEGER,
            PRIMARY KEY(watch, candle, kind)
        );
        CREATE TABLE IF NOT EXISTS trading_alert_log (
            watch TEXT, kind TEXT, event TEXT, observed INTEGER, message TEXT,
            PRIMARY KEY(watch, kind, event)
        );
    """)
    return db


def save_bars(db, symbol, timeframe, rows, retrieved):
    db.executemany("INSERT INTO trading_bars VALUES(?,?,?,?,?) "
                   "ON CONFLICT DO UPDATE SET bar=excluded.bar,retrieved=excluded.retrieved "
                   "WHERE excluded.retrieved >= trading_bars.retrieved",
                   [(symbol, timeframe, row[0], retrieved, json.dumps(row, allow_nan=False)) for row in rows])


def cached_bars(db, symbol, timeframe, limit=160, cutoff=2**63-1):
    rows = db.execute("SELECT bar FROM trading_bars WHERE symbol=? AND timeframe=? AND stamp<=? "
                      "ORDER BY stamp DESC LIMIT ?", (symbol, timeframe, cutoff, limit))
    return [json.loads(bar) for (bar,) in reversed(rows.fetchall())]


def latest(db, watch=None):
    if watch is None:
        record = db.execute("SELECT payload FROM trading_assessments ORDER BY observed DESC LIMIT 1").fetchone()
    else:
        record = db.execute("SELECT payload FROM trading_assessments WHERE watch=?", (watch,)).fetchone()
    return json.loads(record[0]) if record else None


def estimate(db, watch, strategy, regime, kind, cutoff, horizon, timeframe, bar_age):
    # Condition on an exact strategy fingerprint, timeframe/watch, trend and volatility pair.
    rows = db.execute(
        "SELECT payload,outcome,resolved FROM trading_predictions WHERE watch=? AND strategy=? "
        "AND regime=? AND kind=? AND outcome IN (0,1) AND resolved<=? ORDER BY resolved",
        (watch, strategy, regime, kind, cutoff),
    ).fetchall()
    samples = [(json.loads(payload), outcome, resolved) for payload, outcome, resolved in rows]
    source = ("Timestamped FYERS Data Socket samples at issue; authoritative FYERS completed candles at resolution"
              if kind in EVENTS else "FYERS closed bars and eligible decision-time snapshots recorded by Sierra")
    result = {
        "outcome": EVENTS.get(kind) or ("Strategy confirmation on the next consecutive completed bar"
                    if kind == "formation" else "Next consecutive close back across the observed breakout boundary"
                    if kind == "false_breakout" else "Target touched before stop in the first fully observable post-forecast bars"),
        "horizon_bars": horizon, "timeframe": timeframe, "strategy_version": strategy,
        "market_regime": regime, "sample_size": len(samples), "source": source,
        "data_freshness": {"latest_resolved_at": samples[-1][2] if samples else None, "bar_age_seconds": bar_age},
        "method": "Matched empirical Bernoulli rate with Wilson 95% interval and Beta(1,1) posterior mean",
        "probability": None, "uncertainty_95": None,
        "validation_status": "prospective outcome logging; insufficient matching observations",
    }
    if len(samples) < MIN_SAMPLE or "unknown" in regime:
        result["reason"] = f"Reliable probability unavailable. Requires a known regime and at least {MIN_SAMPLE} matching resolved outcomes."
        return result
    hits = sum(sample[1] for sample in samples)
    empirical = conditional_probability(hits, len(samples))
    forecasted = [(payload["probability"], outcome) for payload, outcome, _ in samples
                  if payload.get("probability") is not None]
    result.update(probability=empirical["probability"], uncertainty_95=empirical["wilson_95_interval"],
                  posterior_mean=beta_update(hits, len(samples) - hits)["posterior_mean"],
                  validation_status="chronological prospective observations; no independent model validation",
                  calibration=calibration(forecasted), payoff_rr_distribution=summarize_risk([row[0] for row in samples]))
    if kind == "target":
        stop_count = sum(payload.get("disposition") == "stop" for payload, _, _ in samples)
        result["mean_resolved_payoff_r_excluding_timeouts"] = (
            (sum(payload["rr"] for payload, outcome, _ in samples if outcome == 1) - stop_count)
            / (hits + stop_count) if hits + stop_count else None)
    return result


def calibration(pairs):
    if not pairs:
        return None
    pairs = pairs[-5000:]
    predictions, outcomes = zip(*pairs)
    score = binary_forecast(list(predictions), list(outcomes), bins=5)
    buckets = []
    for lower in range(0, 100, 20):
        selected = [(p, y) for p, y in pairs if min(99, int(p * 100)) // 20 * 20 == lower]
        if selected:
            n = len(selected)
            buckets.append({"lower": lower / 100, "count": n, "mean_prediction": sum(p for p, _ in selected) / n,
                            "observed_rate": sum(y for _, y in selected) / n})
    return {**score, "reliability": buckets}


def resolve_predictions(db, watch, rows, signals, candle, observed, *, closing_only=False):
    outcomes = {}
    for fingerprint, kind, stamp, payload in db.execute(
        "SELECT strategy,kind,candle,payload FROM trading_predictions "
        "WHERE watch=? AND resolved IS NULL AND candle<?", (watch, candle),
    ).fetchall():
        if closing_only and kind == "formation":
            continue
        forecast = json.loads(payload)
        if kind in EVENTS:
            closing = forecast["ends"]
            if candle < closing:
                continue
            expected = next((row for row in rows if row[0] == stamp), None)
            disposition, outcome = score_intrabar(kind, forecast, expected)
        elif kind == "target":
            disposition, outcome = decide_outcome(rows, forecast)
        elif kind == "false_breakout":
            expected = next((row for row in rows if row[0] == stamp), None)
            outcome = None if expected is None else int(
                expected[4] <= forecast["level"] if forecast["side"] == "long" else expected[4] >= forecast["level"])
            disposition = "coverage gap" if outcome is None else "failed breakout" if outcome else "held boundary"
        elif (candle == stamp + TIMEFRAMES[forecast["timeframe"]]
              and signals.get(fingerprint, {}).get("state") != "confirmation pending"
              and fingerprint in signals):
            outcome = int(signals[fingerprint]["state"] == "strategy confirmed")
            disposition = "formed" if outcome else "did not form"
        else:
            disposition, outcome = "unverified confirmation", None
        if disposition is None:
            continue
        forecast["disposition"] = disposition
        db.execute("UPDATE trading_predictions SET resolved=?,outcome=?,disposition=?,payload=? "
                   "WHERE watch=? AND strategy=? AND kind=? AND candle=? AND resolved IS NULL",
                   (observed, outcome, disposition, json.dumps(forecast), watch, fingerprint, kind, stamp))
        if kind == "target":
            outcomes[fingerprint] = disposition
    return outcomes


def issue(db, watch, symbol, timeframe, regime, strategy, signal, candle, observed, probabilities):
    state, fingerprint = signal["state"], signal["version"]
    if state == "strategy confirmed":
        kind = "target"
    elif state in {"potential setup", "developing setup", "confirmation pending"}:
        kind = "formation"
    else:
        return
    if db.execute("SELECT 1 FROM trading_predictions WHERE watch=? AND strategy=? AND kind=? AND resolved IS NULL",
                  (watch, fingerprint, kind)).fetchone():
        return
    horizon = strategy.get("outcome_bars", 10) if kind == "target" else 1
    if observed >= candle + TIMEFRAMES[timeframe]:
        return
    payload = {
        "candle": candle, "first_bar": candle + TIMEFRAMES[timeframe] * int(observed > candle),
        "side": strategy["side"], "stop": strategy["stop"], "target": strategy["target"],
        "horizon": horizon, "timeframe": timeframe, "rr": signal["risk"]["rr"],
        "probability": probabilities[kind]["probability"], "estimate": probabilities[kind],
        "model_version": "closed-rule-v1",
        "issue_evidence": {"conditions": signal["conditions"], "risk": signal["risk"]},
        "transaction_cost_assumptions": "Gross price barriers only; fills and costs unmodelled",
        "reference_close": signal["risk"]["reference_close"],
    }
    payload["baseline"] = prior_baseline(db, watch, fingerprint, kind, observed)
    db.execute("INSERT OR IGNORE INTO trading_predictions VALUES(?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)",
               (watch, fingerprint, symbol, timeframe, regime, kind, candle, observed, json.dumps(payload)))


def score_intrabar(kind, forecast, bar):
    if bar is None:
        return "missing authoritative close", None
    value = bar[4]
    level, direction = forecast["level"], forecast["direction"]
    if kind in {"close_beyond", "invalidation"}:
        hit = COMPARE[forecast["op"]](value, level)
    elif kind == "intrabar_false_breakout":
        hit = direction*(value-level) <= 0
    elif kind == "continuation":
        hit = direction*(value-level) > 0 and direction*(value-forecast["issue_price"]) > 0
    else:
        hit = direction*(value-level) > 0
    return ("event observed" if hit else "event did not occur"), int(hit)


def intrabar_forecasts(db, report, setup, candle, events, observed):
    watch, timeframe = report["watch"], report["timeframe"]
    regime = report["chart"]["regime"]
    raw_regime = f"{regime['trend']}/{regime['volatility']}"
    fingerprint = setup["version"]
    current = db.execute("SELECT kind,payload FROM trading_predictions WHERE watch=? AND strategy=? AND candle=?",
                         (watch, fingerprint, candle["start"])).fetchall()
    estimates = {kind: json.loads(payload)["estimate"] for kind, payload in current if kind in EVENTS}
    for kind, details in events.items():
        if kind in estimates or observed >= candle["ends"] or raw_regime.startswith("unknown"):
            continue
        side = "above" if details["direction"] == 1 else "below"
        location = "through" if details["direction"]*(details["issue_price"]-details["level"]) > 0 else "approach"
        cohort = f"{raw_regime}/{side}/{location}/{details['distance_bucket']}/{details['checkpoint']}/{MODEL_VERSION}"
        result = estimate(db, watch, fingerprint, cohort, kind, observed, 1, timeframe,
                          observed-candle["observed_at"])
        result.update(model_version=MODEL_VERSION, issue_time=observed, expires_at=candle["ends"],
                      conditional_on={"level": details["level"], "direction": side, "location_at_issue": location,
                                      "distance_bucket": details["distance_bucket"], "checkpoint": details["checkpoint"]})
        baseline = prior_baseline(db, watch, fingerprint, kind, observed)
        forecast = {**details, "estimate": result, "probability": result["probability"], "baseline": baseline,
                    "model_version": MODEL_VERSION, "ends": candle["ends"], "timeframe": timeframe,
                    "evidence": {"developing": candle, "conditions": setup["conditions"],
                                 "risk": setup["risk_if_closed_here"], "regime": regime},
                    "transaction_cost_assumptions": "Not applicable to a candle-close event"}
        db.execute("INSERT OR IGNORE INTO trading_predictions VALUES(?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)",
                   (watch, fingerprint, report["symbol"], timeframe, cohort, kind, candle["start"],
                    observed, json.dumps(forecast, allow_nan=False)))
        estimates[kind] = result
    return estimates


def prior_baseline(db, watch, fingerprint, kind, observed):
    n, hits = db.execute("SELECT COUNT(*),SUM(outcome) FROM trading_predictions "
                         "WHERE watch=? AND strategy=? AND kind=? AND resolved<=? AND outcome IN (0,1)",
                         (watch, fingerprint, kind, observed)).fetchone()
    return beta_update(hits or 0, n-(hits or 0))["posterior_mean"]


def prospective_validation(db, watch, cutoff, limit=1500, *, issued_after=0):
    rows = db.execute("SELECT instrument,timeframe,kind,regime,issued,resolved,outcome,payload "
                      "FROM trading_predictions WHERE watch=? AND issued>=? AND issued<? AND resolved<=? AND outcome IN (0,1) "
                      "ORDER BY issued DESC LIMIT ?", (watch, issued_after, cutoff, cutoff, limit)).fetchall()
    groups = {}
    overall = {}
    for instrument, timeframe, kind, regime, issued, resolved, outcome, raw in reversed(rows):
        record = json.loads(raw)
        probability = record.get("probability")
        if probability is None or issued >= resolved:
            continue
        model = record.get("model_version", "closed-rule-v1")
        sample = (probability, outcome, record.get("baseline"))
        overall.setdefault((instrument, timeframe, kind, model), []).append(sample)
        groups.setdefault((instrument, timeframe, kind, model, regime), []).append(sample)
    def score(samples):
        scored = calibration([(p, actual) for p, actual, _ in samples])
        matched = [(p, baseline, actual) for p, actual, baseline in samples if baseline is not None]
        if matched:
            scored["baseline_comparison"] = {
                "matched": len(matched),
                "model_brier": calibration([(p, y) for p, _, y in matched])["brier_score"],
                "expanding_unconditional_brier": calibration([(base, y) for _, base, y in matched])["brier_score"],
            }
        if len(samples) >= 40:
            a = calibration([(p, y) for p, y, _ in samples[-40:-20]])
            b = calibration([(p, y) for p, y, _ in samples[-20:]])
            scored["recent_brier_change"] = b["brier_score"] - a["brier_score"]
            scored["recent_base_rate_change"] = b["observed_base_rate"] - a["observed_base_rate"]
            scored["drift_window_observations"] = 20
        return scored
    def summarize(cohorts, *, regime=False):
        return [{"instrument": key[0], "timeframe": key[1], "event": key[2], "model_version": key[3],
                 **({"regime": key[4]} if regime else {}), "metrics": score(samples)}
                for key, samples in sorted(cohorts.items())]
    return {"cohorts": summarize(overall), "by_regime": summarize(groups, regime=True),
            "scope": "Chronologically issued and resolved forecasts; overlapping market regimes may be dependent."}


def false_breakout(db, watch, symbol, timeframe, regime, chart, candle, observed, age, *, issue_new):
    fingerprint = "range-boundary-20-v1"
    estimate_now = estimate(db, watch, fingerprint, regime, "false_breakout", observed, 1, timeframe, age)
    if not issue_new or observed >= candle + TIMEFRAMES[timeframe]:
        return estimate_now
    events, facts = chart["events"], chart["facts"]
    if "breakout" in events or "breakdown" in events:
        upward = "breakout" in events
        payload = {"timeframe": timeframe, "side": "long" if upward else "short",
                   "level": facts["resistance" if upward else "support"], "probability": estimate_now["probability"],
                   "model_version": fingerprint, "evidence": facts,
                   "baseline": prior_baseline(db, watch, fingerprint, "false_breakout", observed)}
        db.execute("INSERT OR IGNORE INTO trading_predictions VALUES(?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)",
                   (watch, fingerprint, symbol, timeframe, regime, "false_breakout", candle, observed, json.dumps(payload)))
    return estimate_now


def history(db, watch, limit=10):
    return [{"kind": kind, "candle": candle, "issued": issued, "resolved": resolved,
             "outcome": outcome, "disposition": disposition,
             "probability": json.loads(payload)["probability"]}
            for kind, candle, issued, resolved, outcome, disposition, payload in db.execute(
                "SELECT kind,candle,issued,resolved,outcome,disposition,payload FROM trading_predictions "
                "WHERE watch=? ORDER BY candle DESC LIMIT ?", (watch, limit))]


def alerts(db, watch, limit=8):
    return [{"kind": kind, "observed": stamp, "message": message} for kind, stamp, message in db.execute(
        "SELECT kind,observed,message FROM trading_alert_log WHERE watch=? ORDER BY observed DESC LIMIT ?",
        (watch, limit))]


CORRECTIONS = {"data mismatch", "false alert", "missed setup", "outcome disputed"}


def correct(db, report, kind, now):
    if kind not in CORRECTIONS or report is None or report.get("candle") is None:
        raise ValueError("A recorded candle and a supported feedback category are required.")
    db.execute("INSERT OR IGNORE INTO trading_corrections VALUES (?,?,?,?)",
               (report["watch"], report["candle"], kind, now))


def correction_history(db, watch):
    return [{"candle": candle, "kind": kind, "recorded": recorded} for candle, kind, recorded in db.execute(
        "SELECT candle,kind,recorded FROM trading_corrections WHERE watch=? ORDER BY recorded DESC LIMIT 10",
        (watch,))]


def replay(rows, strategy, timeframe, as_of, *, source):
    """Fixed-rule historical replay with an expanding, strictly prior matched cohort."""
    from core.trading_intelligence import chart, completed, personal, validate_strategy, version

    if timeframe not in TIMEFRAMES or type(as_of) is not int or not isinstance(source, str) or not source.strip():
        raise ValueError("Supply a supported timeframe, UTC epoch cutoff and source label.")
    if not isinstance(rows, list) or len(rows) > 5000:
        raise ValueError("Supply at most 5,000 historical OHLCV rows.")
    validate_strategy(strategy)
    bars = completed(rows, timeframe, as_of)
    duration = TIMEFRAMES[timeframe]
    horizon = strategy.get("outcome_bars", 10)
    matured = []
    pending = None
    signal = None
    formation = None
    formation_cases = []
    split = int(len(bars) * .7)
    for index in range(19, len(bars)):
        row = bars[index]
        candle = row[0] + duration
        analysis = chart(bars[max(0, index-159):index+1])
        regime = analysis["regime"]
        cohort = (regime["trend"], regime["volatility"])
        signal = personal(strategy, analysis["facts"], regime, candle, usable=True, prior=signal, timeframe=timeframe)
        if formation:
            if candle == formation["candle"] + duration and signal["state"] != "confirmation pending":
                formation_cases.append({**formation, "outcome": int(signal["state"] == "strategy confirmed")})
            formation = None
        if signal["state"] in {"potential setup", "developing setup"}:
            related = [sample for sample in formation_cases if sample["cohort"] == cohort]
            formation = {"candle": candle, "cohort": cohort, "holdout": index >= split,
                         "p": sum(item["outcome"] for item in related) / len(related) if len(related) >= MIN_SAMPLE else None}
        if pending:
            future = bars[pending["index"]+1:index+1]
            disposition, outcome = decide_outcome(future, pending)
            if disposition:
                matured.append({**pending, "disposition": disposition, "outcome": outcome})
                pending = None
                signal["state"] = "outcome recorded"
        if signal["state"] != "strategy confirmed" or pending is not None:
            continue
        related = [sample for sample in matured if sample["cohort"] == cohort and sample["outcome"] is not None]
        pending = {"index": index, "candle": candle, "side": strategy["side"], "stop": strategy["stop"],
                   "target": strategy["target"], "horizon": horizon, "timeframe": timeframe,
                   "cohort": cohort, "holdout": index >= split,
                   "p": sum(item["outcome"] for item in related) / len(related) if len(related) >= MIN_SAMPLE else None,
                   "rr": signal["risk"]["rr"]}
    def summarize(cases):
        scored = [(item["p"], item["outcome"]) for item in cases
                  if item["holdout"] and item["p"] is not None and item["outcome"] is not None]
        return {"resolved": sum(item["outcome"] is not None for item in cases),
                "unscored_ambiguous_or_gapped": sum(item["outcome"] is None for item in cases),
                "holdout_calibration": calibration(scored),
                "holdout_scored": len(scored)}
    return {"type": "research replay", "source": source, "strategy_version": version(strategy),
            "as_of": as_of, "bars": len(bars), "timeframe": timeframe,
            "formation_horizon_bars": 1, "target_horizon_bars": horizon,
            "formation": summarize(formation_cases), "target_before_stop": summarize(matured),
            "target_rr_distribution": summarize_risk(matured),
            "validation_status": "Chronological 70/30 expanding replay on caller-supplied history",
            "limitations": ["Rules must have been fixed independently of holdout data.",
                            "Live auxiliary inputs are excluded. Intrabar target/stop ties and gaps are unscored.",
                            "Historical replay cannot attest to point-in-time provider revisions, costs or survivorship."]}
