"""Read-only Sierra action for probability, stochastic, econometrics, derivatives, HFT, risk, portfolio, ML & backtesting."""

from __future__ import annotations

import json

import numpy as np

from core import quant_backtesting as qb
from core import quant_derivatives_ext as qd
from core import quant_econometrics_ext as qee
from core import quant_finance_ext as qfe
from core import quant_ml_forecasting as qml
from core import quant_probability as qp
from core import quant_risk_portfolio_fi as qrp
from core import quant_statistics as qs
from core import quant_stochastic as qst
from core import quant_strategies_hft as qsh

_OPERATIONS = {
    # Probability, Distributions & Advanced Probability (Domains 05-07)
    "probability_bounds": qp.probability_bounds,
    "bayesian_conjugate": qp.bayesian_conjugate,
    "empirical_mgf_cf": qp.empirical_mgf_cf,
    "extended_distribution": qp.extended_distribution,
    "mixture_normal": qp.mixture_normal_evaluate,
    "multivariate_normal_or_t": qp.multivariate_normal_or_t,
    "ks_goodness_of_fit": qp.kolmogorov_smirnov_test,
    "copula": qp.copula_evaluate,
    "evt_pot_gpd": qp.evt_pot_gpd,
    "esscher_tilt": qp.esscher_tilt,
    "multinomial_evaluate": qp.multinomial_evaluate,
    "block_maxima_gev": qp.block_maxima_gev_fit,
    "vine_copula_3d": qp.vine_copula_3d,
    "copula_portfolio_sim": qp.copula_portfolio_sim,
    # Extended Statistics (Domain 08)
    "robust_stats": qs.robust_stats,
    "hypothesis_test": qs.hypothesis_test,
    "regularized_regression": qs.regularized_regression,
    "logistic_regression": qs.logistic_regression,
    "quantile_regression": qs.quantile_regression,
    "huber_regression": qs.huber_regression,
    "regression_diagnostics_ext": qs.regression_diagnostics_ext,
    "block_bootstrap": qs.block_bootstrap,
    "jackknife": qs.jackknife,
    "kde": qs.kde_evaluate,
    "sample_size_power": qs.sample_size_power,
    "polynomial_regression": qs.polynomial_regression,
    "glm_poisson_gamma": qs.glm_poisson_gamma,
    "ancova": qs.ancova,
    "gmm_estimator": qs.gmm_moment_estimator,
    "white_heteroskedasticity": qs.white_heteroskedasticity_test,
    # Stochastic Processes & Simulation (Domains 09 & 21)
    "markov_chain": qst.markov_chain_analysis,
    "ctmc": qst.ctmc_transition_probs,
    "hmm": qst.hmm_forward_viterbi,
    "simulate_advanced_process": qst.simulate_advanced_process,
    "barrier_hitting_probability": qst.barrier_hitting_probability,
    "ito_lemma": qst.ito_lemma_transform,
    "qmc": qst.quasi_monte_carlo,
    "variance_reduced_mc": qst.variance_reduced_mc,
    "mcmc": qst.mcmc_sample,
    "fokker_planck_1d": qst.fokker_planck_1d,
    "importance_sampling": qst.importance_sampling,
    "rejection_sampling": qst.rejection_sampling,
    "gibbs_bivariate_normal": qst.gibbs_bivariate_normal,
    "hmc_sample": qst.hmc_sample,
    "particle_filter_1d": qst.particle_filter_1d,
    # Financial Math Ext (Domain 11)
    "kelly_criterion": qfe.kelly_criterion,
    "utility_certainty_equivalent": qfe.utility_certainty_equivalent,
    "drawdown_leverage": qfe.drawdown_leverage_analysis,
    # Econometrics Ext (Domain 12)
    "phillips_perron": qee.phillips_perron,
    "johansen_cointegration": qee.johansen_cointegration,
    "granger_causality": qee.granger_causality,
    "arma_arima": qee.arma_fit_forecast,
    "har_rv": qee.har_rv,
    "exponential_smoothing": qee.exponential_smoothing,
    "cusum_break": qee.cusum_structural_break,
    "hurst_exponent": qee.hurst_exponent,
    "causal_panel": qee.causal_panel_methods,
    "sarimax": qee.sarimax_fit_forecast,
    "vecm": qee.vecm_fit,
    "figarch": qee.figarch_filter,
    "ekf_ukf_filter": qee.ekf_ukf_filter,
    "seasonal_decompose": qee.seasonal_decompose,
    "dynamic_factor": qee.dynamic_factor_extract,
    # Derivatives & Volatility (Domains 14-15)
    "bsm_full_greeks": qd.bsm_full_greeks,
    "portfolio_greeks": qd.portfolio_greeks,
    "black76_option": qd.black76_option,
    "bachelier_option": qd.bachelier_option,
    "binomial_tree_option": qd.binomial_tree_option,
    "trinomial_tree_option": qd.trinomial_tree_option,
    "crank_nicolson_option_pde": qd.crank_nicolson_option_pde,
    "lsm_american_option": qd.lsm_american_option,
    "exotic_option": qd.exotic_option,
    "merton_jump_option": qd.merton_jump_option,
    "heston_option": qd.heston_option,
    "sabr_implied_vol": qd.sabr_implied_vol,
    "sabr_calibrate": qd.sabr_calibrate,
    "bipower_jump_variation": qd.bipower_jump_variation,
    "svi_check_arbitrage": qd.svi_check_arbitrage,
    "svi_fit": qd.svi_fit,
    "iv_rank_percentile": qd.iv_rank_percentile,
    "variance_swap_strike": qd.variance_swap_strike,
    "implied_correlation": qd.implied_correlation,
    "bates_option": qd.bates_option,
    "variance_gamma_option": qd.variance_gamma_option,
    "dupire_local_vol": qd.dupire_local_vol,
    "american_pde_psor": qd.american_pde_psor,
    "bachelier_implied_vol": qd.bachelier_implied_vol,
    "ssvi_surface": qd.ssvi_surface_and_arbitrage,
    "forward_volatility": qd.forward_volatility,
    "realized_kernel_vol": qd.realized_kernel_vol,
    # Quant Strategies & HFT Microstructure (Domains 16-17)
    "pairs_spread_ou": qsh.pairs_spread_ou,
    "factor_neutralize": qsh.factor_neutralize,
    "alpha_decay": qsh.alpha_decay_profile,
    "strategy_capacity": qsh.strategy_capacity_estimate,
    "queueing_metrics": qsh.queueing_metrics,
    "orderbook_imbalance_ofi": qsh.orderbook_imbalance_ofi,
    "microstructure_liquidity": qsh.microstructure_liquidity_metrics,
    "almgren_chriss": qsh.almgren_chriss,
    "avellaneda_stoikov": qsh.avellaneda_stoikov,
    "momentum_carry_rank": qsh.momentum_carry_rank,
    "glosten_milgrom": qsh.glosten_milgrom_spread,
    "lee_ready": qsh.lee_ready_classify,
    "epps_correlation": qsh.epps_correlation_curve,
    "simulate_exchange_lob": qsh.simulate_exchange_lob,
    # Risk, Portfolio & Fixed Income (Domains 18-20)
    "cornish_fisher_var_es": qrp.cornish_fisher_var_es,
    "portfolio_var_decomposition": qrp.portfolio_var_decomposition,
    "risk_of_ruin": qrp.risk_of_ruin,
    "merton_credit": qrp.merton_credit_model,
    "counterparty_ee_pfe": qrp.counterparty_ee_pfe,
    "mean_variance_optimize": qrp.mean_variance_optimize,
    "black_litterman": qrp.black_litterman,
    "min_cvar_portfolio": qrp.min_cvar_portfolio,
    "factor_attribution": qrp.factor_attribution,
    "interest_rate_swap": qrp.interest_rate_swap,
    "credit_hazard_cds": qrp.credit_hazard_cds,
    "short_rate_bond": qrp.short_rate_bond,
    "calibrate_nelson_siegel": qrp.calibrate_nelson_siegel,
    "reverse_stress_test": qrp.reverse_stress_test,
    "liquidity_adjusted_var": qrp.liquidity_adjusted_var,
    "incremental_var": qrp.incremental_var,
    "robust_turnover_mvo": qrp.robust_turnover_mvo,
    "yield_to_call": qrp.yield_to_call,
    "key_rate_duration": qrp.key_rate_duration,
    "hull_white_bond_option": qrp.hull_white_bond_option,
    "calibrate_svensson": qrp.calibrate_svensson,
    "arrow_debreu_sdf": qrp.arrow_debreu_sdf,
    # ML & Forecasting (Domains 23-24)
    "decision_tree_classify": qml.decision_tree_classify,
    "gbdt_regress": qml.gbdt_regress,
    "linear_svm": qml.linear_svm,
    "kmeans_cluster": qml.kmeans_cluster,
    "gmm_em": qml.gmm_em,
    "concept_drift_psi": qml.concept_drift_psi,
    "shapley_linear": qml.shapley_linear_attribution,
    "directional_probabilities": qml.directional_scenario_probabilities,
    "expected_price_range": qml.expected_price_range,
    "brier_decomposition": qml.brier_decomposition_reliability,
    "platt_scaling": qml.platt_scaling,
    "kernel_svm_rbf": qml.kernel_svm_rbf,
    "mlp_backprop": qml.mlp_backprop,
    "scaled_dot_product_attention": qml.scaled_dot_product_attention,
    "gmm_multidim_em": qml.gmm_multidim_em,
    "q_learning_tabular": qml.q_learning_tabular,
    "bias_variance_bootstrap": qml.bias_variance_bootstrap,
    "breakout_reversal_probabilities": qml.breakout_reversal_probabilities,
    # Backtesting & Validation (Domain 25)
    "extended_performance": qb.extended_performance_metrics,
    "trade_excursion": qb.trade_excursion_metrics,
    "psr": qb.probabilistic_sharpe_ratio,
    "dsr": qb.deflated_sharpe_ratio,
    "pbo": qb.probability_backtest_overfitting,
    "leakage_audit": qb.leakage_audit,
    "parameter_sensitivity_grid": qb.parameter_sensitivity_grid,
    "regime_performance_breakdown": qb.regime_performance_breakdown,
    "survivorship_bias_check": qb.survivorship_bias_check,
}


