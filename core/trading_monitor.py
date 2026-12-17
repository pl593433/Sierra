"""Opt-in FYERS polling, local state transitions and alert selection."""
from contextlib import closing
from datetime import datetime, time
from email.utils import parsedate_to_datetime
import json
import re
import sqlite3
import time as clock
from urllib.parse import urlsplit

from actions import rss_feeds

from core import trading_evidence as evidence, trading_intrabar as intrabar
from core.trading_stream import MAX_SYMBOLS
from core.financial_calendar import load_calendar
from core.financial_observations import snapshot as reference_snapshot
from core.local_data import user_file
from core.financial_microstructure import depth_snapshot
from core.strategy_backtest import evaluate_strategy
from core.strategy_registry import get_strategy
from core.trading_alerts import (
    HISTORY as LEGACY_DB, AlertUnavailable, FyersMarketData, IST, _number, _option_values, _request,
    recent as legacy_recent,
)
from core.trading_intelligence import TIMEFRAMES, chart, completed, personal, scenarios, validate_strategy, version
from core.trading_storage import STRATEGY_ALERTS_DIR

CONFIG = STRATEGY_ALERTS_DIR / "intelligence.json"
_SYMBOL = re.compile(r"[A-Z0-9]+:[A-Z0-9][A-Z0-9_.&-]{0,69}", re.ASCII)
DEFAULTS = {"enabled": False, "symbol": "NSE:SBIN-EQ", "timeframes": ["5m", "15m"],
            "poll_seconds": 30, "language": "english", "strategies": [], "library": [],
            "session": ["09:15", "15:30"], "intrabar": False, "streaming": False, "watchlist": {}}


def prepare(path=CONFIG):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as file:
            json.dump(DEFAULTS, file, indent=2)
    except FileExistsError:
        pass
    return path


def load(path=CONFIG):
    if not path.is_file():
        return DEFAULTS.copy()
    with path.open(encoding="utf-8") as file:
        raw = json.loads(file.read(96_001))
    fields = {*DEFAULTS, "calendar", "depth", "open_interest", "option", "basis_symbol", "continuous", "reference_instruments", "information_file", "news_feeds"}
    if not isinstance(raw, dict) or raw.keys() - fields:
        raise ValueError("Unknown monitoring configuration field.")
    config = {**DEFAULTS, **raw}
    for key in ("enabled", "depth", "open_interest", "continuous", "intrabar", "streaming"):
        if key in config and type(config[key]) is not bool:
            raise ValueError(f"{key} must be a boolean.")
    if not config["enabled"]:
        return config
    for key in ("symbol", "basis_symbol"):
        if key in config and (not isinstance(config[key], str) or not _SYMBOL.fullmatch(config[key])):
            raise ValueError("Use exact FYERS instrument symbols.")
    frames = config["timeframes"]
    if (not isinstance(frames, list) or not 1 <= len(frames) <= 3
            or any(not isinstance(frame, str) or frame not in TIMEFRAMES for frame in frames)
            or len(set(frames)) != len(frames)):
        raise ValueError("Select up to three unique timeframes from 1m, 3m, 5m and 15m.")
    if type(config["poll_seconds"]) is not int or not 15 <= config["poll_seconds"] <= 300:
        raise ValueError("poll_seconds must be between 15 and 300.")
    if config["language"] not in ("english", "hindi", "hinglish"):
        raise ValueError("Select english, hindi or hinglish for alert delivery.")
    for key in ("calendar", "information_file"):
        if key in config and not isinstance(config[key], str):
            raise ValueError("Select a local JSON file.")
    references = config.get("reference_instruments", [])
    if not isinstance(references, list) or len(references) > 6 or any(not isinstance(row, dict) for row in references):
        raise ValueError("Configure up to six existing provider reference instruments.")
    feeds = config.get("news_feeds", [])
    if (not isinstance(feeds, list) or len(feeds) > 2
            or any(not isinstance(url, str) or not url.startswith("https://") or len(url) > 400
                   or not urlsplit(url).hostname or urlsplit(url).username or urlsplit(url).password
                   for url in feeds)):
        raise ValueError("Configure up to two explicit public HTTPS RSS feed URLs.")
    session = config["session"]
    if not isinstance(session, list) or len(session) != 2 or any(not isinstance(s, str) for s in session):
        raise ValueError("Supply two IST session times.")
    opens, closes = map(time.fromisoformat, session)
    if opens.tzinfo or closes.tzinfo or opens >= closes:
        raise ValueError("Supply a same-day IST session window.")
    strategies = config["strategies"]
    if not isinstance(strategies, list) or len(strategies) > 12:
        raise ValueError("Configure up to 12 personal strategies per watch.")
    for strategy in strategies:
        validate_strategy(strategy)
    if len({version(item) for item in strategies}) != len(strategies):
        raise ValueError("Remove duplicate personal strategies.")
    library = config["library"]
    if (not isinstance(library, list) or len(library) > 12 or
            any(not isinstance(item, str) or get_strategy(item) is None for item in library)):
        raise ValueError("Select up to 12 existing strategy library IDs.")
    option = config.get("option")
    if option is not None and (
        not isinstance(option, dict) or set(option) != {"underlying", "symbol", "expiry"} or
        type(option["expiry"]) is not int or not 0 < option["expiry"] < 4_102_444_800 or
        any(not isinstance(option[key], str) or not _SYMBOL.fullmatch(option[key])
            for key in ("underlying", "symbol")) or not option["symbol"].endswith(("CE", "PE"))
    ):
        raise ValueError("Use exact option and underlying symbols and an FYERS expiry epoch.")
    watchlist = config["watchlist"]
    if (not isinstance(watchlist, dict) or any(not _SYMBOL.fullmatch(symbol) or
        role not in ("underlying", "futures", "option", "sector", "reference") for symbol, role in watchlist.items())
            or len(watch_symbols(config)) > MAX_SYMBOLS):
        raise ValueError("Use exact FYERS symbols and configured relationship labels within the watch limit.")
    return config


