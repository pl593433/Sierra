"""Nominal fixed-income research on supplied cash flows and discount curves."""
from bisect import bisect_left
import math

import numpy as np

from core.financial_analysis import number, series


def _maturities(values, minimum=1):
    years = series(values, "Maturities", minimum)
    if (len(years) > 200 or years[0] < 1 / 366 or years[-1] > 100
            or any(right - left < 1e-9 for left, right in zip(years, years[1:]))):
        raise ValueError("Provide distinct increasing maturities from one day to 100 years, up to 200 rows.")
    return years


def _flows(cashflows):
    if not isinstance(cashflows, list) or not 1 <= len(cashflows) <= 200:
        raise ValueError("Provide 1–200 ordered cash flows.")
    if any(not isinstance(row, list) or len(row) != 2 for row in cashflows):
        raise ValueError("Each cash flow must be [years, amount].")
    years = _maturities([row[0] for row in cashflows])
    amounts = [number(row[1], "Cash flow") for row in cashflows]
    if any(not 0 < amount <= 1e15 for amount in amounts):
        raise ValueError("Cash flows must be positive and at most 1e15.")
    return list(zip(years, amounts))


def _price(value):
    price = number(value, "Full price")
    if not 0 < price <= 1e15:
        raise ValueError("Full price must be positive and at most 1e15.")
    return price


def _curve_outputs(years, logs):
    discount = [math.exp(value) for value in logs]
    return {
        "maturities_years": years,
        "discount_factors": discount,
        "continuously_compounded_zero_rates": [-log / year for log, year in zip(logs, years)],
        "continuously_compounded_adjacent_forwards": [
            (left_log - right_log) / (right - left)
            for left, right, left_log, right_log in zip(years, years[1:], logs, logs[1:])
        ],
    }


def bootstrap_curve(instruments):
    """Solve one discount factor per distinct terminal maturity of known cash flows."""
    if not isinstance(instruments, list) or not 2 <= len(instruments) <= 200:
        raise ValueError("Provide 2–200 instruments in increasing final maturity order.")
    discounts = {}
    last = 0
    for instrument in instruments:
        if not isinstance(instrument, dict) or set(instrument) != {"full_price", "cashflows"}:
            raise ValueError("Each instrument needs full_price and cashflows.")
        cashflows, price = _flows(instrument["cashflows"]), _price(instrument["full_price"])
        maturity, terminal = cashflows[-1]
        if maturity - last < 1e-9:
            raise ValueError("Terminal maturities must strictly increase.")
        try:
            present_known = math.fsum(amount * discounts[year] for year, amount in cashflows[:-1])
        except KeyError as error:
            raise ValueError("Every earlier coupon time must match a previously solved maturity.") from error
        discount = (price - present_known) / terminal
        if not math.exp(-100) <= discount <= math.exp(100):
            raise ValueError("A price implied a nonpositive or unsupported discount factor.")
        discounts[maturity] = discount
        last = maturity
    result = _curve_outputs(list(discounts), [math.log(value) for value in discounts.values()])
    result["assumption"] = "Same-currency, same-settlement full prices and exact cash-flow times. No interpolation or data provenance inferred during bootstrap."
    return result


def _discount_logs(maturities, discounts):
    years = _maturities(maturities, 2)
    factors = series(discounts, "Discount factors", 2)
    if len(years) != len(factors) or any(not math.exp(-100) <= x <= math.exp(100) for x in factors):
        raise ValueError("Match each maturity to a positive, in-range discount factor.")
    return years, [math.log(x) for x in factors]