def run(parameters):
    if not isinstance(parameters, dict):
        return "Supply an object of quantitative finance model parameters."
    operation = parameters.get("operation")
    if not isinstance(operation, str) or operation not in _OPERATIONS:
        return "Unsupported quant_models operation."

    kwargs = {}
    if "params_json" in parameters and parameters["params_json"] is not None:
        raw = parameters["params_json"]
        if isinstance(raw, dict):
            kwargs.update(raw)
        elif isinstance(raw, str) and raw.strip():
            try:
                decoded = json.loads(raw)
            except json.JSONDecodeError as exc:
                return f"Invalid params_json: {exc}"
            if not isinstance(decoded, dict):
                return "params_json must decode to a JSON object."
            kwargs.update(decoded)

    for k, v in parameters.items():
        if k not in {"operation", "params_json"} and v is not None:
            kwargs[k] = v

    fn = _OPERATIONS[operation]
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            result = fn(**kwargs)
        return json.dumps({"operation": operation, "result": result}, allow_nan=False)
    except (TypeError, ValueError, ArithmeticError, np.linalg.LinAlgError) as error:
        return f"Calculation unavailable: {error}"


_NUMBER = {"type": "NUMBER"}
_VECTOR = {"type": "ARRAY", "items": _NUMBER}

TOOL = {
    "name": "quant_models",
    "description": (
        "Read-only quantitative finance & statistical modeling engine (research/simulation only, never live execution). "
        "Covers probability bounds/copulas/EVT/extended distributions, t/ANOVA/Ridge/Lasso/Logistic/Quantile regressions, "
        "stochastic processes (CTMC, HMM, Hawkes, Heston, Merton JD, fBM, barrier target-before-stop hitting probabilities, "
        "QMC Sobol/Halton, variance-reduced MC, MCMC), Kelly/utility sizing, econometrics (PP, Johansen, Granger, ARIMA, "
        "HAR-RV, CUSUM, Hurst, DiD/2SLS), derivatives (13 BSM Greeks, Black-76, Bachelier, CRR/Trinomial, PDE, LSM, Heston, "
        "SABR, Exotics, SVI, Variance Swaps), pairs/OU half-life/Almgren-Chriss/Avellaneda-Stoikov/VPIN/Kyle lambda, "
        "Cornish-Fisher/Euler VaR/Merton credit/MVO/Black-Litterman/Min-CVaR/IRS/CDS/Vasicek/CIR, lightweight ML & calibrated "
        "directional probabilities, and backtesting PSR/DSR/PBO/leakage audits. Pass parameters directly or via params_json."
    ),
    "parameters": {
        "type": "OBJECT",
        "required": ["operation"],
        "properties": {
            "operation": {"type": "STRING", "enum": list(_OPERATIONS)},
            "params_json": {"type": "STRING", "description": "JSON object string of arguments for the chosen operation."},
            "spot": _NUMBER,
            "strike": _NUMBER,
            "years": _NUMBER,
            "rate": _NUMBER,
            "volatility": _NUMBER,
            "returns": _VECTOR,
            "values": _VECTOR,
            "seed": {"type": "INTEGER"},
        },
    },
    "handler": run,
}
