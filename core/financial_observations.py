"""Comparable provenance for read-only quote and reference-rate observations."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import re

from actions import alpha_vantage, coingecko, finnhub, frankfurter


_PROVIDERS = {
    "finnhub": ("equity", "stock_quote", "provider_timestamp"),
    "alpha_vantage": ("equity", "end_of_day_stock_quote", "date_only"),
    "coingecko": ("crypto", "crypto_quote", "provider_timestamp"),
    "frankfurter": ("forex", "fx_reference_rate", "date_only"),
}
_CURRENCY = re.compile(r"[A-Z]{3}\Z")
_FIELDS = {"provider", "symbol", "base", "currency", "exchange", "date"}


def capabilities():
    return {
        "finnhub": {"capability":"Equity quote", "configuration":"saved API key", "timestamp":"provider instant"},
        "alpha_vantage": {"capability":"End-of-day equity quote", "configuration":"saved API key", "timestamp":"trading date"},
        "coingecko": {"capability":"Crypto quote", "configuration":"saved Demo key", "timestamp":"provider instant when supplied"},
        "frankfurter": {"capability":"FX reference rate", "configuration":"public endpoint", "timestamp":"rate date when supplied"},
    }


def _validate(item):
    if not isinstance(item, dict) or set(item) - _FIELDS:
        raise ValueError("Use a provider and only the supported instrument fields.")
    provider = item.get("provider")
    if not isinstance(provider,str) or provider not in _PROVIDERS:
        raise ValueError("Choose a supported observation provider.")
    cleaned = {key:value.strip() for key,value in item.items()
               if isinstance(value,str) and 0 < len(value.strip()) <= 100}
    if len(cleaned) != len(item):
        raise ValueError("Provide non-empty observation fields of at most 100 characters.")
    if provider == "frankfurter":
        if "symbol" in cleaned or not {"base","currency"} <= cleaned.keys():
            raise ValueError("For FX supply an explicit base and quote currency.")
    elif "symbol" not in cleaned or "base" in cleaned or "date" in cleaned:
        raise ValueError("For stock or crypto quotes supply an exact provider symbol.")
    if any(not _CURRENCY.fullmatch(cleaned[k].upper()) for k in ("base","currency") if k in cleaned):
        raise ValueError("Currency codes must contain three letters.")
    if "date" in cleaned and date.fromisoformat(cleaned["date"]).isoformat() != cleaned["date"]:
        raise ValueError("Provide FX reference dates as YYYY-MM-DD.")
    return cleaned


def _provider_result(item):
    provider = item["provider"]
    if provider == "frankfurter":
        return frankfurter.convert({"base":item["base"], "quote":item["currency"], "amount":1,
                                     **({"date":item["date"]} if "date" in item else {})})
    fn = {"finnhub":finnhub.lookup, "alpha_vantage":alpha_vantage.lookup, "coingecko":coingecko.lookup}[provider]
    params = {"mode":"quote","query":item["symbol"]}
    if provider == "coingecko" and "currency" in item:
        params["currency"] = item["currency"]
    return fn(params)


def _observation(item, max_age_seconds):
    provider = item["provider"]
    asset_class, kind, precision = _PROVIDERS[provider]
    try:
        data = _provider_result(item)
        if not isinstance(data, dict):
            raise ValueError
        if data.get("status") != "ok":
            return {"provider":provider,"status":"unavailable","reason":data.get("message","Provider returned no observation.")}
        obtained = datetime.now(timezone.utc)
        if provider == "frankfurter":
            base, currency = data["base"], data["quote"]
            if base != item["base"].upper() or currency != item["currency"].upper():
                raise ValueError
            symbol, price = f"{base}/{currency}", data["rate"]
            reported = data.get("rate_date")
            source = data["source"]
        else:
            quote = data["quote"]
            symbol, price = quote["symbol"], quote["price"]
            if symbol.casefold() != item["symbol"].casefold():
                raise ValueError
            currency = quote.get("currency")
            if provider == "coingecko" and currency != item.get("currency", "usd").upper():
                raise ValueError
            reported = quote.get("as_of_utc") if precision == "provider_timestamp" else quote.get("trading_date")
            source = quote.get("url") or data.get("documentation") or "Finnhub quote API"
        decimal = Decimal(str(price))
        if not decimal.is_finite() or decimal <= 0 or abs(decimal.adjusted()) > 30:
            raise ValueError
        freshness = "unverified"
        age = None
        if reported and precision == "provider_timestamp":
            stamp = datetime.fromisoformat(reported)
            if stamp.tzinfo is None:
                raise ValueError
            age = int((obtained-stamp).total_seconds())
            if age < -120:
                raise ValueError
            freshness = "clock_skew" if age < 0 else (
                "stale" if age > max_age_seconds else "within_requested_age"
            )
        elif reported:
            stamp = date.fromisoformat(reported)
            if stamp.isoformat() != reported or stamp > obtained.date():
                raise ValueError
            if "date" in item and reported > item["date"]:
                raise ValueError
            freshness = "date_only"
        return {"provider":provider,"status":"ok","symbol":symbol,
                "original_symbol":item.get("symbol") or f"{item['base']}/{item['currency']}",
                "asset_class":asset_class,"observation_type":kind,"value":str(decimal),
                "currency":currency,"requested_currency":item.get("currency"),
                "requested_exchange":item.get("exchange"),
                "observed_at":reported,"ingested_at_utc":obtained.isoformat(),
                "age_seconds":age,"freshness":freshness,"source":source,
                "timeliness":"provider entitlement unverified"}
    except (InvalidOperation, TypeError, ValueError, OverflowError, KeyError, AttributeError):
        return {"provider":provider,"status":"unavailable","reason":"Invalid price or observation timestamp."}


def snapshot(instruments, max_age_seconds=900):
    if not isinstance(instruments,list) or not 1 <= len(instruments) <= 6:
        raise ValueError("Supply 1–6 explicit provider instruments.")
    if type(max_age_seconds) is not int or not 1 <= max_age_seconds <= 604800:
        raise ValueError("Freshness threshold must be from one second to one week.")
    clean = [_validate(item) for item in instruments]
    with ThreadPoolExecutor(max_workers=min(3,len(clean))) as pool:
        result = list(pool.map(lambda item: _observation(item,max_age_seconds), clean))
    return {"external_data_untrusted":True,"observations":result,
            "comparison_limit":"Verify time, currency and instrument identity before comparing. No provider substitution or inferred live entitlement."}
