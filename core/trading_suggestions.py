"""Read-Only Multi-Asset Trade Suggestion Engine, Quantitative Validator & 9-Stage Lifecycle Tracker.

Reuses Sierra's existing quantitative engines (``trading_evidence``, ``financial_risk``,
``financial_analysis``, ``trading_intelligence``, ``strategy_backtest``) without duplicating
math or inventing probabilities/risk limits. Strictly read-only: never executes orders.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import time
from typing import Any
import uuid

from core import trading_evidence as evidence
from core.financial_analysis import beta_update, conditional_probability
from core.financial_risk import binary_forecast, performance, trade_metrics
from core.trading_alerts import IST
from core.trading_intelligence import TIMEFRAMES, number, personal, scenarios
from core.trading_storage import STRATEGY_ALERTS_DIR
from core.trading_visual import normalize_instrument_text

SUGGESTIONS_DB = STRATEGY_ALERTS_DIR / "trading_suggestions.sqlite3"

LIFECYCLE_STAGES = (
    "INITIAL_OBSERVATION",
    "DEVELOPING_SETUP",
    "CONFIRMATION_PENDING",
    "CONFIRMED_SETUP",
    "ENTRY_OPPORTUNITY",
    "ACTIVE_MONITORING",
    "TARGET_STOP_OR_INVALIDATION",
    "POST_TRADE_ANALYSIS",
    "VERIFIED_LEARNING",
)

VERDICTS = (
    "VALID SETUP",
    "WAIT FOR CONFIRMATION",
    "HIGH RISK",
    "AVOID TRADE",
    "INSUFFICIENT DATA",
)


def classify_asset_class(instrument: str) -> str:
    """Identify supported multi-asset class across equities, F&O, forex, commodities, crypto."""
    parsed = normalize_instrument_text(instrument)
    if parsed.get("identified") and parsed.get("asset_class") != "unknown":
        itype = parsed.get("instrument_type", "")
        if itype in {"call_option", "put_option", "futures", "index"}:
            return f"indian_fno/{itype}"
        return str(parsed["asset_class"])
    up = str(instrument or "").upper()
    if any(k in up for k in ("BINANCE:", "COINBASE:", "BTC", "ETH", "SOL", "USDT")):
        return "crypto"
    if up.startswith("FOREX:") or any(p in up for p in ("EURUSD", "USDJPY", "GBPUSD", "USDINR", "AUDUSD")):
        return "forex"
    if up.startswith(("MCX:", "COMEX:")) or any(c in up for c in ("GOLD", "SILVER", "CRUDE", "NATURALGAS", "XAUUSD", "XAGUSD")):
        return "commodity"
    if any(t in up for t in ("CE", "PE", "FUT", "NIFTY", "SENSEX")):
        return "indian_fno"
    return "indian_equity"


def compute_quantitative_validation(
    *,
    db: sqlite3.Connection | None = None,
    watch: str | None = None,
    strategy_version: str | None = None,
    regime_label: str = "unknown",
    timeframe: str = "5m",
    bar_age: int | None = None,
    historical_trades: list[dict[str, Any]] | None = None,
    bars: list[list[float]] | None = None,
    library_strategy_id: str | None = None,
    cost_bps: float = 0.0,
    rr: float | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Compute sample-gated probability, Bayesian posterior, EV, drawdown, walk-forward, Brier & log loss."""
    cutoff = int(time.time()) if now is None else int(now)
    min_sample = evidence.MIN_SAMPLE  # 30
    cost_frac = max(0.0, float(cost_bps or 0.0)) / 10_000.0 * 2.0

    # 1. Try existing prospective evidence store first (zero leakage, prior forecasts only)
    if db is not None and watch and strategy_version and "unknown" not in regime_label:
        target_est = evidence.estimate(db, watch, strategy_version, regime_label, "target", cutoff, 10, timeframe, bar_age)
        prospective = evidence.prospective_validation(db, watch, cutoff)
        n = int(target_est.get("sample_size") or 0)
        if n >= min_sample and target_est.get("probability") is not None:
            p = float(target_est["probability"])
            post = target_est.get("posterior_mean")
            cal = target_est.get("calibration") or {}
            ev = (p * rr - (1.0 - p)) if (rr is not None and rr > 0) else None
            cost_ev = ((p * rr - (1.0 - p)) - cost_frac) if ev is not None else None
            return {
                "status": "ESTIMATED",
                "data_source": target_est.get("source"),
                "sample_size": n,
                "method": target_est.get("method"),
                "market_regime": regime_label,
                "probability": round(p, 4),
                "posterior_mean": round(float(post), 4) if post is not None else None,
                "uncertainty_95": [round(float(x), 4) for x in target_est["uncertainty_95"]],
                "expected_value_r": round(ev, 4) if ev is not None else None,
                "cost_adjusted_expectancy_r": round(cost_ev, 4) if cost_ev is not None else None,
                "brier_score": cal.get("brier_score"),
                "log_loss": cal.get("log_loss"),
                "calibration": cal,
                "prospective_cohorts": prospective.get("cohorts") or [],
                "out_of_sample_status": "Chronological prospective outcome resolution (prior cutoff verified)",
            }

    # 2. Evaluate explicit chronologically ordered historical trades/observations if supplied
    if historical_trades and len(historical_trades) >= min_sample:
        outcomes = [1 if float(t.get("pnl", 0.0)) > 0 else 0 for t in historical_trades if t.get("pnl") is not None]
        pnls = [float(t["pnl"]) for t in historical_trades if t.get("pnl") is not None]
        probs = [float(t["probability"]) for t in historical_trades if t.get("probability") is not None and t.get("pnl") is not None]
        if len(outcomes) >= min_sample:
            hits = sum(outcomes)
            emp = conditional_probability(hits, len(outcomes))
            post = beta_update(hits, len(outcomes) - hits)
            tm = trade_metrics(pnls)
            simple_rets = [float(t["return_dec"]) for t in historical_trades if t.get("return_dec") is not None and float(t["return_dec"]) > -1.0]
            dd_summary = performance(simple_rets) if len(simple_rets) >= 4 else None
            cal = binary_forecast(probs, [1 if float(t["pnl"]) > 0 else 0 for t in historical_trades if t.get("probability") is not None and t.get("pnl") is not None], bins=5) if len(probs) >= 10 else None
            p = float(emp["probability"])
            payoff = tm.get("payoff_ratio") or rr
            ev_r = (p * payoff - (1.0 - p)) if payoff is not None else None
            net_expectancy = float(tm["expectancy_per_trade"]) - (cost_frac * abs(float(tm.get("average_loss_magnitude") or 0.0)))
            return {
                "status": "ESTIMATED",
                "data_source": "Ordered historical resolved setups/trades",
                "sample_size": len(outcomes),
                "method": "Empirical conditional rate, Wilson 95% CI, Beta(1,1) update, trade metrics",
                "market_regime": regime_label,
                "probability": round(p, 4),
                "posterior_mean": round(float(post["posterior_mean"]), 4),
                "uncertainty_95": [round(float(x), 4) for x in emp["wilson_95_interval"]],
                "expected_value_r": round(ev_r, 4) if ev_r is not None else None,
                "cost_adjusted_expectancy": round(net_expectancy, 4),
                "trade_metrics": tm,
                "drawdown_distribution": {
                    "max_drawdown_loss": dd_summary.get("max_drawdown_loss") if dd_summary else None,
                    "longest_drawdown_periods": dd_summary.get("longest_drawdown_periods") if dd_summary else None,
                    "ulcer_index": dd_summary.get("ulcer_index") if dd_summary else None,
                },
                "brier_score": cal.get("brier_score") if cal else None,
                "log_loss": cal.get("log_loss") if cal else None,
                "calibration": cal,
                "out_of_sample_status": "Historical sample evaluation (verify forward holdout before scaling)",
            }

    # 3. Walk-forward library strategy evaluation if enough bars + strategy_id provided
    if bars and library_strategy_id and len(bars) >= 90:
        try:
            from core.strategy_backtest import walk_forward_strategy

            wf = walk_forward_strategy(library_strategy_id, bars, train_size=50, test_size=20, step=20)
            oos_trades = wf.get("total_oos_trades", 0)
            if oos_trades >= min_sample:
                p = float(wf.get("oos_win_rate") or 0.0)
                hits = int(round(p * oos_trades))
                emp = conditional_probability(min(oos_trades, max(0, hits)), oos_trades)
                post = beta_update(min(oos_trades, max(0, hits)), oos_trades - min(oos_trades, max(0, hits)))
                return {
                    "status": "ESTIMATED",
                    "data_source": f"Walk-forward OOS replay ({library_strategy_id})",
                    "sample_size": oos_trades,
                    "method": "Chronological walk-forward split (no future leakage) + Wilson 95% CI",
                    "market_regime": regime_label,
                    "probability": round(p, 4),
                    "posterior_mean": round(float(post["posterior_mean"]), 4),
                    "uncertainty_95": [round(float(x), 4) for x in emp["wilson_95_interval"]],
                    "cost_adjusted_expectancy": wf.get("oos_expectancy"),
                    "drawdown_distribution": {"max_drawdown_pct": wf.get("max_oos_drawdown_pct")},
                    "brier_score": None,
                    "log_loss": None,
                    "walk_forward": wf,
                    "out_of_sample_status": "Walk-forward out-of-sample verified (gross/configured slippage only)",
                }
        except Exception:
            pass

    observed_n = len(historical_trades or [])
    return {
        "status": "PROBABILITY_UNAVAILABLE",
        "sample_size": observed_n,
        "minimum_required_sample": min_sample,
        "market_regime": regime_label,
        "probability": None,
        "uncertainty_95": None,
        "expected_value_r": None,
        "cost_adjusted_expectancy": None,
        "brier_score": None,
        "log_loss": None,
        "reason": (
            f"Reliable probability is unavailable: requires at least {min_sample} chronologically verified "
            f"matched outcomes in a known regime (observed {observed_n}). Indicator scores are not probabilities."
        ),
    }


