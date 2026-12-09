"""Read-only pricing, volatility and payoff calculations on supplied inputs."""
import math

from core.financial_analysis import european_option, number, series


def implied_volatility(spot, strike, years, rate, price, kind="call", dividend=0):
    s, k, t, r, observed, q = (number(x, name) for x, name in zip(
        (spot,strike,years,rate,price,dividend),
        ("Spot","Strike","Years","Rate","Option price","Dividend yield")))
    if not 0 < s <= 1e12 or not 0 < k <= 1e12 or not 0 < t <= 100 or not -2 <= r <= 2 or not -2 <= q <= 2:
        raise ValueError("Use positive bounded spot, strike and maturity, and absolute decimal rates at most 2.")
    if kind not in {"call", "put"} or observed < 0:
        raise ValueError("Specify call or put and a non-negative price.")
    pv_spot, pv_strike = s * math.exp(-q * t), k * math.exp(-r * t)
    signed = (pv_spot - pv_strike) * (1 if kind == "call" else -1)
    lower, upper = max(0, signed), pv_spot if kind == "call" else pv_strike
    tol = max(math.ulp(max(abs(observed), lower)) * 8, 1e-10)
    if observed < lower - tol or observed >= upper:
        raise ValueError("The observed premium violates European no-arbitrage bounds.")
    if abs(observed - lower) <= tol:
        return {"implied_volatility": 0.0, "status": "lower_bound", "model_price": lower}
    low, high = 0, 8.0
    if european_option(s,k,t,r,high,kind,q)["price"] < observed:
        raise ValueError("Implied volatility exceeds the solver bracket (800%).")
    for _ in range(70):
        mid = (low+high)/2
        price_at_mid = european_option(s,k,t,r,mid,kind,q)["price"]
        if abs(price_at_mid-observed) <= tol:
            break
        if price_at_mid < observed:
            low = mid
        else:
            high = mid
    else:
        raise ValueError("Implied volatility did not converge at the requested premium precision.")
    return {"implied_volatility": mid, "status": "solved", "model_price": price_at_mid,
            "absolute_price_error": abs(price_at_mid-observed)}


def volatility_slice(spot, years, rate, quotes, kind="call", dividend=0):
    """Report per-strike midpoint IV and static-arbitrage diagnostics."""
    s, t, r, q = (number(x, name) for x,name in zip((spot, years, rate, dividend),
                                                       ("Spot","Years","Rate","Dividend")))
    if not 0 < s <= 1e12 or not 0 < t <= 100 or not -2 <= r <= 2 or not -2 <= q <= 2 or kind not in {"call", "put"}:
        raise ValueError("Use bounded spot, maturity and rates and choose call or put.")
    if not isinstance(quotes,list) or not 2 <= len(quotes) <= 250:
        raise ValueError("Supply 2–250 strike, bid, ask rows for one expiry and option side.")
    clean = []
    for quote in quotes:
        strike,bid,ask = series(quote,"Strike, bid and ask",3)
        if not 0 < strike <= 1e12 or not 0 <= bid <= ask <= 1e12:
            raise ValueError("Use a positive strike and ordered non-negative quotes.")
        clean.append((strike,bid,ask))
    clean.sort()
    if any(a[0] == b[0] for a,b in zip(clean,clean[1:])):
        raise ValueError("Option strikes must be unique within the slice.")
    rows = []
    for strike,bid,ask in clean:
        premium = (bid+ask)/2
        row = {"strike":strike, "bid":bid, "ask":ask, "mid": premium}
        try:
            row.update(implied_volatility(s,strike,t,r,premium,kind,q))
        except ValueError as exc:
            row.update(status="unavailable",reason=str(exc))
        rows.append(row)
    slopes = [(b["mid"]-a["mid"])/(b["strike"]-a["strike"]) for a,b in zip(rows,rows[1:])]
    discount = math.exp(-r*t)
    low,high = (-discount,0) if kind == "call" else (0,discount)
    return {"status":"indicative_midpoints", "rows":rows,
            "vertical_spread_bound_violations": sum(not low-1e-9 <= slope <= high+1e-9 for slope in slopes),
            "convexity_violations": sum(before > after+1e-9 for before,after in zip(slopes,slopes[1:])),
            "assumption":"One European expiry and option side. Diagnostic midpoint violations do not establish executable arbitrage."}


def futures_basis(spot, futures, years, rate, yield_rate=0):
    s, f, t, r, income = (number(x, name) for x, name in zip(
        (spot,futures,years,rate,yield_rate),("Spot","Futures","Years","Rate","Income yield")))
    if min(s,f,t) <= 0:
        raise ValueError("Spot, futures and maturity must be positive.")
    return {"basis_futures_minus_spot":f-s,"basis_fraction_of_spot":(f-s)/s,
            "annualized_log_carry":(math.log(f)-math.log(s))/t,
            "theoretical_forward":s*math.exp((r-income)*t),
            "assumption":"Constant continuously compounded financing and income yield, no daily-margin adjustment or transaction costs."}


def option_payoff(legs, terminal_prices):
    prices = series(terminal_prices,"Terminal prices")
    if min(prices) < 0 or not isinstance(legs,list) or not 1 <= len(legs) <= 32 or len(prices) > 250:
        raise ValueError("Provide at most 250 non-negative prices and 1–32 option legs.")
    positions = []
    for leg in legs:
        if not isinstance(leg,dict) or set(leg) != {"kind","strike","premium","quantity"}:
            raise ValueError("Each leg must specify kind, strike, premium and signed quantity.")
        kind = leg["kind"]
        strike,premium,quantity = (number(leg[k],k) for k in ("strike","premium","quantity"))
        if kind not in ("call","put") or strike <= 0 or premium < 0 or not quantity:
            raise ValueError("Use call or put, positive strike, non-negative premium, and nonzero quantity.")
        positions.append((1 if kind=="call" else -1,strike,premium,quantity))
    return {"status":"simulation","terminal_pnl":[
                {"terminal_price":s,"pnl":math.fsum(quantity*(max(0,sign*(s-strike))-premium)
                                                   for sign,strike,premium,quantity in positions)}
                for s in prices],
            "assumption":"Same-underlying options at common expiry. Quantities are signed underlying units; premiums are per unit. No fees, margin or early exercise."}
