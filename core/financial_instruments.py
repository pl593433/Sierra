"""Resolve explicitly supplied instrument metadata by effective and known dates."""
from dataclasses import dataclass
from datetime import date, datetime
import re

from core.financial_analysis import number
from core.financial_calendar import iso_day, utc_instant

_QUERY = {"provider", "exchange", "symbol"}
_REQUIRED = {"mapping_id", "instrument_id", "asset_class", "currency", "source", "known_at", "effective_from"} | _QUERY
_OPTIONAL = {"effective_through", "contract_type", "expiry", "strike", "option_type", "contract_multiplier", "tick_size"}
_ASSET_CLASSES = {"equity", "index", "forex", "crypto", "commodity", "fixed_income"}
_CODE = re.compile(r"[A-Za-z0-9_./:&=^-]{1,80}\Z")


@dataclass(frozen=True, slots=True)
class Mapping:
    values: dict
    known: datetime
    first: date
    last: date


def _key(metadata):
    values = tuple(metadata[k] for k in ("provider", "exchange", "symbol"))
    if any(not isinstance(value, str) or not _CODE.fullmatch(value) for value in values):
        raise ValueError("Provider, exchange, and symbol must be explicit printable codes.")
    return values


def _limit(value, label):
    result = number(value, label)
    if not 0 < result <= 1e12:
        raise ValueError(f"{label} must be positive and at most 1e12.")
    return result


def _validated(row, known):
    _key(row)
    for name in ("mapping_id", "instrument_id"):
        if not isinstance(row[name], str) or not _CODE.fullmatch(row[name]):
            raise ValueError(f"Supply an explicit printable {name}.")
    currency, source = row["currency"], row["source"]
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("Supply a three-letter uppercase currency code.")
    if not isinstance(source, str) or not 0 < len(source.strip()) <= 240 or not source.isprintable():
        raise ValueError("Supply a record source of at most 240 characters.")
    if not isinstance(row["asset_class"], str) or row["asset_class"] not in _ASSET_CLASSES:
        raise ValueError("Unsupported instrument asset class.")
    first = iso_day(row["effective_from"])
    last = iso_day(row["effective_through"]) if "effective_through" in row else date.max
    expiry = iso_day(row["expiry"]) if "expiry" in row else None
    kind = row.get("contract_type", "cash")
    common = {"expiry", "contract_multiplier", "tick_size"}
    option = {"strike", "option_type"}
    derivatives = row.keys() & (common | option)
    if kind == "cash" and (derivatives - {"tick_size"}):
        raise ValueError("Cash metadata permits a tick size without derivative terms.")
    if kind == "future" and derivatives != common:
        raise ValueError("A future requires expiry, multiplier and tick size.")
    if kind == "option" and (derivatives != common | option or row["option_type"] not in ("call", "put")):
        raise ValueError("An option requires full contract terms and call or put side.")
    if kind not in ("cash", "future", "option"):
        raise ValueError("Contract type must be cash, future, or option.")
    if expiry is not None:
        last = min(last, expiry)
    if last < first:
        raise ValueError("Effective period ends before it starts.")
    for field in ("strike", "contract_multiplier", "tick_size"):
        if field in row:
            _limit(row[field], field)
    return Mapping(dict(row), known, first, last)


def resolve_metadata(lookup, records, effective_date, as_of):
    """Resolve an exact venue and provider symbol after applying eligible revisions."""
    if not isinstance(lookup, dict) or lookup.keys() != _QUERY:
        raise ValueError("Supply exact provider, exchange, and symbol lookup fields.")
    wanted = _key(lookup)
    target, cutoff = iso_day(effective_date), utc_instant(as_of)
    if not isinstance(records, list) or not 1 <= len(records) <= 2000:
        raise ValueError("Supply 1–2,000 metadata records including revisions.")
    by_id, versions = {}, {}
    for row in records:
        if not isinstance(row, dict) or not _REQUIRED <= row.keys() <= _REQUIRED | _OPTIONAL:
            raise ValueError("A metadata record has missing or unrecognized fields.")
        known = utc_instant(row["known_at"])
        if known > cutoff:
            continue
        item = _validated(row, known)
        key = row["mapping_id"]
        stamp = (key, known)
        if versions.setdefault(stamp, item) != item:
            raise ValueError("Conflicting instrument revisions share an availability timestamp.")
        previous = by_id.get(key)
        if previous is None or known > previous.known:
            by_id[key] = item
    matches = [item for item in by_id.values() if item.first <= target <= item.last and _key(item.values) == wanted]
    if len(matches) > 1:
        raise ValueError("Multiple eligible mappings overlap for this provider, venue and symbol.")
    result = {"status": "unavailable_as_of", "lookup": lookup, "as_of_utc": cutoff.isoformat(),
              "effective_date": target.isoformat(), "metadata": None,
              "limit": "Caller-supplied metadata and dates. No provider or listing identity verification."}
    if matches:
        item = matches[0]
        result.update(status="caller_supplied_match", metadata={**item.values,
                      "known_at": item.known.isoformat(), "contract_type": item.values.get("contract_type", "cash")})
    return result
