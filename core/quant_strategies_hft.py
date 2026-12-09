"""Quantitative strategy mathematics and strictly offline market microstructure / HFT research."""

from __future__ import annotations

import math

import numpy as np

from core.financial_analysis import number, series
from core.financial_distributions import integer, positive
from core.financial_statistics import _ranks
from core.quant_core_math import _rect_matrix


# ── Domain 16: Quantitative Strategy Mathematics ──────────────────────────────

def pairs_spread_ou(series_y: list[float], series_x: list[float], dt: float = 1.0) -> dict:
    """Estimate OLS hedge ratio, spread, Ornstein-Uhlenbeck parameters, and half-life."""
    y = np.asarray(series(series_y, "Series Y", 12), dtype=float)
    x = np.asarray(series(series_x, "Series X", len(y)), dtype=float)
    if len(x) != len(y):
        raise ValueError("Series Y and X must have equal length.")
    dt_v = positive(dt, "Time step dt")
    design = np.column_stack((np.ones(len(x)), x))
    coef, _, _, _ = np.linalg.lstsq(design, y, rcond=None)
    alpha, beta = float(coef[0]), float(coef[1])
    spread = y - (alpha + beta * x)

    # AR(1): S_{t+1} = c + phi S_t + eps_t -> OU mapping
    s_prev = spread[:-1]
    s_next = spread[1:]
    ar_design = np.column_stack((np.ones(len(s_prev)), s_prev))
    ar_c, _, _, _ = np.linalg.lstsq(ar_design, s_next, rcond=None)
    c, phi = float(ar_c[0]), float(ar_c[1])
    resid = s_next - ar_design @ ar_c
    sd_eps = float(np.std(resid, ddof=2))
    mean_rev = 0.0 < phi < 1.0
    if mean_rev:
        kappa = -math.log(phi) / dt_v
        theta = c / (1.0 - phi)
        half_life = math.log(2.0) / kappa
        sigma_ou = sd_eps * math.sqrt(-2.0 * math.log(phi) / (dt_v * (1.0 - phi * phi)))
    else:
        kappa = theta = half_life = sigma_ou = None

    sd_spread = float(np.std(spread, ddof=1))
    z_score = float((spread[-1] - spread.mean()) / sd_spread) if sd_spread > 0 else 0.0
    return {
        "intercept": alpha,
        "hedge_ratio": beta,
        "ar1_phi": phi,
        "mean_reverting": mean_rev,
        "ou_kappa": kappa,
        "ou_theta": theta,
        "ou_sigma": sigma_ou,
        "half_life": half_life,
        "latest_z_score": z_score,
        "status": "research_only",
    }


def factor_neutralize(signals: list[float], exposures: list[list[float]], standardize: bool = True) -> dict:
    """Orthogonalize cross-sectional signals against factor exposures (plus intercept)."""
    s = np.asarray(series(signals, "Signals", 4), dtype=float)
    f = _rect_matrix(exposures, "Factor exposures", max_rows=len(s), max_cols=16)
    if f.shape[0] != len(s):
        raise ValueError("Exposures rows must match signals length.")
    design = np.column_stack((np.ones(len(s)), f))
    coef, _, _, _ = np.linalg.lstsq(design, s, rcond=None)
    neutral = s - design @ coef
    resid_norm = float(np.linalg.norm(neutral))
    if resid_norm <= 1e-12 * max(1.0, float(np.linalg.norm(s))):
        return {
            "neutralized_signals": [0.0] * len(s),
            "residual_exposure_norm": 0.0,
            "standardized": False,
        }
    if standardize:
        sd = float(np.std(neutral, ddof=1))
        if sd > 1e-12:
            neutral = (neutral - neutral.mean()) / sd
    fc = f - f.mean(axis=0)
    f_norm = np.maximum(np.linalg.norm(fc, axis=0), 1e-12)
    max_corr = float(np.max(np.abs(fc.T @ neutral) / (f_norm * float(np.linalg.norm(neutral)))))
    return {
        "neutralized_signals": neutral.tolist(),
        "residual_exposure_norm": max_corr,
        "standardized": bool(standardize),
    }


