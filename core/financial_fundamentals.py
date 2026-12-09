"""Reproducible fundamental calculations from explicit, dated statement inputs."""
from statistics import median
import re

from core.financial_analysis import number
from core.financial_calendar import iso_day

_MONEY_FIELDS = {
    "sales", "cost_of_sales", "income", "operating_income", "depreciation_amortization",
    "operating_cash_flow", "capital_expenditure", "begin_assets", "end_assets",
    "begin_equity", "end_equity", "current_assets", "current_liabilities",
    "long_term_debt", "total_debt", "interest_expense", "diluted_shares",
}
_NONNEGATIVE = {
    "sales", "cost_of_sales", "depreciation_amortization", "capital_expenditure",
    "begin_assets", "end_assets", "current_assets", "current_liabilities",
    "long_term_debt", "total_debt", "interest_expense", "diluted_shares",
}
_META = {"ticker", "currency", "source", "period_end", "published_at"}
_F_SCORE_FIELDS = {"sales","cost_of_sales","income","operating_cash_flow","begin_assets",
                   "end_assets","long_term_debt","current_assets","current_liabilities"}


def _name(value):
    if not isinstance(value,str) or not 0 < len(value.strip()) <= 160 or not value.isprintable():
        raise ValueError("Supply a non-empty, bounded identity or source.")
    return value.strip()


def _currency(value):
    value = _name(value).upper()
    if not re.fullmatch(r"[A-Z]{3}",value):
        raise ValueError("Currency must be a three-letter code.")
    return value


def _statement(data, cutoff):
    if not isinstance(data,dict) or set(data) - (_MONEY_FIELDS | _META | {"issued_common_equity"}) or not _META <= data.keys():
        raise ValueError("Statements require ticker, currency, source, period_end and published_at.")
    period, published = iso_day(data["period_end"]), iso_day(data["published_at"])
    if not period <= published <= cutoff:
        raise ValueError("Statement was not publicly available by the requested date.")
    fields = {}
    for key in data.keys() & _MONEY_FIELDS:
        value = number(data[key], key)
        if abs(value) > 1e24 or (key in _NONNEGATIVE and value < 0):
            raise ValueError(f"Invalid {key}. Check scale and sign convention.")
        fields[key] = value
    if "issued_common_equity" in data:
        if type(data["issued_common_equity"]) is not bool:
            raise ValueError("Common equity issuance must be supplied as a boolean.")
        fields["issued_common_equity"] = data["issued_common_equity"]
    return fields, {"ticker":_name(data["ticker"]).upper(),"currency":_currency(data["currency"]),
                    "period_end":period.isoformat(),"published_at":published.isoformat(),"source":_name(data["source"])}


def _ratio(numerator, denominator):
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return numerator / denominator


def _difference(left, right):
    return left-right if left is not None and right is not None else None


def _mean_begin_end(statement, field):
    begin, end = statement.get("begin_"+field), statement.get("end_"+field)
    return (begin + end) / 2 if begin is not None and end is not None else None


def _profile(data):
    sales, income = data.get("sales"), data.get("income")
    assets, equity = _mean_begin_end(data,"assets"), _mean_begin_end(data,"equity")
    profit_margin = _ratio(income,sales)
    turnover, multiplier = _ratio(sales,assets), _ratio(assets,equity)
    return {
        "gross_margin":_ratio(_difference(sales,data.get("cost_of_sales")),sales),
        "operating_margin":_ratio(data.get("operating_income"),sales),
        "net_margin":profit_margin,
        "ebitda":sum(data[k] for k in ("operating_income","depreciation_amortization"))
                 if {"operating_income","depreciation_amortization"} <= data.keys() else None,
        "diluted_eps":_ratio(income,data.get("diluted_shares")),
        "free_cash_flow":_difference(data.get("operating_cash_flow"),data.get("capital_expenditure")),
        "roe_on_average_equity":_ratio(income,equity),
        "roa_on_average_assets":_ratio(income,assets),
        "debt_to_equity":_ratio(data.get("total_debt"),data.get("end_equity")),
        "interest_coverage":_ratio(data.get("operating_income"),data.get("interest_expense")),
        "working_capital":_difference(data.get("current_assets"),data.get("current_liabilities")),
        "current_ratio":_ratio(data.get("current_assets"),data.get("current_liabilities")),
        "asset_turnover":turnover,
        "accruals_fraction_of_average_assets":_ratio(_difference(income,data.get("operating_cash_flow")),assets),
        "dupont": {"net_margin":profit_margin,"asset_turnover":turnover,"equity_multiplier":multiplier,
                   "implied_roe":profit_margin*turnover*multiplier
                   if None not in (profit_margin,turnover,multiplier) else None},
    }