def watch_symbols(config):
    option = config.get("option") or {}
    return ({config["symbol"], config.get("basis_symbol"), option.get("underlying"), option.get("symbol")}
            | set(config.get("watchlist", {}))) - {None}


def session_at(config, now):
    local = now.astimezone(IST)
    if config.get("continuous"):
        return {"status": "configured continuous", "eligible": True, "source": "local configuration", "closed": None}
    if config.get("calendar"):
        calendar = load_calendar(config["calendar"])
        if calendar.exchange.upper() != config["symbol"].split(":")[0]:
            raise ValueError("Calendar exchange does not match the watch.")
        info = calendar.inspect(now)
        active = next((item for item in calendar.sessions if item.opens <= now < item.closes), None)
        grace = next((item for item in reversed(calendar.sessions)
                      if 0 <= (now-item.closes).total_seconds() <= max(90, config["poll_seconds"]*2)), None)
        scheduled = active or grace
        return {**info, "eligible": active is not None, "closing_grace": grace is not None,
                "opened": int(scheduled.opens.timestamp()) if scheduled else None,
                "closed": int(scheduled.closes.timestamp()) if scheduled else None}
    opens, closes = map(time.fromisoformat, config["session"])
    opening = local.replace(hour=opens.hour, minute=opens.minute, second=opens.second, microsecond=0)
    close_epoch = int(local.replace(hour=closes.hour, minute=closes.minute, second=closes.second, microsecond=0).timestamp())
    eligible = local.weekday() < 5 and opens <= local.time() < closes
    grace = local.weekday() < 5 and 0 <= now.timestamp()-close_epoch <= max(90, config["poll_seconds"]*2)
    return {"status": "configured window open" if eligible else "outside configured window",
            "eligible": eligible, "closing_grace": grace, "opened": int(opening.timestamp()),
            "closed": close_epoch,
            "source": "configured IST hours; holiday coverage unavailable"}


def _quote_book(api, config, observed):
    symbols = watch_symbols(config)
    quote = _request(api.quotes, {"symbols": ",".join(sorted(symbols))})
    result = {}
    for row in quote.get("d", []):
        if row.get("n") not in symbols or row.get("s") != "ok":
            continue
        item = row.get("v") or {}
        price, stamp = _number(item.get("lp")), _number(item.get("tt"))
        if stamp is not None and (not stamp.is_integer() or not 0 < stamp < 4_102_444_800):
            stamp = None
        bid, ask = _number(item.get("bid")), _number(item.get("ask"))
        spread = ask - bid if bid is not None and ask is not None and 0 < bid <= ask else None
        result[row["n"]] = {
            "price": price if price is not None and price > 0 else None, "provider_time": stamp,
            "recent_timestamp": stamp is not None and 0 <= observed - stamp <= config["poll_seconds"] * 3,
            "bid": bid, "ask": ask, "spread": spread,
            "spread_pct": 200 * spread / (bid + ask) if spread is not None else None,
            "volume": _number(item.get("volume")),
        }
    return result


def _depth(api, symbol):
    response = _request(api.depth, {"symbol": symbol, "ohlcv_flag": "1"})
    item = response.get("d", {}).get(symbol) or {}
    def levels(key):
        return [[_number(row["price"]), _number(row["volume"])] for row in item.get(key, [])
                if (_number(row.get("price")) or 0) > 0 and (_number(row.get("volume")) or 0) > 0]
    bids, asks = levels("bids"), levels("ask")
    return depth_snapshot(bids, asks, top=5) if bids and asks else None