def alpha_decay_profile(signal_series: list[list[float]], forward_returns_horizons: list[list[float]]) -> dict:
    """Measure cross-sectional Pearson IC and Spearman Rank IC across multiple forecast horizons."""
    sig_mat = _rect_matrix(signal_series, "Signals (T x N)", max_rows=1000, max_cols=128)
    t_len, n_assets = sig_mat.shape
    if n_assets < 4:
        raise ValueError("Cross-sectional IC requires at least 4 assets.")
    # forward_returns_horizons: list of H flattened (T x N) or (T x N) per horizon -> accept list[list[list[float]]] or 1 horizon T x N
    if isinstance(forward_returns_horizons, list) and forward_returns_horizons and isinstance(forward_returns_horizons[0][0], (int, float)):
        horizons = [forward_returns_horizons]
    else:
        horizons = forward_returns_horizons

    profile = []
    for h_idx, h_mat_raw in enumerate(horizons, 1):
        ret_mat = _rect_matrix(h_mat_raw, f"Horizon {h_idx} returns", max_rows=t_len, max_cols=n_assets)
        if ret_mat.shape != (t_len, n_assets):
            raise ValueError("Each horizon return matrix must match signal shape (T x N).")
        ics, rank_ics = [], []
        for t in range(t_len):
            sv, rv = sig_mat[t], ret_mat[t]
            sc, rc = sv - sv.mean(), rv - rv.mean()
            denom = math.sqrt(float((sc @ sc) * (rc @ rc)))
            if denom > 1e-16:
                ics.append(float(sc @ rc) / denom)
            rs, rr = _ranks(sv), _ranks(rv)
            rsc, rrc = rs - rs.mean(), rr - rr.mean()
            rdenom = math.sqrt(float((rsc @ rsc) * (rrc @ rrc)))
            if rdenom > 1e-16:
                rank_ics.append(float(rsc @ rrc) / rdenom)
        profile.append({
            "horizon": h_idx,
            "mean_ic": float(np.mean(ics)) if ics else 0.0,
            "mean_rank_ic": float(np.mean(rank_ics)) if rank_ics else 0.0,
            "periods": len(ics),
        })
    return {"horizon_profile": profile, "status": "research_only"}


def strategy_capacity_estimate(annual_vol: float, adv_dollars: float, gross_alpha: float,
                               impact_coeff: float = 0.5, participation_cap: float = 0.1) -> dict:
    """Square-root impact model capacity bound where impact cost equals gross alpha."""
    vol = positive(annual_vol, "Annual volatility")
    adv = positive(adv_dollars, "Average daily dollar volume")
    alpha = positive(gross_alpha, "Annual gross alpha")
    y = positive(impact_coeff, "Impact coefficient Y")
    cap = number(participation_cap, "Participation cap")
    if not 0.0 < cap <= 1.0:
        raise ValueError("Participation cap must lie in (0, 1].")
    daily_vol = vol / math.sqrt(252.0)
    # Daily cost ~ Y * daily_vol * sqrt(Q / ADV) => max Q where cost <= alpha_daily (approx alpha / 252)
    daily_alpha = alpha / 252.0
    max_order_impact = adv * ((daily_alpha / (y * daily_vol)) ** 2)
    max_order_part = adv * cap
    return {
        "max_daily_trade_impact_bound": max_order_impact,
        "max_daily_trade_participation_bound": max_order_part,
        "binding_daily_capacity": min(max_order_impact, max_order_part),
        "assumptions": "Square-root impact law on single-day turnover; research estimate only.",
    }


# ── Domain 17: Market Microstructure and HFT Mathematics ──────────────────────

