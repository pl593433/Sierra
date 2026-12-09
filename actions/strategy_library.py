"""Read-only Sierra action tool for the 127-strategy trading research library (A01–H16)."""

from __future__ import annotations

import json
from typing import Any

from core.strategy_backtest import (
    backtest_strategy,
    evaluate_strategy,
    scan_strategies,
    suitable_strategies_for_market,
    walk_forward_strategy,
)
from core.strategy_registry import (
    compare_strategies,
    coverage_summary,
    get_strategy,
    list_strategies,
    missing_data_strategies,
)


def _decode_json_field(val: Any, name: str) -> Any:
    if val is None:
        return None
    if isinstance(val, (dict, list)):
        return val
    if isinstance(val, str) and val.strip():
        try:
            return json.loads(val)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in '{name}': {exc}") from exc
    return None


def run(parameters: dict[str, Any]) -> str:
    if not isinstance(parameters, dict):
        return "Supply an operation for strategy_library."
    op = str(parameters.get("operation") or "").strip().casefold()
    sid = str(parameters.get("strategy_id") or "").strip().upper()
    category = parameters.get("category")
    query = parameters.get("query")
    status = parameters.get("status")
    regime = parameters.get("regime")

    try:
        data = _decode_json_field(parameters.get("data_json"), "data_json") or {}
        if not isinstance(data, dict):
            raise ValueError("data_json must decode to a JSON object.")
        if parameters.get("bars") is not None and "bars" not in data:
            data["bars"] = parameters["bars"]
        params = _decode_json_field(parameters.get("params_json"), "params_json") or {}
        if not isinstance(params, dict):
            raise ValueError("params_json must decode to a JSON object.")
        context = _decode_json_field(parameters.get("context_json"), "context_json") or {}

        if op == "coverage":
            result = coverage_summary()
        elif op == "explain":
            if not sid:
                if query:
                    matches = list_strategies(query=str(query), limit=5)
                    result = {"matches": matches, "count": len(matches)}
                else:
                    return "Supply strategy_id (e.g. A01, B04, E01) or query to explain a strategy."
            else:
                entry = get_strategy(sid)
                if entry is None:
                    return f"Unknown strategy_id '{sid}'."
                result = entry
        elif op in ("list", "search"):
            matches = list_strategies(
                category=str(category) if category else None,
                status=str(status) if status else None,
                regime=str(regime) if regime else None,
                query=str(query) if query else None,
                limit=int(parameters.get("limit", 25) or 25),
            )
            result = {"count": len(matches), "strategies": matches}
        elif op == "missing_data":
            items = missing_data_strategies()
            result = {"count": len(items), "strategies": items}
        elif op == "compare":
            ids = parameters.get("strategy_ids") or _decode_json_field(parameters.get("strategy_ids_json"), "strategy_ids_json")
            if not isinstance(ids, list) or len(ids) < 2:
                return "Supply at least 2 strategy_ids to compare."
            result = compare_strategies([str(x) for x in ids])
        elif op == "detect":
            if not sid:
                return "Supply strategy_id for setup detection."
            result = evaluate_strategy(sid, data, params=params, context=context)
        elif op == "scan":
            ids = parameters.get("strategy_ids")
            result = scan_strategies(
                data,
                category=str(category) if category else None,
                strategy_ids=[str(x) for x in ids] if isinstance(ids, list) else None,
                params=params,
                context=context,
            )
        elif op == "suitable":
            result = suitable_strategies_for_market(data, category=str(category) if category else None)
        elif op == "backtest":
            if not sid:
                return "Supply strategy_id for backtest."
            bt_kwargs = {
                k: parameters[k]
                for k in (
                    "cost_bps", "slippage_bps", "spread_bps", "tax_bps",
                    "swap_annual_rate", "stop_loss_pct", "take_profit_pct",
                    "trailing_stop_pct", "max_holding_bars", "initial_capital",
                    "periods_per_year", "fill_at",
                )
                if k in parameters and parameters[k] is not None
            }
            result = backtest_strategy(sid, data, params=params, **bt_kwargs)
        elif op == "walk_forward":
            if not sid:
                return "Supply strategy_id for walk_forward."
            grid = _decode_json_field(parameters.get("param_grid_json"), "param_grid_json") or [params or {}]
            result = walk_forward_strategy(
                sid,
                data,
                grid,
                cost_bps=float(parameters.get("cost_bps", 2.0) or 2.0),
                slippage_bps=float(parameters.get("slippage_bps", 1.0) or 1.0),
                periods_per_year=int(parameters.get("periods_per_year", 252) or 252),
            )
        else:
            return "Unsupported strategy_library operation."

        return json.dumps({"operation": op, "result": result}, ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError, ArithmeticError) as exc:
        return f"Strategy research unavailable: {exc}"


