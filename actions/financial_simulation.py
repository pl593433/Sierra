"""Read-only virtual portfolio execution with explicit historical assumptions."""

import json

from core import financial_simulation as simulator

_OPERATIONS = {
    "rebalance": (simulator.rebalance_backtest, ("assets", "targets"), ()),
    "rebalance_with_actions": (simulator.rebalance_with_actions,
                               ("assets", "targets", "corporate_actions", "price_basis"), ()),
    "strategy": (simulator.strategy_backtest, ("assets", "strategy"), ("lookback", "rebalance_every", "top_assets")),
}

_EXECUTION = ("initial_cash", "max_participation", "commission_bps", "slippage_bps",
              "impact_bps", "order_lifetime", "recent")
_NUMBER = {"type": "NUMBER"}
_SERIES = {"type": "ARRAY", "items": _NUMBER}


def run(parameters):
    if not isinstance(parameters, dict):
        return "Supply named inputs for one read-only portfolio simulation."
    args = dict(parameters)
    operation = args.pop("operation", None)
    if not isinstance(operation, str) or operation not in _OPERATIONS:
        return "Unsupported operation. This tool only runs historical portfolio simulations."
    fn, required, optional = _OPERATIONS[operation]
    if set(args) - set(required + optional + _EXECUTION):
        return "Unexpected inputs. This tool cannot accept execution commands or credentials."
    missing = [name for name in required if name not in args]
    if missing:
        return "Missing data: " + ", ".join(missing)
    try:
        return json.dumps({"operation": operation, "input_source": "caller-supplied",
                           "result": fn(**args)}, allow_nan=False)
    except (ValueError, ArithmeticError) as exc:
        return f"Portfolio simulation unavailable: {exc}"


TOOL = {
    "name": "financial_simulation",
    "description": (
        "Run a read-only, multi-asset virtual cash account backtest on supplied matched "
        "historical OHLCV data. Rebalance uses timestamped long-only target weights. "
        "Strategy forms equal_weight, cross_sectional_momentum or inverse_volatility "
        "allocation signals. Signals use completed closes; fills use later opens "
        "with prior-volume caps, cash-constrained partial fills, costs and mark-to-market. "
        "Rebalance_with_actions accounts for supplied splits and dividend receivables on unadjusted bars. "
        "Outcomes are historical simulations, never trades or forecasts."
    ),
    "parameters": {"type": "OBJECT", "required": ["operation"], "properties": {
        "operation": {"type": "STRING", "enum": list(_OPERATIONS)},
        "assets": {"type": "ARRAY", "description": "Aligned assets in one currency, in target-weight order.",
                   "items": {"type": "OBJECT", "required": ["symbol", "bars"], "properties": {
                       "symbol": {"type": "STRING"},
                       "bars": {"type": "ARRAY", "items": _SERIES,
                                "description": "Ascending [UTC bar close epoch seconds, open, high, low, close, volume] rows."},
                   }}},
        "targets": {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["timestamp", "weights"],
                    "properties": {"timestamp": {"type": "INTEGER"},
                                   "weights": {**_SERIES, "description": "Long-only decimal weights in asset order, summing to at most one."}}}},
        "price_basis": {"type": "STRING", "enum": ["unadjusted"]},
        "corporate_actions": {"type": "ARRAY", "items": {"type": "OBJECT", "required": [
            "symbol", "ex_bar_timestamp", "ex_open_at", "known_at", "source"], "properties": {
                "symbol": {"type": "STRING"}, "source": {"type": "STRING"},
                **{key: {"type": "INTEGER", "description": "UTC epoch seconds."} for key in
                   ("ex_bar_timestamp", "ex_open_at", "known_at", "payout_bar_timestamp")},
                "split_ratio": _NUMBER, "cash_per_post_split_share": _NUMBER,
            }}},
        "strategy": {"type": "STRING", "enum": list(simulator._STRATEGIES)},
        "lookback": {"type": "INTEGER", "description": "Periods of history for momentum or inverse volatility."},
        "rebalance_every": {"type": "INTEGER", "description": "Number of bars between decision closes."},
        "top_assets": {"type": "INTEGER", "description": "Number of ranked assets for momentum."},
        **{key: _NUMBER for key in ("initial_cash", "commission_bps", "slippage_bps", "impact_bps")},
        "max_participation": {**_NUMBER, "description": "Maximum fraction of the previous completed bar's volume per asset and execution open."},
        "order_lifetime": {"type": "INTEGER", "description": "Maximum later opens to fill remaining target quantities before the plan expires."},
        "recent": {"type": "INTEGER", "description": "Maximum latest fills and close NAV rows to return, each capped at 100."},
    }},
    "handler": run,
}