def queueing_metrics(arrival_rate: float, service_rate: float, servers: int = 1) -> dict:
    """M/M/1 and M/M/c queue utilization, Erlang-C wait probability, L_q, and W_q."""
    lam = positive(arrival_rate, "Arrival rate lambda")
    mu = positive(service_rate, "Service rate mu")
    c = integer(servers, 1, 64, "Servers c")
    rho = lam / (c * mu)
    if rho >= 1.0:
        return {"servers": c, "utilization": rho, "stable": False, "reason": "Arrival rate >= total service capacity."}
    a = lam / mu
    if c == 1:
        p_wait = rho
        lq = (rho * rho) / (1.0 - rho)
    else:
        sum_terms = sum((a ** k) / math.factorial(k) for k in range(c))
        last_term = ((a ** c) / math.factorial(c)) * (1.0 / (1.0 - rho))
        p0 = 1.0 / (sum_terms + last_term)
        p_wait = last_term * p0
        lq = p_wait * rho / (1.0 - rho)
    wq = lq / lam
    return {
        "servers": c,
        "utilization": rho,
        "stable": True,
        "erlang_c_wait_prob": p_wait,
        "expected_queue_length": lq,
        "expected_wait_time": wq,
        "expected_system_time": wq + 1.0 / mu,
    }


def orderbook_imbalance_ofi(
    bid_price: float, bid_size: float, ask_price: float, ask_size: float,
    prev_bid_price: float | None = None, prev_bid_size: float | None = None,
    prev_ask_price: float | None = None, prev_ask_size: float | None = None,
) -> dict:
    """Top-of-book microprice, queue imbalance, and Cont-Kukanov-Stoikov OFI."""
    bp, bs = positive(bid_price, "Bid price"), number(bid_size, "Bid size")
    ap, asz = positive(ask_price, "Ask price"), number(ask_size, "Ask size")
    if bp >= ap or bs < 0 or asz < 0 or (bs + asz) <= 0:
        raise ValueError("Require 0 < bid < ask and positive combined top-of-book size.")
    imbalance = (bs - asz) / (bs + asz)
    microprice = (bp * asz + ap * bs) / (bs + asz)
    out = {
        "mid_price": 0.5 * (bp + ap),
        "spread": ap - bp,
        "queue_imbalance": imbalance,
        "microprice": microprice,
    }
    if None not in (prev_bid_price, prev_bid_size, prev_ask_price, prev_ask_size):
        pbp, pbs = positive(prev_bid_price, "Prev bid price"), number(prev_bid_size, "Prev bid size")
        pap, pas = positive(prev_ask_price, "Prev ask price"), number(prev_ask_size, "Prev ask size")
        e_b = bs if bp > pbp else (bs - pbs if bp == pbp else -pbs)
        e_a = -pas if ap > pap else (asz - pas if ap == pap else asz)
        out["order_flow_imbalance"] = e_b - e_a
    return out