def _f_score(current, prior):
    required = _F_SCORE_FIELDS | {"issued_common_equity"}
    if not required <= current.keys() or not _F_SCORE_FIELDS <= prior.keys():
        return {"status":"data_unavailable","missing_current":sorted(required-current.keys()),
                "missing_prior":sorted(_F_SCORE_FIELDS-prior.keys())}
    def signals(fields):
        assets = _mean_begin_end(fields,"assets")
        return (_ratio(fields["income"],fields["begin_assets"]),
                _ratio(fields["operating_cash_flow"],fields["begin_assets"]),
                _ratio(fields["long_term_debt"],assets),
                _ratio(fields["current_assets"],fields["current_liabilities"]),
                _ratio(fields["sales"]-fields["cost_of_sales"],fields["sales"]),
                _ratio(fields["sales"],assets))
    roa,cfo,leverage,liquidity,margin,turnover = signals(current)
    prev_roa, _, prev_leverage, prev_liquidity, prev_margin, prev_turnover = signals(prior)
    if None in (roa,cfo,leverage,liquidity,margin,turnover,prev_roa,prev_leverage,prev_liquidity,prev_margin,prev_turnover):
        return {"status":"data_unavailable","reason":"Undefined asset, sales or current-liability denominators."}
    flags = {"positive_roa":roa>0,"positive_operating_cash_flow":cfo>0,
             "improving_roa":roa>prev_roa,"cash_flow_exceeds_income":cfo>roa,
             "declining_leverage":leverage<prev_leverage,"improving_liquidity":liquidity>prev_liquidity,
             "no_common_equity_issuance":not current["issued_common_equity"],
             "improving_gross_margin":margin>prev_margin,"improving_turnover":turnover>prev_turnover}
    return {"status":"calculated","score":sum(flags.values()),"components":flags}


def profile(statement, as_of, prior_statement=None):
    cutoff = iso_day(as_of)
    data, identity = _statement(statement,cutoff)
    result = {"statement":identity,"as_of":as_of,"ratios":_profile(data),
              "limitation":"Caller supplied, currency amounts must share a scale; earnings and cash-flow measures are not forecasts."}
    if prior_statement is not None:
        old, old_identity = _statement(prior_statement,cutoff)
        gap = (iso_day(identity["period_end"])-iso_day(old_identity["period_end"])).days
        if not 330 <= gap <= 400 or any(identity[k] != old_identity[k] for k in ("ticker","currency")):
            raise ValueError("Year-over-year analysis requires adjacent annual statements for the same ticker and currency.")
        result.update(prior_statement=old_identity,
                      revenue_growth=_ratio(_difference(data.get("sales"),old.get("sales")),old.get("sales")),
                      piotroski=_f_score(data,old))
    return result


_COMPS = {"ticker","currency","source","market_at","published_at","equity_value","debt","cash",
          "ebitda","earnings","book_equity","sales"}


def comparable_multiples(peers, as_of):
    cutoff = iso_day(as_of)
    if not isinstance(peers,list) or not 2 <= len(peers) <= 80:
        raise ValueError("Supply 2–80 explicit comparable-company rows.")
    result, seen, currency, market_at = [], set(), None, None
    for row in peers:
        if not isinstance(row,dict) or set(row) != _COMPS:
            raise ValueError("Supply peer identity, dates, valuation inputs and denominators.")
        name, unit, source = _name(row["ticker"]).upper(),_currency(row["currency"]),_name(row["source"])
        quoted = iso_day(row["market_at"])
        if name in seen or not iso_day(row["published_at"]) <= quoted <= cutoff:
            raise ValueError("Comparable tickers must be unique and statements known on the quote date.")
        if currency is not None and (currency != unit or market_at != quoted):
            raise ValueError("Compare peers in a common currency on the same market date.")
        seen.add(name)
        currency,market_at = unit,quoted
        values = {k:number(row[k],k) for k in ("equity_value","debt","cash","ebitda","earnings","book_equity","sales")}
        if values["equity_value"] <= 0 or min(values["debt"],values["cash"]) < 0 or any(abs(v)>1e24 for v in values.values()):
            raise ValueError("Invalid peer valuation inputs.")
        equity = values["equity_value"]
        ev = equity+values["debt"]-values["cash"]
        result.append({"ticker":name,"source":source,"published_at":row["published_at"],"enterprise_value":ev,
                       "pe":_ratio(equity,values["earnings"]),"pb":_ratio(equity,values["book_equity"]),
                       "ps":_ratio(equity,values["sales"]),"ev_ebitda":_ratio(ev,values["ebitda"]) if ev>0 else None})
    medians = {}
    for key in ("pe","pb","ps","ev_ebitda"):
        available = [row[key] for row in result if row[key] is not None]
        medians[key] = {"median":median(available) if available else None,"sample_count":len(available)}
    return {"currency":currency,"market_at":market_at.isoformat(),"peers":result,"group_medians":medians,
            "limitation":"Caller-selected comparable peers. Enterprise value is equity value plus debt minus cash; other claims and accounting adjustments are not inferred."}
