"""Category G: Quantitative Trading Strategies (G01–G17) composing Sierra quant engines."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from core.financial_analysis import beta_update
from core.financial_econometrics import cointegration, kalman_filter, stationarity
from core.financial_timeseries import descriptive_regime
from core.financial_volatility import fit_volatility
from core.quant_backtesting import regime_performance_breakdown
from core.quant_core_math import linear_algebra_ext
from core.quant_derivatives_ext import implied_correlation, iv_rank_percentile
from core.quant_ml_forecasting import concept_drift_psi, decision_tree_classify, gbdt_regress
from core.quant_probability import bayesian_conjugate
from core.quant_risk_portfolio_fi import factor_attribution, robust_turnover_mvo
from core.quant_statistics import robust_stats
from core.quant_stochastic import barrier_hitting_probability, hmm_forward_viterbi
from core.quant_strategies_hft import (
    alpha_decay_profile,
    factor_neutralize,
    momentum_carry_rank,
    pairs_spread_ou,
    strategy_capacity_estimate,
)
from core.strategy_engine import (
    build_signal,
    ctx_meta,
    data_required_signal,
    detect_market_regime,
    hypothetical_risk,
    parse_bars,
)


def _extract_prices(data: dict[str, Any], key: str = "prices") -> list[float] | None:
    if key in data and isinstance(data[key], list) and len(data[key]) >= 4:
        return [float(x) for x in data[key]]
    if key == "prices" and data.get("bars"):
        return parse_bars(data["bars"]).closes.tolist()
    return None


def _eval_g01(data: dict[str, Any], params: dict[str, Any], ctx: dict[str, Any] | None) -> dict[str, Any]:
    y = _extract_prices(data, "series_y") or _extract_prices(data, "prices")
    x = _extract_prices(data, "series_x")
    if y is None or x is None or len(y) != len(x) or len(y) < 12:
        return data_required_signal(strategy_id="G01", missing_data=["series_y (or prices/bars)", "series_x (equal length >= 12)"], reason="Pairs Trading requires two equal-length price series.", context=ctx)
    ou = pairs_spread_ou(y, x, dt=float(params.get("dt", 1.0)))
    coint = cointegration(y, x)
    z = ou["latest_z_score"]
    ent = float(params.get("entry_z", 2.0))
    stop_z = float(params.get("stop_z", 4.0))
    is_coint = bool(coint["reject_no_cointegration_5pct"])
    if abs(z) >= stop_z or not is_coint:
        state = "INVALIDATED" if abs(z) >= stop_z else "DEVELOPING"
        d = "neutral"
    elif z <= -ent:
        state, d = "CONFIRMED", "long"
    elif z >= ent:
        state, d = "CONFIRMED", "short"
    else:
        state, d = "NO_SETUP", "neutral"
    return build_signal(
        strategy_id="G01", **ctx_meta(ctx), setup_state=state,
        observed_conditions=[f"Pairs hedge_ratio={ou['hedge_ratio']:.4f}, spread_z={z:+.2f}, half_life={ou['half_life']}, coint_5pct={is_coint}"],
        confirmation_status="confirmed" if state == "CONFIRMED" else state.lower(),
        missing_conditions=[] if state == "CONFIRMED" else ["Cointegration at 5% and |z| in [entry_z, stop_z)"],
        directional_hypothesis=d, relevant_price_levels={**ou, "cointegration": coint},
        hypothetical_invalidation_level=None, hypothetical_risk_info={"stop_z": stop_z, "half_life": ou["half_life"]},
        market_regime="cointegrated_mean_reversion" if is_coint else "non_cointegrated",
        supporting_evidence=["Reuses pairs_spread_ou and cointegration"], contradictory_evidence=[] if is_coint else ["Pair fails 5% Engle-Granger cointegration"],
        known_limitations=["OLS hedge ratio may drift over time; test G08 Kalman variant."],
    )


def _eval_g02(data: dict[str, Any], params: dict[str, Any], ctx: dict[str, Any] | None) -> dict[str, Any]:
    mat = data.get("returns_matrix")
    if not isinstance(mat, list) or len(mat) < 10:
        return data_required_signal(strategy_id="G02", missing_data=["returns_matrix (T x N, T>=10, N>=3)"], reason="Statistical Arbitrage requires an aligned multi-asset returns matrix.", context=ctx)
    arr = np.asarray(mat, dtype=float)
    if arr.ndim != 2 or arr.shape[1] < 3:
        raise ValueError("returns_matrix must be 2D with at least 3 assets.")
    pca = linear_algebra_ext("pca", arr.tolist(), k=min(2, arr.shape[1] - 1))
    # Factor exposures = PCA loadings (N x k)
    loadings = np.asarray(pca["components"], dtype=float).T
    latest_ret = arr[-1]
    mean_ret = np.mean(arr, axis=0)
    raw_sig = -(latest_ret - mean_ret)
    neut = factor_neutralize(raw_sig.tolist(), loadings.tolist(), standardize=True)
    cap = strategy_capacity_estimate(float(params.get("annual_vol", 0.15)), float(params.get("adv_dollars", 1e7)), float(params.get("gross_alpha", 0.05)))
    return build_signal(
        strategy_id="G02", **ctx_meta(ctx), setup_state="CONFIRMED",
        observed_conditions=[f"PCA stat-arb residual signals across {arr.shape[1]} assets (explained_var={sum(pca['explained_variance_ratio']):.1%})"],
        confirmation_status="confirmed", missing_conditions=[], directional_hypothesis="neutral",
        relevant_price_levels={"neutralized_signals": neut["neutralized_signals"], "capacity": cap},
        hypothetical_invalidation_level=None, hypothetical_risk_info={"residual_factor_corr": neut["residual_exposure_norm"], "binding_daily_capacity": cap["binding_daily_capacity"]},
        market_regime="statistical_arbitrage", supporting_evidence=["Reuses PCA, factor_neutralize, and strategy_capacity_estimate"],
        contradictory_evidence=["Cost/capacity erosion if turnover exceeds gross alpha"], known_limitations=["PCA factors assume stable covariance structure."],
    )


def _eval_g03(data: dict[str, Any], params: dict[str, Any], ctx: dict[str, Any] | None) -> dict[str, Any]:
    prices = _extract_prices(data)
    if prices is None or len(prices) < 12:
        return data_required_signal(strategy_id="G03", missing_data=["prices (or bars) length >= 12"], reason="OU Mean Reversion requires >= 12 prices.", context=ctx)
    p_arr = np.asarray(prices, dtype=float)
    dt = float(params.get("dt", 1.0))
    s_prev, s_next = p_arr[:-1], p_arr[1:]
    design = np.column_stack((np.ones(len(s_prev)), s_prev))
    coef, _, _, _ = np.linalg.lstsq(design, s_next, rcond=None)
    c, phi = float(coef[0]), float(coef[1])
    resid = s_next - design @ coef
    sd_eps = float(np.std(resid, ddof=2))
    mean_rev = 0.0 < phi < 1.0
    if not mean_rev:
        return build_signal(
            strategy_id="G03", **ctx_meta(ctx), setup_state="INVALIDATED",
            observed_conditions=[f"AR(1) phi={phi:.4f} not in (0, 1); series is non-mean-reverting"],
            confirmation_status="non_stationary", missing_conditions=["0 < phi < 1"],
            directional_hypothesis="neutral", relevant_price_levels={"phi": phi, "latest_price": float(p_arr[-1])},
            hypothetical_invalidation_level=None, hypothetical_risk_info={}, market_regime="non_stationary",
            supporting_evidence=[], contradictory_evidence=["Explosive or random-walk AR(1) parameter"], known_limitations=["OU model invalid outside 0 < phi < 1."],
        )
    kappa = -math.log(phi) / dt
    theta = c / (1.0 - phi)
    half_life = math.log(2.0) / kappa
    sigma_ou = sd_eps * math.sqrt(-2.0 * math.log(phi) / (dt * (1.0 - phi * phi)))
    stat_sd = sigma_ou / math.sqrt(2.0 * kappa)
    z = (float(p_arr[-1]) - theta) / max(stat_sd, 1e-12)
    ent = float(params.get("entry_z", 1.5))
    d = "long" if z <= -ent else "short" if z >= ent else "neutral"
    return build_signal(
        strategy_id="G03", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "DEVELOPING",
        observed_conditions=[f"OU equilibrium={theta:.4f}, kappa={kappa:.4f}, half_life={half_life:.2f}, z={z:+.2f}"],
        confirmation_status="confirmed" if d != "neutral" else "within_band", missing_conditions=[],
        directional_hypothesis=d, relevant_price_levels={"theta": theta, "kappa": kappa, "half_life": half_life, "ou_sigma": sigma_ou, "z_score": z},
        hypothetical_invalidation_level=None, hypothetical_risk_info={"half_life_periods": half_life},
        market_regime="ornstein_uhlenbeck", supporting_evidence=["Exact AR(1)->OU mapping"],
        contradictory_evidence=[], known_limitations=["Assumes constant equilibrium level theta."],
    )


def _eval_g04(data: dict[str, Any], params: dict[str, Any], ctx: dict[str, Any] | None) -> dict[str, Any]:
    prices = _extract_prices(data)
    if prices is None or len(prices) < 10:
        return data_required_signal(strategy_id="G04", missing_data=["prices (or bars) length >= 10"], reason="Z-Score Trading requires >= 10 prices.", context=ctx)
    lb = min(int(params.get("lookback", 20)), len(prices))
    win = np.asarray(prices[-lb:], dtype=float)
    robust = bool(params.get("robust", False))
    if robust:
        rs = robust_stats(win.tolist())
        center = rs["median"]
        scale = max(rs["mad"] * 1.4826, 1e-12)
    else:
        center = float(np.mean(win))
        scale = max(float(np.std(win, ddof=1)), 1e-12)
    z = (float(prices[-1]) - center) / scale
    ent = float(params.get("entry_z", 2.0))
    d = "long" if z <= -ent else "short" if z >= ent else "neutral"
    return build_signal(
        strategy_id="G04", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "NO_SETUP",
        observed_conditions=[f"{'Robust MAD' if robust else 'Rolling'} Z-score={z:+.2f} (center={center:.4f})"],
        confirmation_status="confirmed" if d != "neutral" else "no_setup", missing_conditions=[],
        directional_hypothesis=d, relevant_price_levels={"z_score": z, "equilibrium": center, "latest": float(prices[-1])},
        hypothetical_invalidation_level=None, hypothetical_risk_info={"robust": robust},
        market_regime="mean_reversion_zscore", supporting_evidence=["Reuses robust_stats" if robust else "Standardized rolling window"],
        contradictory_evidence=["Z-score mean reversion fails in sustained trends"], known_limitations=["Assumes local stationarity."],
    )


def _eval_g05(data: dict[str, Any], params: dict[str, Any], ctx: dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(data.get("returns_matrix"), list):
        res = momentum_carry_rank(data["returns_matrix"], lookback=min(int(params.get("lookback", 12)), len(data["returns_matrix"])))
        return build_signal(
            strategy_id="G05", **ctx_meta(ctx), setup_state="CONFIRMED",
            observed_conditions=[f"Cross-sectional momentum ranks={res['ranks']}"],
            confirmation_status="confirmed", missing_conditions=[], directional_hypothesis="long",
            relevant_price_levels=res, hypothetical_invalidation_level=None, hypothetical_risk_info={"lookback": res["lookback"]},
            market_regime="cross_sectional_momentum", supporting_evidence=["Reuses momentum_carry_rank"],
            contradictory_evidence=["Sharp market reversals trigger momentum crashes"], known_limitations=["Relative ranks ignore absolute crash drawdown."],
        )
    prices = _extract_prices(data)
    if prices is None or len(prices) < 25:
        return data_required_signal(strategy_id="G05", missing_data=["prices/bars (>= 25) or returns_matrix"], reason="Momentum requires >= 25 prices or returns_matrix.", context=ctx)
    p_arr = np.asarray(prices, dtype=float)
    horizons = [h for h in params.get("horizons", [5, 20, 60]) if h < len(p_arr)]
    if not horizons:
        horizons = [min(10, len(p_arr) - 1)]
    moms = [float(p_arr[-1] / p_arr[-1 - h] - 1.0) for h in horizons]
    rets = np.diff(p_arr) / p_arr[:-1]
    ann_vol = float(np.std(rets[-min(20, len(rets)):], ddof=1)) * math.sqrt(252.0)
    vol_target = float(params.get("vol_target", 0.15))
    vol_scale = min(2.0, vol_target / max(ann_vol, 1e-6))
    avg_mom = float(np.mean(moms))
    d = "long" if avg_mom > 0.01 else "short" if avg_mom < -0.01 else "neutral"
    return build_signal(
        strategy_id="G05", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "NO_SETUP",
        observed_conditions=[f"Multi-horizon momentum={avg_mom:+.2%}, ann_vol={ann_vol:.1%}, vol_scalar={vol_scale:.2f}"],
        confirmation_status="confirmed" if d != "neutral" else "flat", missing_conditions=[],
        directional_hypothesis=d, relevant_price_levels={"horizon_returns": dict(zip(horizons, moms)), "vol_scaled_weight": vol_scale},
        hypothetical_invalidation_level=None, hypothetical_risk_info={"annualized_vol": ann_vol, "momentum_crash_risk": ann_vol > 0.35},
        market_regime="time_series_momentum", supporting_evidence=["Volatility-scaled multi-horizon momentum"],
        contradictory_evidence=["Elevated volatility increases momentum-crash probability"] if ann_vol > 0.35 else [],
        known_limitations=["Time-series momentum suffers sharp whipsaws at market turning points."],
    )


def _eval_g06_g07_g12_g13(sid: str, data: dict[str, Any], params: dict[str, Any], ctx: dict[str, Any] | None) -> dict[str, Any]:
    if sid == "G06":
        if not data.get("asset_returns") or not data.get("factor_returns"):
            return data_required_signal(strategy_id="G06", missing_data=["asset_returns", "factor_returns (T x K)"], reason="Factor Investing requires asset_returns and factor_returns.", context=ctx)
        res = factor_attribution(data["asset_returns"], data["factor_returns"])
        ann_alpha = float(res["alpha_per_period"]) * 252.0
        return build_signal(
            strategy_id="G06", **ctx_meta(ctx), setup_state="CONFIRMED",
            observed_conditions=[f"Factor attribution R^2={res['r_squared']:.3f}, annualized_alpha={ann_alpha:+.2%}"],
            confirmation_status="confirmed", missing_conditions=[], directional_hypothesis="long" if ann_alpha > 0 else "neutral",
            relevant_price_levels={**res, "annualized_alpha": ann_alpha}, hypothetical_invalidation_level=None, hypothetical_risk_info={"betas": res["factor_betas"]},
            market_regime="factor_attribution", supporting_evidence=["Reuses factor_attribution"], contradictory_evidence=[],
            known_limitations=["Factor exposures are estimated in-sample on supplied history."],
        )
    if sid == "G07":
        y, f = data.get("asset_returns"), data.get("factor_returns")
        if not isinstance(y, list) or not isinstance(f, list) or len(y) != len(f) or len(y) < 12:
            return data_required_signal(strategy_id="G07", missing_data=["asset_returns", "factor_returns (T x K, T>=12)"], reason="Residual Trading requires matched asset and factor returns.", context=ctx)
        y_arr = np.asarray(y, dtype=float)
        f_mat = np.asarray(f, dtype=float)
        if f_mat.ndim == 1:
            f_mat = f_mat[:, None]
        design = np.column_stack((np.ones(len(y_arr)), f_mat))
        coef, _, _, _ = np.linalg.lstsq(design, y_arr, rcond=None)
        resid = y_arr - design @ coef
        cum_resid = np.cumsum(resid)
        z = float((cum_resid[-1] - np.mean(cum_resid)) / max(float(np.std(cum_resid, ddof=1)), 1e-12))
        st = stationarity(cum_resid.tolist()) if len(cum_resid) >= 26 else {"finding": "insufficient_length_for_adf"}
        d = "long" if z <= -1.5 else "short" if z >= 1.5 else "neutral"
        return build_signal(
            strategy_id="G07", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "DEVELOPING",
            observed_conditions=[f"Cumulative residual Z={z:+.2f}, stationarity={st.get('finding', 'checked')}"],
            confirmation_status="confirmed" if d != "neutral" else "developing", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={"residual_z": z, "factor_betas": coef[1:].tolist()},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"stationarity": st},
            market_regime="idiosyncratic_residual", supporting_evidence=["Factor-orthogonal residual"], contradictory_evidence=[],
            known_limitations=["Static regression betas may lag structural exposure shifts."],
        )
    if sid == "G12":
        if not data.get("alpha_scores") or not data.get("factor_exposures"):
            return data_required_signal(strategy_id="G12", missing_data=["alpha_scores", "factor_exposures"], reason="Market-Neutral requires alpha_scores and factor_exposures.", context=ctx)
        neut = factor_neutralize(data["alpha_scores"], data["factor_exposures"], standardize=True)
        w = neut["neutralized_signals"]
        l1 = sum(abs(v) for v in w) or 1.0
        dollar_neutral = [v / l1 for v in w]
        return build_signal(
            strategy_id="G12", **ctx_meta(ctx), setup_state="CONFIRMED",
            observed_conditions=[f"Factor- & dollar-neutral portfolio across {len(w)} assets (max_residual_corr={neut['residual_exposure_norm']:.4f})"],
            confirmation_status="confirmed", missing_conditions=[], directional_hypothesis="neutral",
            relevant_price_levels={"dollar_neutral_weights": dollar_neutral, "gross_exposure": sum(abs(x) for x in dollar_neutral), "net_exposure": sum(dollar_neutral)},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"residual_exposure": neut["residual_exposure_norm"]},
            market_regime="market_neutral", supporting_evidence=["Reuses factor_neutralize"], contradictory_evidence=[],
            known_limitations=["Assumes unrestricted shorting and zero borrow cost."],
        )
    # G13 Cross-Sectional Ranking
    mat = data.get("returns_matrix")
    if not isinstance(mat, list) or len(mat) < 5:
        return data_required_signal(strategy_id="G13", missing_data=["returns_matrix (T x N)"], reason="Cross-Sectional Ranking requires returns_matrix.", context=ctx)
    res = momentum_carry_rank(mat, lookback=min(int(params.get("lookback", 12)), len(mat)))
    return build_signal(
        strategy_id="G13", **ctx_meta(ctx), setup_state="CONFIRMED",
        observed_conditions=[f"Cross-sectional ranking across {len(res['ranks'])} assets: ranks={res['ranks']}"],
        confirmation_status="confirmed", missing_conditions=[], directional_hypothesis="neutral",
        relevant_price_levels=res, hypothetical_invalidation_level=None, hypothetical_risk_info={"lookback": res["lookback"]},
        market_regime="cross_sectional_rank", supporting_evidence=["Reuses momentum_carry_rank"], contradictory_evidence=[],
        known_limitations=["Turnover and short-borrow constraints reduce realized net rank alpha."],
    )


def _eval_g08(data: dict[str, Any], params: dict[str, Any], ctx: dict[str, Any] | None) -> dict[str, Any]:
    y = _extract_prices(data, "series_y") or _extract_prices(data, "prices")
    x = _extract_prices(data, "series_x")
    if y is None or x is None or len(y) != len(x) or len(y) < 12:
        # Fallback: 1D level-plus-velocity Kalman filter on single series
        if y is not None and len(y) >= 10:
            kf = kalman_filter(y, observation_variance=float(params.get("obs_var", 1.0)), process_variance=float(params.get("proc_var", 0.05)))
            innov = float(y[-1] - kf["filtered_state"])
            sd = max(math.sqrt(float(kf["state_covariance"])), 1e-9)
            z = innov / sd
            d = "long" if z <= -1.5 else "short" if z >= 1.5 else "neutral"
            return build_signal(
                strategy_id="G08", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "DEVELOPING",
                observed_conditions=[f"1D Kalman state={kf['filtered_state']:.4f}, innovation_z={z:+.2f}"],
                confirmation_status="confirmed" if d != "neutral" else "developing", missing_conditions=[],
                directional_hypothesis=d, relevant_price_levels={"filtered_state": kf["filtered_state"], "next_forecast": kf["next_observation_mean_conditional"], "z_score": z},
                hypothetical_invalidation_level=None, hypothetical_risk_info={"state_covariance": kf["state_covariance"]},
                market_regime="kalman_adaptive", supporting_evidence=["Reuses financial_econometrics.kalman_filter"], contradictory_evidence=[],
                known_limitations=["Single-series Kalman assumes Gaussian linear dynamics."],
            )
        return data_required_signal(strategy_id="G08", missing_data=["series_y (or prices) and optional series_x"], reason="Kalman Filter Strategy requires price series.", context=ctx)

    # 2D adaptive hedge ratio [alpha, beta] causal online Kalman filter
    delta = float(params.get("delta", 1e-4))
    R = float(params.get("obs_var", 1e-3))
    Vw = delta / (1.0 - delta) * np.eye(2)
    theta = np.zeros(2)
    P = np.eye(2)
    errors, stds = [], []
    for yt, xt in zip(y, x):
        H = np.array([1.0, xt])
        P_pred = P + Vw
        y_hat = float(H @ theta)
        e = yt - y_hat
        Q = float(H @ P_pred @ H + R)
        K = (P_pred @ H) / Q
        theta = theta + K * e
        P = P_pred - np.outer(K, H) @ P_pred
        errors.append(e)
        stds.append(math.sqrt(max(Q, 1e-12)))
    z = errors[-1] / stds[-1]
    ent = float(params.get("entry_z", 2.0))
    d = "long" if z <= -ent else "short" if z >= ent else "neutral"
    return build_signal(
        strategy_id="G08", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "DEVELOPING",
        observed_conditions=[f"Kalman dynamic hedge_ratio={theta[1]:.4f}, intercept={theta[0]:.4f}, innovation_z={z:+.2f}"],
        confirmation_status="confirmed" if d != "neutral" else "within_band", missing_conditions=[],
        directional_hypothesis=d, relevant_price_levels={"dynamic_hedge_ratio": float(theta[1]), "intercept": float(theta[0]), "innovation_z": z, "spread_error": errors[-1]},
        hypothetical_invalidation_level=None, hypothetical_risk_info={"innovation_std": stds[-1]},
        market_regime="kalman_adaptive_spread", supporting_evidence=["Strictly causal online Kalman state update"],
        contradictory_evidence=[], known_limitations=["Sensitive to delta / observation variance tuning."],
    )


def _eval_g09(data: dict[str, Any], params: dict[str, Any], ctx: dict[str, Any] | None) -> dict[str, Any]:
    prices = _extract_prices(data)
    if prices is None or len(prices) < 20:
        return data_required_signal(strategy_id="G09", missing_data=["prices or bars (>= 20)"], reason="Regime Switching requires >= 20 prices.", context=ctx)
    p_arr = np.asarray(prices, dtype=float)
    rets = (np.diff(p_arr) / p_arr[:-1]).tolist()
    reg = descriptive_regime(rets, window=min(10, len(rets) // 3), calibration=min(20, len(rets) // 2))
    # Also run 2-state HMM forward-Viterbi using empirical low/high vol means
    mu_hi = float(np.mean(rets))
    sd_all = max(float(np.std(rets, ddof=1)), 1e-4)
    hmm = hmm_forward_viterbi(
        observations=rets[-min(60, len(rets)):],
        initial_probs=[0.5, 0.5],
        transition_matrix=[[0.92, 0.08], [0.10, 0.90]],
        emission_means=[mu_hi, -abs(mu_hi) * 0.5],
        emission_sds=[sd_all * 0.7, sd_all * 1.5],
    )
    latest_prob_calm = hmm["filtered_state_probs"][-1][0]
    trend = reg["latest_trend"]
    d = "long" if trend == "up" and latest_prob_calm > 0.5 else "short" if trend == "down" else "neutral"
    return build_signal(
        strategy_id="G09", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "DEVELOPING",
        observed_conditions=[f"Regime={trend}/{reg['latest_volatility']} vol, HMM calm_state_prob={latest_prob_calm:.2f}"],
        confirmation_status="confirmed" if d != "neutral" else "transitioning", missing_conditions=[],
        directional_hypothesis=d, relevant_price_levels={"hmm_calm_prob": latest_prob_calm, "viterbi_last_state": hmm["viterbi_states"][-1], "descriptive_regime": reg},
        hypothetical_invalidation_level=None, hypothetical_risk_info={"hmm_log_likelihood": hmm["log_likelihood"]},
        market_regime=f"{trend}_{reg['latest_volatility']}", supporting_evidence=["Reuses hmm_forward_viterbi and descriptive_regime"],
        contradictory_evidence=["Regime shifts exhibit classification lag"], known_limitations=["Emission parameters must avoid in-sample overfitting."],
    )


def _eval_g10_g11(sid: str, data: dict[str, Any], params: dict[str, Any], ctx: dict[str, Any] | None) -> dict[str, Any]:
    if sid == "G11":
        idx_iv = data.get("index_iv")
        c_ivs = data.get("constituent_ivs")
        c_w = data.get("constituent_weights")
        if idx_iv is None or not isinstance(c_ivs, list) or not isinstance(c_w, list):
            return data_required_signal(strategy_id="G11", missing_data=["index_iv", "constituent_ivs", "constituent_weights"], reason="Dispersion Trading requires index IV, constituent IVs, and weights.", context=ctx)
        ic = implied_correlation(float(idx_iv), [float(x) for x in c_ivs], [float(x) for x in c_w])
        rc = data.get("realized_correlation")
        spread = (ic["implied_correlation"] - float(rc)) if rc is not None else None
        confirmed = (spread is not None and spread >= float(params.get("corr_threshold", 0.1))) or ic["implied_correlation"] > 0.65
        return build_signal(
            strategy_id="G11", **ctx_meta(ctx), setup_state="CONFIRMED" if confirmed else "DEVELOPING",
            observed_conditions=[f"Implied correlation={ic['implied_correlation']:.3f}, realized={rc}, spread={spread}"],
            confirmation_status="confirmed" if confirmed else "developing", missing_conditions=[],
            directional_hypothesis="neutral", relevant_price_levels={**ic, "realized_correlation": rc, "corr_spread": spread},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"correlation_risk": "Systemic correlation spike toward 1.0 causes dispersion losses"},
            market_regime="dispersion_trading", supporting_evidence=["Reuses quant_derivatives_ext.implied_correlation"],
            contradictory_evidence=[], known_limitations=["Assumes constant pairwise correlation approximation."],
        )
    # G10 Volatility Trading
    prices = _extract_prices(data)
    if prices is None or len(prices) < 25:
        return data_required_signal(strategy_id="G10", missing_data=["prices/bars (>= 25)"], reason="Volatility Trading requires >= 25 prices.", context=ctx)
    p_arr = np.asarray(prices, dtype=float)
    rets = (np.diff(p_arr) / p_arr[:-1]).tolist()
    fit = fit_volatility(rets, model=str(params.get("garch_model", "garch")), horizon=1)
    fc0 = fit["forecast"][0]
    exp_var = float(fc0["expected_variance"]) if isinstance(fc0, dict) else float(fc0)
    cond_ann = math.sqrt(max(exp_var, 0.0) * 252.0)
    iv = data.get("implied_volatility")
    vrp = (float(iv) - cond_ann) if iv is not None else None
    d = "short" if (vrp is not None and vrp > 0.03) else "long" if (vrp is not None and vrp < -0.03) else "neutral"
    return build_signal(
        strategy_id="G10", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "DEVELOPING",
        observed_conditions=[f"GARCH ann forecast={cond_ann:.2%}, IV={iv}, VRP={vrp}"],
        confirmation_status="confirmed" if d != "neutral" else "vol_fair_value", missing_conditions=[] if iv is not None else ["Optional implied_volatility for VRP comparison"],
        directional_hypothesis=d, relevant_price_levels={"garch_annualized_vol": cond_ann, "implied_volatility": iv, "vrp": vrp},
        hypothetical_invalidation_level=None, hypothetical_risk_info={"garch_params": fit.get("parameters")},
        market_regime="volatility_trading", supporting_evidence=["Reuses financial_volatility.fit_volatility"],
        contradictory_evidence=[], known_limitations=["Vol forecasts assume stationary GARCH innovation variance."],
    )


def _eval_g14_g15_g16_g17(sid: str, data: dict[str, Any], params: dict[str, Any], ctx: dict[str, Any] | None) -> dict[str, Any]:
    if sid == "G14":
        wins = data.get("wins")
        losses = data.get("losses")
        if wins is None or losses is None:
            prices = _extract_prices(data)
            if prices is None or len(prices) < 10:
                return data_required_signal(strategy_id="G14", missing_data=["wins & losses OR prices/bars"], reason="Bayesian strategy requires observed outcome counts or price history.", context=ctx)
            rets = np.diff(prices) / np.asarray(prices[:-1])
            wins = int(np.sum(rets > 0))
            losses = int(np.sum(rets <= 0))
        alpha0 = float(params.get("prior_alpha", 2.0))
        beta0 = float(params.get("prior_beta", 2.0))
        post = beta_update(int(wins), int(losses), alpha0, beta0)
        conj = bayesian_conjugate("beta_bernoulli", alpha=alpha0, beta=beta0, successes=int(wins), failures=int(losses))
        p_mean = float(post["posterior_mean"])
        pa, pb = float(post["posterior_alpha"]), float(post["posterior_beta"])
        post_var = (pa * pb) / (((pa + pb) ** 2) * (pa + pb + 1.0))
        d = "long" if p_mean >= 0.58 else "short" if p_mean <= 0.42 else "neutral"
        return build_signal(
            strategy_id="G14", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" else "DEVELOPING",
            observed_conditions=[f"Bayesian posterior mean={p_mean:.3f}, std={math.sqrt(post_var):.3f}"],
            confirmation_status="confirmed" if d != "neutral" else "uncertain_posterior", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={"posterior_mean": p_mean, "posterior_alpha": pa, "posterior_beta": pb},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"posterior_variance": post_var, "conjugate": conj},
            market_regime="bayesian_updating", supporting_evidence=["Reuses beta_update and bayesian_conjugate"],
            contradictory_evidence=[], known_limitations=["Assumes exchangeable Bernoulli outcomes."],
        )

    if sid == "G15":
        X, y = data.get("features"), data.get("labels")
        if not isinstance(X, list) or not isinstance(y, list) or len(X) < 30 or len(X) != len(y):
            return data_required_signal(strategy_id="G15", missing_data=["features (N x D, N>=30)", "labels (N)"], reason="ML Strategy requires >= 30 aligned feature rows and out-of-sample split.", context=ctx)
        split = int(len(X) * 0.7)
        X_tr, y_tr = X[:split], y[:split]
        X_te, y_te = X[split:], y[split:]
        model_name = str(params.get("model", "gbdt")).lower()
        if model_name == "decision_tree":
            res = decision_tree_classify(X_tr, [int(v) for v in y_tr], X_te, max_depth=int(params.get("max_depth", 3)))
            pred = res["test_predictions"][-1]
            d = "long" if pred > 0 else "short"
        else:
            res = gbdt_regress(X_tr, [float(v) for v in y_tr], X_te, n_estimators=int(params.get("n_estimators", 15)), max_depth=2)
            pred = res["test_predictions"][-1]
            d = "long" if pred > 0 else "short" if pred < 0 else "neutral"
        psi = concept_drift_psi([float(r[0]) for r in X_tr], [float(r[0]) for r in X_te])
        drift_warn = psi["psi"] >= float(params.get("psi_alert", 0.25))
        return build_signal(
            strategy_id="G15", **ctx_meta(ctx), setup_state="INVALIDATED" if drift_warn else ("CONFIRMED" if d != "neutral" else "NO_SETUP"),
            observed_conditions=[f"Causal train/OOS split ({split}/{len(X_te)}): latest_OOS_pred={pred:.4f}, feature_PSI={psi['psi']:.3f}"],
            confirmation_status="drift_invalidated" if drift_warn else "confirmed", missing_conditions=[],
            directional_hypothesis="neutral" if drift_warn else d,
            relevant_price_levels={"latest_oos_prediction": pred, "psi": psi["psi"]},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"drift_detected": drift_warn},
            market_regime="ml_oos_walk_forward", supporting_evidence=["Strict chronological train->OOS separation"],
            contradictory_evidence=["Feature concept drift PSI >= 0.25"] if drift_warn else [],
            known_limitations=["ML models require substantial out-of-sample testing to avoid overfitting."],
        )

    if sid == "G16":
        sigs = data.get("model_signals")
        if not isinstance(sigs, list) or len(sigs) < 2:
            return data_required_signal(strategy_id="G16", missing_data=["model_signals (list of signal vectors or scalars >= 2)"], reason="Ensemble Strategy requires >= 2 sub-model signals.", context=ctx)
        latest = [float(s[-1] if isinstance(s, list) else s) for s in sigs]
        weights = params.get("weights")
        if isinstance(weights, list) and len(weights) == len(latest):
            w = np.asarray(weights, dtype=float)
            w = w / max(float(np.sum(np.abs(w))), 1e-12)
        else:
            w = np.ones(len(latest)) / len(latest)
        combined = float(np.sum(w * np.asarray(latest)))
        disagreement = float(np.std(latest))
        d = "long" if combined > 0.25 else "short" if combined < -0.25 else "neutral"
        return build_signal(
            strategy_id="G16", **ctx_meta(ctx), setup_state="CONFIRMED" if d != "neutral" and disagreement < 0.8 else "DEVELOPING",
            observed_conditions=[f"Ensemble combined={combined:+.3f}, model_disagreement_std={disagreement:.3f}"],
            confirmation_status="confirmed" if d != "neutral" else "high_disagreement_or_flat", missing_conditions=[],
            directional_hypothesis=d, relevant_price_levels={"combined_signal": combined, "disagreement_std": disagreement, "inputs": latest},
            hypothetical_invalidation_level=None, hypothetical_risk_info={"weights": w.tolist()},
            market_regime="ensemble", supporting_evidence=["Weighted multi-model signal consensus"],
            contradictory_evidence=["High model disagreement"] if disagreement >= 0.8 else [],
            known_limitations=["Ensemble gains diminish if sub-models are collinear."],
        )

    # G17 Adaptive Strategy
    prices = _extract_prices(data)
    if prices is None or len(prices) < 30:
        return data_required_signal(strategy_id="G17", missing_data=["prices/bars (>= 30)"], reason="Adaptive Strategy requires >= 30 prices for regime-dependent evaluation.", context=ctx)
    p_arr = np.asarray(prices, dtype=float)
    rets = (np.diff(p_arr) / p_arr[:-1]).tolist()
    reg_perf = regime_performance_breakdown(rets, vol_window=min(15, len(rets) // 3))
    reg = descriptive_regime(rets, window=min(10, len(rets) // 3), calibration=min(20, len(rets) // 2))
    # Champion-challenger: momentum vs mean-reversion based on trailing causal regime
    mode = "momentum" if reg["latest_trend"] in ("up", "down") else "mean_reversion"
    last_ret = rets[-1]
    d = ("long" if reg["latest_trend"] == "up" else "short") if mode == "momentum" else ("long" if last_ret < 0 else "short")
    return build_signal(
        strategy_id="G17", **ctx_meta(ctx), setup_state="CONFIRMED",
        observed_conditions=[f"Adaptive selection='{mode}' under regime={reg['latest_trend']}/{reg['latest_volatility']}"],
        confirmation_status="confirmed", missing_conditions=[], directional_hypothesis=d,
        relevant_price_levels={"selected_sub_strategy": mode, "regime_breakdown": reg_perf["regimes"]},
        hypothetical_invalidation_level=None, hypothetical_risk_info={"regime": reg},
        market_regime=f"{reg['latest_trend']}_{reg['latest_volatility']}",
        supporting_evidence=["Reuses causal regime_performance_breakdown"],
        contradictory_evidence=["Adaptive switching can chase noise if regimes flip rapidly"],
        known_limitations=["Champion-challenger adaptation requires out-of-sample walk-forward verification."],
    )


def evaluate(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Evaluate Category G Quantitative Trading strategy (G01–G17)."""
    sid = strategy_id.strip().upper()
    p = params or {}
    ctx = context or {}
    if sid == "G01":
        return _eval_g01(data, p, ctx)
    if sid == "G02":
        return _eval_g02(data, p, ctx)
    if sid == "G03":
        return _eval_g03(data, p, ctx)
    if sid == "G04":
        return _eval_g04(data, p, ctx)
    if sid == "G05":
        return _eval_g05(data, p, ctx)
    if sid in ("G06", "G07", "G12", "G13"):
        return _eval_g06_g07_g12_g13(sid, data, p, ctx)
    if sid == "G08":
        return _eval_g08(data, p, ctx)
    if sid == "G09":
        return _eval_g09(data, p, ctx)
    if sid in ("G10", "G11"):
        return _eval_g10_g11(sid, data, p, ctx)
    if sid in ("G14", "G15", "G16", "G17"):
        return _eval_g14_g15_g16_g17(sid, data, p, ctx)
    raise ValueError(f"Unknown Category G strategy ID: {strategy_id}")