def microstructure_liquidity_metrics(metric: str, **kwargs) -> dict:
    """Roll spread, Kyle lambda, Amihud illiquidity, VPIN, or Hayashi-Yoshida async covariance."""
    if metric == "roll_spread":
        if not kwargs.get("prices"):
            return {"status": "DATA_REQUIRED", "reason": "Historical transaction prices required for Roll spread."}
        p = np.asarray(series(kwargs["prices"], "Prices", 6), dtype=float)
        dp = np.diff(p)
        cov1 = float(np.cov(dp[1:], dp[:-1], ddof=1)[0, 1])
        spread = 2.0 * math.sqrt(-cov1) if cov1 < 0 else 0.0
        return {"metric": metric, "lag1_autocovariance": cov1, "roll_effective_spread": spread}

    if metric == "kyle_lambda":
        if not kwargs.get("price_changes") or not kwargs.get("signed_volumes"):
            return {"status": "DATA_REQUIRED", "reason": "price_changes and signed_volumes required for Kyle lambda."}
        dp = np.asarray(series(kwargs["price_changes"], "Price changes", 5), dtype=float)
        q = np.asarray(series(kwargs["signed_volumes"], "Signed volumes", len(dp)), dtype=float)
        if len(dp) != len(q):
            raise ValueError("price_changes and signed_volumes must match length.")
        x = np.column_stack((np.ones(len(q)), q))
        coef, _, _, _ = np.linalg.lstsq(x, dp, rcond=None)
        resid = dp - x @ coef
        return {"metric": metric, "intercept": float(coef[0]), "kyle_lambda": float(coef[1]), "residual_sd": float(np.std(resid, ddof=2))}

    if metric == "amihud_illiquidity":
        if not kwargs.get("returns") or not kwargs.get("dollar_volumes"):
            return {"status": "DATA_REQUIRED", "reason": "returns and positive dollar_volumes required for Amihud."}
        r = np.asarray(series(kwargs["returns"], "Returns", 3), dtype=float)
        dv = np.asarray(series(kwargs["dollar_volumes"], "Dollar volumes", len(r)), dtype=float)
        if len(r) != len(dv) or np.any(dv <= 0):
            raise ValueError("Matched returns and positive dollar_volumes required.")
        ratios = np.abs(r) / dv
        return {"metric": metric, "amihud_illiquidity": float(np.mean(ratios)), "observations": len(r)}

    if metric == "vpin":
        if not kwargs.get("bucket_buy_vols") or not kwargs.get("bucket_sell_vols"):
            return {"status": "DATA_REQUIRED", "reason": "Volume-bucketed buy and sell volumes required for VPIN."}
        vb = np.asarray(series(kwargs["bucket_buy_vols"], "Buy bucket vols", 2), dtype=float)
        vs = np.asarray(series(kwargs["bucket_sell_vols"], "Sell bucket vols", len(vb)), dtype=float)
        if len(vb) != len(vs) or np.any(vb < 0) or np.any(vs < 0) or np.any(vb + vs <= 0):
            raise ValueError("Matched non-negative bucket volumes required.")
        vpin_val = float(np.sum(np.abs(vb - vs)) / np.sum(vb + vs))
        return {"metric": metric, "vpin": vpin_val, "buckets": len(vb)}

    if metric == "hayashi_yoshida":
        for k in ("times1", "values1", "times2", "values2"):
            if not kwargs.get(k):
                return {"status": "DATA_REQUIRED", "reason": "Asynchronous observation timestamps and levels required."}
        t1 = np.asarray(series(kwargs["times1"], "Times 1", 3), dtype=float)
        v1 = np.asarray(series(kwargs["values1"], "Values 1", len(t1)), dtype=float)
        t2 = np.asarray(series(kwargs["times2"], "Times 2", 3), dtype=float)
        v2 = np.asarray(series(kwargs["values2"], "Values 2", len(t2)), dtype=float)
        if np.any(np.diff(t1) <= 0) or np.any(np.diff(t2) <= 0) or len(t1) != len(v1) or len(t2) != len(v2):
            raise ValueError("Strictly increasing timestamps with matching value lengths required.")
        dv1, dv2 = np.diff(v1), np.diff(v2)
        cov_hy = 0.0
        for i in range(len(dv1)):
            a0, a1 = t1[i], t1[i + 1]
            for j in range(len(dv2)):
                b0, b1 = t2[j], t2[j + 1]
                if max(a0, b0) < min(a1, b1):
                    cov_hy += float(dv1[i] * dv2[j])
        var1 = float(np.sum(dv1 * dv1))
        var2 = float(np.sum(dv2 * dv2))
        corr_hy = cov_hy / math.sqrt(var1 * var2) if var1 > 0 and var2 > 0 else 0.0
        return {"metric": metric, "hy_covariance": cov_hy, "hy_correlation": max(-1.0, min(1.0, corr_hy))}

    raise ValueError("Metric must be roll_spread, kyle_lambda, amihud_illiquidity, vpin, or hayashi_yoshida.")