def _chain(api, option):
    response = _request(api.optionchain, {"symbol": option["underlying"], "timestamp": str(option["expiry"]),
                                         "strikecount": 10, "greeks": "1"})
    rows = (response.get("data") or {}).get("optionsChain") or []
    contracts = [{"symbol": row.get("symbol"), "strike": _number(row.get("strike_price")),
                  "type": row["option_type"], "premium": _number(row.get("ltp")), **_option_values(row)}
                 for row in rows if row.get("option_type") in {"CE", "PE"}]
    selected = next((row for row in contracts if row["symbol"] == option["symbol"]), None)
    positioning = {kind: [row["oi"] for row in contracts if row["type"] == kind] for kind in ("CE", "PE")}
    sums = {kind: sum(values) if values and all(value is not None for value in values) else None
            for kind, values in positioning.items()}
    ratio = sums["PE"]/sums["CE"] if sums["PE"] is not None and sums["CE"] else None
    return {"contracts": contracts, "selected": selected, "expiry": option["expiry"],
            "sampled_open_interest": sums, "sampled_put_call_oi_ratio": ratio,
            "freshness": "retrieval time only; provider observation time unverified"}


def _apply_auxiliary(api, config, stamp, now):
    report, facts, errors = {}, {}, []
    for kind, fetch in (
        ("quotes", lambda: _quote_book(api, config, stamp if now is not None else int(clock.time()))),
        ("depth", lambda: _depth(api, config["symbol"])) if config.get("depth") else ("depth", None),
        ("option_chain", lambda: _chain(api, config["option"])) if config.get("option") else ("option_chain", None),
    ):
        if fetch is None:
            continue
        try:
            report[kind] = fetch()
        except (AlertUnavailable, KeyError, ValueError, TypeError, AttributeError):
            errors.append(kind)
    quotes = report.get("quotes", {})
    spot, future = quotes.get(config["symbol"]), quotes.get(config.get("basis_symbol"))
    if spot and spot["recent_timestamp"]:
        facts.update({key: spot[key] for key in ("price", "spread", "spread_pct")})
        if (future and future["recent_timestamp"] and future["price"] is not None and spot["price"] is not None
                and abs(spot["provider_time"] - future["provider_time"]) <= config["poll_seconds"]):
            facts["basis"] = future["price"] - spot["price"]
    report.update(unavailable=errors, retrieved=stamp, source="FYERS market-data snapshots",
                  basis=facts.get("basis"), basis_definition="configured basis symbol minus watch symbol")
    return report, facts


def information(config, observed, prior, *, fetch_references):
    result = {}
    if filename := config.get("information_file"):
        try:
            path = user_file(filename)
            with path.open(encoding="utf-8") as stream:
                payload = json.loads(stream.read(96_001))
            if not isinstance(payload, list) or len(payload) > 100:
                raise ValueError("Use up to 100 sourced information rows.")
            relevant = []
            for row in payload:
                if not isinstance(row, dict) or row.get("kind") not in ("news", "economic event"):
                    continue
                known, event = row.get("known_at"), row.get("event_at")
                if (type(known) is not int or type(event) is not int or not 0 < known <= observed
                        or not observed-7*86400 <= event <= observed+7*86400
                        or row["kind"] == "news" and event > observed):
                    continue
                if any(not isinstance(row.get(key), str) or not row[key].isprintable()
                       or not 0 < len(row[key]) <= 240 for key in ("title", "source")):
                    continue
                relevant.append({key: row[key] for key in ("kind", "title", "source", "known_at", "event_at")})
            result["events"] = sorted(relevant, key=lambda row: abs(row["event_at"] - observed))[:10]
            result["events_provenance"] = "Locally supplied source labels; publication and relevance require verification."
        except (OSError, ValueError, TypeError):
            result["events_status"] = "Local information file unavailable."
    if instruments := config.get("reference_instruments"):
        reference_key = version(instruments)
        previous = (prior or {}).get("information", {})
        if previous.get("reference_key") == reference_key:
            result.update({key: value for key, value in previous.items() if key.startswith("reference_")})
        if fetch_references and observed - result.get("reference_checked", 0) >= 900:
            result.update(reference_checked=observed, reference_key=reference_key)
            try:
                result["reference_data"] = reference_snapshot(instruments)
                result["reference_status"] = "Retrieved separately from chart and strategy inputs."
            except (ValueError, OSError, TypeError):
                result["reference_data"] = None
                result["reference_status"] = "Reference data unavailable."
    if feeds := config.get("news_feeds"):
        news_key = version(feeds)
        previous = (prior or {}).get("information", {})
        if previous.get("news_key") == news_key:
            result.update({key: value for key, value in previous.items() if key.startswith("news_")})
        if fetch_references and observed - result.get("news_checked", 0) >= 900:
            result.update(news_key=news_key, news_checked=observed, news_items=[], news_unavailable=0)
            seen = set()
            for url in feeds:
                feed = rss_feeds.run({"mode": "read", "url": url})
                if feed.get("status") != "ok":
                    result["news_unavailable"] += 1
                    continue
                origin = urlsplit(feed["feed_url"]).hostname
                for item in feed["posts"]:
                    try:
                        when = _published(item["published"])
                    except (ValueError, TypeError, OverflowError):
                        continue
                    stamp = int(when.timestamp()) if when.tzinfo is not None else None
                    identity = item.get("url") or item["title"]
                    if stamp is None or not observed-7*86400 <= stamp <= observed or identity in seen:
                        continue
                    seen.add(identity)
                    result["news_items"].append({"title": item["title"], "source": origin, "event_at": stamp})
            result["news_items"].sort(key=lambda item: item["event_at"], reverse=True)
            result["news_items"] = result["news_items"][:10]
    return result


