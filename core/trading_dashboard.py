"""Trading intelligence text in Sierra's existing dashboard content panel."""
from contextlib import closing
from datetime import datetime
import time

from core import trading_evidence as evidence, trading_monitor as monitor
from core.trading_alerts import IST
from core.trading_intelligence import FEATURES, INDICATORS, TIMEFRAMES, number, personal


TITLE = "Trading Intelligence"


def current(config, *, db_path=evidence.DB):
    if not db_path.is_file():
        return None
    with closing(evidence.connect(db_path)) as db:
        report = evidence.latest(db, monitor.watch_id(config)) if config.get("enabled") else evidence.latest(db)
        if report:
            report["corrections"] = evidence.correction_history(db, report["watch"])
    if report:
        report["monitoring"] = "enabled" if config["enabled"] else "off"
        elapsed = max(0, int(time.time()) - report["observed"])
        if report["quality"] == "recent completed bars" and (not config["enabled"] or
           elapsed > max(TIMEFRAMES[report["timeframe"]], config["poll_seconds"] * 3)):
            report["quality"] = "cached assessment"
            report["source"] = "SQLite cache · historical assessment"
        if report.get("intrabar"):
            now = int(time.time())
            state = report["intrabar"]
            candles = {symbol: {frame: item for frame, item in frames.items()
                                if now < item["ends"] and now-item["observed_at"] <= (
                                    12 if item["source"] == "FYERS Data Socket samples" else config["poll_seconds"]*2)}
                       for symbol, frames in state["candles"].items()} if config["enabled"] else {}
            state["candles"] = {symbol: frames for symbol, frames in candles.items() if frames}
            if report["timeframe"] not in state["candles"].get(report["symbol"], {}):
                state.update(anticipation=[], cross_market=[], status="no current developing evidence")
    return report


def _stamp(epoch):
    return datetime.fromtimestamp(epoch, IST).strftime("%d %b %H:%M:%S IST") if epoch else "unavailable"


def _num(value):
    return f"{value:.5g}" if number(value) is not None else "unavailable"


def _probability_line(estimate):
    summary = f"{estimate['outcome']} · {estimate['horizon_bars']} bar(s) · n={estimate['sample_size']}"
    if estimate["probability"] is None:
        return f"{summary} · reliable probability unavailable"
    lo, hi = estimate["uncertainty_95"]
    return f"{summary} · {estimate['probability']:.0%} · Wilson 95% {lo:.0%}–{hi:.0%}"


def _toggle_line(prefs):
    p = prefs or {}
    flags = (
        ("Trade Suggestions", p.get("trading_suggestions_enabled", True)),
        ("Trading Awareness", p.get("trading_awareness_enabled", True)),
        ("Proactive Alerts", p.get("trading_proactive_alerts_enabled", True)),
        ("Behavioral Awareness", p.get("trading_behavioral_awareness_enabled", True)),
    )
    return "Controls · " + " · ".join(f"{name}: {'ON' if on else 'OFF'}" for name, on in flags)