def almgren_chriss(
    total_shares: float,
    horizon: float,
    steps: int,
    volatility: float,
    eta_temp: float,
    gamma_perm: float = 0.0,
    risk_aversion: float = 1e-6,
) -> dict:
    """Almgren-Chriss (2001) optimal execution schedule, expected shortfall, and variance."""
    x0 = positive(total_shares, "Total shares")
    t_h = positive(horizon, "Horizon T")
    n = integer(steps, 2, 500, "Steps N")
    sigma = positive(volatility, "Price volatility")
    eta = positive(eta_temp, "Temporary impact eta")
    gam = number(gamma_perm, "Permanent impact gamma")
    lam = number(risk_aversion, "Risk aversion lambda")
    if gam < 0 or lam < 0:
        raise ValueError("Permanent impact and risk aversion must be non-negative.")

    tau = t_h / n
    eta_tilde = eta - 0.5 * gam * tau
    if eta_tilde <= 0:
        eta_tilde = eta * 0.5
    kappa_sq = (lam * sigma * sigma) / eta_tilde
    kappa = math.sqrt(kappa_sq) if kappa_sq > 0 else 0.0

    holdings = []
    trades = []
    if kappa * t_h < 1e-6:
        holdings = [x0 * (1.0 - j / n) for j in range(n + 1)]
    else:
        denom = math.sinh(kappa * t_h)
        holdings = [x0 * math.sinh(kappa * (t_h - j * tau)) / denom for j in range(n + 1)]
    trades = [holdings[j] - holdings[j + 1] for j in range(n)]

    exp_cost = 0.5 * gam * x0 * x0 + eta_tilde * sum((tr * tr) / tau for tr in trades)
    var_cost = (sigma * sigma) * tau * sum(h * h for h in holdings[1:])
    return {
        "status": "simulation_only",
        "holdings_trajectory": holdings,
        "trade_schedule": trades,
        "expected_implementation_shortfall": exp_cost,
        "execution_variance": var_cost,
        "execution_std": math.sqrt(max(0.0, var_cost)),
    }


def avellaneda_stoikov(
    mid_price: float,
    inventory: float,
    risk_aversion: float,
    volatility: float,
    time_remaining: float,
    order_intensity_k: float,
) -> dict:
    """Avellaneda-Stoikov (2008) reservation price and optimal market-making quotes (research only)."""
    s = positive(mid_price, "Mid price")
    q = number(inventory, "Signed inventory")
    gamma = positive(risk_aversion, "Risk aversion gamma")
    sigma = positive(volatility, "Volatility sigma")
    tau = number(time_remaining, "Time remaining T - t")
    k = positive(order_intensity_k, "Order book decay k")
    if tau < 0:
        raise ValueError("Time remaining must be non-negative.")
    reservation = s - q * gamma * (sigma * sigma) * tau
    half_spread = 0.5 * gamma * (sigma * sigma) * tau + (1.0 / gamma) * math.log1p(gamma / k)
    return {
        "status": "simulation_only",
        "mid_price": s,
        "reservation_price": reservation,
        "optimal_spread": 2.0 * half_spread,
        "bid_quote": reservation - half_spread,
        "ask_quote": reservation + half_spread,
    }


