"""Read-only trading situational awareness, position context, and chart intelligence tool."""

from __future__ import annotations

import threading
from typing import Any

from core.trading_context_engine import TradingContextEngine

_ENGINE_LOCK = threading.Lock()
_ENGINE: TradingContextEngine | None = None


def get_trading_context_engine() -> TradingContextEngine:
    """Return the process-wide TradingContextEngine singleton."""
    global _ENGINE
    with _ENGINE_LOCK:
        if _ENGINE is None:
            _ENGINE = TradingContextEngine()
        return _ENGINE


def set_trading_context_engine(engine: TradingContextEngine | None) -> None:
    """Allow tests to inject an isolated TradingContextEngine."""
    global _ENGINE
    with _ENGINE_LOCK:
        _ENGINE = engine


def run(parameters: dict[str, Any], player=None) -> dict[str, Any] | str:
    args = dict(parameters or {})
    operation = str(args.get("operation") or "get_context").strip()
    engine = get_trading_context_engine()

    if operation == "get_context":
        use_broker = bool(args.get("check_broker", False))
        if use_context := (engine._last_context if (engine._last_context is not None and not use_broker) else engine.build_fused_context(check_broker=use_broker)):
            pass
        return {
            "read_only": True,
            "session_date": use_context["session_date"],
            "overall_freshness": use_context["overall_freshness"],
            "charts": use_context["charts"],
            "positions": use_context["positions"],
            "recent_events": use_context["recent_events"],
            "cross_chart": use_context["cross_chart"],
            "awareness": use_context["awareness"],
            "awareness_10d": use_context.get("awareness_10d"),
            "independent_judgment": use_context.get("latest_judgment"),
            "active_suggestions": use_context.get("active_suggestions"),
            "uncertainties": use_context["uncertainties"],
            "contradictions": use_context["contradictions"],
            "chart_movements": use_context.get("chart_movements", {}),
            "visual_stats": engine.visual_stats(),
            "prompt_summary": engine.prompt_context_summary(),
        }

    if operation == "record_user_event":
        text = str(args.get("text") or "").strip()
        if not text:
            return {"status": "error", "message": "Provide the user statement describing the trade event."}
        res = engine.observe_conversation(text)
        return {"read_only": True, "broker_action_taken": False, **res}

    if operation == "resolve_reference":
        query = str(args.get("query") or "").strip()
        if not query:
            return {"status": "error", "message": "Provide a chart location or instrument reference."}
        chart_res = engine.charts.resolve_reference(query)
        pos_res = engine.positions.resolve_position(query)
        pos_dict = pos_res["position"].to_dict() if pos_res.get("position") else None
        return {
            "read_only": True,
            "chart_match": chart_res,
            "position_match": {
                "matched": pos_res["matched"],
                "ambiguous": pos_res["ambiguous"],
                "position": pos_dict,
                "reason": pos_res["reason"],
            },
        }

    if operation == "analyze_charts":
        ctx = engine._last_context if engine._last_context is not None else engine.build_fused_context(check_broker=False)
        return {
            "read_only": True,
            "charts": ctx["charts"],
            "analyses": ctx["analyses"],
            "multi_timeframe": ctx["multi_timeframe"],
            "cross_chart": ctx["cross_chart"],
            "chart_movements": ctx.get("chart_movements", {}),
            "uncertainties": ctx["uncertainties"],
        }

    if operation == "check_probabilities":
        ctx = engine.build_fused_context(check_broker=False)
        return {
            "read_only": True,
            "probabilities": ctx["probabilities"],
            "overall_freshness": ctx["overall_freshness"],
        }

    if operation == "evaluate_decision":
        text = str(args.get("text") or "").strip()
        proposal = args.get("proposal")
        if not text and not isinstance(proposal, dict):
            return {"status": "error", "message": "Provide decision text or proposal object to evaluate independently."}
        res = engine.evaluate_decision(text or proposal)
        return {"read_only": True, "broker_action_taken": False, **res}

    if operation == "suggest_trades":
        ctx = engine.build_fused_context(check_broker=False)
        return {
            "read_only": True,
            "broker_action_taken": False,
            "verdicts": ctx.get("active_suggestions") or [],
            "awareness_10d": ctx.get("awareness_10d"),
            "no_trade_valid": True,
        }

    if operation == "lifecycle_status":
        return {
            "read_only": True,
            "recent_suggestions": engine.suggestions.recent_suggestions(limit=10),
        }

    if operation == "forecast_scorecard":
        return {
            "read_only": True,
            "calibration": engine.suggestions.forecast_calibration_summary(),
        }

    if operation == "validate_reply":
        text = str(args.get("text") or "").strip()
        return engine.validate_reply(text)

    return "Choose get_context, record_user_event, resolve_reference, analyze_charts, check_probabilities, evaluate_decision, suggest_trades, lifecycle_status, forecast_scorecard, or validate_reply."


TOOL = {
    "name": "trading_context",
    "description": (
        "Read-only trading situational awareness & independent judgment tool. Use get_context to inspect identified visible charts "
        "(index vs call/put option premium), open/reported/closed positions, recent SL/exit events, "
        "cross-chart observations, 10D awareness, and data freshness. Use evaluate_decision to independently evaluate a proposed trade "
        "or user bias without sycophancy. Use suggest_trades, lifecycle_status, and forecast_scorecard for structured read-only setups "
        "and calibration. Use record_user_event when the user reports taking a trade, trailing SL, or exiting (updates memory only, NEVER orders)."
    ),
    "parameters": {
        "type": "OBJECT",
        "required": ["operation"],
        "properties": {
            "operation": {
                "type": "STRING",
                "enum": [
                    "get_context",
                    "record_user_event",
                    "resolve_reference",
                    "analyze_charts",
                    "check_probabilities",
                    "evaluate_decision",
                    "suggest_trades",
                    "lifecycle_status",
                    "forecast_scorecard",
                    "validate_reply",
                ],
            },
            "text": {"type": "STRING", "description": "User trading statement or candidate reply text."},
            "query": {"type": "STRING", "description": "Spatial or instrument reference (e.g., 'upper-left chart', 'call premium chart')."},
            "proposal": {"type": "OBJECT", "description": "Optional structured trade proposal (instrument, direction, entry_price, stop_loss, target, quantity, timeframe)."},
            "check_broker": {"type": "BOOLEAN", "description": "Whether to check read-only broker status if available."},
        },
    },
    "handler": run,
}
