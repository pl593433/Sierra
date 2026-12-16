"""Trading Event Intelligence — English, Hindi, and Hinglish interpreter.

Parses natural conversational trade reports, trailing stop-loss updates,
partial/full exits, and chart corrections with duplicate-event suppression,
timestamp ordering, and contradiction detection. Strictly read-only: a user
statement like 'Maine SL trail kiya' is recorded as a report of user action,
never an instruction for Sierra to modify any broker order.
"""

from __future__ import annotations

from hashlib import sha256
import re
import time
from typing import Any

from core.trading_visual import normalize_instrument_text

EVENT_TYPES = frozenset({
    "ENTRY_PLANNED",
    "ENTRY_REPORTED",
    "ENTRY_CONFIRMED",
    "POSITION_OPENED",
    "POSITION_OPEN_CONFIRMED",
    "QUANTITY_INCREASED",
    "QUANTITY_REDUCED",
    "STOP_LOSS_PLACED",
    "STOP_LOSS_MODIFIED",
    "STOP_LOSS_TRAILED",
    "STOP_LOSS_CANCELLED",
    "TARGET_PLACED",
    "TARGET_MODIFIED",
    "PARTIAL_PROFIT_BOOKED",
    "PARTIAL_EXIT",
    "STOP_LOSS_TRIGGERED",
    "STOP_LOSS_FILLED",
    "TARGET_TRIGGERED",
    "TARGET_FILLED",
    "MANUAL_EXIT",
    "POSITION_CLOSED",
    "POSITION_REVERSED",
    "CHART_CORRECTION",
})

# Exclusion guard so phone/WhatsApp calls ('call Mom') never parse as Call option entries
_NON_TRADING_CALL_RE = re.compile(
    r"\b(?:phone|whatsapp|telegram|video|voice|audio|mom|dad|bro|sir|friend)\s+call\b"
    r"|\bcall\s+(?:kar(?:o|na| do| dijiye)|lagao|karke|mom|dad|bhai|didi|him|her)\b",
    re.I,
)

# ── Extraction Helpers ───────────────────────────────────────────────────────

_PRICE_NUM_RE = r"(\d{1,6}(?:\.\d{1,4})?)"
_QTY_RE = re.compile(
    r"\b(?P<qty>\d{1,5})\s*(?:lots?|qty|quantity|shares?|units?|contracts?)\b",
    re.I,
)
_SL_PRICE_RE = re.compile(
    rf"\b(?:sl|stop\s*loss|stoploss)\b[^0-9\n]{{0,24}}?(?:to|at|par|pe|hai|is|=|:|@)?\s*{_PRICE_NUM_RE}\b",
    re.I,
)
_TGT_PRICE_RE = re.compile(
    rf"\b(?:target|tgt|tp)\b[^0-9\n]{{0,24}}?(?:to|at|par|pe|hai|is|=|:|@)?\s*{_PRICE_NUM_RE}\b",
    re.I,
)
_ENTRY_PRICE_RE = re.compile(
    rf"(?:@|at|entry(?:\s+price)?|price|avg|bought\s+at|sold\s+at|liya\s+hai|liya)\s*[:=]?\s*{_PRICE_NUM_RE}\b"
    rf"|\b{_PRICE_NUM_RE}\s*(?:par|pe)\s*(?:liya|entry|buy|bought|short|sell|sold)\b",
    re.I,
)
_BREAKEVEN_RE = re.compile(
    r"\b(?:cost|breakeven|break[- ]even|entry(?:\s+price)?|c2c)\s*(?:par|pe|to|at|pr)?\b",
    re.I,
)
_PCT_PARTIAL_RE = re.compile(r"\b(?P<pct>\d{1,2})\s*%\b")

# ── Pattern Rules (ordered from most specific lifecycle semantics to general) ─

_SL_WORD = r"(?:sl|stop\s*loss|stoploss)"
_TGT_WORD = r"(?:target|tgt|tp)"

