"""Expose read-only statement and peer analysis in Sierra."""
from core.financial_fundamentals import comparable_multiples, profile


def run(parameters):
    args = dict(parameters or {})
    op = args.pop("operation", None)
    try:
        if op == "statement_profile" and {"statement","as_of"} <= args.keys() <= {"statement","prior_statement","as_of"}:
            return profile(**args)
        if op == "comparables" and set(args) == {"peers","as_of"}:
            return comparable_multiples(**args)
    except (ValueError,ArithmeticError) as exc:
        return f"Foundation data or calculation unavailable: {exc}"
    return "Select statement_profile or comparables and provide sourced, dated inputs."


_NUM = {"type":"NUMBER"}
_TEXT = {"type":"STRING"}
_STMT = {"type":"OBJECT","required":["ticker","currency","source","period_end","published_at"],"properties":{
    **{k:_TEXT for k in ("ticker","currency","source","period_end","published_at")},
    **{k:_NUM for k in ("sales","cost_of_sales","income","operating_income","depreciation_amortization",
                        "operating_cash_flow","capital_expenditure","begin_assets","end_assets","begin_equity",
                        "end_equity","current_assets","current_liabilities","long_term_debt","total_debt","interest_expense","diluted_shares")},
    "issued_common_equity":{"type":"BOOLEAN"},
}}
_PEER_TEXT = ("ticker","currency","source","market_at","published_at")
_PEER_NUM = ("equity_value","debt","cash","ebitda","earnings","book_equity","sales")
_PEER = {"type":"OBJECT","required":[*_PEER_TEXT,*_PEER_NUM],"properties":{
    **{k:_TEXT for k in _PEER_TEXT},**{k:_NUM for k in _PEER_NUM},
}}
TOOL = {
    "name":"financial_fundamentals",
    "description":"Calculate margins, EPS, FCF, working capital, DuPont, and point-in-time annual Piotroski F-score; or market-date matched same-currency peer multiples. Supply verified statement sources/dates and matched annual inputs for F-score (income before extraordinary items). Research only, no data fetch or trading.",
    "parameters":{"type":"OBJECT","required":["operation","as_of"],"properties":{
        "operation":{"type":"STRING","enum":["statement_profile","comparables"]},
        "as_of":_TEXT,"statement":_STMT,"prior_statement":_STMT,
        "peers":{"type":"ARRAY","items":_PEER},
    }},"handler":run,
}
