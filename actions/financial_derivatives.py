"""Route read-only derivatives calculations for the finance action registry."""
import json

from core import financial_derivatives as d

_REQUIRED_PRICING = ("spot","years","rate")
_OPERATIONS = {
    "implied_volatility": (d.implied_volatility, _REQUIRED_PRICING + ("strike","price"), ("kind","dividend")),
    "volatility_slice": (d.volatility_slice, _REQUIRED_PRICING + ("quotes",), ("kind","dividend")),
    "futures_basis": (d.futures_basis, _REQUIRED_PRICING + ("futures",), ("yield_rate",)),
    "option_payoff": (d.option_payoff, ("legs","terminal_prices"), ()),
}


def run(parameters):
    args = dict(parameters or {})
    operation = args.pop("operation", None)
    if not isinstance(operation,str) or operation not in _OPERATIONS:
        return "Unsupported derivatives research operation."
    fn, required, optional = _OPERATIONS[operation]
    if any(k not in required + optional for k in args) or not all(k in args for k in required):
        return "Supply only the required and optional inputs for this operation."
    try:
        return json.dumps({"operation":operation,"result":fn(**args)},allow_nan=False)
    except (ValueError, TypeError, ArithmeticError) as exc:
        return f"Derivatives calculation unavailable: {exc}"


TOOL = {
    "name":"financial_derivatives",
    "description":"Read-only research from supplied data: invert European BSM premiums to implied volatility; build an expiry-side IV slice and detect midpoint spread/convexity violations; calculate futures basis and theoretical cost-of-carry; evaluate multi-leg expiry P/L for explicitly supplied price scenarios. No claims of executable arbitrage or live orders.",
    "parameters":{"type":"OBJECT","required":["operation"],"properties":{
        "operation":{"type":"STRING","enum":list(_OPERATIONS)},
        **{k:{"type":"NUMBER"} for k in ("spot","strike","years","rate","price","dividend","futures","yield_rate")},
        "kind":{"type":"STRING","enum":["call","put"]},
        "quotes":{"type":"ARRAY","items":{"type":"ARRAY","items":{"type":"NUMBER"}},"description":"Rows of strike, bid, ask."},
        "terminal_prices":{"type":"ARRAY","items":{"type":"NUMBER"}},
        "legs":{"type":"ARRAY","items":{"type":"OBJECT","required":["kind","strike","premium","quantity"],"properties":{
            "kind":{"type":"STRING","enum":["call","put"]},
            **{k:{"type":"NUMBER"} for k in ("strike","premium","quantity")},
        }}},
    }},
    "handler":run,
}