_TRAIL_SL_RE = re.compile(
    rf"\b{_SL_WORD}\b.*\b(?:trail(?:ed|ing)?|shift(?:ed)?|move(?:d)?|cost\s*(?:par|pe|pr)|"
    rf"breakeven|break[- ]even|upar|up|neeche|niche|down|badha|badhaya|aage|lock)\b"
    rf"|\b(?:trail(?:ed|ing)?|shift(?:ed)?|move(?:d)?)\b.*\b{_SL_WORD}\b",
    re.I,
)
_CANCEL_SL_RE = re.compile(
    rf"\b{_SL_WORD}\b.*\b(?:cancel(?:led)?|hata\s*(?:diya|dia)|remove(?:d)?|delete(?:d)?)\b"
    rf"|\b(?:cancel(?:led)?|remove(?:d)?|hataya)\b.*\b{_SL_WORD}\b",
    re.I,
)
_FILL_SL_RE = re.compile(
    rf"\b{_SL_WORD}\b.*\b(?:fill(?:ed)?|executed|kat\s*gaya|kata|exit\s*ho\s*gaya)\b",
    re.I,
)
_TRIGGER_SL_RE = re.compile(
    rf"\b{_SL_WORD}\b.*\b(?:hit|trigger(?:ed)?|lag\s*gaya|touch(?:ed)?)\b",
    re.I,
)
_MODIFY_SL_RE = re.compile(
    rf"\b{_SL_WORD}\b.*\b(?:modif(?:y|ied)|update(?:d)?|change(?:d)?|adjust(?:ed)?|revise(?:d)?|kar\s*diya)\b"
    rf"|\b(?:modif(?:y|ied)|update(?:d)?|change(?:d)?)\b.*\b{_SL_WORD}\b",
    re.I,
)
_PLACE_SL_RE = re.compile(
    rf"\b{_SL_WORD}\b.*\b(?:place(?:d)?|set|lagaya|laga\s*diya|rakha|rakh\s*diya|hai)\b"
    rf"|\b(?:place(?:d)?|set)\b.*\b{_SL_WORD}\b",
    re.I,
)

_FILL_TGT_RE = re.compile(
    rf"\b{_TGT_WORD}\b.*\b(?:fill(?:ed)?|book(?:ed)?|done|mil\s*gaya|achieve(?:d)?)\b",
    re.I,
)
_TRIGGER_TGT_RE = re.compile(
    rf"\b{_TGT_WORD}\b.*\b(?:hit|trigger(?:ed)?|reach(?:ed)?|touch(?:ed)?|aa\s*gaya)\b",
    re.I,
)
_MODIFY_TGT_RE = re.compile(
    rf"\b{_TGT_WORD}\b.*\b(?:trail(?:ed)?|modif(?:y|ied)|update(?:d)?|change(?:d)?|upar|badha|extend|kar\s*diya)\b"
    rf"|\b(?:place(?:d)?|set|put)\b.*\b{_TGT_WORD}\b",
    re.I,
)

