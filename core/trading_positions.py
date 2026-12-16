"""Read-only Live Position Awareness Engine.

Tracks trading positions across their complete lifecycle without any broker order
placement, modification, cancellation, or execution capability. Distinguishes
user-reported state, visual corroboration, and broker-verified positions, and
strictly separates trailing stop-loss modifications from position exits.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
import time
from typing import Any, Protocol
import uuid


class PositionState(StrEnum):
    NO_POSITION = "NO_POSITION"
    ENTRY_PLANNED = "ENTRY_PLANNED"
    ENTRY_REPORTED = "ENTRY_REPORTED"
    ENTRY_PENDING_VERIFICATION = "ENTRY_PENDING_VERIFICATION"
    POSITION_OPEN = "POSITION_OPEN"
    POSITION_INCREASED = "POSITION_INCREASED"
    POSITION_REDUCED = "POSITION_REDUCED"
    PARTIALLY_CLOSED = "PARTIALLY_CLOSED"
    EXIT_PENDING = "EXIT_PENDING"
    POSITION_CLOSED = "POSITION_CLOSED"
    POSITION_STATE_UNKNOWN = "POSITION_STATE_UNKNOWN"


ACTIVE_OPEN_STATES = frozenset({
    PositionState.ENTRY_REPORTED.value,
    PositionState.ENTRY_PENDING_VERIFICATION.value,
    PositionState.POSITION_OPEN.value,
    PositionState.POSITION_INCREASED.value,
    PositionState.POSITION_REDUCED.value,
    PositionState.PARTIALLY_CLOSED.value,
    PositionState.EXIT_PENDING.value,
})


class BrokerPositionProvider(Protocol):
    """Strictly read-only interface for optional broker position snapshots."""

    def fetch_positions(self) -> dict[str, Any]:
        """Return {'available': bool, 'positions': [...], 'source': str, 'observed_at': int}."""


class UnavailableBrokerProvider:
    """Default read-only stub when only FYERS market-data scope is configured."""

    def fetch_positions(self) -> dict[str, Any]:
        return {
            "available": False,
            "positions": [],
            "source": "broker_positions_unavailable",
            "reason": "Sierra operates with market-data-only credentials; no broker position endpoint is authorized.",
            "observed_at": int(time.time()),
        }


@dataclass
class PositionRecord:
    position_id: str
    instrument: str
    canonical_key: str
    symbol: str | None = None
    exchange: str = "UNKNOWN"
    asset_class: str = "unknown"
    instrument_type: str = "unknown"
    underlying: str | None = None
    option_type: str | None = None
    strike_price: float | None = None
    direction: str = "long"  # long | short
    entry_price: float | None = None
    entry_time: int | None = None
    original_quantity: float | None = None
    remaining_quantity: float | None = None
    average_entry_price: float | None = None
    original_stop_loss: float | None = None
    current_stop_loss: float | None = None
    sl_trail_mode: str | None = None  # None | breakeven_cost | trailed_price | direction_only
    target: float | None = None
    current_market_price: float | None = None
    unrealized_pnl: float | None = None
    realized_pnl: float = 0.0
    realized_pnl_guaranteed: bool = False
    mfe: float | None = None
    mae: float | None = None
    status: str = PositionState.POSITION_STATE_UNKNOWN.value
    last_verified_event: str | None = None
    last_event_type: str | None = None
    last_update_ts: int = 0
    data_source: str = "user_reported"  # broker_verified | user_reported | visual_observed | mixed
    verification_confidence: str = "reported"  # confirmed | reported | tentative | conflicting | unverified
    needs_verification: bool = False
    sl_history: list[dict[str, Any]] = field(default_factory=list)
    partial_exits: list[dict[str, Any]] = field(default_factory=list)
    contradictions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def is_open(self) -> bool:
        return self.status in ACTIVE_OPEN_STATES

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["is_open"] = self.is_open
        return data


def _pnl_delta(direction: str, entry: float | None, exit_or_mark: float | None, qty: float | None) -> float | None:
    if entry is None or exit_or_mark is None or qty is None or qty <= 0:
        return None
    sign = 1.0 if direction == "long" else -1.0
    return round(sign * (exit_or_mark - entry) * qty, 4)


def _points_delta(direction: str, entry: float | None, mark: float | None) -> float | None:
    if entry is None or mark is None:
        return None
    sign = 1.0 if direction == "long" else -1.0
    return sign * (mark - entry)


class PositionManager:
    """Manage active and recently closed positions safely in read-only mode."""

    def __init__(self, broker_provider: BrokerPositionProvider | None = None) -> None:
        self._positions: dict[str, PositionRecord] = {}
        self._broker = broker_provider or UnavailableBrokerProvider()
        self._last_broker_check: dict[str, Any] | None = None
        self._visual_only_observations: list[dict[str, Any]] = []

    def open_positions(self) -> list[PositionRecord]:
        return [p for p in self._positions.values() if p.is_open]

    def closed_positions(self) -> list[PositionRecord]:
        return [p for p in self._positions.values() if p.status == PositionState.POSITION_CLOSED.value]

    def all_positions(self) -> list[PositionRecord]:
        return list(self._positions.values())

    def get(self, position_id: str) -> PositionRecord | None:
        return self._positions.get(position_id)

    def resolve_position(self, instrument_hint: str | None = None, *, canonical_key: str | None = None) -> dict[str, Any]:
        """Find matching open position; never silently conflate multiple distinct open positions."""
        opens = self.open_positions()
        if not opens:
            return {"matched": False, "ambiguous": False, "position": None, "candidates": [], "reason": "No open positions."}
        if canonical_key:
            hits = [p for p in opens if p.canonical_key == canonical_key or p.symbol == canonical_key]
            if len(hits) == 1:
                return {"matched": True, "ambiguous": False, "position": hits[0], "candidates": hits, "reason": "Exact instrument match."}
            if len(hits) > 1:
                return {"matched": False, "ambiguous": True, "position": None, "candidates": hits, "reason": "Multiple matching positions."}
        if instrument_hint:
            hint = instrument_hint.casefold().strip()
            hits = [
                p for p in opens
                if hint in (p.instrument or "").casefold()
                or hint in (p.symbol or "").casefold()
                or (p.option_type and (
                    (p.option_type == "CE" and any(k in hint for k in ("call", "ce")))
                    or (p.option_type == "PE" and any(k in hint for k in ("put", "pe")))
                ))
            ]
            if len(hits) == 1:
                return {"matched": True, "ambiguous": False, "position": hits[0], "candidates": hits, "reason": "Instrument hint match."}
            if len(hits) > 1:
                return {"matched": False, "ambiguous": True, "position": None, "candidates": hits, "reason": "Multiple open positions match hint."}
        if len(opens) == 1:
            return {"matched": True, "ambiguous": False, "position": opens[0], "candidates": opens, "reason": "Only active open position."}
        return {"matched": False, "ambiguous": True, "position": None, "candidates": opens, "reason": "Multiple open positions; specify instrument."}

    def apply_event(self, event: dict[str, Any]) -> dict[str, Any]:
        """Apply a normalized trading event cleanly to position state."""
        etype = event.get("event_type", "")
        ts = int(event.get("timestamp") or time.time())
        instrument = event.get("instrument") or "UNSPECIFIED"
        canonical_key = event.get("canonical_key") or f"UNK:{instrument}"
        direction = event.get("direction") or "long"
        price = event.get("price")
        qty = event.get("quantity")
        sl = event.get("stop_loss")
        target = event.get("target")
        source = event.get("source") or "user_reported"
        is_broker = source == "broker_verified"

        if etype == "ENTRY_PLANNED":
            pid = f"pos_{uuid.uuid4().hex[:10]}"
            rec = PositionRecord(
                position_id=pid,
                instrument=instrument,
                canonical_key=canonical_key,
                symbol=event.get("symbol"),
                exchange=event.get("exchange") or "UNKNOWN",
                asset_class=event.get("asset_class") or "unknown",
                instrument_type=event.get("instrument_type") or "unknown",
                underlying=event.get("underlying"),
                option_type=event.get("option_type"),
                strike_price=event.get("strike_price"),
                direction=direction,
                entry_price=price,
                original_quantity=qty,
                remaining_quantity=qty,
                average_entry_price=price,
                original_stop_loss=sl,
                current_stop_loss=sl,
                target=target,
                status=PositionState.ENTRY_PLANNED.value,
                last_verified_event=event.get("summary") or "Entry planned",
                last_event_type=etype,
                last_update_ts=ts,
                data_source=source,
                verification_confidence="planned",
            )
            self._positions[pid] = rec
            return {"action": "created_planned", "position": rec.to_dict(), "ambiguous": False}

        if etype in {"ENTRY_REPORTED", "ENTRY_CONFIRMED", "POSITION_OPENED"}:
            # Check if an existing planned, visually-pending, or open position matches cleanly
            candidates = [
                p for p in self._positions.values()
                if p.status in (ACTIVE_OPEN_STATES | {PositionState.ENTRY_PLANNED.value})
            ]
            existing = next((p for p in candidates if p.canonical_key == canonical_key), None)
            if existing is None and canonical_key == "UNK:UNSPECIFIED":
                pending_or_open = [
                    p for p in candidates
                    if p.status in {PositionState.ENTRY_PENDING_VERIFICATION.value, PositionState.ENTRY_PLANNED.value, PositionState.ENTRY_REPORTED.value, PositionState.POSITION_OPEN.value}
                ]
                if len(pending_or_open) == 1:
                    existing = pending_or_open[0]
            if existing is not None:
                if existing.status in {PositionState.ENTRY_PLANNED.value, PositionState.ENTRY_PENDING_VERIFICATION.value}:
                    existing.status = PositionState.POSITION_OPEN.value if is_broker else PositionState.ENTRY_REPORTED.value
                    if existing.data_source == "visual_observed" and not is_broker:
                        existing.data_source = "mixed"
                        existing.verification_confidence = "visual_and_reported"
                elif is_broker:
                    existing.status = PositionState.POSITION_OPEN.value
                if price is not None and existing.entry_price is None:
                    existing.entry_price = existing.average_entry_price = price
                if qty is not None and existing.original_quantity is None:
                    existing.original_quantity = existing.remaining_quantity = qty
                if sl is not None and existing.current_stop_loss is None:
                    existing.original_stop_loss = existing.current_stop_loss = sl
                if target is not None and existing.target is None:
                    existing.target = target
                existing.entry_time = existing.entry_time or ts
                existing.last_update_ts = ts
                existing.last_event_type = etype
                existing.last_verified_event = event.get("summary") or "Position open"
                existing.needs_verification = False
                if is_broker:
                    existing.data_source = "broker_verified"
                    existing.verification_confidence = "confirmed"
                elif existing.verification_confidence == "planned":
                    existing.verification_confidence = "reported"
                return {"action": "updated_open", "position": existing.to_dict(), "ambiguous": False}

            pid = f"pos_{uuid.uuid4().hex[:10]}"
            rec = PositionRecord(
                position_id=pid,
                instrument=instrument,
                canonical_key=canonical_key,
                symbol=event.get("symbol"),
                exchange=event.get("exchange") or "UNKNOWN",
                asset_class=event.get("asset_class") or "unknown",
                instrument_type=event.get("instrument_type") or "unknown",
                underlying=event.get("underlying"),
                option_type=event.get("option_type"),
                strike_price=event.get("strike_price"),
                direction=direction,
                entry_price=price,
                entry_time=ts,
                original_quantity=qty,
                remaining_quantity=qty,
                average_entry_price=price,
                original_stop_loss=sl,
                current_stop_loss=sl,
                target=target,
                status=PositionState.POSITION_OPEN.value if is_broker else PositionState.ENTRY_REPORTED.value,
                last_verified_event=event.get("summary") or f"Entry {'confirmed' if is_broker else 'reported'}",
                last_event_type=etype,
                last_update_ts=ts,
                data_source=source,
                verification_confidence="confirmed" if is_broker else "reported",
                needs_verification=False,
            )
            self._positions[pid] = rec
            return {"action": "opened", "position": rec.to_dict(), "ambiguous": False}

        # For events operating on an existing open position, resolve target position
        resolved = self.resolve_position(
            event.get("instrument_hint") or (None if instrument == "UNSPECIFIED" else instrument),
            canonical_key=None if canonical_key.startswith("UNK:") else canonical_key,
        )
        if not resolved["matched"]:
            return {
                "action": "unresolved",
                "ambiguous": resolved["ambiguous"],
                "candidates": [p.to_dict() for p in resolved["candidates"]],
                "reason": resolved["reason"],
                "position": None,
            }
        pos: PositionRecord = resolved["position"]

        if etype == "POSITION_OPEN_CONFIRMED":
            pos.last_update_ts = ts
            pos.last_event_type = etype
            pos.last_verified_event = event.get("summary") or "User confirmed position still open"
            pos.needs_verification = False
            if pos.status == PositionState.POSITION_STATE_UNKNOWN.value:
                pos.status = PositionState.ENTRY_REPORTED.value
            return {"action": "confirmed_still_open", "position": pos.to_dict(), "ambiguous": False}

        if etype == "QUANTITY_INCREASED":
            add_qty = qty
            if add_qty is not None and add_qty > 0:
                cur_rem = pos.remaining_quantity or 0.0
                if pos.average_entry_price is not None and price is not None and (cur_rem + add_qty) > 0:
                    pos.average_entry_price = round(
                        (pos.average_entry_price * cur_rem + price * add_qty) / (cur_rem + add_qty), 4
                    )
                pos.remaining_quantity = cur_rem + add_qty
                pos.original_quantity = (pos.original_quantity or 0.0) + add_qty
            pos.status = PositionState.POSITION_INCREASED.value
            pos.last_event_type = etype
            pos.last_update_ts = ts
            pos.last_verified_event = event.get("summary") or "Position quantity increased"
            return {"action": "increased", "position": pos.to_dict(), "ambiguous": False}

        if etype in {"STOP_LOSS_PLACED", "STOP_LOSS_MODIFIED", "STOP_LOSS_TRAILED"}:
            # CRITICAL: Stop-loss modification/trail NEVER closes a position or guarantees profit!
            old_sl = pos.current_stop_loss
            trail_mode = event.get("sl_mode")
            new_sl = sl
            if trail_mode == "breakeven_cost" and new_sl is None and pos.average_entry_price is not None:
                new_sl = pos.average_entry_price
            if pos.original_stop_loss is None and new_sl is not None:
                pos.original_stop_loss = old_sl if old_sl is not None else new_sl
            if new_sl is not None:
                pos.current_stop_loss = new_sl
            pos.sl_trail_mode = trail_mode or ("trailed_price" if etype == "STOP_LOSS_TRAILED" else "modified")
            pos.sl_history.append({
                "at": ts,
                "event_type": etype,
                "from_sl": old_sl,
                "to_sl": pos.current_stop_loss,
                "mode": pos.sl_trail_mode,
                "note": event.get("summary") or "",
            })
            # Preserve active open status (never transition to POSITION_CLOSED)
            if pos.status == PositionState.EXIT_PENDING.value:
                pos.status = PositionState.POSITION_OPEN.value if pos.data_source == "broker_verified" else PositionState.ENTRY_REPORTED.value
            pos.realized_pnl_guaranteed = False
            pos.last_event_type = etype
            pos.last_update_ts = ts
            pos.last_verified_event = event.get("summary") or "Stop-loss trailed/modified; position remains open"
            return {"action": "stop_loss_updated", "position": pos.to_dict(), "ambiguous": False}

        if etype == "STOP_LOSS_CANCELLED":
            pos.sl_history.append({"at": ts, "event_type": etype, "from_sl": pos.current_stop_loss, "to_sl": None})
            pos.current_stop_loss = None
            pos.sl_trail_mode = None
            pos.last_event_type = etype
            pos.last_update_ts = ts
            pos.last_verified_event = event.get("summary") or "Stop-loss cancelled; position open without active SL"
            return {"action": "stop_loss_cancelled", "position": pos.to_dict(), "ambiguous": False}

        if etype in {"TARGET_PLACED", "TARGET_MODIFIED"}:
            if target is not None:
                pos.target = target
            pos.last_event_type = etype
            pos.last_update_ts = ts
            pos.last_verified_event = event.get("summary") or "Target updated"
            return {"action": "target_updated", "position": pos.to_dict(), "ambiguous": False}

        if etype in {"PARTIAL_EXIT", "PARTIAL_PROFIT_BOOKED", "QUANTITY_REDUCED"}:
            exit_qty = qty
            fraction = event.get("fraction")
            if exit_qty is None and fraction is not None and pos.remaining_quantity is not None:
                exit_qty = pos.remaining_quantity * float(fraction)
            if exit_qty is not None and pos.remaining_quantity is not None:
                exit_qty = min(pos.remaining_quantity, exit_qty)
                pos.remaining_quantity = max(0.0, pos.remaining_quantity - exit_qty)
            exit_price = price if price is not None else pos.current_market_price
            pnl = _pnl_delta(pos.direction, pos.average_entry_price, exit_price, exit_qty)
            if pnl is not None:
                pos.realized_pnl = round(pos.realized_pnl + pnl, 4)
            pos.partial_exits.append({
                "at": ts,
                "quantity": exit_qty,
                "fraction": fraction,
                "price": exit_price,
                "realized_pnl": pnl,
            })
            if pos.remaining_quantity is not None and pos.remaining_quantity <= 0:
                pos.status = PositionState.POSITION_CLOSED.value
                pos.unrealized_pnl = 0.0
            else:
                pos.status = PositionState.PARTIALLY_CLOSED.value if etype in {"PARTIAL_EXIT", "PARTIAL_PROFIT_BOOKED"} else PositionState.POSITION_REDUCED.value
                if pos.current_market_price is not None:
                    pos.unrealized_pnl = _pnl_delta(pos.direction, pos.average_entry_price, pos.current_market_price, pos.remaining_quantity)
            pos.last_event_type = etype
            pos.last_update_ts = ts
            pos.last_verified_event = event.get("summary") or "Partial exit recorded"
            return {"action": "partial_exit", "position": pos.to_dict(), "ambiguous": False}

        if etype in {"STOP_LOSS_TRIGGERED", "TARGET_TRIGGERED"}:
            # Triggered alone without confirmed fill puts position into EXIT_PENDING rather than silently assuming filled
            pos.status = PositionState.EXIT_PENDING.value
            pos.last_event_type = etype
            pos.last_update_ts = ts
            pos.last_verified_event = event.get("summary") or f"{etype}; awaiting fill confirmation"
            return {"action": "exit_pending", "position": pos.to_dict(), "ambiguous": False}

        if etype in {"STOP_LOSS_FILLED", "TARGET_FILLED", "MANUAL_EXIT", "POSITION_CLOSED"}:
            exit_price = price if price is not None else pos.current_market_price
            pnl = _pnl_delta(pos.direction, pos.average_entry_price, exit_price, pos.remaining_quantity)
            if pnl is not None:
                pos.realized_pnl = round(pos.realized_pnl + pnl, 4)
            pos.remaining_quantity = 0.0
            pos.unrealized_pnl = 0.0
            pos.status = PositionState.POSITION_CLOSED.value
            pos.last_event_type = etype
            pos.last_update_ts = ts
            pos.last_verified_event = event.get("summary") or "Position closed"
            return {"action": "closed", "position": pos.to_dict(), "ambiguous": False}

        if etype == "POSITION_REVERSED":
            exit_price = price if price is not None else pos.current_market_price
            pnl = _pnl_delta(pos.direction, pos.average_entry_price, exit_price, pos.remaining_quantity)
            if pnl is not None:
                pos.realized_pnl = round(pos.realized_pnl + pnl, 4)
            pos.remaining_quantity = 0.0
            pos.unrealized_pnl = 0.0
            pos.status = PositionState.POSITION_CLOSED.value
            pos.last_event_type = etype
            pos.last_update_ts = ts
            pos.last_verified_event = "Closed for reversal"
            new_dir = "short" if pos.direction == "long" else "long"
            new_event = {**event, "event_type": "ENTRY_REPORTED", "direction": new_dir,
                         "instrument": pos.instrument, "canonical_key": pos.canonical_key,
                         "symbol": pos.symbol, "option_type": pos.option_type}
            return self.apply_event(new_event)

        return {"action": "ignored", "position": pos.to_dict(), "ambiguous": False}

    def update_market_price(self, instrument_key: str, price: float, *, observed_at: int | None = None) -> list[dict[str, Any]]:
        """Update mark-to-market unrealized P&L, MFE/MAE, and SL/target proximity alerts."""
        ts = int(time.time()) if observed_at is None else int(observed_at)
        alerts: list[dict[str, Any]] = []
        for pos in self.open_positions():
            if instrument_key not in {pos.canonical_key, pos.symbol, pos.instrument}:
                continue
            pos.current_market_price = float(price)
            pos.unrealized_pnl = _pnl_delta(pos.direction, pos.average_entry_price, price, pos.remaining_quantity)
            pts = _points_delta(pos.direction, pos.average_entry_price, price)
            if pts is not None:
                pos.mfe = pts if pos.mfe is None else max(pos.mfe, pts)
                pos.mae = pts if pos.mae is None else min(pos.mae, pts)
            # Proximity warnings (never claim SL filled from LTP alone!)
            if pos.current_stop_loss is not None:
                dist = (price - pos.current_stop_loss) if pos.direction == "long" else (pos.current_stop_loss - price)
                thresh = max(1.0, abs(pos.current_stop_loss) * 0.005)
                if dist <= 0:
                    alerts.append({
                        "kind": "price_at_or_beyond_stop_loss",
                        "position_id": pos.position_id,
                        "instrument": pos.instrument,
                        "price": price,
                        "stop_loss": pos.current_stop_loss,
                        "observed_at": ts,
                        "note": "Observed price reached or crossed stop-loss level; fill not independently verified.",
                    })
                elif dist <= thresh:
                    alerts.append({
                        "kind": "price_approaching_stop_loss",
                        "position_id": pos.position_id,
                        "instrument": pos.instrument,
                        "price": price,
                        "stop_loss": pos.current_stop_loss,
                        "distance": round(dist, 4),
                        "observed_at": ts,
                    })
            if pos.target is not None:
                tdist = (pos.target - price) if pos.direction == "long" else (price - pos.target)
                tthresh = max(1.0, abs(pos.target) * 0.005)
                if tdist <= 0:
                    alerts.append({
                        "kind": "price_at_or_beyond_target",
                        "position_id": pos.position_id,
                        "instrument": pos.instrument,
                        "price": price,
                        "target": pos.target,
                        "observed_at": ts,
                        "note": "Observed price reached or exceeded target level; exit fill not independently verified.",
                    })
                elif tdist <= tthresh:
                    alerts.append({
                        "kind": "price_approaching_target",
                        "position_id": pos.position_id,
                        "instrument": pos.instrument,
                        "price": price,
                        "target": pos.target,
                        "distance": round(tdist, 4),
                        "observed_at": ts,
                    })
        return alerts

    def observe_visual_markers(self, trading_panels: list[dict[str, Any]], *, observed_at: int | None = None) -> dict[str, Any]:
        """Integrate structured visual position-panel observations safely as supplemental evidence.

        Strictly distinguishes open position rows from pending orders and historical executions.
        Never marks visually observed rows as ``broker_verified``.
        """
        from core.trading_visual import extract_visual_position_rows

        ts = int(time.time()) if observed_at is None else int(observed_at)
        self._visual_only_observations = []
        updated_ids: list[str] = []
        contradictions: list[dict[str, Any]] = []
        ignored_non_open = 0

        for panel in (trading_panels or []):
            lines = list(panel.get("lines") or [])[:24]
            parsed_rows = list(panel.get("parsed_rows") or extract_visual_position_rows(lines))
            self._visual_only_observations.append({
                "observed_at": ts,
                "lines": lines[:12],
                "parsed_rows": parsed_rows,
                "source": "visual_panel_unverified",
            })
            for row in parsed_rows:
                cat = row.get("row_category")
                if cat != "open_position":
                    ignored_non_open += 1
                    continue
                inst = row.get("instrument")
                ckey = row.get("canonical_key") or inst
                sym = row.get("symbol")
                qty = row.get("quantity")
                if not inst or qty in (None, 0):
                    continue

                match = next(
                    (p for p in self.open_positions() if p.canonical_key == ckey or (sym and p.symbol == sym) or p.instrument == inst),
                    None,
                )
                if match is not None:
                    vis_dir = row.get("direction")
                    if vis_dir and vis_dir != match.direction:
                        msg = f"Visual panel shows {vis_dir} for {inst}, conflicting with tracked {match.direction} position."
                        if msg not in match.contradictions:
                            match.contradictions.append(msg)
                        match.verification_confidence = "conflicting"
                        match.needs_verification = True
                        contradictions.append({"position_id": match.position_id, "instrument": inst, "detail": msg})
                        continue
                    if match.average_entry_price is None and row.get("entry_price") is not None:
                        match.average_entry_price = match.entry_price = float(row["entry_price"])
                    if match.remaining_quantity is None and qty is not None:
                        match.remaining_quantity = match.original_quantity = float(qty)
                    if match.current_stop_loss is None and row.get("stop_loss") is not None:
                        match.current_stop_loss = float(row["stop_loss"])
                        if match.original_stop_loss is None:
                            match.original_stop_loss = match.current_stop_loss
                    if match.target is None and row.get("target") is not None:
                        match.target = float(row["target"])
                    if row.get("current_price") is not None:
                        match.current_market_price = float(row["current_price"])
                        if match.average_entry_price is not None and match.remaining_quantity is not None:
                            match.unrealized_pnl = _pnl_delta(match.direction, match.average_entry_price, match.current_market_price, match.remaining_quantity)
                    if row.get("unrealized_pnl") is not None and match.unrealized_pnl is None:
                        match.unrealized_pnl = float(row["unrealized_pnl"])
                    if match.data_source == "user_reported":
                        match.data_source = "mixed"
                    if match.verification_confidence in {"reported", "tentative", "stale_pending_reverification"}:
                        match.verification_confidence = "visual_and_reported"
                    if match.status == PositionState.ENTRY_PENDING_VERIFICATION.value:
                        match.last_verified_event = "Visual open position panel observed (requires user/broker confirmation)"
                    match.last_update_ts = max(match.last_update_ts, ts)
                    updated_ids.append(match.position_id)
                    continue

                # Check if recently closed locally -> preserve disagreement instead of silently reopening
                recently_closed = next(
                    (p for p in self.closed_positions() if (p.canonical_key == ckey or p.instrument == inst) and ts - p.last_update_ts <= 3600),
                    None,
                )
                if recently_closed is not None:
                    msg = f"Visual panel still shows open {inst} row, while session recorded {recently_closed.instrument} closed."
                    if msg not in recently_closed.contradictions:
                        recently_closed.contradictions.append(msg)
                    contradictions.append({"position_id": recently_closed.position_id, "instrument": inst, "detail": msg})

                # Record unconfirmed visual observation as ENTRY_PENDING_VERIFICATION (never broker_verified!)
                pid = f"pos_{uuid.uuid4().hex[:10]}"
                entry_p = row.get("entry_price")
                ltp = row.get("current_price")
                sl = row.get("stop_loss")
                tgt = row.get("target")
                rec = PositionRecord(
                    position_id=pid,
                    instrument=inst,
                    canonical_key=str(ckey),
                    symbol=sym,
                    exchange=row.get("exchange") or "UNKNOWN",
                    asset_class=row.get("asset_class") or "unknown",
                    instrument_type=row.get("instrument_type") or "unknown",
                    direction=row.get("direction") or "long",
                    entry_price=float(entry_p) if entry_p is not None else None,
                    entry_time=ts,
                    original_quantity=float(qty),
                    remaining_quantity=float(qty),
                    average_entry_price=float(entry_p) if entry_p is not None else None,
                    original_stop_loss=float(sl) if sl is not None else None,
                    current_stop_loss=float(sl) if sl is not None else None,
                    target=float(tgt) if tgt is not None else None,
                    current_market_price=float(ltp) if ltp is not None else None,
                    unrealized_pnl=float(row["unrealized_pnl"]) if row.get("unrealized_pnl") is not None else (
                        _pnl_delta(row.get("direction") or "long", entry_p, ltp, qty)
                        if entry_p is not None and ltp is not None else None
                    ),
                    status=PositionState.ENTRY_PENDING_VERIFICATION.value,
                    last_verified_event="Visual trading panel row observed (unverified by broker)",
                    last_event_type="VISUAL_POSITION_OBSERVED",
                    last_update_ts=ts,
                    data_source="visual_observed",
                    verification_confidence="tentative",
                    needs_verification=True,
                    notes=["Visually observed in trading panel; requires user/broker verification."],
                )
                self._positions[pid] = rec
                updated_ids.append(pid)

        return {
            "panels_seen": len(self._visual_only_observations),
            "updated_position_ids": updated_ids,
            "ignored_non_open_rows": ignored_non_open,
            "contradictions": contradictions,
        }

    def reconcile_broker_positions(self) -> dict[str, Any]:
        """Reconcile against read-only broker snapshot without silently erasing contradictions."""
        snapshot = self._broker.fetch_positions()
        self._last_broker_check = snapshot
        if not snapshot.get("available"):
            return {
                "broker_available": False,
                "reason": snapshot.get("reason", "Broker position API unavailable."),
                "contradictions": [],
                "updated": 0,
            }

        broker_rows = snapshot.get("positions") or []
        ts = int(snapshot.get("observed_at") or time.time())
        contradictions: list[dict[str, Any]] = []
        updated = 0
        broker_keys: set[str] = set()

        for row in broker_rows:
            sym = row.get("symbol") or row.get("instrument")
            ckey = row.get("canonical_key") or sym
            qty = float(row.get("net_qty") or row.get("quantity") or 0)
            if qty == 0:
                continue
            broker_keys.add(ckey)
            direction = "long" if qty > 0 else "short"
            abs_qty = abs(qty)
            match = next((p for p in self.open_positions() if p.canonical_key == ckey or p.symbol == sym), None)
            if match is None:
                self.apply_event({
                    "event_type": "POSITION_OPENED",
                    "instrument": row.get("instrument") or sym,
                    "canonical_key": ckey,
                    "symbol": sym,
                    "exchange": row.get("exchange") or "UNKNOWN",
                    "asset_class": row.get("asset_class") or "unknown",
                    "instrument_type": row.get("instrument_type") or "unknown",
                    "direction": direction,
                    "price": row.get("avg_price"),
                    "quantity": abs_qty,
                    "stop_loss": row.get("stop_loss"),
                    "target": row.get("target"),
                    "source": "broker_verified",
                    "timestamp": ts,
                    "summary": f"Broker verified open {direction} position",
                })
                updated += 1
            else:
                if match.direction != direction:
                    msg = f"Direction mismatch for {match.instrument}: local={match.direction}, broker={direction}."
                    match.contradictions.append(msg)
                    match.verification_confidence = "conflicting"
                    contradictions.append({"position_id": match.position_id, "instrument": match.instrument, "detail": msg})
                else:
                    match.data_source = "broker_verified"
                    match.verification_confidence = "confirmed"
                    match.needs_verification = False
                    if match.status in {PositionState.ENTRY_REPORTED.value, PositionState.ENTRY_PENDING_VERIFICATION.value, PositionState.POSITION_STATE_UNKNOWN.value}:
                        match.status = PositionState.POSITION_OPEN.value
                    if row.get("avg_price") is not None:
                        match.average_entry_price = float(row["avg_price"])
                    match.remaining_quantity = abs_qty
                    match.last_update_ts = ts
                    updated += 1

        # Detect local open positions absent from fresh broker snapshot -> preserve contradiction, do NOT silently delete!
        for pos in self.open_positions():
            if pos.canonical_key not in broker_keys and pos.symbol not in broker_keys:
                msg = f"Local session tracks {pos.instrument} as {pos.status}, but broker snapshot shows no open position."
                if msg not in pos.contradictions:
                    pos.contradictions.append(msg)
                pos.verification_confidence = "conflicting"
                pos.needs_verification = True
                contradictions.append({"position_id": pos.position_id, "instrument": pos.instrument, "detail": msg})

        return {
            "broker_available": True,
            "source": snapshot.get("source", "broker_verified"),
            "observed_at": ts,
            "contradictions": contradictions,
            "updated": updated,
        }

    def mark_all_unverified_on_restart(self) -> None:
        """After restart, preserve active positions for continuity but require fresh verification."""
        for pos in self.open_positions():
            pos.needs_verification = True
            if pos.verification_confidence == "confirmed":
                pos.verification_confidence = "stale_pending_reverification"

    def load_snapshot(self, rows: list[dict[str, Any]]) -> None:
        self._positions.clear()
        for row in rows or []:
            clean = dict(row)
            clean.pop("is_open", None)
            try:
                rec = PositionRecord(**clean)
                self._positions[rec.position_id] = rec
            except (TypeError, KeyError):
                continue

    def dump_snapshot(self) -> list[dict[str, Any]]:
        return [p.to_dict() for p in self._positions.values()]
