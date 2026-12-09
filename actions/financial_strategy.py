"""Expose causal research operations through Sierra's action registry."""
import json

from core import financial_strategy as research

_OPERATIONS = {
    "technical_profile": (research.technical_profile, ("bars",), ("lookback", "recent", "features")),
    "backtest": (research.backtest, ("prices", "strategy"),
                 ("lookback", "fast", "threshold", "cost_bps", "slippage_bps")),
    "walk_forward": (research.walk_forward, ("prices", "strategy", "lookbacks", "train_bars", "test_bars"),
                     ("fast", "threshold", "cost_bps", "slippage_bps", "expanding")),
    "quote_metrics": (research.quote_metrics, ("bid", "ask", "bid_size", "ask_size"), ()),
    "factor_association": (research.factor_association, ("scores", "forward_returns"), ()),
}


def run(parameters):
    if not isinstance(parameters, dict):
        return "Supply a financial research operation and its input object."
    operation = parameters.get("operation")
    if not isinstance(operation, str) or operation not in _OPERATIONS:
        return "Unsupported operation. Only read-only indicators, historical simulations, and research metrics are available."
    fn, required, optional = _OPERATIONS[operation]
    fields = set(parameters) - {"operation"}
    if fields - set(required + optional):
        return "Unexpected parameters for this research operation."
    if not all(field in fields for field in required):
        return "Missing data: " + ", ".join(field for field in required if field not in fields)
    try:
        result = fn(*(parameters[field] for field in required),
                    **{field: parameters[field] for field in optional if field in fields})
        return json.dumps({"operation": operation, "input_source": "caller-supplied; verify provenance",
                           "result": result}, allow_nan=False)
    except (ValueError, ArithmeticError) as exc:
        return f"Research calculation unavailable: {exc}"


_NUMERIC = ("threshold", "cost_bps", "slippage_bps", "bid", "ask", "bid_size", "ask_size")
_INTEGERS = ("lookback", "recent", "fast", "train_bars", "test_bars")
_ARRAYS = ("prices", "scores", "forward_returns")

TOOL = {
    "name": "financial_strategy",
    "description": (
        "Run deterministic read-only financial research on sourced user inputs. "
        "technical_profile calculates OHLCV indicators including SMA, EMA, RSI, ATR, ADX, MACD, Bollinger, Keltner, Donchian, "
        "stochastic, bar-price VWAP proxy, OBV, money-flow index, relative volume and simple price patterns. "
        "backtest and walk_forward simulate long or cash with next-close fills, fees and slippage; use chronological closes and report benchmark and limitations. "
        "quote_metrics uses one top-of-book snapshot for spread, imbalance and microprice. "
        "factor_association measures matched historical factor scores versus subsequent returns. Outputs are research, never orders or forecasts."
    ),
    "parameters": {"type": "OBJECT", "required": ["operation"], "properties": {
        "operation": {"type": "STRING", "enum": list(_OPERATIONS)},
        "strategy": {"type": "STRING", "enum": list(research.STRATEGIES)},
        "bars": {"type": "ARRAY", "description": "Ascending [UTC epoch seconds, open, high, low, close, volume] arrays.",
                 "items": {"type": "ARRAY", "items": {"type": "NUMBER"}}},
        "features": {"type": "ARRAY", "items": {"type": "STRING"},
                     "description": "Optional output field names, such as sma, rsi_wilder, macd_12_26, or relative_volume. Omit for all."},
        "lookbacks": {"type": "ARRAY", "items": {"type": "INTEGER"}, "description": "Candidate lookbacks for walk-forward selection."},
        "expanding": {"type": "BOOLEAN", "description": "Expand training from a fixed origin instead of rolling a fixed-size window."},
        **{field: {"type": "NUMBER"} for field in _NUMERIC},
        **{field: {"type": "INTEGER"} for field in _INTEGERS},
        **{field: {"type": "ARRAY", "items": {"type": "NUMBER"}} for field in _ARRAYS},
    }},
    "handler": run,
}