_PARTIAL_EXIT_RE = re.compile(
    r"\b(?:half|aadha|aadhi|partial(?:ly)?|kuch|thodi|some)\b.*\b(?:qty|quantity|lot|lots|position|profit|exit|book|nikal|bech|cut|square)\b"
    r"|\b(?:booked?\s+partial|partial\s+(?:exit|profit|book(?:ing)?)|scale[d]?\s+out|trimmed?\s+position)\b"
    r"|\b\d{1,2}\s*%.*\b(?:nikal|book|exit|close|sell|cut)\b",
    re.I,
)
_REVERSE_RE = re.compile(
    r"\b(?:revers(?:e|ed)|flip(?:ped)?\s+position|ulta\s+trade|position\s+reverse)\b",
    re.I,
)
_MANUAL_EXIT_RE = re.compile(
    r"\b(?:maine|i|main|humne)?\s*(?:exit|close|square\s*off|sq\s*off|nikal|bech|kat)\s*(?:kar\s*diya|diya|gaya|liya|kar\s*liya|position|trade|all|sab)?\b"
    r"|\b(?:trade\s+(?:close|closed|exit|over|khatam)|position\s+(?:close|closed|exited)|exited\s+(?:the\s+)?(?:trade|position)|squared\s*off|sab\s+nikal\s+diya)\b",
    re.I,
)
_OPEN_CONFIRM_RE = re.compile(
    r"\b(?:position\s+(?:abhi\s+)?(?:open|running|chalu|hold)\s*(?:hai)?|abhi\s+bhi\s+(?:hold|open|trade\s+mein)|still\s+(?:in\s+(?:the\s+)?trade|open|holding))\b",
    re.I,
)
_QTY_INC_RE = re.compile(
    r"\b(?:add(?:ed)?|pyramid(?:ed)?|scale[d]?\s+in|aur\s+(?:liya|buy|add)|increased?\s+(?:qty|quantity|lot|position)|qty\s+badha)\b",
    re.I,
)
_QTY_RED_RE = re.compile(
    r"\b(?:reduc(?:e|ed)|qty\s+kam|quantity\s+kam|kam\s+kar\s+di)\b",
    re.I,
)
_ENTRY_PLANNED_RE = re.compile(
    r"\b(?:plan(?:ning)?\s+to\s+(?:enter|buy|sell|take)|entry\s+plan|soch\s+raha|lene\s+wala|waiting\s+to\s+enter)\b",
    re.I,
)
_ENTRY_REPORTED_RE = re.compile(
    r"\b(?:maine\s+)?(?:trade|entry|position)\s*(?:le\s+li(?:ya)?|liya|ho\s+gayi|gayi|kar\s+li|open\s+ki|entered|taken|took)\b"
    r"|\b(?:i\s+)?(?:entered|took|opened|bought|shorted|sold)\s+(?:a\s+)?(?:trade|position|long|short|nifty|banknifty|finnifty|sensex|call|put|\d{3,6}\s*(?:ce|pe))\b"
    r"|\b(?:call|put|ce|pe)\s+(?:option\s+)?(?:liya|buy\s+kiya|bought|mein\s+position|mein\s+trade|mein\s+entry|le\s+liya)\b"
    r"|\b(?:long|short)\s+(?:liya|kiya|entered|position\s+hai|trade\s+hai)\b"
    r"|\b(?:position\s+hai|trade\s+mein\s+hoon|in\s+a\s+trade)\b"
    r"|मैंने\s+(?:ट्रेड|एंट्री|कॉल|पुट)\s*(?:ले\s+लि|लिया|ली|हो\s+गई)",
    re.I,
)
_CORRECTION_RE = re.compile(
    r"\b(?:correction|galat|wrong|nahi\s+hai|not\s+(?:an?\s+)?index|call\s+option\s+(?:hai|chart)|"
    r"put\s+option\s+(?:hai|chart)|index\s+chart\s+nahi|woh\s+.*?\s+nahi)\b",
    re.I,
)


