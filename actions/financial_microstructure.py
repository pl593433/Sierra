"""Read-only level-two book and signed-flow research tool."""
import json
from core import financial_microstructure as m

_OPS = {
    "depth_snapshot":(m.depth_snapshot,{"bids","asks"},{"top","simulation_side","quantity"}),
    "replay_depth":(m.replay_depth,{"bids","asks","snapshot_sequence","events"},{"top","recent"}),
    "trade_flow":(m.trade_flow,{"trades","quotes"},{"max_quote_age_ms","horizon_ms","price_bin"}),
}


def run(parameters):
    args=dict(parameters or {})
    op=args.pop("operation",None)
    if not isinstance(op,str) or op not in _OPS:
        return "Choose a supported read-only microstructure calculation."
    fn,required,optional=_OPS[op]
    if not required <= args.keys() <= required|optional:
        return "Supply only the required or optional inputs for the selected calculation."
    try:
        return json.dumps(fn(**args),allow_nan=False)
    except (ValueError,ArithmeticError,TypeError) as exc:
        return f"Microstructure calculation unavailable: {exc}"


_ROW = {"type":"ARRAY","items":{"type":"NUMBER"}}
# Keep mixed numeric and text structures explicit for provider schema validation:
# submit trades and changes as arrays of objects and convert at the boundary.
def _dispatch(parameters):
    args=dict(parameters or {})
    try:
        if "trades" in args:
            args["trades"]=[[r["utc_ms"],r["price"],r["quantity"],r.get("side")] for r in args["trades"]]
        if "events" in args:
            args["events"]=[{"utc_ms":e["utc_ms"],"sequence":e["sequence"],"changes":[
                [r["side"],r["price"],r["quantity"]] for r in e["changes"]]} for e in args["events"]]
    except (KeyError,TypeError):
        return "Trade or book update fields are invalid."
    return run(args)


_CHANGE={"type":"OBJECT","required":["side","price","quantity"],"properties":{
    "side":{"type":"STRING","enum":["bid","ask"]},
    "price":{"type":"NUMBER"},"quantity":{"type":"NUMBER"},
}}
_TOOL_TRADE={"type":"OBJECT","required":["utc_ms","price","quantity"],"properties":{
    "utc_ms":{"type":"INTEGER"},"price":{"type":"NUMBER"},"quantity":{"type":"NUMBER"},
    "side":{"type":"STRING","enum":["buy","sell","unknown"]},
}}
TOOL={
    "name":"financial_microstructure",
    "description":"Analyze sourced L2 depth, replay contiguous absolute level updates, or estimate signed trade flow, volume bins and effective/retrospective spreads. All walks are hypothetical, all quote/trade timestamps UTC epoch milliseconds. No network or broker execution.",
    "parameters":{"type":"OBJECT","required":["operation"],"properties":{
        "operation":{"type":"STRING","enum":list(_OPS)},
        **{k:{"type":"ARRAY","items":_ROW,"description":d} for k,d in (
            ("bids","Price and displayed quantity rows."),("asks","Price and displayed quantity rows."),
            ("quotes","Strictly ascending UTC epoch millisecond, bid and ask rows."))},
        "events":{"type":"ARRAY","items":{"type":"OBJECT","required":["utc_ms","sequence","changes"],"properties":{
            "utc_ms":{"type":"INTEGER"},"sequence":{"type":"INTEGER"},
            "changes":{"type":"ARRAY","items":_CHANGE},
        }}},
        "trades":{"type":"ARRAY","items":_TOOL_TRADE},
        "simulation_side":{"type":"STRING","enum":["buy","sell"]},
        **{k:{"type":"INTEGER"} for k in ("top","recent","snapshot_sequence","max_quote_age_ms","horizon_ms")},
        **{k:{"type":"NUMBER"} for k in ("quantity","price_bin")},
    }},
    "handler":_dispatch,
}
