"""Bridge existing read-only FYERS checks to the durable desktop outbox."""
from datetime import datetime
from hashlib import sha256
import json

from core import market_alert_delivery, price_alerts, trading_alerts


def key_for(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:24]


def sync_levels(store, *, now=None, error="", worker=True):
    now = now or datetime.now(price_alerts.IST)
    stamp = int(now.timestamp())
    keys = set()
    verified = []
    for row in price_alerts.current_levels(now):
        key = f"level:{row['id']}"
        keys.add(key)
        if row["triggered"]:
            continue
        trigger = f"{row['symbol']} · FYERS 1m close {row['direction']} {row['level']:g}"
        state = "cancelled" if row["cancelled"] else "expired" if stamp >= row["session_end"]+65 else "waiting"
        checked = row["checked"]
        if not worker:
            coverage = "unavailable · worker stopped"
        elif error:
            coverage = ("stale" if "candle" in error else "disconnected") + " · " + error
        elif checked is not None and 0 <= stamp-checked-60 < 75:
            coverage = "verified through " + price_alerts.clock(checked+60)
            verified.append(row["id"])
        elif stamp >= row["first_candle"]+75:
            coverage = "stale · no current close verified"
        else:
            coverage = "waiting for first completed candle"
        store.watch(key, trigger, coverage, expires=row["session_end"], state=state)
    for row in price_alerts.pending_notifications():
        key = f"level:{row['id']}"
        keys.add(key)
        age = stamp-row["triggered"]
        detail = f"{price_alerts.describe(row)} · FYERS · {age}s after close at retrieval"
        store.watch(key, detail, "verified historic close", expires=row["session_end"])
        speech = market_alert_delivery.price_announcement(row)
        store.post(key, "Nifty Price Alert", detail, speech, priority=2, until=row["triggered"]+300)
        # The durable outbox now owns delivery, including retries after restart.
        price_alerts.mark_announced(row["id"])
    store.reconcile("level:", keys)
    return verified


def intelligence(store, config, report, alert, *, replay=False):
    from core.trading_monitor import announcement, watch_id
    key = "intel:" + watch_id(config)
    condition = f"{report['symbol']} · FYERS {report['timeframe']} close"
    condition += " · " + ", ".join(row["name"] for row in report.get("strategies", []))
    quality = report["quality"]
    coverage = "verified " + quality if quality == "recent completed bars" else quality
    intra = report.get("intrabar") or {}
    if intra:
        status = intra["status"]
        coverage += " · intrabar " + status
        if config.get("streaming") and status not in ("streaming", "connecting", "subscription requested", "subscribed"):
            coverage = "disconnected · " + coverage
    if not replay:
        store.watch(key, condition, coverage, repeat=True)
        store.reconcile("intel:", {key})
    if not alert or alert["kind"] in {"stale", "unavailable", "disconnected"}:
        return
    observed = intra.get("checked_at") or report.get("observed") or int(store.clock())
    label = datetime.fromtimestamp(observed, trading_alerts.IST).isoformat(timespec="seconds")
    message = f"{alert['message']} · FYERS · {coverage} · checked {label}"
    if quality == "recent completed bars" and report.get("candle"):
        close = report.get("chart", {}).get("facts", {}).get("close")
        if close is not None:
            message += f" · confirmed close {close:g} at {price_alerts.clock(report['candle'])}"
    sample = intra.get("candles", {}).get(report["symbol"], {}).get(report["timeframe"])
    if sample:
        message += (f" · developing sample {sample['observed_ohlc']['close']:g}"
                    f" · {observed-sample['observed_at']}s old · {sample['coverage']}")
    event = key_for([alert["kind"], alert["message"], observed])
    store.post(f"{key}:{event}", "Trading Intelligence", message, announcement(alert, config["language"]),
               owner=key, priority=2 if "stale" in alert["kind"] else 1, until=observed+180)


def strategy_notice(store, key, snapshot):
    store.post(f"{key}:{snapshot['candle']}", "FYERS Trading Alert", trading_alerts.describe(snapshot),
               f"FYERS trading alert. {snapshot['option_symbol']}. {snapshot['status']}.",
               owner=key, priority=2, until=snapshot["observed"]+180)