def parse_trading_event(text: str, *, timestamp: int | None = None, source: str = "user_reported") -> dict[str, Any] | None:
    """Interpret natural English/Hindi/Hinglish trading text into a structured event.

    Returns None when the utterance does not express a trading lifecycle event.
    """
    raw = " ".join(str(text or "").split())
    if not raw:
        return None
    if _NON_TRADING_CALL_RE.search(raw) and not re.search(r"\b(?:nifty|banknifty|ce|pe|strike|option|sl|stop\s*loss|target)\b", raw, re.I):
        return None

    ts = int(time.time()) if timestamp is None else int(timestamp)
    low = raw.casefold()
    parsed_inst = normalize_instrument_text(raw)

    # Extract optional option/direction hints even without full strike
    option_hint = None
    if re.search(r"\b(?:call|ce)\b", low) and not _NON_TRADING_CALL_RE.search(low):
        option_hint = "CE"
    elif re.search(r"\b(?:put|pe)\b", low):
        option_hint = "PE"

    direction = "short" if re.search(r"\b(?:short|shorted|sell|sold|becha)\b", low) and option_hint is None else "long"

    qty_m = _QTY_RE.search(raw)
    qty = float(qty_m.group("qty")) if qty_m else None

    sl_m = _SL_PRICE_RE.search(raw)
    sl_price = float(sl_m.group(1)) if sl_m else None

    tgt_m = _TGT_PRICE_RE.search(raw)
    tgt_price = float(tgt_m.group(1)) if tgt_m else None

    entry_m = _ENTRY_PRICE_RE.search(raw)
    entry_raw = next((g for g in entry_m.groups() if g is not None), None) if entry_m else None
    entry_price = float(entry_raw) if entry_raw is not None else None

    fraction = None
    if re.search(r"\b(?:half|aadha|aadhi)\b", low):
        fraction = 0.5
    elif pct_m := _PCT_PARTIAL_RE.search(raw):
        pct = int(pct_m.group("pct"))
        if 0 < pct < 100:
            fraction = pct / 100.0

    # 1. Chart / instrument correction
    if _CORRECTION_RE.search(raw) and any(k in low for k in ("chart", "index", "call", "put", "option", "nifty", "banknifty")):
        corrected_clause = re.split(r"\b(?:nahi|not)\b[^,\n]*[,.;]?\s*", raw, maxsplit=1, flags=re.I)[-1].strip()
        corrected_inst = normalize_instrument_text(corrected_clause) if corrected_clause else parsed_inst
        if not corrected_inst.get("identified") and option_hint:
            corrected_inst = {
                "identified": False,
                "instrument": f"CALL OPTION ({option_hint})" if option_hint == "CE" else f"PUT OPTION ({option_hint})",
                "instrument_type": "call_option" if option_hint == "CE" else "put_option",
                "option_type": option_hint,
            }
        return _build_event(
            "CHART_CORRECTION", raw, ts, source, corrected_inst, option_hint, direction,
            corrected_clause=corrected_clause,
            summary=f"User chart/instrument correction: {raw[:140]}",
        )

    # 2. Trailing / modified / placed / cancelled / triggered / filled stop-loss (BEFORE exit so 'SL trail' never triggers exit!)
    if _CANCEL_SL_RE.search(raw):
        return _build_event(
            "STOP_LOSS_CANCELLED", raw, ts, source, parsed_inst, option_hint, direction,
            summary="User reported stop-loss cancelled",
        )
    if _TRAIL_SL_RE.search(raw):
        sl_mode = "breakeven_cost" if _BREAKEVEN_RE.search(raw) else ("trailed_price" if sl_price is not None else "direction_only")
        trail_dir = "up" if re.search(r"\b(?:upar|up|badha|badhaya|higher)\b", low) else (
            "down" if re.search(r"\b(?:neeche|niche|down|lower)\b", low) else None
        )
        return _build_event(
            "STOP_LOSS_TRAILED", raw, ts, source, parsed_inst, option_hint, direction,
            stop_loss=sl_price, sl_mode=sl_mode, trail_direction=trail_dir,
            summary=f"User trailed stop-loss ({sl_mode})" + (f" to {sl_price:g}" if sl_price is not None else ""),
        )
    if _FILL_SL_RE.search(raw):
        return _build_event(
            "STOP_LOSS_FILLED", raw, ts, source, parsed_inst, option_hint, direction,
            price=sl_price or entry_price,
            summary="User reported stop-loss filled",
        )
    if _TRIGGER_SL_RE.search(raw):
        return _build_event(
            "STOP_LOSS_TRIGGERED", raw, ts, source, parsed_inst, option_hint, direction,
            price=sl_price,
            summary="Stop-loss triggered reported (awaiting fill confirmation)",
        )
    if _MODIFY_SL_RE.search(raw):
        sl_mode = "breakeven_cost" if _BREAKEVEN_RE.search(raw) else "modified"
        return _build_event(
            "STOP_LOSS_MODIFIED", raw, ts, source, parsed_inst, option_hint, direction,
            stop_loss=sl_price, sl_mode=sl_mode,
            summary=f"User modified stop-loss" + (f" to {sl_price:g}" if sl_price is not None else ""),
        )
    if _PLACE_SL_RE.search(raw) and sl_price is not None and not _ENTRY_REPORTED_RE.search(raw):
        return _build_event(
            "STOP_LOSS_PLACED", raw, ts, source, parsed_inst, option_hint, direction,
            stop_loss=sl_price,
            summary=f"Stop-loss placed at {sl_price:g}",
        )

    # 3. Target events
    if _FILL_TGT_RE.search(raw):
        return _build_event(
            "TARGET_FILLED", raw, ts, source, parsed_inst, option_hint, direction,
            price=tgt_price,
            summary="User reported target filled/booked",
        )
    if _TRIGGER_TGT_RE.search(raw):
        return _build_event(
            "TARGET_TRIGGERED", raw, ts, source, parsed_inst, option_hint, direction,
            price=tgt_price,
            summary="Target hit/triggered reported (confirm whether fully exited)",
        )
    if _MODIFY_TGT_RE.search(raw) and not _ENTRY_REPORTED_RE.search(raw):
        return _build_event(
            "TARGET_MODIFIED" if "modif" in low or "trail" in low or "change" in low or "badha" in low else "TARGET_PLACED",
            raw, ts, source, parsed_inst, option_hint, direction,
            target=tgt_price,
            summary=f"Target updated" + (f" to {tgt_price:g}" if tgt_price is not None else ""),
        )

    # 4. Partial exit / partial profit booking / quantity increase or reduction
    if _PARTIAL_EXIT_RE.search(raw):
        etype = "PARTIAL_PROFIT_BOOKED" if "profit" in low else "PARTIAL_EXIT"
        return _build_event(
            etype, raw, ts, source, parsed_inst, option_hint, direction,
            quantity=qty, fraction=fraction, price=entry_price,
            summary="User reported partial exit / quantity reduction; remaining position still open",
        )
    if _REVERSE_RE.search(raw):
        return _build_event(
            "POSITION_REVERSED", raw, ts, source, parsed_inst, option_hint, direction,
            price=entry_price, quantity=qty,
            summary="User reported position reversal",
        )
    if _QTY_INC_RE.search(raw):
        return _build_event(
            "QUANTITY_INCREASED", raw, ts, source, parsed_inst, option_hint, direction,
            quantity=qty, price=entry_price,
            summary="User reported position quantity increased",
        )
    if _QTY_RED_RE.search(raw):
        return _build_event(
            "QUANTITY_REDUCED", raw, ts, source, parsed_inst, option_hint, direction,
            quantity=qty, fraction=fraction, price=entry_price,
            summary="User reported position quantity reduced",
        )

    # 5. Full manual exit (ONLY when not partial and not SL trail!)
    if _MANUAL_EXIT_RE.search(raw) and not _OPEN_CONFIRM_RE.search(raw):
        return _build_event(
            "MANUAL_EXIT", raw, ts, source, parsed_inst, option_hint, direction,
            price=entry_price,
            summary="User reported manual full exit",
        )

    # 6. Position still open confirmation
    if _OPEN_CONFIRM_RE.search(raw):
        return _build_event(
            "POSITION_OPEN_CONFIRMED", raw, ts, source, parsed_inst, option_hint, direction,
            summary="User confirmed position remains open",
        )

    # 7. Planned vs taken entry
    if _ENTRY_PLANNED_RE.search(raw):
        return _build_event(
            "ENTRY_PLANNED", raw, ts, source, parsed_inst, option_hint, direction,
            price=entry_price, quantity=qty, stop_loss=sl_price, target=tgt_price,
            summary="User described a planned entry (not yet entered)",
        )
    if _ENTRY_REPORTED_RE.search(raw):
        return _build_event(
            "ENTRY_REPORTED", raw, ts, source, parsed_inst, option_hint, direction,
            price=entry_price, quantity=qty, stop_loss=sl_price, target=tgt_price,
            summary="User reported entering a trade",
        )

    return None