def curve_price(maturities, discount_factors, cashflows, shift_bps=0, full_price=None):
    """Discount explicit flows and measure parallel/key-rate risk or a fitted Z-spread."""
    years, log_discounts = _discount_logs(maturities, discount_factors)
    rows = _flows(cashflows)
    shift = number(shift_bps, "Parallel shift") / 10_000
    if not -1 <= shift <= 1 or rows[-1][0] > years[-1]:
        raise ValueError("Use a shift within 10,000 basis points and cash flows inside the curve horizon.")
    knots, logs = [0, *years], [0, *log_discounts]
    key_terms = [0.0] * len(knots)
    present = []
    for year, amount in rows:
        right = bisect_left(knots, year)
        left = right - 1
        weight_right = (year - knots[left]) / (knots[right] - knots[left])
        weight_left = 1 - weight_right
        base_log = logs[left] * weight_left + logs[right] * weight_right
        pv = amount * math.exp(base_log - shift * year)
        present.append((year, pv))
        key_terms[left] += pv * knots[left] * weight_left
        key_terms[right] += pv * knots[right] * weight_right
    value = math.fsum(pv for _, pv in present)
    result = {
        "full_present_value": value,
        "parallel_shift_bps": shift_bps,
        "effective_duration_years": math.fsum(key_terms) / value,
        "effective_convexity": math.fsum(year * year * pv for year, pv in present) / value,
        "parallel_dv01_first_order": math.fsum(key_terms) / 10_000,
        "key_rate_dv01_first_order": [{"years": year, "dv01": risk / 10_000}
                                       for year, risk in zip(years, key_terms[1:])],
        "assumption": "Log-linear discount factors anchored at time zero. Risk uses continuous zero-rate shifts, fixed cash flows, and no extrapolation. A Z-spread is not a default probability.",
    }
    if full_price is not None:
        target = _price(full_price)
        def spread_value(spread):
            return math.fsum(pv * math.exp(-spread * year) for year, pv in present)

        lo, hi = -2.0, 2.0
        if not spread_value(hi) <= target <= spread_value(lo):
            raise ValueError("Full price implies a Z-spread outside the supported interval.")
        for _ in range(70):
            mid = (lo + hi) / 2
            if spread_value(mid) > target:
                lo = mid
            else:
                hi = mid
        result["z_spread_bps"] = (lo + hi) * 5_000
    return result


def _loadings(years, decay):
    x = np.asarray(years) / decay
    slope = -np.expm1(-x) / x
    return slope, slope - np.exp(-x)


def fit_zero_curve(maturities, zero_rates, decay_years, secondary_decay_years=None, evaluate_maturities=None):
    """Estimate Nelson–Siegel or Svensson loadings at fixed caller-supplied decay(s)."""
    years = _maturities(maturities, 3)
    rates = series(zero_rates, "Continuous zero rates", 3)
    decay = number(decay_years, "First decay")
    secondary = number(secondary_decay_years, "Second decay") if secondary_decay_years is not None else None
    if (len(years) != len(rates) or max(map(abs, rates)) > 2 or not .001 <= decay <= 100
            or (secondary is not None and not .001 <= secondary <= 100)):
        raise ValueError("Match in-range continuous zero rates to maturities and supply bounded positive decays.")

    def design(points):
        slope, curvature = _loadings(points, decay)
        columns = [np.ones(len(points)), slope, curvature]
        if secondary is not None:
            columns.append(_loadings(points, secondary)[1])
        return np.column_stack(columns)

    matrix = design(years)
    if len(years) < matrix.shape[1] or np.linalg.cond(matrix) > 1e8:
        raise ValueError("The supplied tenors and decays do not identify independent model factors.")
    coefficients, _, rank, _ = np.linalg.lstsq(matrix, rates, rcond=None)
    if rank != matrix.shape[1]:
        raise ValueError("The specified curve factors are rank deficient.")
    residuals = np.asarray(rates) - matrix @ coefficients
    targets = _maturities(evaluate_maturities) if evaluate_maturities is not None else years
    fitted = design(targets) @ coefficients
    result = _curve_outputs(targets, [-year * rate for year, rate in zip(targets, fitted)])
    result.update(model="Nelson–Siegel" if secondary is None else "Nelson–Siegel–Svensson",
                  decay_years=decay, secondary_decay_years=secondary, coefficients=coefficients.tolist(),
                  in_sample_rate_rmse=float(np.sqrt(np.mean(residuals ** 2))),
                  evaluation_includes_extrapolation=targets[0] < years[0] or targets[-1] > years[-1],
                  assumption="Unweighted least squares on supplied continuous zero rates with fixed decay parameters. Static fit without empirical validation or parameter search.")
    return result