def momentum_carry_rank(
    asset_returns_matrix: list[list[float]],
    lookback: int = 12,
    forwards: list[float] | None = None,
    spots: list[float] | None = None,
) -> dict:
    """Cross-sectional momentum, optional carry/roll yield, z-score signal, and neutral weights."""
    mat = _rect_matrix(asset_returns_matrix, "Asset returns matrix", max_rows=2000, max_cols=128)
    n_obs, n_assets = mat.shape
    if n_assets < 2:
        raise ValueError("At least 2 assets are required for cross-sectional ranking.")
    lb = integer(lookback, 1, n_obs, "Lookback")
    window = mat[-lb:, :]
    if np.any(window <= -1.0):
        raise ValueError("Simple returns must exceed -100%.")
    mom = np.prod(1.0 + window, axis=0) - 1.0
    mom_std = float(np.std(mom, ddof=0))
    mom_z = (mom - np.mean(mom)) / mom_std if mom_std > 1e-12 else np.zeros(n_assets)

    carry = None
    carry_z = None
    combined_z = mom_z
    if forwards is not None or spots is not None:
        if forwards is None or spots is None:
            raise ValueError("Both forwards and spots are required when computing carry.")
        f = np.asarray(series(forwards, "Forwards", n_assets), dtype=float)
        s = np.asarray(series(spots, "Spots", n_assets), dtype=float)
        if len(f) != n_assets or len(s) != n_assets:
            raise ValueError("Forwards and spots must match number of assets.")
        if np.any(f <= 0.0) or np.any(s <= 0.0):
            raise ValueError("Forwards and spots must be positive.")
        carry = (s - f) / f
        c_std = float(np.std(carry, ddof=0))
        carry_z = (carry - np.mean(carry)) / c_std if c_std > 1e-12 else np.zeros(n_assets)
        combined_z = 0.5 * mom_z + 0.5 * carry_z

    order = np.argsort(-combined_z)
    ranks = [0] * n_assets
    for rank_idx, asset_idx in enumerate(order, start=1):
        ranks[int(asset_idx)] = rank_idx
    demeaned = combined_z - np.mean(combined_z)
    l1 = float(np.sum(np.abs(demeaned)))
    weights = (demeaned / l1).tolist() if l1 > 1e-12 else [0.0] * n_assets

    return {
        "status": "research_only",
        "lookback": lb,
        "momentum_returns": [float(v) for v in mom],
        "momentum_z": [float(v) for v in mom_z],
        "carry_yields": [float(v) for v in carry] if carry is not None else None,
        "carry_z": [float(v) for v in carry_z] if carry_z is not None else None,
        "combined_z": [float(v) for v in combined_z],
        "ranks": ranks,
        "long_short_weights": weights,
    }


def glosten_milgrom_spread(
    prior_high_prob: float,
    informed_frac: float,
    value_high: float,
    value_low: float,
    trade_sequence: list[str] | None = None,
) -> dict:
    """Glosten-Milgrom sequential adverse-selection bid/ask Bayesian quote updating."""
    theta = number(prior_high_prob, "Prior high prob")
    mu = number(informed_frac, "Informed fraction")
    vh = number(value_high, "High value")
    vl = number(value_low, "Low value")
    if not 0.0 < theta < 1.0:
        raise ValueError("prior_high_prob must be in (0, 1).")
    if not 0.0 < mu < 1.0:
        raise ValueError("informed_frac must be in (0, 1).")
    if vh <= vl:
        raise ValueError("value_high must exceed value_low.")

    def _quotes(th: float) -> dict:
        p_buy_h = 0.5 * (1.0 + mu)
        p_buy_l = 0.5 * (1.0 - mu)
        denom_buy = p_buy_h * th + p_buy_l * (1.0 - th)
        ask = (p_buy_h * th * vh + p_buy_l * (1.0 - th) * vl) / denom_buy
        p_sell_h = 0.5 * (1.0 - mu)
        p_sell_l = 0.5 * (1.0 + mu)
        denom_sell = p_sell_h * th + p_sell_l * (1.0 - th)
        bid = (p_sell_h * th * vh + p_sell_l * (1.0 - th) * vl) / denom_sell
        mid = th * vh + (1.0 - th) * vl
        return {"belief_high": th, "bid": bid, "ask": ask, "mid": mid, "spread": ask - bid}

    initial = _quotes(theta)
    path = []
    cur = theta
    for raw in trade_sequence or []:
        side = str(raw).strip().lower()
        if side in ("buy", "b", "1", "+1"):
            num = 0.5 * (1.0 + mu) * cur
            den = num + 0.5 * (1.0 - mu) * (1.0 - cur)
            cur = num / den
            label = "buy"
        elif side in ("sell", "s", "-1"):
            num = 0.5 * (1.0 - mu) * cur
            den = num + 0.5 * (1.0 + mu) * (1.0 - cur)
            cur = num / den
            label = "sell"
        else:
            raise ValueError(f"Unsupported trade side '{raw}'; expected buy or sell.")
        q_step = _quotes(cur)
        q_step["trade"] = label
        path.append(q_step)

    final = _quotes(cur)
    return {
        "initial": initial,
        "final": final,
        "steps": path,
    }