def _published(raw):
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return parsedate_to_datetime(raw)


def legacy_personal(symbol, timeframe):
    try:
        if timeframe != "1m" or not LEGACY_DB.is_file():
            return None
        return next((row for row in legacy_recent(10) if row.get("underlying") == symbol), None)
    except (OSError, ValueError, KeyError, sqlite3.Error):
        return None


def _library(ids, views, symbol):
    signals = []
    for sid in ids:
        entry = get_strategy(sid)
        frame = next((key for key in views if key in entry["market_compatibility"]["timeframes"]), None)
        if frame is None:
            signals.append({"strategy_id": sid, "status": "compatible timeframe unavailable"})
            continue
        observation = views[frame]
        if not observation["usable"]:
            signals.append({"strategy_id": sid, "status": "current completed bars unavailable"})
            continue
        result = evaluate_strategy(sid, {"bars": [row[:6] for row in observation["rows"]]}, context={
            "instrument": symbol, "market": symbol.split(":")[0], "timeframe": frame,
            "data_source": "FYERS completed bars", "data_freshness": observation["freshness"],
        })
        signals.append(result)
    return signals


def _alert(db, watch, dataset, previous, now, *, developing=True, closed=True):
    context = f"{dataset['symbol']} {dataset['timeframe']}"
    prior = {row["version"]: row["state"] for row in (previous or {}).get("strategies", [])}
    alerts = _intrabar_alerts(dataset, previous) if developing else []
    quality = dataset["quality"]
    if closed and quality in {"stale", "disconnected", "unavailable"} and (previous or {}).get("quality") != quality:
        alerts.append((100, quality, str(dataset["candle"]), f"{context} · {quality} market data"))
    elif closed and quality == "recent completed bars":
        ranks = {"strategy confirmed": 90, "risk rejected": 85, "invalidated": 80, "missed setup": 75,
                 "confirmation pending": 65, "developing setup": 60, "potential setup": 50}
        for signal in dataset["strategies"]:
            state = signal["state"]
            if state in ranks and prior.get(signal["version"]) != state:
                alerts.append((ranks[state], f"{signal['version']}/{state}", str(dataset["candle"]),
                               f"{context} · {signal['name']} · {state}"))
            if not signal["eligible_regime"] and dataset.get("chart", {}).get("regime", {}).get("transition"):
                alerts.append((55, "unsuitable regime", str(dataset["candle"]),
                               f"{context} · {signal['name']} · outside configured regimes"))
        old_quote = (previous or {}).get("auxiliary", {}).get("quotes", {}).get(dataset["symbol"], {})
        new_quote = dataset["auxiliary"].get("quotes", {}).get(dataset["symbol"], {})
        facts = dataset["chart"]["facts"]
        if old_quote.get("recent_timestamp") and new_quote.get("recent_timestamp"):
            before, after = old_quote.get("price"), new_quote.get("price")
            if before is not None and after is not None:
                for level in ("support", "resistance"):
                    boundary = facts[level]
                    if (before < boundary <= after or before > boundary >= after):
                        alerts.append((52, "quote crossed " + level, str(new_quote["provider_time"]),
                                       f"{context} · quote crossed {level} {boundary:g} · awaiting closed-bar evidence"))
        if dataset["candle"] != (previous or {}).get("candle"):
            relative, oi_change = facts["relative_volume"], facts["oi_change"]
            if relative is not None and relative >= 2:
                alerts.append((45, "volume expansion", str(dataset["candle"]),
                               f"{context} · closed-bar volume {relative:.1f}× the preceding average"))
            if oi_change is not None and abs(oi_change) >= .1 * max(1, facts["oi"] - oi_change):
                alerts.append((45, "material open interest change", str(dataset["candle"]),
                               f"{context} · closed-bar open interest changed by {oi_change:g}"))
        for event in dataset["chart"]["events"]:
            if ("failed" in event or "rejection" in event) and event not in (previous or {}).get("chart", {}).get("events", []):
                alerts.append((70, event, str(dataset["candle"]), f"{context} · {event}"))
        regime = dataset["chart"]["regime"]
        if regime["volatility"] == "high" and (previous or {}).get("chart", {}).get("regime", {}).get("volatility") != "high":
            alerts.append((55, "high volatility", str(dataset["candle"]), f"{context} · unusually high volatility"))
    if not alerts:
        return None
    _, kind, event, message = max(alerts)
    prior_alert = db.execute("SELECT MAX(observed) FROM trading_alert_log WHERE watch=? AND kind=?",
                             (watch, kind)).fetchone()[0]
    if prior_alert is not None and now - prior_alert < 180:
        return None
    row = db.execute("INSERT OR IGNORE INTO trading_alert_log VALUES(?,?,?,?,?)", (watch, kind, event, now, message))
    return {"kind": kind, "message": message} if row.rowcount else None