def render_independent_sections(context, preferences=None):
    """Render independent judgment, active setups, risk/behavioral awareness, suggestion history, and forecast scorecard."""
    ctx = context or {}
    prefs = preferences or {}
    lines = ["", "Independent Trading Intelligence (read-only)", _toggle_line(prefs)]
    lines.append(
        f"Data freshness · {ctx.get('overall_freshness', 'unknown')} · observed {_stamp(ctx.get('observed_at'))}"
    )

    judgment = ctx.get("latest_judgment")
    if isinstance(judgment, dict) and judgment.get("verdict"):
        lines += [
            "",
            "Independent Verdict",
            f"{judgment.get('instrument', 'UNSPECIFIED')} · {judgment.get('verdict')} · "
            f"agreement={judgment.get('agreement_with_user', 'neutral')}",
        ]
        rev = judgment.get("revision_note") or judgment.get("revision_reason")
        if judgment.get("conclusion_revised") and rev:
            lines.append(f"  Revision · {rev}")
        for item in (judgment.get("challenged_assumptions") or [])[:4]:
            lines.append(f"  Challenge · {item}")
        for item in (judgment.get("facts") or [])[:3]:
            lines.append(f"  Fact · {item}")
        for item in (judgment.get("observations") or [])[:3]:
            lines.append(f"  Observation · {item}")
        competing = judgment.get("competing_hypotheses") or {}
        if isinstance(competing, dict):
            for stance, details in competing.items():
                sup_txt = "; ".join((details or {}).get("supporting") or [])
                if sup_txt:
                    lines.append(f"  {str(stance).title()} case · {sup_txt}")

    sug_enabled = prefs.get("trading_suggestions_enabled", True)
    lines += ["", "Active Setup Monitoring"]
    if not sug_enabled:
        lines.append("Trade suggestions toggle is OFF.")
    else:
        suggestions = ctx.get("active_suggestions") or []
        if not suggestions:
            lines.append("No active setups meeting observation criteria. No trade is a valid decision.")
        for sug in suggestions:
            lines.append(
                f"{sug.get('instrument')} · {sug.get('asset_class', 'instrument')} · {sug.get('timeframe', '5m')} · "
                f"{sug.get('directional_bias')} · verdict {sug.get('verdict')} · stage {sug.get('lifecycle_stage')}"
            )
            zone = sug.get("entry_zone")
            if isinstance(zone, (list, tuple)) and len(zone) == 2:
                zone_txt = f"{_num(zone[0])}–{_num(zone[1])}"
            elif isinstance(zone, dict):
                zone_txt = f"{_num(zone.get('low'))}–{_num(zone.get('high'))}"
            else:
                zone_txt = str(zone or "pending confirmation")
            lines.append(
                f"  Entry zone {zone_txt} · stop {_num(sug.get('stop_loss'))} · "
                f"target {_num((sug.get('targets') or [None])[0])} · R:R {_num(sug.get('estimated_rr'))}"
            )
            invs = sug.get("invalidation_conditions") or []
            lines.append(f"  Invalidation · {'; '.join(invs[:2]) if invs else 'unspecified'}")
            for item in (sug.get("supporting_evidence") or [])[:3]:
                lines.append(f"  Supports · {item}")
            for item in (sug.get("contradictory_evidence") or [])[:3]:
                lines.append(f"  Against · {item}")
            qv = sug.get("probability_estimate") or {}
            if qv.get("status") == "ESTIMATED" and qv.get("probability") is not None:
                ci = qv.get("uncertainty_95") or [0.0, 0.0]
                lines.append(
                    f"  Probability {qv['probability']:.0%} · Wilson 95% {ci[0]:.0%}–{ci[1]:.0%} · "
                    f"n={qv.get('sample_size')} · EV {_num(qv.get('expected_value_r'))}R · "
                    f"Brier {_num(qv.get('brier_score'))}"
                )
            else:
                lines.append(
                    f"  Probability & uncertainty · unavailable (n={qv.get('sample_size', 0)}, "
                    f"{qv.get('reason') or sug.get('uncertainty', 'insufficient validated sample')})"
                )

    aw_enabled = prefs.get("trading_awareness_enabled", True)
    beh_enabled = prefs.get("trading_behavioral_awareness_enabled", True)
    aw10 = ctx.get("awareness_10d") or {}
    lines += ["", "Risk Warnings & Awareness"]
    if not aw_enabled:
        lines.append("Trading awareness toggle is OFF.")
    else:
        risk_info = aw10.get("risk") or {}
        if risk_info.get("warnings"):
            for warn in risk_info["warnings"]:
                lines.append(f"  Risk warning · {warn}")
        else:
            lines.append(
                f"  Configured risk limits: {'yes' if risk_info.get('risk_limits_configured') else 'not configured (never invented)'}"
            )
        for contra in (aw10.get("contradictions") or [])[:4]:
            lines.append(f"  Contradiction · {contra.get('detail')}")
        self_aw = aw10.get("self_awareness") or {}
        if self_aw.get("missing_sources"):
            lines.append("  Data gaps · " + ", ".join(self_aw["missing_sources"]))
        if not beh_enabled:
            lines.append("  Behavioral awareness toggle is OFF.")
        else:
            beh = aw10.get("behavioral") or {}
            cues = beh.get("cues") or []
            if cues:
                for cue in cues[:4]:
                    msg = cue.get("observed_evidence") or cue.get("trading_consequence") or ""
                    lines.append(f"  Behavioral note (tentative) · {cue.get('pattern')}: {msg}")
            else:
                lines.append("  Behavioral cues · none observed in active session.")

    hist = ctx.get("suggestion_history") or []
    lines += ["", "Suggestion History"]
    if not hist:
        lines.append("No recorded suggestion lifecycle entries yet.")
    else:
        for row in hist[:6]:
            lines.append(
                f"  {row.get('suggestion_id') or row.get('id')} · {row.get('instrument')} · {row.get('verdict')} · "
                f"stage={row.get('lifecycle_stage')} · outcome={row.get('outcome') if row.get('outcome') is not None else 'open'}"
                + (f" · quality={row['decision_quality']}" if row.get("decision_quality") else "")
            )

    cal = ctx.get("forecast_calibration") or {}
    lines += ["", "Forecast Validation History"]
    resolved_n = cal.get("resolved_forecasts") or cal.get("observations") or 0
    if not resolved_n:
        lines.append("No resolved independent forecasts recorded yet.")
    else:
        lines.append(
            f"  Resolved n={resolved_n} · Brier {_num(cal.get('brier_score'))} · "
            f"log loss {_num(cal.get('log_loss'))}"
        )
    return "\n".join(lines)


