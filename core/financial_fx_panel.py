"""Point-in-time translation of aligned historical prices into a target currency."""

from datetime import datetime, timezone
import re

from core.financial_analysis import number

_SYMBOL = re.compile(r"[A-Za-z0-9^][A-Za-z0-9:._&/-]{0,39}\Z")
_CURRENCY = re.compile(r"[A-Za-z]{3}\Z")
_EARLIEST = datetime(1970, 1, 1, tzinfo=timezone.utc)
_LATEST = datetime(2100, 1, 1, tzinfo=timezone.utc)


def _currency(value):
    if not isinstance(value, str) or not _CURRENCY.fullmatch(value):
        raise ValueError("Use three-letter currency codes.")
    return value.upper()


def _time(value):
    try:
        if type(value) in (int, float) and 0 <= value <= 4102444800 and int(value) == value:
            stamp = datetime.fromtimestamp(value, timezone.utc)
        elif isinstance(value, str) and len(value) <= 40:
            parsed = datetime.fromisoformat(value)
            if parsed.utcoffset() is None:
                raise ValueError
            stamp = parsed.astimezone(timezone.utc)
        else:
            raise ValueError
        if not _EARLIEST <= stamp <= _LATEST:
            raise ValueError
    except (ValueError, OverflowError, OSError) as exc:
        raise ValueError("Use timezone-aware ISO timestamps or integer UTC epoch seconds in 1970–2100.") from exc
    return stamp


def _positive(value, label):
    value = number(value, label)
    if not 1e-12 <= value <= 1e12:
        raise ValueError(f"{label} must be positive and in [1e-12, 1e12].")
    return value


def _prices(assets):
    if not isinstance(assets, list) or not 1 <= len(assets) <= 8:
        raise ValueError("Supply 1–8 assets with aligned local prices.")
    seen = set()
    result = []
    marks = None
    for asset in assets:
        if not isinstance(asset, dict) or set(asset) != {"symbol", "currency", "observations"}:
            raise ValueError("Each asset needs symbol, currency and observations.")
        symbol = asset["symbol"]
        if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol):
            raise ValueError("Asset symbols must use 1–40 ticker characters.")
        symbol = symbol.upper()
        if symbol in seen:
            raise ValueError("Asset symbols must be unique.")
        currency = _currency(asset["currency"])
        rows = asset["observations"]
        if not isinstance(rows, list) or not 2 <= len(rows) <= 1000:
            raise ValueError("Each asset needs 2–1,000 price marks.")
        points = []
        for row in rows:
            if not isinstance(row, list) or len(row) != 2:
                raise ValueError("Each local observation must be [mark_time, price].")
            stamp = _time(row[0])
            if points and stamp <= points[-1][0]:
                raise ValueError("Local price marks must be unique and increasing.")
            points.append((stamp, _positive(row[1], "Local price")))
        timeline = tuple(stamp for stamp, _ in points)
        if marks is not None and timeline != marks:
            raise ValueError("Assets must share the same mark timestamps. Align history first.")
        marks = timeline
        seen.add(symbol)
        result.append((symbol, currency, tuple(price for _, price in points)))
    return marks, result