def _build_event(
    event_type: str,
    raw_text: str,
    timestamp: int,
    source: str,
    parsed_inst: dict[str, Any],
    option_hint: str | None,
    direction: str,
    **extra: Any,
) -> dict[str, Any]:
    identified = bool(parsed_inst.get("identified"))
    instrument = parsed_inst.get("instrument") if identified else (
        f"CALL OPTION ({option_hint})" if option_hint == "CE"
        else f"PUT OPTION ({option_hint})" if option_hint == "PE"
        else "UNSPECIFIED"
    )
    canonical_key = parsed_inst.get("canonical_key") if identified else None
    instrument_hint = (
        parsed_inst.get("instrument") if identified
        else ("call" if option_hint == "CE" else "put" if option_hint == "PE" else None)
    )
    return {
        "event_type": event_type,
        "timestamp": timestamp,
        "source": source,
        "raw_text": raw_text[:280],
        "instrument": instrument,
        "canonical_key": canonical_key,
        "symbol": parsed_inst.get("symbol") if identified else None,
        "exchange": parsed_inst.get("exchange") if identified else None,
        "asset_class": parsed_inst.get("asset_class") if identified else ("option" if option_hint else "unknown"),
        "instrument_type": parsed_inst.get("instrument_type") if identified else (
            "call_option" if option_hint == "CE" else "put_option" if option_hint == "PE" else "unknown"
        ),
        "underlying": parsed_inst.get("underlying") if identified else None,
        "option_type": parsed_inst.get("option_type") or option_hint,
        "strike_price": parsed_inst.get("strike_price") if identified else None,
        "instrument_hint": instrument_hint,
        "direction": direction,
        **extra,
    }