def render(report, config, *, context=None, preferences=None):
    monitoring = "Enabled" if config["enabled"] else "Off"
    if not report:
        base = f"Monitoring · {monitoring}\nNo assessment recorded. Enter Trading setup to create a local configuration."
        if context is not None or preferences is not None:
            return base + "\n" + render_independent_sections(context, preferences)
        return base
    chart = report["chart"]
    facts = chart.get("facts", {})
    regime = chart.get("regime", {})
    lines = [
        f"{report['symbol']} · {report['timeframe']}  |  Monitoring {monitoring}",
        f"{report['quality']} · {report['source']} · closed {_stamp(report['candle'])}",
        f"Last checked {_stamp(report['observed'])} · session {report['session']['status']}",
    ]
    if report.get("intrabar"):
        lines.extend(_developing_lines(report))
    if facts:
        lines += [
            "", "Completed-bar observations",
            f"Open {_num(facts['open'])} · high {_num(facts['high'])} · low {_num(facts['low'])} · close {_num(facts['close'])}",
            f"Regime {regime['trend']} / {regime['volatility']} volatility · timeframe alignment {report['trend_alignment']}",
            f"Support {_num(facts['support'])} · resistance {_num(facts['resistance'])} · ATR {_num(facts['atr'])}",
            f"Volume {_num(facts['volume'])} · relative volume {_num(facts['relative_volume'])}× · OI {_num(facts['oi'])} · OI change {_num(facts['oi_change'])}",
            f"Candle {chart['pattern'] or '—'} · body {_num(chart['body'])} · wicks {_num(chart['upper_wick'])} / {_num(chart['lower_wick'])}",
            f"Closing strength {_num(chart['closing_strength'])} · opening gap {_num(chart['opening_gap'])}",
        ]
        lines.append("Indicators · " + " · ".join(f"{key} {_num(facts[key])}" for key in INDICATORS))
        structure = chart["structure"]
        lines.append("Swing highs " + str(structure["highs"]["direction"] or "unavailable") +
                     " · swing lows " + str(structure["lows"]["direction"] or "unavailable"))
        if chart["events"]:
            lines.append("Chart events · " + ", ".join(chart["events"]))
        for frame, item in report["timeframes"].items():
            frame_regime = item.get("regime") or {}
            lines.append(f"{frame} · {item['freshness']} · {frame_regime.get('trend', 'unknown')} · {_stamp(item['candle'])}")
    auxiliary = report["auxiliary"]
    quotes = auxiliary.get("quotes", {})
    if quotes:
        lines += ["", "Quote snapshots"]
        for symbol, row in quotes.items():
            lines.append(f"{symbol} · price {_num(row['price'])} · spread {_num(row['spread'])} · "
                         f"provider time {_stamp(row['provider_time'])} · {'recent at check' if row['recent_timestamp'] else 'freshness unverified'}")
        if auxiliary.get("basis") is not None:
            lines.append(f"Basis (configured futures symbol minus watch symbol) · {_num(auxiliary['basis'])}")
    if auxiliary.get("depth"):
        book = auxiliary["depth"]
        lines.append(f"Displayed depth (retrieval snapshot) · {book['bids']} bid · {book['asks']} ask")
    if auxiliary.get("option_chain"):
        chain = auxiliary["option_chain"]
        lines.append(f"Option chain · {len(chain['contracts'])} contracts · {chain['freshness']}")
        if chain.get("sampled_put_call_oi_ratio") is not None:
            lines.append(f"Sampled strike OI put/call ratio · {_num(chain['sampled_put_call_oi_ratio'])}")
        if chain["selected"]:
            row = chain["selected"]
            lines.append(f"{row['symbol']} · " + " · ".join(f"{key} {_num(row[key])}" for key in
                         ("premium", "oi", "oi_day_change", "iv", "delta", "gamma", "theta", "vega", "spread")))
    if auxiliary.get("unavailable"):
        lines.append("Unavailable snapshots · " + ", ".join(auxiliary["unavailable"]))
    information = report.get("information", {})
    if information:
        lines += ["", "Reference observations and events"]
        if information.get("reference_checked"):
            lines.append(f"Reference snapshot checked {_stamp(information['reference_checked'])}")
        for item in (information.get("reference_data") or {}).get("observations", []):
            lines.append(f"{item.get('symbol', item.get('provider'))} · {item.get('value', 'unavailable')} "
                         f"{item.get('currency') or ''} · {item.get('freshness', item.get('status'))} · "
                         f"as of {item.get('observed_at') or 'unavailable'}")
        for item in information.get("news_items", []):
            lines.append(f"Feed news · {_stamp(item['event_at'])} · {item['title']} · {item['source']}")
        if information.get("news_unavailable"):
            lines.append(f"Unavailable news feeds · {information['news_unavailable']}")
        for item in information.get("events", []):
            lines.append(f"{item['kind']} · {_stamp(item['event_at'])} · {item['title']} · {item['source']}")
        lines.extend(information[key] for key in ("events_provenance", "events_status", "reference_status")
                     if information.get(key))
    lines += ["", "Personal strategy checklist"]
    if not report["strategies"]:
        lines.append("No personal strategy configured for this watch.")
    for signal in report["strategies"]:
        lines.append(f"{signal['name']} · {signal['state']} · version {signal['version']}")
        lines.append(f"Mandatory conditions complete {_num(signal['condition_completion_pct'])}% · "
                     f"regime {'eligible' if signal['eligible_regime'] else 'outside configuration'}")
        for rule in signal["conditions"] + signal["no_trade"] + signal["invalidation_rules"]:
            lines.append(f"  {rule['result']} · {rule['field']} {rule['op']} {rule['value']} "
                         f"({_num(rule['actual'])} / {_num(rule['reference'])})"
                         + (" · optional" if not rule.get("required", True) else ""))
        risk = signal["risk"]
        lines.append(f"Confirmation levels {signal['confirmation_levels']} · stop {_num(signal['stop'])} · target {_num(signal['target'])}")
        lines.append(f"Reference reward/risk {_num(risk['rr'])} · per-unit risk {_num(risk['price_risk_pct'])}% · "
                     f"position risk {_num(risk['position_risk_pct'])}%")
        for probability in signal["probabilities"].values():
            lines.append("  " + _probability_line(probability))
            if probability.get("calibration"):
                lines.append(f"  Walk-forward observation Brier score {probability['calibration']['brier_score']:.3f} "
                             f"· n={probability['calibration']['observations']}")
    if legacy := report.get("legacy_strategy_observation"):
        lines.extend(("", "Recorded FYERS chart and option strategy",
                      f"{legacy['option_symbol']} · {legacy['status']} · checked {_stamp(legacy['observed'])}"))
        for condition in legacy["chart_checks"] + legacy["option_checks"]:
            lines.append(f"  {condition['result']} · {condition['field']} {condition['op']} {condition['target']}")
    if report["library"]:
        lines += ["", "Strategy library research signals"]
        lines.extend(f"{row['strategy_id']} · {row.get('status') or row.get('setup_state', 'unavailable')}"
                     for row in report["library"])
    if breakout := report.get("false_breakout_probability"):
        lines.extend(("", "Observed range breakout follow-through", _probability_line(breakout)))
    lines += ["", "Hypothetical scenarios"]
    for scenario in report["scenarios"]:
        lines.append(f"{scenario['scenario']} · {scenario['required']} · invalidates if {scenario['invalidation']}")
        lines.append(f"  {scenario['risk']} · {scenario['potential_strategy_status']}")
        lines.extend("  Supports · " + item for item in scenario["supporting"])
        lines.extend("  Against · " + item for item in scenario["opposing"])
    lines += ["", f"Next observation · {report['next_observation']}", "", "Recent alerts and prediction outcomes"]
    lines.extend(f"{_stamp(row['observed'])} · {row['message']}" for row in report["alerts"])
    lines.extend(f"{_stamp(row['candle'])} · {row['kind']} · {row['disposition'] or 'awaiting outcome'}"
                 for row in report["history"])
    if report.get("corrections"):
        lines.extend(("", "User feedback awaiting review"))
        lines.extend(f"{_stamp(row['candle'])} · {row['kind']}" for row in report["corrections"])
    if context is not None or preferences is not None:
        lines.append(render_independent_sections(context, preferences))
    return "\n".join(lines)