def lee_ready_classify(
    trade_prices: list[float] | None = None,
    bids: list[float] | None = None,
    asks: list[float] | None = None,
) -> dict:
    """Lee-Ready trade initiation classifier (quote rule + tick test); DATA_REQUIRED if absent."""
    if not trade_prices or not bids or not asks:
        return {
            "status": "DATA_REQUIRED",
            "reason": "Tick-level trade_prices, bids, and asks are required for Lee-Ready classification.",
        }
    p = np.asarray(series(trade_prices, "Trade prices", 1), dtype=float)
    b = np.asarray(series(bids, "Bids", len(p)), dtype=float)
    a = np.asarray(series(asks, "Asks", len(p)), dtype=float)
    if len(b) != len(p) or len(a) != len(p):
        raise ValueError("trade_prices, bids, and asks must have equal length.")

    signs = []
    last_tick_sign = 0
    for i in range(len(p)):
        mid = 0.5 * (b[i] + a[i])
        if p[i] > mid + 1e-12:
            sign = 1
        elif p[i] < mid - 1e-12:
            sign = -1
        else:
            if i > 0:
                if p[i] > p[i - 1] + 1e-12:
                    sign = 1
                elif p[i] < p[i - 1] - 1e-12:
                    sign = -1
                else:
                    sign = last_tick_sign
            else:
                sign = 0
        if i > 0 and abs(p[i] - p[i - 1]) > 1e-12:
            last_tick_sign = 1 if p[i] > p[i - 1] else -1
        elif sign != 0:
            last_tick_sign = sign
        signs.append(sign)

    buys = sum(1 for s in signs if s == 1)
    sells = sum(1 for s in signs if s == -1)
    uncl = sum(1 for s in signs if s == 0)
    return {
        "status": "ok",
        "classifications": signs,
        "buy_count": buys,
        "sell_count": sells,
        "unclassified_count": uncl,
        "net_order_flow_count": buys - sells,
    }


def epps_correlation_curve(
    times1: list[float],
    vals1: list[float],
    times2: list[float],
    vals2: list[float],
    sampling_intervals: list[float],
) -> dict:
    """Estimate asynchronous high-frequency correlation vs sampling frequency (Epps effect)."""
    t1 = np.asarray(series(times1, "Times 1", 4), dtype=float)
    v1 = np.asarray(series(vals1, "Values 1", len(t1)), dtype=float)
    t2 = np.asarray(series(times2, "Times 2", 4), dtype=float)
    v2 = np.asarray(series(vals2, "Values 2", len(t2)), dtype=float)
    dts = [positive(x, "Sampling interval") for x in series(sampling_intervals, "Sampling intervals", 1)]
    if len(t1) != len(v1) or len(t2) != len(v2):
        raise ValueError("Time and value arrays must match in length.")
    idx1 = np.argsort(t1, kind="mergesort")
    t1, v1 = t1[idx1], v1[idx1]
    idx2 = np.argsort(t2, kind="mergesort")
    t2, v2 = t2[idx2], v2[idx2]

    t_start = max(float(t1[0]), float(t2[0]))
    t_end = min(float(t1[-1]), float(t2[-1]))
    if t_end <= t_start:
        raise ValueError("Observation intervals of the two series must overlap.")

    curve = []
    for dt in dts:
        grid = np.arange(t_start, t_end + 1e-12, dt)
        if len(grid) < 4:
            curve.append({"dt": dt, "grid_points": int(len(grid)), "correlation": None})
            continue
        i1 = np.searchsorted(t1, grid, side="right") - 1
        i2 = np.searchsorted(t2, grid, side="right") - 1
        y1 = v1[np.clip(i1, 0, len(v1) - 1)]
        y2 = v2[np.clip(i2, 0, len(v2) - 1)]
        r1 = np.diff(y1)
        r2 = np.diff(y2)
        s1 = float(np.std(r1))
        s2 = float(np.std(r2))
        corr = float(np.corrcoef(r1, r2)[0, 1]) if s1 > 1e-15 and s2 > 1e-15 else 0.0
        curve.append({"dt": dt, "grid_points": int(len(grid)), "correlation": corr})

    return {"overlap_window": [t_start, t_end], "curve": curve}


