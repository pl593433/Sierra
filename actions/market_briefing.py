"""FYERS market snapshots and sourced news for one index or stock."""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from actions.web_search import _ddg_news, _run_bounded
from core.trading_alerts import (
    AlertUnavailable, FyersMarketData, IST, _number, _request,
)
from core.trading_storage import BRIEFINGS_DIR, NEWS_SECTION, save_briefing_sections

NIFTY = "NSE:NIFTY50-INDEX"


def _symbol(value):
    symbol = (value or "").strip().upper()
    if symbol in {"", "NIFTY", "NIFTY 50", "NIFTY50"}:
        return NIFTY
    if re.fullmatch(r"[A-Z0-9&._-]+", symbol):
        return f"NSE:{symbol}-EQ"
    if re.fullmatch(r"(?:NSE|BSE):[A-Z0-9&._-]+", symbol):
        return symbol
    raise ValueError("Please give the exact FYERS symbol, such as NSE:RELIANCE-EQ.")


def _value(number, signed=False):
    return "unavailable" if number is None else f"{number:{'+' if signed else ''},.2f}"


def _market_data(symbol, now):
    try:
        api = FyersMarketData()
    except AlertUnavailable as exc:
        return [f"FYERS: {exc}"]
    lines = []
    epoch = int(now.timestamp())
    try:
        payload = _request(api.quotes, {"symbols": symbol})
        quote = next((item.get("v") for item in payload.get("d", [])
                      if item.get("n") == symbol and item.get("s") == "ok"), None)
        if not quote or (_number(quote.get("lp")) or 0) <= 0:
            raise AlertUnavailable(f"No usable quote for {symbol}.")
        price = _number(quote.get("lp"))
        change, percent = (_number(quote.get(key)) for key in ("ch", "chp"))
        change_pct = f"{_value(percent, signed=True)}%" if percent is not None else "unavailable"
        lines += [
            f"Last quoted value: {_value(price)}",
            f"Change vs previous close: {_value(change, signed=True)} ({change_pct})",
            f"Session high: {_value(_number(quote.get('high_price')))} | "
            f"Low: {_value(_number(quote.get('low_price')))}",
        ]
        if symbol.endswith("-EQ"):
            volume = _number(quote.get("volume"))
            bid, ask = (_number(quote.get(key)) for key in ("bid", "ask"))
            spread = ask - bid if bid is not None and ask is not None and 0 < bid <= ask else None
            lines += [f"Volume: {_value(volume)} | Bid–ask spread: {_value(spread)}"]
    except AlertUnavailable as exc:
        lines.append(f"Quote unavailable: {exc}")

    completed_through = epoch // 60 * 60 - 60
    try:
        result = _request(api.history, {
            "symbol": symbol, "resolution": "1", "date_format": "0",
            "range_from": str(int((now - timedelta(days=7)).timestamp())),
            "range_to": str(completed_through), "cont_flag": "0",
        })
        closes = {}
        for row in result.get("candles", []):
            if not isinstance(row, list) or len(row) < 6:
                continue
            start, close = _number(row[0]), _number(row[4])
            if start is not None and 0 < start <= completed_through and close is not None and close > 0:
                closes[int(start)] = close
        if closes:
            lines.append("Recent completed 1-minute closes (IST):")
            for start in sorted(closes)[-5:]:
                stamp = datetime.fromtimestamp(start + 60, IST).strftime("%d %b %H:%M")
                lines.append(f"- {stamp} · {_value(closes[start])}")
        else:
            lines.append("No completed 1-minute candles in the past seven days.")
    except AlertUnavailable as exc:
        lines.append(f"Candles unavailable: {exc}")
    return lines


def _news(topic):
    results = _run_bounded(
        lambda: _ddg_news(topic, max_results=5), timeout=6, label="Market briefing news"
    )
    lines = []
    seen = set()
    for item in results or []:
        url = item.get("url") or ""
        title = " ".join((item.get("title") or "").split())
        parsed = urlsplit(url)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname or not title or url in seen:
            continue
        seen.add(url)
        source = " ".join((item.get("source") or parsed.hostname).split())
        date = " ".join(str(item.get("date") or "").split())
        snippet = " ".join((item.get("snippet") or "").split())[:220]
        lines.append(f"- {title} · {source}" + (f" · {date}" if date else "") +
                     (f"\n  {snippet}" if snippet else "") + f"\n  {url}")
    return lines or ["No linked news results available."]


def market_briefing(parameters, player=None):
    try:
        symbol = _symbol(parameters.get("symbol"))
    except ValueError as exc:
        return str(exc)
    now = datetime.now(IST)
    name = "Nifty 50" if symbol == NIFTY else symbol.split(":", 1)[1].removesuffix("-EQ")
    with ThreadPoolExecutor(max_workers=2) as work:
        market = work.submit(_market_data, symbol, now)
        news = work.submit(_news, f"{name} India market news")
        header = [f"{name} ({symbol})", f"Requested {now:%d %b %Y %H:%M:%S} IST | Market data: FYERS"]
        price_lines = market.result()
        news_lines = [NEWS_SECTION, *news.result()]
    prices = "\n".join([*header, *price_lines])
    report = "\n".join([prices, "", *news_lines])
    filename = f"briefing-{now:%Y%m%d-%H%M%S-%f}.md"
    try:
        BRIEFINGS_DIR.mkdir(parents=True, exist_ok=True)
        (BRIEFINGS_DIR / filename).write_text(report + "\n", encoding="utf-8")
        save_briefing_sections(filename, prices, "\n".join([*header, "", *news_lines]))
    except OSError:
        report += "\n\nCould not save the briefing locally."
    if player:
        player.show_content("Market Briefing", report)
    return report


TOOL = {
    "name": "market_briefing",
    "description": (
        "Get a FYERS quote, recent completed one-minute candles and linked news for Nifty 50 "
        "or one stock. Default to Nifty 50 when the user asks for a general market update. "
        "Use the exact ticker for a named stock. Explain possible news impact only as an inference."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "symbol": {"type": "STRING", "description": "FYERS symbol such as NSE:SBIN-EQ or NSE:NIFTY50-INDEX."},
        },
    },
    "handler": market_briefing,
}