def generate_signals(strategy_id: str, data: dict[str, Any], params: dict[str, Any] | None = None) -> list[int]:
    """Generate causal bar-by-bar directional signals (+1, -1, 0) for backtestable Category G strategies."""
    sid = strategy_id.strip().upper()
    p = params or {}
    bars = parse_bars(data.get("bars")) if data.get("bars") else None
    prices = bars.closes.tolist() if bars is not None else _extract_prices(data)
    if prices is None:
        raise ValueError(f"Strategy {sid} requires OHLCV bars or price series for single-series backtesting.")
    n = len(prices)
    signals = [0] * n
    warmup = min(max(15, int(p.get("warmup", 25))), max(2, n - 2))

    if sid in ("G01", "G08") and data.get("series_x"):
        sx = [float(v) for v in data["series_x"]]
        for i in range(warmup, n):
            res = evaluate(sid, {"series_y": prices[: i + 1], "series_x": sx[: i + 1]}, p)
            if res["setup_state"] == "CONFIRMED":
                signals[i] = 1 if res["directional_hypothesis"] == "long" else -1 if res["directional_hypothesis"] == "short" else 0
        return signals

    if sid in ("G03", "G04", "G05", "G08", "G09", "G10", "G14", "G17"):
        for i in range(warmup, n):
            res = evaluate(sid, {"prices": prices[: i + 1]}, p)
            if res["setup_state"] == "CONFIRMED":
                signals[i] = 1 if res["directional_hypothesis"] == "long" else -1 if res["directional_hypothesis"] == "short" else 0
        return signals

    raise ValueError(f"Strategy {sid} is cross-sectional/multi-model; evaluate via evaluate() or portfolio simulation.")