def simulate_exchange_lob(
    orders: list[dict],
    initial_bids: list[list[float]] | None = None,
    initial_asks: list[list[float]] | None = None,
) -> dict:
    """Strictly isolated offline price-time limit order book matching simulator (simulation_only)."""
    if not isinstance(orders, list):
        raise ValueError("orders must be a list of order dicts.")
    # Book entries stored as [price, remaining_qty, seq, order_id]
    bids: list[dict] = []
    asks: list[dict] = []
    seq = 0
    for lvl in initial_bids or []:
        seq += 1
        p, q = positive(lvl[0], "Bid price"), positive(lvl[1], "Bid qty")
        bids.append({"price": p, "qty": q, "seq": seq, "id": f"init_b_{seq}"})
    for lvl in initial_asks or []:
        seq += 1
        p, q = positive(lvl[0], "Ask price"), positive(lvl[1], "Ask qty")
        asks.append({"price": p, "qty": q, "seq": seq, "id": f"init_a_{seq}"})

    def _sort_book() -> None:
        bids.sort(key=lambda o: (-o["price"], o["seq"]))
        asks.sort(key=lambda o: (o["price"], o["seq"]))

    _sort_book()
    trades = []
    for raw in orders:
        if not isinstance(raw, dict):
            raise ValueError("Each order must be a dict.")
        otype = str(raw.get("order_type", "limit")).strip().lower()
        oid = str(raw.get("order_id", f"ord_{seq + 1}"))
        if otype == "cancel":
            bids[:] = [o for o in bids if o["id"] != oid]
            asks[:] = [o for o in asks if o["id"] != oid]
            continue
        side = str(raw.get("side", "")).strip().lower()
        if side not in ("buy", "sell"):
            raise ValueError("Order side must be 'buy' or 'sell'.")
        qty = positive(raw.get("qty"), "Order qty")
        limit_px = positive(raw.get("price"), "Limit price") if otype == "limit" else None
        seq += 1

        if side == "buy":
            while qty > 1e-12 and asks and (limit_px is None or asks[0]["price"] <= limit_px + 1e-12):
                best = asks[0]
                fill = min(qty, best["qty"])
                trades.append({
                    "aggressor_side": "buy",
                    "aggressor_id": oid,
                    "passive_id": best["id"],
                    "price": best["price"],
                    "qty": fill,
                })
                qty -= fill
                best["qty"] -= fill
                if best["qty"] <= 1e-12:
                    asks.pop(0)
            if otype == "limit" and qty > 1e-12:
                bids.append({"price": limit_px, "qty": qty, "seq": seq, "id": oid})
        else:
            while qty > 1e-12 and bids and (limit_px is None or bids[0]["price"] >= limit_px - 1e-12):
                best = bids[0]
                fill = min(qty, best["qty"])
                trades.append({
                    "aggressor_side": "sell",
                    "aggressor_id": oid,
                    "passive_id": best["id"],
                    "price": best["price"],
                    "qty": fill,
                })
                qty -= fill
                best["qty"] -= fill
                if best["qty"] <= 1e-12:
                    bids.pop(0)
            if otype == "limit" and qty > 1e-12:
                asks.append({"price": limit_px, "qty": qty, "seq": seq, "id": oid})
        _sort_book()

    best_bid = bids[0]["price"] if bids else None
    best_ask = asks[0]["price"] if asks else None
    mid = 0.5 * (best_bid + best_ask) if best_bid is not None and best_ask is not None else None
    spread = (best_ask - best_bid) if best_bid is not None and best_ask is not None else None
    return {
        "status": "simulation_only",
        "trades": trades,
        "trade_count": len(trades),
        "resting_bids": [{"price": o["price"], "qty": o["qty"], "order_id": o["id"]} for o in bids],
        "resting_asks": [{"price": o["price"], "qty": o["qty"], "order_id": o["id"]} for o in asks],
        "best_bid": best_bid,
        "best_ask": best_ask,
        "mid_price": mid,
        "spread": spread,
    }