def _intrabar_alerts(report, previous):
    primary = report["symbol"]
    label = f"{primary} {report['timeframe']}"
    update = report.get("intrabar", {})
    old = (previous or {}).get("intrabar", {})
    signals = {row["version"]: row for row in old.get("anticipation", [])}
    candle = update.get("candles", {}).get(primary, {}).get(report["timeframe"], {})
    event = str(candle.get("ends") or report["candle"])
    alerts = []
    if not candle and old.get("candles", {}).get(primary, {}).get(report["timeframe"]):
        alerts.append((95, "intrabar stale", event, f"{label} · developing observations unavailable"))
    ranks = {"provisional invalidation": 78, "provisional risk exceeded": 75,
             "approaching confirmation": 68, "developing conditions": 56}
    for row in update.get("anticipation", []):
        state = row["state"]
        prior = signals.get(row["version"], {})
        if state in ranks and prior.get("state") != state:
            detail = ""
            if levels := row["confirmation_levels"]:
                level = levels[0]
                detail = f" · closing rule {level['op']} {level['level']:g}"
            alerts.append((ranks[state], f"{row['version']}/{state}", event,
                           f"{label} · {state}{detail} · candle confirmation pending"))
        for kind, estimate_now in row.get("probabilities", {}).items():
            prior_estimate = prior.get("probabilities", {}).get(kind, {})
            before = prior_estimate.get("probability")
            after = estimate_now["probability"]
            old_condition, new_condition = prior_estimate.get("conditional_on", {}), estimate_now["conditional_on"]
            comparable = (old_condition.get("level") == new_condition["level"] and
                          old_condition.get("direction") == new_condition["direction"])
            if comparable and before is not None and after is not None and abs(after-before) >= .15:
                alerts.append((55, f"{row['version']}/probability changed", event,
                               f"{label} · matched-cohort probability changed by {abs(after-before):.0%}"))
    return alerts


def _develop(config, report, db, feed, observed):
    intrabar_on = config.get("intrabar") or config.get("streaming")
    if not intrabar_on or not report["session"]["eligible"] or feed is None:
        return
    closed_at = report["session"].get("closed")
    if closed_at is not None and observed >= closed_at:
        return
    status, collection = feed.snapshot(observed, quote_max_age=max(30, config["poll_seconds"]*2))
    chart = report["chart"]
    symbol, frame = report["symbol"], report["timeframe"]
    anchor = report["session"].get("opened") or 0
    candles, anticipation = {}, []
    for observed_symbol, (source, points) in collection.items():
        views = {}
        for timeframe in config["timeframes"]:
            average = report.get("volume_baselines", {}).get(timeframe) if observed_symbol == symbol else None
            sample = intrabar.develop(points, timeframe, observed, anchor=anchor, source=source, average_volume=average,
                                      atr=chart.get("facts", {}).get("atr") if observed_symbol == symbol and timeframe == frame else None)
            if sample is not None:
                views[timeframe] = sample
        if views:
            candles[observed_symbol] = views
    primary = candles.get(symbol, {}).get(frame)
    if (primary and report["quality"] == "recent completed bars" and report["candle"] == primary["start"]
            and (closed_at is None or primary["ends"] <= closed_at)):
        points = collection[symbol][1]
        for strategy in config["strategies"]:
            preview = {**chart, "facts": {**chart["facts"], **report.get("next_bar_levels", {})}}
            setup = intrabar.anticipate(strategy, primary, preview, points, timeframe=frame)
            events = intrabar.forecast_events(strategy, setup, primary)
            setup["probabilities"] = evidence.intrabar_forecasts(db, report, setup, primary, events, observed)
            anticipation.append(setup)
    roles = dict(config.get("watchlist", {}))
    if config.get("basis_symbol"):
        roles.setdefault(config["basis_symbol"], "futures")
    if config.get("option"):
        roles.setdefault(config["option"]["symbol"], "option")
        if config["option"]["underlying"] != symbol:
            roles.setdefault(config["option"]["underlying"], "underlying")
    report["intrabar"] = {"status": status, "checked_at": observed, "candles": candles, "anticipation": anticipation,
                         "cross_market": intrabar.cross_market({**config, "watchlist": roles}, candles, collection),
                         "unknown": "Intrabar trade completeness, aggressor and hidden order flow."}