class EventProcessor:
    """Timestamp-ordered, deduplicated trading event processor with contradiction checks."""

    def __init__(self, dedup_window_seconds: int = 12) -> None:
        self._dedup_window = max(1, int(dedup_window_seconds))
        self._history: list[dict[str, Any]] = []
        self._fingerprints: dict[str, int] = {}

    @staticmethod
    def fingerprint(event: dict[str, Any]) -> str:
        parts = "|".join(
            str(event.get(k) or "")
            for k in ("event_type", "canonical_key", "instrument", "price", "stop_loss", "target", "quantity", "fraction", "sl_mode")
        )
        return sha256(parts.encode("utf-8")).hexdigest()[:16]

    def ingest(self, event: dict[str, Any]) -> dict[str, Any]:
        """Validate timestamp ordering, suppress duplicates, and detect out-of-order contradictions."""
        ts = int(event.get("timestamp") or time.time())
        fp = self.fingerprint(event)
        last_seen = self._fingerprints.get(fp)
        if last_seen is not None and abs(ts - last_seen) <= self._dedup_window:
            return {"accepted": False, "duplicate": True, "out_of_order": False, "contradiction": None, "event": event}

        latest_ts = self._history[-1]["timestamp"] if self._history else 0
        out_of_order = ts < latest_ts
        contradiction = None
        if out_of_order:
            # Do not blindly overwrite newer verified state with an older stale event
            newer_same = [
                e for e in reversed(self._history)
                if e["timestamp"] > ts and (
                    e.get("canonical_key") == event.get("canonical_key")
                    or e.get("instrument") == event.get("instrument")
                )
            ]
            if newer_same:
                contradiction = (
                    f"Out-of-order event ({event['event_type']} at {ts}) arrived after newer "
                    f"event ({newer_same[0]['event_type']} at {newer_same[0]['timestamp']})."
                )
                return {
                    "accepted": False,
                    "duplicate": False,
                    "out_of_order": True,
                    "contradiction": contradiction,
                    "event": event,
                }

        self._fingerprints[fp] = ts
        recorded = {**event, "fingerprint": fp, "timestamp": ts}
        self._history.append(recorded)
        self._history.sort(key=lambda e: e["timestamp"])
        if len(self._history) > 250:
            self._history = self._history[-250:]
        return {"accepted": True, "duplicate": False, "out_of_order": out_of_order, "contradiction": None, "event": recorded}

    def recent(self, limit: int = 15) -> list[dict[str, Any]]:
        return list(self._history[-limit:])

    def load_snapshot(self, rows: list[dict[str, Any]]) -> None:
        self._history = list(rows or [])[-250:]
        self._fingerprints = {r["fingerprint"]: int(r["timestamp"]) for r in self._history if "fingerprint" in r}

    def dump_snapshot(self) -> list[dict[str, Any]]:
        return list(self._history)