def strategy(store, config, result=None, error=""):
    if not config.get("enabled") and not error:
        store.reconcile("strategy:", set())
        return
    key = "strategy:" + key_for(config)
    trigger = f"FYERS {config.get('option_symbol', '')} · 1m close and option rules"
    coverage = "waiting for a completed session bar"
    if error:
        coverage = ("stale" if "candle" in error else "unavailable") + " · " + error
    elif result:
        snapshot, changed = result
        coverage = ("unavailable" if snapshot["status"] == "UNVERIFIED" else "verified") + " · " + price_alerts.clock(snapshot["observed"])
        if changed:
            strategy_notice(store, key, snapshot)
    else:
        local = datetime.fromtimestamp(store.clock(), trading_alerts.IST)
        if local.weekday() >= 5 or not config["session_start"] <= local.strftime("%H:%M") < config["session_end"]:
            coverage = "scheduled closed"
        elif any(c["id"] == key and c["coverage"] != "scheduled closed" for c in store.pending()):
            return
    store.watch(key, trigger, coverage, repeat=True)
    store.reconcile("strategy:", {key})


def stage(db, config, alert, report=None):
    """In the source DB transaction, retain only the fields needed to replay delivery."""
    db.execute("CREATE TABLE IF NOT EXISTS alert_handoff (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
    if report and alert["kind"] in {"stale", "unavailable", "disconnected"}:
        return
    if report:
        config = {k: config[k] for k in ("symbol", "timeframes", "language", "session", "streaming",
                                         "option", "basis_symbol", "open_interest", "continuous") if k in config}
        intra = report.get("intrabar", {})
        sample = intra.get("candles", {}).get(report["symbol"], {}).get(report["timeframe"])
        report = {k: report[k] for k in ("symbol", "timeframe", "quality", "observed", "candle") if k in report} | {
            "intrabar": ({"checked_at": intra["checked_at"], "status": intra["status"],
                          "candles": {report["symbol"]: {report["timeframe"]: sample}}} if intra else {}),
            "chart": {"facts": {"close": report.get("chart", {}).get("facts", {}).get("close")}}}
    else:
        config = {"key": "strategy:" + key_for(config)}
    db.execute("INSERT INTO alert_handoff(payload) VALUES(?)",
               (json.dumps([config, alert, report], allow_nan=False),))


def drain(store, path):
    """Safe to retry after either DB commit. The same event has the same outbox key."""
    import sqlite3
    from contextlib import closing

    if not path.is_file():
        return
    with closing(sqlite3.connect(path)) as db, db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alert_handoff'").fetchone():
            return
        for identifier, payload in db.execute("SELECT id,payload FROM alert_handoff ORDER BY id").fetchall():
            config, alert, report = json.loads(payload)
            if report:
                intelligence(store, config, report, alert, replay=True)
            else:
                strategy_notice(store, config["key"], alert)
            db.execute("DELETE FROM alert_handoff WHERE id=?", (identifier,))


def matches_level_request(request, args):
    """Reject unsupported instruments, timing and invented levels before persisting an alert."""
    import re
    import unicodedata

    if not re.search(r"\b(?:nifty|निफ्टी|निफ़्टी)(?: ?50)?(?!\w)", request, re.I):
        return False
    if re.search(r"bank|बैंक|fin\s*nifty|midcap|sensex|touch|intrabar|intra.bar|tick|"
                 r"instant|immediate|every time|repeat|hour|\b(?!1\b)\d+\s*(?:min|m\b)|"
                 r"\b(?:five|three|ten|fifteen)[ -]min|\b(?:ce|pe|options?|futures?)\b", request, re.I):
        return False
    normalized = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in request)
    numbers = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", normalized.replace(",", ""))}
    directions = {"above": r"above|over|higher|more than|cross(?:es)? (?!below|under|down)|break(?:s)? (?!below|under|down)|upar|ooper|ऊपर|पार|>",
                  "below": r"below|under|lower|less than|fall|drop|neeche|niche|नीचे|<"}
    return all(type(args[d]) in (int, float) and args[d] in numbers and re.search(pattern, request, re.I)
               for d, pattern in directions.items() if d in args)