def _rates(fx_series):
    if not isinstance(fx_series, list) or len(fx_series) > 8:
        raise ValueError("Supply at most eight explicit FX series.")
    result = {}
    for pair in fx_series:
        if not isinstance(pair, dict) or set(pair) != {"base", "quote", "observations"}:
            raise ValueError("Each FX series needs base, quote and observations.")
        base, quote = _currency(pair["base"]), _currency(pair["quote"])
        if base == quote or (base, quote) in result or (quote, base) in result:
            raise ValueError("FX pairs must be distinct. Supply one direction per pair.")
        rows = pair["observations"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 4000:
            raise ValueError("Each FX series needs 1–4,000 dated observations.")
        versions = {}
        for row in rows:
            if not isinstance(row, list) or len(row) != 3:
                raise ValueError("Each FX row must be [observed_at, available_at, quote_per_base].")
            observed, available = _time(row[0]), _time(row[1])
            if available < observed:
                raise ValueError("FX availability cannot be earlier than the observation.")
            rate = _positive(row[2], "FX rate")
            key = (available, observed)
            if key in versions and versions[key] != rate:
                raise ValueError("Conflicting FX versions for the same observation and availability.")
            versions[key] = rate
        result[base, quote] = [(available, observed, rate)
                               for (available, observed), rate in sorted(versions.items())]
    return result


def _known_rates(marks, pairs, local, target, max_age):
    if local == target:
        return ("identity", None, [(1.0, "identity", None, None, None)] * len(marks))
    direct = (local, target)
    inverse = (target, local)
    if direct in pairs:
        history, direction, pair = pairs[direct], "direct", direct
    elif inverse in pairs:
        history, direction, pair = pairs[inverse], "inverse", inverse
    else:
        return ("missing", None, [(None, "missing_pair", None, None, None)] * len(marks))
    result = []
    known = None
    next_row = 0
    for mark in marks:
        while next_row < len(history) and history[next_row][0] <= mark:
            available, observed, rate = history[next_row]
            # A late revision to an older observation does not displace a
            # newer observation. Within one observation take its latest version.
            if known is None or observed >= known[0]:
                known = observed, available, rate
            next_row += 1
        if known is None:
            result.append((None, "not_yet_available", None, None, None))
            continue
        observed, available, rate = known
        age = (mark - observed).total_seconds()
        stamps = (observed.isoformat(), available.isoformat(), age)
        if age > max_age:
            result.append((None, "stale", *stamps))
        else:
            result.append((rate if direction == "direct" else 1 / rate, "available", *stamps))
    return direction, f"{pair[0]}/{pair[1]}", result


def _translated_rows(prices, known, start):
    for index in range(start, len(prices)):
        price = prices[index]
        rate, state, observed, available, age = known[index]
        translated = price * rate if rate is not None else None
        local_return = fx_return = interaction = translated_return = None
        if index:
            previous = prices[index - 1]
            local_return = price / previous - 1
            previous_fx = known[index - 1][0]
            if rate is not None and previous_fx is not None:
                fx_return = rate / previous_fx - 1
                interaction = local_return * fx_return
                translated_return = translated / (previous * previous_fx) - 1
        yield [price, translated, rate, state, observed, available, age,
               local_return, fx_return, interaction, translated_return]


def translate_panel(assets, fx_series, target_currency, max_age_seconds=172800, recent=30):
    """Translate marked prices using only FX rates available at each mark."""
    target = _currency(target_currency)
    if type(max_age_seconds) is not int or not 1 <= max_age_seconds <= 2678400:
        raise ValueError("Maximum FX age must be between one second and 31 days.")
    if type(recent) is not int or not 1 <= recent <= 250:
        raise ValueError("Recent marks must be between 1 and 250.")
    marks, series = _prices(assets)
    start = max(0, len(marks) - recent)
    if len(series) * (len(marks) - start) > 600:
        raise ValueError("At most 600 returned asset marks are allowed. Reduce recent or asset count.")
    pairs = _rates(fx_series)
    conversion = {currency: _known_rates(marks, pairs, currency, target, max_age_seconds)
                  for currency in {currency for _, currency, _ in series}}
    result = []
    for symbol, currency, prices in series:
        direction, pair, known = conversion[currency]
        result.append({
            "symbol": symbol,
            "local_currency": currency,
            "fx_pair": pair,
            "fx_direction": direction,
            "rows": list(_translated_rows(prices, known, start)),
        })
    return {
        "status": "historical_translation",
        "target_currency": target,
        "max_fx_age_seconds": max_age_seconds,
        "source_marks": len(marks),
        "mark_times_utc": [stamp.isoformat() for stamp in marks[start:]],
        "columns": ["local_price", "translated_price", "fx_target_per_local", "fx_status",
                    "fx_observed_at_utc", "fx_available_at_utc", "fx_age_seconds",
                    "local_simple_return", "fx_simple_return", "local_fx_interaction",
                    "translated_simple_return"],
        "assets": result,
        "assumptions": (
            "Caller-verified aligned marks in their stated currencies, with local prices known at their marks. "
            "Only supplied FX versions available by each mark are eligible. Direct or inverse pairs only; "
            "no provider, triangulation, forward fill beyond the age threshold, or price substitution. "
            "Adjacent simple returns include the local return, currency return and their interaction. "
            "Missing FX does not bridge a return gap. FX conversion excludes transaction costs and hedging."
        ),
    }