_OPS = [
    "coverage", "explain", "list", "search", "missing_data",
    "compare", "detect", "scan", "suitable", "backtest", "walk_forward",
]

TOOL = {
    "name": "strategy_library",
    "description": (
        "Read-only Comprehensive Trading Strategy Library covering 127 strategies across 8 categories "
        "(A: Price Action, B: SMC/ICT, C: Technical Indicators, D: Indian F&O, E: Global Forex, "
        "F: Gold & Commodities, G: Quantitative, H: Order Flow & HFT Research). "
        "Supports explaining logic/limitations, listing/searching/comparing strategies, identifying DATA_REQUIRED gaps, "
        "evaluating market regime suitability, detecting causal setups with full signal schema, running realistic "
        "transaction-cost backtests with leakage audits, and walk-forward validation. "
        "Strictly read-only research & simulation; never places live orders and never treats unvalidated setups as recommendations."
    ),
    "parameters": {
        "type": "OBJECT",
        "required": ["operation"],
        "properties": {
            "operation": {"type": "STRING", "enum": _OPS},
            "strategy_id": {"type": "STRING", "description": "Strategy ID from A01 to H16."},
            "strategy_ids": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "List of strategy IDs for compare or scan."},
            "category": {"type": "STRING", "description": "Optional category code A–H or category keyword."},
            "query": {"type": "STRING", "description": "Search keyword (e.g. 'london breakout', 'fair value gap', 'iron condor', 'kalman')."},
            "status": {"type": "STRING", "description": "Optional status filter (UNVALIDATED, PARTIAL, DATA_REQUIRED, VALIDATED)."},
            "regime": {"type": "STRING", "description": "Optional market regime filter."},
            "limit": {"type": "INTEGER"},
            "bars": {"type": "ARRAY", "items": {"type": "ARRAY", "items": {"type": "NUMBER"}}, "description": "Ascending [UTC epoch, open, high, low, close, volume] bars."},
            "data_json": {"type": "STRING", "description": "JSON object string containing bars, secondary_bars, option_chain, legs, bids/asks, etc."},
            "params_json": {"type": "STRING", "description": "JSON object string of strategy-specific parameters."},
            "context_json": {"type": "STRING", "description": "JSON object string of instrument, market, timeframe, data_source."},
            "param_grid_json": {"type": "STRING", "description": "JSON array of parameter dicts for walk_forward."},
            "cost_bps": {"type": "NUMBER"},
            "slippage_bps": {"type": "NUMBER"},
            "spread_bps": {"type": "NUMBER"},
            "tax_bps": {"type": "NUMBER"},
            "swap_annual_rate": {"type": "NUMBER"},
            "stop_loss_pct": {"type": "NUMBER"},
            "take_profit_pct": {"type": "NUMBER"},
            "trailing_stop_pct": {"type": "NUMBER"},
            "max_holding_bars": {"type": "INTEGER"},
            "initial_capital": {"type": "NUMBER"},
            "periods_per_year": {"type": "INTEGER"},
            "fill_at": {"type": "STRING", "enum": ["next_open", "next_close"]},
        },
    },
    "handler": run,
}
