"""FYERS market-data checks and local, rules-based option alerts."""

import json
import math
import operator
import sqlite3
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

import requests

from core.trading_storage import STRATEGY_ALERTS_DIR, prepare_trading_folders
from core.fyers_credentials import get_session

CONFIG = STRATEGY_ALERTS_DIR / "strategy.json"
HISTORY = STRATEGY_ALERTS_DIR / "alerts.sqlite3"
IST = ZoneInfo("Asia/Kolkata")
CHART_FIELDS = {"open", "high", "low", "close", "volume"}
OPTION_FIELDS = {"oi", "oi_change", "oi_day_change", "delta", "gamma", "theta",
                 "vega", "iv", "spread", "spread_pct"}
COMPARE = {">": operator.gt, ">=": operator.ge, "<": operator.lt,
           "<=": operator.le, "==": operator.eq}


class AlertUnavailable(ValueError):
    """A check could not produce a usable result."""


def prepare():
    prepare_trading_folders()
    try:
        with CONFIG.open("x", encoding="utf-8") as file:
            json.dump({
                "enabled": False,
                "underlying": "",
                "option_symbol": "",
                "expiry_epoch": "",
                "session_start": "09:15",
                "session_end": "15:30",
                "chart_rules": [],
                "option_rules": [],
            }, file, indent=2)
    except FileExistsError:
        pass
    with sqlite3.connect(HISTORY) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS checks (
                strategy TEXT NOT NULL,
                candle INTEGER NOT NULL,
                observed INTEGER NOT NULL,
                status TEXT NOT NULL,
                snapshot TEXT NOT NULL,
                PRIMARY KEY (strategy, candle)
            )
        """)


def load_strategy():
    data = json.loads(CONFIG.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise AlertUnavailable("Strategy must be a JSON object.")
    return data


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _validate_rules(rules, fields):
    if not isinstance(rules, list) or not rules:
        raise AlertUnavailable("Add at least one chart rule and one option rule.")
    for rule in rules:
        if (not isinstance(rule, dict) or rule.get("field") not in fields
                or rule.get("op") not in COMPARE):
            raise AlertUnavailable("A strategy rule has an unknown field or comparison.")
        target = rule.get("value")
        if _number(target) is None and (not isinstance(target, str) or target not in fields):
            raise AlertUnavailable("A rule value must be numeric or another supported field.")


def _check_rules(rules, values):
    results = []
    for rule in rules:
        field, comparison, target = rule["field"], rule["op"], rule["value"]
        actual = values.get(field)
        reference = values.get(target) if isinstance(target, str) and target in values else _number(target)
        if actual is None or reference is None:
            result = "unverified"
        else:
            result = "pass" if COMPARE[comparison](actual, reference) else "fail"
        results.append({
            "field": field, "op": comparison, "target": target,
            "actual": actual, "reference": reference, "result": result,
        })
    return results


class FyersMarketData:
    def __init__(self, session=None):
        session = session if session is not None else get_session()
        if session is None:
            raise AlertUnavailable("FYERS is disconnected. Run Connect_FYERS.command to sign in.")
        app_id, token = session
        self._headers = {"Authorization": f"{app_id}:{token}", "version": "3"}

    def _get(self, endpoint, data):
        if endpoint not in {"history", "options-chain-v3", "quotes", "depth"}:
            raise AlertUnavailable("FYERS endpoint is outside the read-only market-data allowlist.")
        response = requests.get(
            f"https://api-t1.fyers.in/data/{endpoint}",
            params=data, headers=self._headers, timeout=(3, 5), allow_redirects=False,
        )
        if response.is_redirect:
            raise AlertUnavailable("FYERS redirected the market-data request.")
        return response.json()

    def history(self, data):
        return self._get("history", data)

    def optionchain(self, data):
        return self._get("options-chain-v3", data)

    def quotes(self, data):
        return self._get("quotes", data)

    def depth(self, data):
        return self._get("depth", data)


def _request(method, data):
    try:
        response = method(data=data)
    except Exception:
        raise AlertUnavailable("FYERS market-data request failed.") from None
    if not isinstance(response, dict) or response.get("s") != "ok":
        code = response.get("code") if isinstance(response, dict) else None
        suffix = f" (code {code})" if type(code) is int else ""
        raise AlertUnavailable("FYERS rejected the market-data request" + suffix + ".")
    return response


def _chart_values(row):
    if len(row) < 6:
        raise AlertUnavailable("FYERS returned an incomplete candle.")
    return {name: _number(value) for name, value in zip(
        ("open", "high", "low", "close", "volume"), row[1:6]
    )}


def _option_values(contract):
    greeks = contract.get("greeks") or {}
    bid, ask = _number(contract.get("bid")), _number(contract.get("ask"))
    valid_quote = bid is not None and ask is not None and 0 < bid <= ask
    spread = ask - bid if valid_quote else None
    oi = _number(contract.get("oi"))
    previous = _number(contract.get("prev_oi"))
    return {
        **{field: _number(greeks.get(field)) for field in ("delta", "gamma", "theta", "vega", "iv")},
        "oi": oi if oi is not None and oi >= 0 else None,
        "oi_day_change": oi - previous if oi is not None and previous is not None else None,
        "spread": spread,
        "spread_pct": 200 * spread / (bid + ask) if valid_quote else None,
    }


def check(config, now, client=None):
    """Check the exact, latest completed minute during the configured session."""
    if not config.get("enabled"):
        return None
    underlying = config.get("underlying")
    symbol = config.get("option_symbol")
    expiry_value = config.get("expiry_epoch")
    if (not isinstance(underlying, str) or not underlying.strip()
            or not isinstance(symbol, str) or not symbol.endswith(("CE", "PE"))
            or not str(expiry_value).isdigit() or int(expiry_value) <= 0):
        raise AlertUnavailable("Set the FYERS underlying, exact option symbol and expiry epoch.")
    expiry = int(expiry_value)
    _validate_rules(config.get("chart_rules"), CHART_FIELDS | {"prev_" + f for f in CHART_FIELDS})
    _validate_rules(config.get("option_rules"), OPTION_FIELDS)
    local = now.astimezone(IST)
    start = time.fromisoformat(config["session_start"])
    end = time.fromisoformat(config["session_end"])
    if start >= end:
        raise AlertUnavailable("Set a same-day market session with start before end.")
    if local.date() > datetime.fromtimestamp(expiry, IST).date():
        raise AlertUnavailable("The configured option contract has expired.")
    session_start = local.replace(hour=start.hour, minute=start.minute, second=0, microsecond=0)
    session_end = local.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
    epoch = int(now.timestamp())
    candle = min(epoch // 60 * 60, int(session_end.timestamp())) - 60
    if (local.weekday() >= 5 or local < session_start or epoch > session_end.timestamp() + 45
            or candle < session_start.timestamp()):
        return None

    strategy = json.dumps([underlying, symbol, expiry, config["chart_rules"], config["option_rules"]],
                          sort_keys=True)
    with sqlite3.connect(HISTORY) as db:
        existing = db.execute("SELECT 1 FROM checks WHERE strategy = ? AND candle = ?",
                              (strategy, candle)).fetchone()
        if existing:
            return None
        prior = db.execute(
            "SELECT observed, status, snapshot FROM checks WHERE strategy = ? AND candle < ? "
            "ORDER BY candle DESC LIMIT 1", (strategy, candle)
        ).fetchone()

    api = client if client is not None else FyersMarketData()
    history = _request(api.history, {
        "symbol": underlying, "resolution": "1", "date_format": "0",
        "range_from": str(max(candle - 120, int(session_start.timestamp()))),
        "range_to": str(candle), "cont_flag": "0",
    })
    rows = {row[0]: row for row in history.get("candles", []) if row}
    if candle not in rows:
        raise AlertUnavailable("The latest completed 1-minute candle is unavailable.")
    chart = _chart_values(rows[candle])
    if candle - 60 in rows:
        chart.update({"prev_" + k: v for k, v in _chart_values(rows[candle - 60]).items()})
    chain = _request(api.optionchain, {
        "symbol": underlying, "strikecount": 50, "timestamp": str(expiry), "greeks": "1",
    })
    contracts = (chain.get("data") or {}).get("optionsChain") or []
    contract = next((item for item in contracts if item.get("symbol") == symbol), None)
    if contract is None:
        raise AlertUnavailable("The exact option contract is unavailable in this FYERS chain.")
    observed = int(datetime.now(timezone.utc).timestamp()) if client is None else epoch
    if observed >= candle + 120 or observed > session_end.timestamp() + 45:
        raise AlertUnavailable("The market-data request completed too late for this candle.")
    option = _option_values(contract)
    prior_oi = (json.loads(prior[2])["option"].get("oi")
                if prior and 0 < observed - prior[0] <= 120 else None)
    option["oi_change"] = (option["oi"] - prior_oi
                           if option["oi"] is not None and prior_oi is not None else None)

    chart_checks = _check_rules(config["chart_rules"], chart)
    option_checks = _check_rules(config["option_rules"], option)
    results = [rule["result"] for rule in chart_checks + option_checks]
    if "unverified" in results:
        status = "UNVERIFIED"
    elif any(rule["result"] == "fail" for rule in chart_checks):
        status = "CHART SETUP PENDING"
    elif "fail" in results:
        status = "WAIT — OPTION FILTER FAILED"
    else:
        status = "SETUP MATCHED USER RULES"
    snapshot = {
        "status": status, "underlying": underlying, "option_symbol": symbol,
        "candle": candle, "observed": observed, "chart": chart, "option": option,
        "chart_checks": chart_checks, "option_checks": option_checks,
    }
    changed = (not prior or datetime.fromtimestamp(prior[0], IST).date() != local.date()
               or status != prior[1])
    with sqlite3.connect(HISTORY) as db:
        inserted = db.execute(
            "INSERT OR IGNORE INTO checks VALUES (?, ?, ?, ?, ?)",
            (strategy, candle, observed, status, json.dumps(snapshot)),
        ).rowcount
        if not inserted:
            return None
        if changed:
            from core.monitor_delivery import stage
            stage(db, config, snapshot)
    return snapshot, changed


def recent(limit=1):
    with sqlite3.connect(HISTORY) as db:
        rows = db.execute("SELECT snapshot FROM checks ORDER BY observed DESC LIMIT ?",
                          (limit,)).fetchall()
    return [json.loads(row[0]) for row in rows]


def describe(snapshot):
    stamp = lambda value: datetime.fromtimestamp(value, IST).strftime("%d %b %H:%M:%S IST")
    option = snapshot["option"]
    lines = [
        snapshot["status"],
        f"{snapshot['underlying']} | {snapshot['option_symbol']}",
        f"1-minute candle closed {stamp(snapshot['candle'] + 60)} | FYERS",
        f"Option snapshot retrieved {stamp(snapshot['observed'])}",
        f"Close: {snapshot['chart']['close']} | OI: {option['oi']}",
        f"OI since last snapshot: {option['oi_change']} | OI vs prior session: {option['oi_day_change']}",
        f"Delta: {option['delta']} | Gamma: {option['gamma']} | Theta: {option['theta']}",
        f"Vega: {option['vega']} | IV: {option['iv']} | Spread: {option['spread']}",
    ]
    for label, field in (("Chart", "chart_checks"), ("Option", "option_checks")):
        for rule in snapshot[field]:
            lines.append(
                f"{label}: {rule['field']} {rule['op']} {rule['target']} — "
                f"{rule['result']} (actual {rule['actual']}, reference {rule['reference']})"
            )
    return "\n".join(lines)
