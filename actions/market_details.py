"""On-demand FYERS option-chain and order-book snapshots."""

from datetime import datetime

from actions.market_briefing import _symbol
from core.trading_alerts import AlertUnavailable, FyersMarketData, IST, _number, _request
from core.trading_storage import DEPTH_DIR, OPTIONS_DIR


def _format(value, decimals=2):
    number = _number(value)
    return "unavailable" if number is None else f"{number:,.{decimals}f}"


def _option_chain(api, symbol, expiry, strike):
    if expiry and not expiry.isdigit():
        raise ValueError("An explicit expiry must be the FYERS expiry epoch.")
    if strike is not None and (_number(strike) or 0) <= 0:
        raise ValueError("Specify a positive strike price.")
    response = _request(api.optionchain, {
        "symbol": symbol, "timestamp": expiry, "strikecount": 50 if strike is not None else 10, "greeks": "1",
    })
    chain = response.get("data") or {}
    rows = chain.get("optionsChain") or []
    options = [row for row in rows if row.get("option_type") in {"CE", "PE"}
               and (_number(row.get("strike_price")) or 0) > 0]
    if strike is not None:
        options = [row for row in options if _number(row["strike_price"]) == _number(strike)]
    if not options:
        raise AlertUnavailable("FYERS returned no options for this underlying, expiry or strike.")

    spot = next((_number(row.get("ltp")) for row in rows if row.get("symbol") == symbol), None)
    if spot is not None and spot > 0:
        options.sort(key=lambda row: (abs(_number(row["strike_price"]) - spot),
                                      _number(row["strike_price"]), row["option_type"]))
    expiries = chain.get("expiryData") or []
    selected = next((entry.get("date") for entry in expiries
                     if expiry and str(entry.get("expiry")) == expiry), None)
    label = selected or (f"requested epoch {expiry}" if expiry else "FYERS current expiry")
    lines = [f"Expiry: {label}",
             f"Chain totals · Call OI: {_format(chain.get('callOi'), 0)} | "
             f"Put OI: {_format(chain.get('putOi'), 0)}"]
    for row in options[:8]:
        greeks = row.get("greeks") or {}
        lines.append(
            f"{row.get('symbol') or row['strike_price']} {row['option_type']} · "
            f"OI {_format(row.get('oi'), 0)} | change vs previous session "
            f"{_format(row.get('oich'), 0)} | IV {_format(greeks.get('iv'))} | "
            f"Delta {_format(greeks.get('delta'), 4)} | Theta {_format(greeks.get('theta'))} | "
            f"Gamma {_format(greeks.get('gamma'), 4)} | Vega {_format(greeks.get('vega'))}"
        )
    return lines


def _depth(api, symbol):
    response = _request(api.depth, {"symbol": symbol, "ohlcv_flag": "1"})
    data = (response.get("d") or {}).get(symbol)
    if not data:
        raise AlertUnavailable(f"FYERS returned no depth for {symbol}.")
    lines = [
        f"Total queued buy quantity: {_format(data.get('totalbuyqty'), 0)}",
        f"Total queued sell quantity: {_format(data.get('totalsellqty'), 0)}",
    ]
    if data.get("oiflag") is True:
        current, previous = (_number(data.get(field)) for field in ("oi", "pdoi"))
        change = current - previous if current is not None and previous is not None else None
        lines.append(f"OI: {_format(current, 0)} | change vs previous session: {_format(change, 0)}")
    for title, key in (("Bids", "bids"), ("Asks", "ask")):
        levels = [row for row in data.get(key, []) if (_number(row.get("price")) or 0) > 0
                  and (_number(row.get("volume")) or 0) > 0]
        levels.sort(key=lambda row: _number(row["price"]), reverse=(key == "bids"))
        lines.append(f"{title} · price × quantity (orders)")
        lines.extend(
            f"{_format(row['price'])} × {_format(row['volume'], 0)} ({_format(row.get('ord'), 0)})"
            for row in levels[:5]
        )
        if not levels:
            lines.append("No levels available in this snapshot.")
    return lines


def market_details(parameters, player=None):
    action = parameters.get("action")
    try:
        symbol = _symbol(parameters.get("symbol"))
        if action == "depth" and symbol.endswith("-INDEX"):
            raise AlertUnavailable("A cash index has no order book. Give a stock or an exact FYERS futures or options symbol.")
        api = FyersMarketData()
        if action == "depth":
            label = "FYERS Market Depth"
            lines = _depth(api, symbol)
        elif action == "option_chain":
            label = "FYERS Option Chain"
            lines = _option_chain(api, symbol, str(parameters.get("expiry_epoch") or ""), parameters.get("strike"))
        else:
            return "Choose the option_chain or depth action."
    except ValueError as exc:
        report = f"FYERS data unavailable: {exc}"
        if player:
            player.show_content("FYERS Market Data", report)
        return report

    now = datetime.now(IST)
    report = "\n".join([symbol, f"Snapshot retrieved {now:%d %b %Y %H:%M:%S} IST", *lines])
    try:
        folder = DEPTH_DIR if action == "depth" else OPTIONS_DIR
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{action}-{now:%Y%m%d-%H%M%S-%f}.md"
        path.write_text(report + "\n", encoding="utf-8")
    except OSError:
        report += "\nCould not save this snapshot locally."
    if player:
        player.show_content(label, report)
    return report


TOOL = {
    "name": "market_details",
    "description": "Read on-demand FYERS OI, option chain, Greeks, or market depth. Use option_chain for OI by underlying/strike. Use depth for queued bids and asks of a stock or exact tradable contract.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["option_chain", "depth"]},
            "symbol": {"type": "STRING", "description": "FYERS underlying for option_chain, exact tradable symbol for depth. Default underlying is Nifty 50."},
            "strike": {"type": "NUMBER", "description": "Optional exact strike for option_chain."},
            "expiry_epoch": {"type": "STRING", "description": "Optional verified FYERS expiry epoch. Omit for the current expiry."},
        },
        "required": ["action"],
    },
    "handler": market_details,
}