def _developing_lines(report):
    state = report["intrabar"]
    primary = state["candles"].get(report["symbol"], {}).get(report["timeframe"])
    lines = ["", f"Developing observations · {state['status']}"]
    if primary:
        lines.extend([
            f"{primary['source']} · {primary['sample_count']} samples · longest gap {primary['max_gap_seconds']}s",
            f"As of {_stamp(primary['observed_at'])} · {primary['seconds_remaining']}s to scheduled close",
            "Sampled OHLC · " + " / ".join(_num(value) for value in primary["observed_ohlc"].values()),
            f"Body {_num(primary['body'])} · upper/lower wick {_num(primary['upper_wick'])} / {_num(primary['lower_wick'])}",
            f"Velocity {_num(primary['velocity_per_second'])}/s · acceleration {_num(primary['acceleration_per_second2'])}/s²",
            f"Uptick share {_num(primary['uptick_share'])} · volume since first sample {_num(primary['observed_volume_delta'])} "
            f"· relative volume {_num(primary['relative_volume_so_far'])}× · {primary['range_state']}",
        ])
    for symbol, frames in state["candles"].items():
        lines.append(f"{symbol} · " + " | ".join(f"{frame} {_num(row['observed_ohlc']['close'])}"
                                                 for frame, row in frames.items()))
    for setup in state["anticipation"]:
        lines.append(f"{setup['strategy']} · {setup['state']} · {setup['confirmation_status']}")
        for condition in setup["conditions"]:
            lines.append(f"  {condition['field']} {condition['op']} {condition['value']} · {condition['result']} if closed here")
        for level in setup["confirmation_levels"]:
            lines.append(f"  Level {_num(level['level'])} · distance {_num(abs(level['distance']))} · "
                         f"cross {'observed' if level['cross_observed'] else 'unverified'} · "
                         f"retest {'observed' if level['retest_observed'] else 'unverified'}")
        lines.append(f"  Stop {_num(setup['stop'])} · provisional reward/risk {_num(setup['risk_if_closed_here']['rr'])}")
        if not setup["probabilities"]:
            lines.append("  No eligible intrabar forecast issued.")
        for result in setup["probabilities"].values():
            lines.append("  " + _probability_line(result))
    for item in state["cross_market"]:
        lines.append(f"{item['symbol']} · {item['role']} · {item['status']} · "
                     f"relative return {_num(item.get('relative_return_pct_points'))} percentage points")
        if item.get("descriptive_correlation") is not None:
            lines.append(f"  Paired sample correlation {_num(item['descriptive_correlation'])} · n={item['paired_returns']}")
        if item.get("quote_basis_points") is not None:
            lines.append(f"  Sampled futures minus watch price {_num(item['quote_basis_points'])}")
    return lines