def generate_trade_suggestion(
    *,
    instrument: str,
    timeframe: str = "5m",
    analysis: dict[str, Any] | None = None,
    strategy: dict[str, Any] | None = None,
    strategy_signal: dict[str, Any] | None = None,
    awareness: dict[str, Any] | None = None,
    quant: dict[str, Any] | None = None,
    data_freshness: str = "unknown",
    risk_limits: dict[str, Any] | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Build a strictly read-only, non-forced structured trade suggestion."""
    ts = int(time.time()) if now is None else int(now)
    ana = analysis or {}
    closed_ohlc = (ana.get("closed_candle") or {}).get("ohlcv") or {}
    hist = ana.get("historical_context") or {}
    regime_d = hist.get("regime") or {}
    regime_label = f"{regime_d.get('trend', 'unknown')}/{regime_d.get('volatility', 'unknown')}"
    close_price = number(closed_ohlc.get("close"))
    support = number(hist.get("support_20"))
    resistance = number(hist.get("resistance_20"))
    atr = number((ana.get("volatility") or {}).get("atr_14"))
    asset_class = classify_asset_class(instrument)

    supporting: list[str] = []
    contradictory: list[str] = []
    confirmations_required: list[str] = []
    invalidations: list[str] = []

    aw_risk = (awareness or {}).get("risk") or {}
    aw_behavior = (awareness or {}).get("behavioral") or {}
    aw_contradictions = (awareness or {}).get("contradictions") or []
    aw_self = (awareness or {}).get("self_awareness") or {}

    for c in aw_contradictions:
        contradictory.append(c.get("detail", str(c)))
    for w in aw_risk.get("warnings") or []:
        if w not in contradictory:
            contradictory.append(w)

    # Insufficient data guard — never force a suggestion!
    stale_or_missing = (
        not ana
        or not ana.get("numerical_available")
        or close_price is None
        or data_freshness in {"stale", "disconnected", "unavailable", "unknown", "visual_only", "cached assessment"}
    )
    if stale_or_missing:
        return {
            "suggestion_id": f"sug_{uuid.uuid4().hex[:10]}",
            "read_only": True,
            "broker_action_taken": False,
            "instrument": instrument,
            "asset_class": asset_class,
            "timeframe": timeframe,
            "timestamp": ts,
            "ist_timestamp": datetime.fromtimestamp(ts, IST).strftime("%Y-%m-%d %H:%M:%S IST"),
            "data_freshness": data_freshness,
            "market_regime": regime_label,
            "directional_bias": "neutral",
            "strategy_name": (strategy or {}).get("name") or "unconfigured",
            "setup_status": "insufficient_data",
            "lifecycle_stage": "INITIAL_OBSERVATION",
            "entry_zone": None,
            "confirmation_conditions": ["Require fresh verified completed OHLCV bars and current quote snapshot."],
            "stop_loss": None,
            "targets": [],
            "estimated_rr": None,
            "position_sizing": {"status": "unavailable", "reason": "Verified entry/stop prices and fresh data required."},
            "supporting_evidence": [],
            "contradictory_evidence": contradictory or [f"Data freshness is '{data_freshness}' or OHLCV bars unavailable."],
            "probability_estimate": quant or compute_quantitative_validation(regime_label=regime_label, timeframe=timeframe, now=ts),
            "sample_size": (quant or {}).get("sample_size", 0),
            "uncertainty": "High uncertainty due to missing or stale market data.",
            "alternative_scenarios": [],
            "invalidation_conditions": ["Any assumption before fresh verified bars arrive is invalid."],
            "verdict": "INSUFFICIENT DATA",
            "no_trade_valid": True,
        }

    # Evaluate personal strategy signal if strategy supplied and signal not precomputed
    sig = strategy_signal
    strat_eval = None
    if strategy is not None:
        strat_eval = {
            **strategy,
            "rules": strategy.get("rules") if strategy.get("rules") is not None else (strategy.get("conditions") or []),
            "invalidate": strategy.get("invalidate") if strategy.get("invalidate") is not None else (strategy.get("invalidation") or []),
            "regimes": strategy.get("regimes") if strategy.get("regimes") is not None else (strategy.get("eligible_regimes") or []),
            "min_rr": strategy.get("min_rr", 1.2),
            "max_risk_pct": strategy.get("max_risk_pct", 5.0),
        }
    if sig is None and strat_eval is not None and closed_ohlc:
        facts_map = {
            **closed_ohlc,
            "support": support,
            "resistance": resistance,
            "atr": atr,
            **{k: v for k, v in (ana.get("indicators") or {}).items() if number(v) is not None},
        }
        sig = personal(strat_eval, facts_map, {"label": regime_label, **regime_d}, int((ana.get("closed_candle") or {}).get("timestamp") or ts), usable=True, timeframe=timeframe if timeframe in TIMEFRAMES else "5m")

    setup = ana.get("setup") or {}
    bo = ana.get("breakout_status") or {}
    struct = ana.get("market_structure") or {}
    trend = regime_d.get("trend", "unknown")
    bias = "long" if (sig and strategy and strategy.get("side") == "long") or (not sig and trend == "up") else (
        "short" if (sig and strategy and strategy.get("side") == "short") or (not sig and trend == "down") else "neutral"
    )

    # Derive explicit non-invented stop, target, entry zone from strategy or structural swings/S&R
    if sig and strategy:
        stop_loss = number(strategy.get("stop"))
        target_1 = number(strategy.get("target"))
        targets = [target_1] if target_1 is not None else []
        entry_zone = [
            number(strategy.get("entry_min")) or round(close_price * 0.999, 4),
            number(strategy.get("entry_max")) or round(close_price * 1.001, 4),
        ]
        rr = number((sig.get("risk") or {}).get("rr"))
        strat_state = sig.get("state", "no setup")
        for s_ev in sig.get("supporting_evidence") or []:
            supporting.append(f"Rule pass: {s_ev['field']} {s_ev['op']} {s_ev['value']} (actual {s_ev.get('actual')})")
        for p_ev in sig.get("pending_conditions") or []:
            confirmations_required.append(f"Pending rule: {p_ev['field']} {p_ev['op']} {p_ev['value']} (actual {p_ev.get('actual')})")
            contradictory.append(f"Unmet strategy condition: {p_ev['field']} {p_ev['op']} {p_ev['value']}")
        for n_ev in sig.get("no_trade") or []:
            if n_ev.get("result") == "pass":
                contradictory.append(f"No-trade exclusion triggered: {n_ev['field']} {n_ev['op']} {n_ev['value']}")
        for i_ev in sig.get("invalidation_rules") or []:
            invalidations.append(f"{i_ev['field']} {i_ev['op']} {i_ev['value']}")
    else:
        strat_state = setup.get("setup_status", "no_setup")
        if bias == "long" and support is not None:
            stop_loss = round(support - 0.5 * (atr or 0.0), 4)
            target_1 = round(close_price + 2.0 * max(atr or 1.0, abs(close_price - stop_loss)), 4)
            targets = [target_1]
            entry_zone = [round(max(support, close_price - 0.3 * (atr or 0.0)), 4), round(close_price, 4)]
        elif bias == "short" and resistance is not None:
            stop_loss = round(resistance + 0.5 * (atr or 0.0), 4)
            target_1 = round(close_price - 2.0 * max(atr or 1.0, abs(stop_loss - close_price)), 4)
            targets = [target_1]
            entry_zone = [round(close_price, 4), round(min(resistance, close_price + 0.3 * (atr or 0.0)), 4)]
        else:
            stop_loss = None
            targets = []
            entry_zone = None
        rr = round(abs(targets[0] - close_price) / abs(close_price - stop_loss), 3) if (stop_loss is not None and targets and abs(close_price - stop_loss) > 0) else None
        if bias == "long":
            invalidations.append(f"Completed candle close below support/stop {stop_loss:g}" if stop_loss else "Structure turns LH/LL")
        elif bias == "short":
            invalidations.append(f"Completed candle close above resistance/stop {stop_loss:g}" if stop_loss else "Structure turns HH/HL")
        else:
            invalidations.append("Price remains inside range without confirmed directional expansion.")

    if trend in {"up", "down"}:
        supporting.append(f"Completed-bar regime trend={trend}, volatility={regime_d.get('volatility')}.")
    if bo.get("confirmed_breakout"):
        supporting.append(f"Confirmed breakout observed ({bo['confirmed_breakout']}).")
    elif bo.get("intrabar_breakout"):
        confirmations_required.append(f"Wait for completed candle close confirming {bo['intrabar_breakout']} (intrabar only).")
        contradictory.append("Only intrabar move seen so far; candle close not confirmed.")
    if bo.get("false_breakout") or bo.get("false_breakdown"):
        contradictory.append("Recent rejection / failed breakout pattern detected near range boundary.")
    if not confirmations_required and bias != "neutral" and strat_state not in {"strategy confirmed", "confirmed_setup"}:
        confirmations_required.append("Wait for completed candle confirmation aligning structure and momentum.")

    # Sizing strictly from configured limits
    limits = dict(risk_limits or {})
    if strategy and {"account_equity", "max_position_risk_pct"} <= strategy.keys():
        limits.setdefault("account_equity", strategy["account_equity"])
        limits.setdefault("max_position_risk_pct", strategy["max_position_risk_pct"])
    equity = number(limits.get("account_equity"))
    max_pos_pct = number(limits.get("max_position_risk_pct"))
    max_loss_abs = number(limits.get("max_loss_amount"))
    if stop_loss is not None and abs(close_price - stop_loss) > 0 and (
        (equity and max_pos_pct) or max_loss_abs
    ):
        allowed_loss = equity * (max_pos_pct / 100.0) if (equity and max_pos_pct) else max_loss_abs
        if max_loss_abs:
            allowed_loss = min(allowed_loss, max_loss_abs)
        per_unit = abs(close_price - stop_loss)
        max_qty = max(0, int(allowed_loss // per_unit))
        sizing = {
            "status": "calculated_from_configured_limits",
            "max_allowed_risk_amount": round(allowed_loss, 2),
            "risk_per_unit": round(per_unit, 4),
            "max_quantity": max_qty,
        }
    else:
        sizing = {
            "status": "risk_limits_not_configured",
            "reason": "Account equity / max risk limit not configured; never inventing risk limits.",
        }

    # Alternative scenarios from existing scenarios() engine when available
    alt_scenarios = []
    if support is not None and resistance is not None and closed_ohlc.get("close") is not None:
        raw_analysis = {
            "facts": {**closed_ohlc, "support": support, "resistance": resistance, "relative_volume": (ana.get("volume_analysis") or {}).get("relative_volume")},
            "regime": {"squeeze": bool(regime_d.get("squeeze", False)), **regime_d},
            "events": [k for k, v in bo.items() if v],
        }
        alt_scenarios = scenarios(raw_analysis, strategy=strat_eval)[:4]

    q_est = quant or compute_quantitative_validation(regime_label=regime_label, timeframe=timeframe, rr=rr, now=ts)

    # Independent Verdict determination (evidence over preference; never forces setups!)
    high_risk_flags = (
        aw_risk.get("risk_breach")
        or any(c.get("severity") == "high" and c.get("pattern") in {"revenge_trading", "fomo", "loss_aversion", "impulsive_entry", "overconfidence"} for c in (aw_behavior.get("cues") or []))
        or (rr is not None and rr < float(limits.get("min_rr") or (strategy or {}).get("min_rr") or 1.2))
    )
    strong_invalidation = (
        strat_state in {"invalidated", "risk rejected", "expired"}
        or any(c.get("type") == "proposed_trade_vs_strategy_rules" and "NO-TRADE" in c.get("detail", "") for c in aw_contradictions)
        or (bias == "neutral" and not bo.get("confirmed_breakout"))
        or bool(bo.get("false_breakout") or bo.get("false_breakdown"))
    )

    if aw_self.get("stale_or_disconnected"):
        verdict = "INSUFFICIENT DATA"
        lifecycle = "INITIAL_OBSERVATION"
    elif strong_invalidation:
        verdict = "AVOID TRADE"
        lifecycle = "TARGET_STOP_OR_INVALIDATION" if strat_state == "invalidated" else "INITIAL_OBSERVATION"
    elif high_risk_flags:
        verdict = "HIGH RISK"
        lifecycle = "CONFIRMATION_PENDING" if confirmations_required else "DEVELOPING_SETUP"
    elif strat_state in {"strategy confirmed", "confirmed_setup"} and not confirmations_required and not aw_contradictions:
        verdict = "VALID SETUP"
        lifecycle = "ENTRY_OPPORTUNITY"
    elif confirmations_required or strat_state in {"developing setup", "potential setup", "confirmation pending", "developing_setup"}:
        verdict = "WAIT FOR CONFIRMATION"
        lifecycle = "CONFIRMATION_PENDING" if strat_state in {"confirmation pending", "developing_setup", "developing setup"} else "DEVELOPING_SETUP"
    else:
        verdict = "AVOID TRADE"
        lifecycle = "INITIAL_OBSERVATION"

    if q_est.get("status") == "ESTIMATED" and q_est.get("expected_value_r") is not None and q_est["expected_value_r"] <= 0:
        contradictory.append(f"Historical expected value ({q_est['expected_value_r']:.2f}R) is non-positive.")
        if verdict == "VALID SETUP":
            verdict = "AVOID TRADE"

    return {
        "suggestion_id": f"sug_{uuid.uuid4().hex[:10]}",
        "read_only": True,
        "broker_action_taken": False,
        "instrument": instrument,
        "asset_class": asset_class,
        "timeframe": timeframe,
        "timestamp": ts,
        "ist_timestamp": datetime.fromtimestamp(ts, IST).strftime("%Y-%m-%d %H:%M:%S IST"),
        "data_freshness": data_freshness,
        "market_regime": regime_label,
        "directional_bias": bias,
        "strategy_name": (strategy or {}).get("name") or (f"structure/{struct.get('bias')}" if struct.get("bias") else "discretionary_structure"),
        "setup_status": strat_state,
        "lifecycle_stage": lifecycle,
        "entry_zone": entry_zone,
        "confirmation_conditions": confirmations_required,
        "stop_loss": stop_loss,
        "targets": targets,
        "estimated_rr": rr,
        "position_sizing": sizing,
        "supporting_evidence": supporting,
        "contradictory_evidence": contradictory,
        "probability_estimate": q_est,
        "sample_size": q_est.get("sample_size", 0),
        "uncertainty": (
            f"Wilson 95% CI {q_est['uncertainty_95']}" if q_est.get("uncertainty_95")
            else "Sample size below statistical minimum (n < 30); no point probability claimed."
        ),
        "alternative_scenarios": alt_scenarios,
        "invalidation_conditions": invalidations,
        "verdict": verdict,
        "no_trade_valid": verdict != "VALID SETUP",
    }


class TradeSuggestionEngine:
    """Persistent read-only setup lifecycle, forecast ledger, and post-trade reviewer."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else SUGGESTIONS_DB

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.db_path, timeout=3.0)
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS trading_suggestions (
                suggestion_id TEXT PRIMARY KEY,
                instrument TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                verdict TEXT NOT NULL,
                lifecycle_stage TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                probability REAL,
                outcome INTEGER,
                decision_quality TEXT,
                entered INTEGER NOT NULL DEFAULT 0,
                payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS suggestion_lifecycle_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                suggestion_id TEXT NOT NULL,
                stage TEXT NOT NULL,
                at INTEGER NOT NULL,
                note TEXT NOT NULL
            );
            """
        )
        return db

    def record_suggestion(self, suggestion: dict[str, Any], *, now: int | None = None) -> dict[str, Any]:
        """Store suggestion & record pre-outcome probability forecast BEFORE resolution."""
        ts = int(time.time()) if now is None else int(now)
        sid = suggestion["suggestion_id"]
        prob = (suggestion.get("probability_estimate") or {}).get("probability")
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT OR REPLACE INTO trading_suggestions
                   (suggestion_id, instrument, timeframe, verdict, lifecycle_stage, created_at, updated_at, probability, payload)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    sid,
                    suggestion["instrument"],
                    suggestion["timeframe"],
                    suggestion["verdict"],
                    suggestion["lifecycle_stage"],
                    int(suggestion.get("timestamp") or ts),
                    ts,
                    prob,
                    json.dumps(suggestion, ensure_ascii=False, allow_nan=False),
                ),
            )
            db.execute(
                "INSERT INTO suggestion_lifecycle_log(suggestion_id, stage, at, note) VALUES (?, ?, ?, ?)",
                (sid, suggestion["lifecycle_stage"], ts, f"Issued with verdict={suggestion['verdict']}"),
            )
        return suggestion

    def advance_stage(
        self,
        suggestion_id: str,
        new_stage: str,
        *,
        note: str = "",
        user_confirmed_entry: bool = False,
        broker_verified_entry: bool = False,
        now: int | None = None,
    ) -> dict[str, Any] | None:
        if new_stage not in LIFECYCLE_STAGES:
            raise ValueError(f"Unsupported lifecycle stage: {new_stage}")
        if new_stage == "ACTIVE_MONITORING" and not (user_confirmed_entry or broker_verified_entry):
            raise ValueError("Cannot enter ACTIVE_MONITORING without explicit user confirmation or authorized broker verification.")
        ts = int(time.time()) if now is None else int(now)
        with closing(self._connect()) as db, db:
            row = db.execute("SELECT payload, entered FROM trading_suggestions WHERE suggestion_id=?", (suggestion_id,)).fetchone()
            if not row:
                return None
            payload = json.loads(row[0])
            entered = int(row[1] or (user_confirmed_entry or broker_verified_entry))
            payload["lifecycle_stage"] = new_stage
            payload["entered"] = bool(entered)
            payload["updated_at"] = ts
            db.execute(
                "UPDATE trading_suggestions SET lifecycle_stage=?, updated_at=?, entered=?, payload=? WHERE suggestion_id=?",
                (new_stage, ts, entered, json.dumps(payload, ensure_ascii=False, allow_nan=False), suggestion_id),
            )
            db.execute(
                "INSERT INTO suggestion_lifecycle_log(suggestion_id, stage, at, note) VALUES (?, ?, ?, ?)",
                (suggestion_id, new_stage, ts, note[:240] or f"Transitioned to {new_stage}"),
            )
            return payload

    def resolve_post_trade(
        self,
        suggestion_id: str,
        *,
        realized_pnl: float,
        target_hit: bool = False,
        stop_hit: bool = False,
        invalidated: bool = False,
        followed_plan: bool | None = None,
        now: int | None = None,
    ) -> dict[str, Any] | None:
        """Evaluate trade outcome AND decision quality independently (Stages 7 -> 8 -> 9)."""
        ts = int(time.time()) if now is None else int(now)
        with closing(self._connect()) as db, db:
            row = db.execute("SELECT payload FROM trading_suggestions WHERE suggestion_id=?", (suggestion_id,)).fetchone()
            if not row:
                return None
            payload = json.loads(row[0])
            win = 1 if (target_hit or float(realized_pnl) > 0 and not stop_hit) else 0
            valid_process = payload.get("verdict") == "VALID SETUP" and (followed_plan is not False)
            if valid_process and win:
                quality = "valid_process_win"
                lesson = "Rule-aligned entry respected risk parameters and reached objective."
            elif valid_process and not win:
                quality = "valid_process_loss"
                lesson = "Decision process was valid despite normal statistical loss; do not abandon disciplined rules."
            elif not valid_process and win:
                quality = "flawed_process_win"
                lesson = "Trade profited despite weak/unconfirmed verdict or rule breach — lucky outcome, do not repeat flawed process."
            else:
                quality = "flawed_process_loss"
                lesson = "Loss resulted from trading against verdict/confirmations or risk limits; enforce entry gates next time."

            payload["outcome"] = win
            payload["realized_pnl"] = float(realized_pnl)
            payload["decision_quality"] = quality
            payload["verified_learning"] = lesson
            payload["lifecycle_stage"] = "VERIFIED_LEARNING"

            db.execute(
                "UPDATE trading_suggestions SET lifecycle_stage=?, updated_at=?, outcome=?, decision_quality=?, payload=? WHERE suggestion_id=?",
                ("VERIFIED_LEARNING", ts, win, quality, json.dumps(payload, ensure_ascii=False, allow_nan=False), suggestion_id),
            )
            for stg, desc in (
                ("TARGET_STOP_OR_INVALIDATION", "Target, stop, or invalidation resolved"),
                ("POST_TRADE_ANALYSIS", f"Quality={quality}; pnl={realized_pnl:g}"),
                ("VERIFIED_LEARNING", lesson),
            ):
                db.execute(
                    "INSERT INTO suggestion_lifecycle_log(suggestion_id, stage, at, note) VALUES (?, ?, ?, ?)",
                    (suggestion_id, stg, ts, desc),
                )
            return payload

    def recent_suggestions(self, limit: int = 10) -> list[dict[str, Any]]:
        if not self.db_path.is_file():
            return []
        try:
            with closing(self._connect()) as db:
                rows = db.execute(
                    "SELECT payload FROM trading_suggestions ORDER BY updated_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [json.loads(r[0]) for r in rows]
        except (OSError, sqlite3.Error, ValueError):
            return []

    def forecast_calibration_summary(self) -> dict[str, Any]:
        """Compute prospective Brier score and log loss over resolved pre-outcome suggestions."""
        if not self.db_path.is_file():
            return {"resolved_forecasts": 0, "status": "no_resolved_forecasts"}
        try:
            with closing(self._connect()) as db:
                rows = db.execute(
                    "SELECT probability, outcome FROM trading_suggestions WHERE probability IS NOT NULL AND outcome IN (0, 1) ORDER BY updated_at ASC"
                ).fetchall()
            if not rows:
                return {"resolved_forecasts": 0, "status": "no_resolved_forecasts"}
            probs = [float(r[0]) for r in rows]
            outs = [int(r[1]) for r in rows]
            scored = binary_forecast(probs, outs, bins=5)
            return {"resolved_forecasts": len(rows), "status": "scored", **scored}
        except (OSError, sqlite3.Error, ValueError):
            return {"resolved_forecasts": 0, "status": "unavailable"}