def refresh_intrabar(config, feed, *, db_path=evidence.DB, now=None):
    """Refresh stream-derived evidence between slower REST/closed-candle polls."""
    if not config["enabled"] or not (config.get("intrabar") or config.get("streaming")):
        return None, None
    observed = int(clock.time()) if now is None else now
    with closing(evidence.connect(db_path)) as db, db:
        report = evidence.latest(db, watch_id(config))
        if not report or not report["session"]["eligible"]:
            return None, None
        previous = report.pop("intrabar", {})
        _develop(config, report, db, feed, observed)
        if "intrabar" not in report:
            return None, None
        state = report["intrabar"]
        alert = _alert(db, report["watch"], report, {"intrabar": previous}, observed, closed=False)
        if alert:
            from core.monitor_delivery import stage
            stage(db, config, alert, report)
            report["alerts"] = evidence.alerts(db, report["watch"])
        current_ids = [(row["version"], row["state"], tuple(row["probabilities"])) for row in state["anticipation"]]
        old_ids = [(row["version"], row["state"], tuple(row["probabilities"])) for row in previous.get("anticipation", [])]
        if (alert or current_ids != old_ids or state["status"] != previous.get("status") or
                bool(state["candles"]) != bool(previous.get("candles")) or observed-previous.get("checked_at", 0) >= 9):
            db.execute("UPDATE trading_assessments SET payload=? WHERE watch=?",
                       (json.dumps(report, allow_nan=False), report["watch"]))
        return report, alert


def watch_id(config):
    return version([config["symbol"], config["timeframes"][0], "FYERS-v1",
                    config.get("option"), config.get("basis_symbol"), config.get("open_interest", False),
                    config.get("calendar"), config["session"], config.get("continuous", False)])