def what_if(report, config, overrides):
    if not report or not report.get("chart", {}).get("facts"):
        raise ValueError("A recorded completed-bar assessment is required.")
    if (not isinstance(overrides, dict) or not overrides or overrides.keys() - FEATURES
            or any(number(value) is None or abs(value) > 1e12 for value in overrides.values())
            or any(value <= 0 for key, value in overrides.items() if key in {"close", "open", "price", "high", "low"})
            or any(value < 0 for key, value in overrides.items() if key in {"volume", "relative_volume", "iv", "oi", "spread"})):
        raise ValueError("Supply finite, domain-valid values for known scenario fields.")
    live = report["chart"]
    facts = {**live["facts"], **overrides}
    if not any(key in overrides for key in ("relative_volume",)) and "volume" in overrides:
        observed_volume, previous_relative = live["facts"]["volume"], live["facts"]["relative_volume"]
        facts["relative_volume"] = (overrides["volume"] / observed_volume * previous_relative
                                    if previous_relative is not None and observed_volume > 0 else None)
    hypothetical = [personal(rule, facts, live["regime"], report["candle"] + TIMEFRAMES[report["timeframe"]],
                             usable=True, timeframe=report["timeframe"]) for rule in config["strategies"]]
    return {"type": "hypothetical", "baseline_candle": report["candle"], "assumptions": overrides,
            "instrument": report["symbol"], "timeframe": report["timeframe"],
            "method": "Rule sensitivity with unchanged baseline fields held fixed. Inputs are assumptions.",
            "probability": None, "probability_status": "No historical cohort for these explicit assumptions.",
            "strategies": hypothetical,
            "required_conditions": [signal["pending_conditions"] for signal in hypothetical],
            "invalidation_levels": [signal["stop"] for signal in hypothetical]}


def render_validation(result):
    cohorts = result.get("cohorts", [])
    if not cohorts:
        return "No resolved probability forecasts eligible for prospective scoring."
    lines = [result["scope"]]
    for score in cohorts:
        metrics = score["metrics"]
        lines.append(f"{score['instrument']} {score['timeframe']} · {score['event']} · {score['model_version']}")
        log_loss = "infinite" if metrics["log_loss_infinite"] else _num(metrics["log_loss"])
        lines.append(f"  n={metrics['observations']} · Brier {_num(metrics['brier_score'])} · log loss {log_loss} · "
                     f"precision {_num(metrics['precision'])} · recall {_num(metrics['recall'])}")
        if baseline := metrics.get("baseline_comparison"):
            lines.append(f"  Matched expanding baseline Brier {_num(baseline['expanding_unconditional_brier'])} · "
                         f"model {_num(baseline['model_brier'])} · n={baseline['matched']}")
        if "recent_brier_change" in metrics:
            lines.append(f"  Recent Brier change {_num(metrics['recent_brier_change'])} · "
                         f"observed rate change {_num(metrics['recent_base_rate_change'])}")
        for bucket in metrics["reliability_bins"]:
            lines.append(f"  {bucket['lower']:.0%}–{bucket['upper']:.0%} · n={bucket['count']} · "
                         f"mean predicted {bucket['mean_probability']:.1%} · observed {bucket['observed_frequency']:.1%}")
    if result["by_regime"]:
        lines.extend(("", "Regime-level scores"))
        for score in result["by_regime"]:
            lines.append(f"{score['instrument']} {score['timeframe']} · {score['event']} · {score['regime']} · "
                         f"n={score['metrics']['observations']} · Brier {_num(score['metrics']['brier_score'])}")
    return "\n".join(lines)