def poll(config, *, now=None, client=None, db_path=evidence.DB, feed=None):
    """Fetch only when enabled and inside the configured schedule; return one alert at most."""
    if not config["enabled"]:
        return None, None
    at = now or datetime.now(IST)
    stamp = int(at.timestamp())
    symbol, frames = config["symbol"], config["timeframes"]
    primary = frames[0]
    watch = watch_id(config)
    session = session_at(config, at)
    with closing(evidence.connect(db_path)) as db, db:
        previous = evidence.latest(db, watch)
        context = information(config, stamp, previous, fetch_references=session["eligible"])
        if now is None:
            at = datetime.now(IST)
            stamp = int(at.timestamp())
            session = session_at(config, at)
        views, quote_facts, auxiliary, updates = {}, {}, {}, []
        active = session["eligible"]
        final_collection = session.get("closing_grace", False)
        try:
            api = (client or FyersMarketData()) if active or final_collection else None
        except AlertUnavailable:
            api = None
        for frame in frames:
            duration = TIMEFRAMES[frame]
            recent, received, connected, responded = [], stamp, False, False
            if api is not None:
                cutoff = min(stamp-3, session["closed"]) if final_collection else stamp-3
                prior_frame = (previous or {}).get("timeframes", {}).get(frame, {})
                expected = ((cutoff - session.get("opened", 0)) // duration * duration + session.get("opened", 0))
                if prior_frame.get("freshness") == "recent completed bars" and prior_frame.get("candle") == expected:
                    recent = evidence.cached_bars(db, symbol, frame, cutoff=cutoff-duration)
                    connected = bool(recent)
                try:
                    if not connected:
                        cached = evidence.cached_bars(db, symbol, frame, limit=160, cutoff=cutoff-duration)
                        lookback = (3 if frame == "1m" else 7) * 86400 if len(cached) < 100 else 5 * duration
                        raw = _request(api.history, {"symbol": symbol, "resolution": frame[:-1], "date_format": "0",
                                                     "range_from": str(max(1, cutoff-lookback)),
                                                     "range_to": str(cutoff-duration), "cont_flag": "0",
                                                     **({"oi_flag": "1"} if config.get("open_interest") else {})})
                        responded = True
                        received = stamp if now is not None else int(clock.time())
                        recent = completed(raw.get("candles", []), frame, cutoff)
                        updates.append((frame, recent[-160:], received))
                        connected = True
                except (AlertUnavailable, ValueError, TypeError, KeyError):
                    pass
            cached_rows = evidence.cached_bars(db, symbol, frame, cutoff=stamp-duration)
            merged = {row[0]: row for row in cached_rows}
            merged.update({row[0]: row for row in recent[-160:]})
            rows = [merged[when] for when in sorted(merged)[-160:]]
            final = rows[-1][0] + duration if rows else None
            age = received - final if final is not None else None
            expected = (stamp - 3 - session.get("opened", 0)) // duration * duration + session.get("opened", 0) if active else None
            usable = connected and len(rows) >= 2 and bool(recent) and final == recent[-1][0] + duration and final == expected
            freshness = ("recent completed bars" if usable else "scheduled closed" if not active else
                         "stale" if connected or responded else "disconnected")
            prior_frame = (previous or {}).get("timeframes", {}).get(frame, {})
            prior_regime = prior_frame.get("regime") if prior_frame.get("candle") != final else None
            views[frame] = {"rows": rows, "candle": final, "age_seconds": age, "freshness": freshness,
                            "usable": usable, **(chart(rows, prior_regime) if len(rows) >= 2 else {})}
        if api is not None and active:
            auxiliary, quote_facts = _apply_auxiliary(api, config, stamp, now)
        observed = stamp if now is not None else int(clock.time())
        if feed is not None:
            feed.quotes(auxiliary.get("quotes", {}), observed)
        for frame, rows, received in updates:
            evidence.save_bars(db, symbol, frame, rows, received)
        if active and session.get("closed") is not None and observed >= session["closed"]:
            active = False
            session.update(eligible=False, status="outside configured window")
            for item in views.values():
                item.update(usable=False, freshness="scheduled closed")
        if active:
            for frame, item in views.items():
                duration = TIMEFRAMES[frame]
                anchor = session.get("opened", 0)
                expected = (observed - 3 - anchor) // duration * duration + anchor
                item["age_seconds"] = observed - item["candle"] if item["candle"] is not None else None
                first_session_bar = item["candle"] == anchor + duration
                latest_gap = (len(item["rows"]) >= 2 and item["rows"][-1][0] - item["rows"][-2][0] != duration)
                if item["usable"] and (item["candle"] != expected or latest_gap and not first_session_bar):
                    item.update(usable=False, freshness="stale")
        view = views[primary]
        if final_collection and any(frame == primary for frame, _, _ in updates):
            if view["candle"] and view["candle"] == session["closed"]:
                evidence.resolve_predictions(db, watch, view["rows"], {}, view["candle"], observed, closing_only=True)
        candle, usable, age = view["candle"], view["usable"], view["age_seconds"]
        old_signals = {row["version"]: row for row in (previous or {}).get("last_usable_strategies", [])}
        report = {"symbol": symbol, "timeframe": primary, "watch": watch, "observed": observed, "candle": candle,
                  "quality": view["freshness"], "bar_age_seconds": age, "session": session,
                  "source": "FYERS History · completed bars" if usable else "SQLite cache where available",
                  "timeframes": {frame: {key: info.get(key) for key in
                                        ("candle", "freshness", "age_seconds", "regime", "events")} for frame, info in views.items()},
                  "chart": {k: v for k, v in view.items() if k != "rows"}, "auxiliary": auxiliary,
                  "strategies": [], "scenarios": [], "library": _library(config["library"], views, symbol),
                  "legacy_strategy_observation": legacy_personal(symbol, primary),
                  "evidence_classes": {"observed": "provider timestamps, completed bars and sampled prices",
                                       "derived": "chart indicators, pattern proxies, risks and co-movement",
                                       "statistical": "chronologically resolved event estimates",
                                       "hypothetical": "conditional strategy scenarios",
                                       "unknown": "sample completeness, hidden order flow and unverified market context"},
                  "next_observation": "Review the next completed bar, its range boundary and verified volume."}
        trends = [item["regime"]["trend"] for item in views.values() if item["usable"] and item.get("regime")]
        report["trend_alignment"] = ("aligned" if len(trends) > 1 and len(set(trends)) == 1 else
                                     "mixed" if len(trends) > 1 else "unavailable")
        if "facts" in view:
            facts = {**view["facts"], **quote_facts}
            signals = {version(strategy): personal(strategy, facts, view["regime"], candle, usable=usable,
                       prior=old_signals.get(version(strategy)), timeframe=primary) for strategy in config["strategies"]}
            changed_bar = usable and candle != (previous or {}).get("last_usable_candle")
            report["last_usable_candle"] = candle if usable else (previous or {}).get("last_usable_candle")
            report["last_usable_strategies"] = list(old_signals.values())
            if usable and not changed_bar:
                signals = {key: old_signals.get(key, signal) if old_signals.get(key, {}).get("candle") == candle
                           else signal for key, signal in signals.items()}
            conclusions = evidence.resolve_predictions(db, watch, view["rows"], signals, candle, observed) if changed_bar else {}
            regime = view["regime"]
            regime_key = f"{regime['trend']}/{regime['volatility']}"
            if "breakout" in view["events"] or "breakdown" in view["events"]:
                report["false_breakout_probability"] = evidence.false_breakout(
                    db, watch, symbol, primary, regime_key, view, candle, observed, age, issue_new=changed_bar)
            for strategy in config["strategies"]:
                signal = signals[version(strategy)]
                if signal["version"] in conclusions:
                    signal.update(state="outcome recorded", outcome=conclusions[signal["version"]])
                signal["probabilities"] = {kind: evidence.estimate(
                    db, watch, signal["version"], regime_key, kind, observed,
                    strategy.get("outcome_bars", 10) if kind == "target" else 1, primary, age)
                    for kind in ("formation", "target")}
                if changed_bar:
                    evidence.issue(db, watch, symbol, primary, regime_key,
                                   strategy, signal, candle, observed, signal["probabilities"])
                report["strategies"].append(signal)
            if usable:
                report["last_usable_strategies"] = [{key: value for key, value in row.items() if key != "probabilities"}
                                                    for row in report["strategies"]]
            report["scenarios"] = scenarios(view, bool(config["strategies"]))
        if feed is not None:
            report["volume_baselines"] = {
                frame: sum(row[5] for row in item["rows"][-20:])/min(20, len(item["rows"]))
                for frame, item in views.items() if item["usable"] and item["rows"]
            }
            report["next_bar_levels"] = ({"support": min(row[3] for row in view["rows"][-20:]),
                                         "resistance": max(row[2] for row in view["rows"][-20:])}
                                         if view["usable"] else {})
            _develop(config, report, db, feed, observed)
        alert = _alert(db, watch, report, previous, observed)
        if alert:
            from core.monitor_delivery import stage
            stage(db, config, alert, report)
        report["information"] = context
        report["alerts"] = evidence.alerts(db, watch)
        report["history"] = evidence.history(db, watch)
        report["corrections"] = evidence.correction_history(db, watch)
        db.execute("INSERT OR REPLACE INTO trading_assessments VALUES(?,?,?)",
                   (watch, observed, json.dumps(report, allow_nan=False)))
    return report, alert


def delivery_allowed(preferences, now, *, quiet_hours, proactive):
    return (proactive and not quiet_hours and preferences.get("enhancement_enabled", True)
            and preferences.get("ambient_awareness", True)
            and not preferences.get("focus_mode") and preferences.get("user_availability") != "focus"
            and not preferences.get("silence_requested") and preferences.get("silence_until_epoch", 0) <= now)


def announcement(alert, language):
    state = alert["kind"].rsplit("/", 1)[-1]
    phrases = {
        "hindi": {
            "approaching confirmation": "सर, भाव पुष्टि स्तर के करीब है। बंद कैंडल का इंतज़ार है।",
            "provisional risk exceeded": "सर, मौजूदा भाव पर जोखिम तय सीमा से ऊपर है।",
            "provisional invalidation": "सर, बनती कैंडल में सेटअप की अमान्यता का संकेत है।",
            "intrabar stale": "सर, बनती कैंडल का ताज़ा डेटा उपलब्ध नहीं है।",
            "strategy confirmed": "सर, हाल के बाज़ार आँकड़े आपकी रणनीति की ज़रूरी शर्तों से मेल खाते हैं।",
            "confirmation pending": "सर, रणनीति की पुष्टि के लिए अभी और जानकारी चाहिए।",
            "invalidated": "सर, दर्ज नियमों के अनुसार सेटअप अमान्य हो गया है।",
            "developing setup": "सर, एक संभावित सेटअप बन रहा है। कुछ शर्तें अभी बाकी हैं।",
        },
        "hinglish": {
            "approaching confirmation": "Sir, price confirmation level ke paas hai. Candle close abhi pending hai.",
            "provisional risk exceeded": "Sir, current price par risk configured limit se upar hai.",
            "provisional invalidation": "Sir, developing candle mein setup invalidate hone ka signal hai.",
            "intrabar stale": "Sir, developing candle ka fresh data available nahi hai.",
            "strategy confirmed": "Sir, latest market observations aapki strategy ki mandatory conditions se match karti hain.",
            "confirmation pending": "Sir, setup ki confirmation abhi pending hai.",
            "invalidated": "Sir, registered rules ke hisaab se setup invalidate ho gaya hai.",
            "developing setup": "Sir, ek setup develop ho raha hai. Kuch conditions abhi pending hain.",
        },
    }
    fallback = {
        "hindi": "सर, ट्रेडिंग की नई जानकारी डैशबोर्ड पर है।",
        "hinglish": "Sir, trading dashboard par naya update hai.",
    }
    return phrases.get(language, {}).get(state) or fallback.get(language) or f"Sir, {alert['message']}."
