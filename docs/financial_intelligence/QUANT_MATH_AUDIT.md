# Sierra Quantitative Mathematics Audit (Phase 00 Baseline)

## Baseline Inspection Summary

- **Python runtime**: Python 3.12 (`.venv`) on Apple Silicon macOS.
- **Numerical stack installed**: `numpy 2.5.3` + Python 3.12 stdlib (`math`, `cmath`, `statistics`, `fractions`, `decimal`, `random`).
- **Not installed (and not required unless strictly needed)**: `scipy`, `sympy`, `pandas`, `statsmodels`, `scikit-learn`, `arch`, `cvxpy`, `QuantLib`, `numba`.
- **Existing baseline tests**: `tests/test_finan*.py` — **165/165 tests passing** (0.643s).
- **Existing financial actions**: 14 tools (`financial_analysis`, `financial_calendar`, `financial_derivatives`, `financial_econometrics`, `financial_fundamentals`, `financial_history`, `financial_microstructure`, `financial_observations`, `financial_risk`, `financial_simulation`, `financial_statistics`, `financial_strategy`, `financial_timeseries`, `financial_validation`).
- **Security baseline**: `core/financial_policy.py` enforces `_READ_TOOLS` allowlist and rejects order/execution/credential payloads and broker targets.

## Preserved Existing Implementations (Reused, Not Rewritten)

| Existing Module | Reused Capabilities | Decision |
|---|---|---|
| `core/financial_analysis.py` | `present_value`, `beta_update`, `european_option`, `risk_summary`, `moving_average_backtest`, `conditional_probability`, `brier_score` | Preserve unchanged; extend via new modules |
| `core/financial_statistics.py` | `matrix_operation`, `numerical_integral` (trapezoid), `spectrum`, `combinatorics`, `probability_table`, `bayes_hypotheses`, `describe`, `outliers`, `association`, `regression`, `resample`, `adjusted_p`, `z_test_mean` | Preserve unchanged; add missing inference & lin-alg in extension modules |
| `core/financial_distributions.py` | 19 distribution families (PDF/PMF, partial CDF/quantile, seeded RNG, 6 MLE fits) | Preserve unchanged; add full CDF/quantile/GoF + missing families in `quant_probability.py` |
| `core/financial_econometrics.py` | `stationarity` (ADF/KPSS), `cointegration` (Engle-Granger), `serial_dependence`, `regression_diagnostics`, `arch_diagnostic`, `vector_autoregression`, `level_changes`, `kalman_filter`, `markov_transitions` | Preserve unchanged; extend with PP, Johansen, Granger, ARMA/ARIMA, HAR-RV, Hurst, CUSUM, DiD/2SLS |
| `core/financial_volatility.py` & `core/financial_dcc.py` | GARCH(1,1), EGARCH(1,1), GJR-GARCH(1,1), DCC(1,1) | Preserve unchanged |
| `core/financial_derivatives.py` | `implied_volatility`, `volatility_slice`, `futures_basis`, `option_payoff` | Preserve unchanged; extend with Black-76, Bachelier, Trees, LSM, PDE, Heston, SABR, Exotics, 13 Greeks, SVI |
| `core/financial_risk.py`, `core/financial_allocation.py`, `core/financial_rates.py` | `performance`, `trade_metrics`, `portfolio`, `risk_budgeting`, `hierarchical_risk_parity`, `bond`, `bootstrap_curve`, `curve_price`, `fit_zero_curve`, `wacc`, `dcf`, forecast evaluation | Preserve unchanged; extend with Efficient Frontier, Black-Litterman, Ledoit-Wolf, CVaR LP, Vasicek/CIR/IRS/CDS, Merton PD |
| `core/financial_microstructure.py` & `core/financial_strategy.py` | `depth_snapshot`, `replay_depth`, `trade_flow`, `technical_profile`, `backtest`, `walk_forward`, `quote_metrics`, `factor_association` | Preserve unchanged; extend with OU half-life, Almgren-Chriss, Avellaneda-Stoikov, VPIN, Kyle lambda, Amihud, Queues |
| `core/financial_validation.py` & `core/financial_simulation.py` | `validation_splits` (purged/CPCV), `conformal_interval`, `forecast_audit`, `evaluate_forecasts`, `rebalance_backtest`, `rebalance_with_actions`, `strategy_backtest` | Preserve unchanged; extend with PSR, DSR, PBO, Ulcer/Omega, leakage checks |

## Baseline Gap Summary Across 25 Domains

- **Complete at baseline**: Basic combinatorics, basic matrix ops (`multiply`, `svd`, `qr`, `cholesky`, `eigh`, `solve`), discrete Bayes, basic OLS/correlations/bootstrap/BH, TVM/NPV/IRR/WACC/DCF.
- **Partial at baseline**: Numerical integration (trapezoid only), Distributions (19 families, many lacking CDF/quantile/GoF), Stochastic simulation (GBM/Brownian/OU only), Econometrics & Volatility, Signal (FFT & mutual info only), Derivatives (BSM 1st-order Greeks & bisection IV), Strategy & Microstructure, Risk/Portfolio/Fixed Income, Forecasting & Backtesting.
- **Missing at baseline**: Fundamental math solver/graphs/recurrences, Extended Linear Algebra (PCA/ICA/pinv/LU/Higham PSD), Calculus/AD/ODE/PDE, Root-finding/splines/Gauss quadrature, Probability inequalities & Copulas/EVT, Regularized/Logistic/Quantile/Robust regression & t/ANOVA tests, Optimization (Simplex LP, QP, BFGS/L-BFGS, DE/PSO/SA), Game theory/MDP/Bandits, Wavelets/Causal filters/Transfer entropy, Exotics/Heston/SABR/SVI/13 Greeks, Almgren-Chriss/Avellaneda-Stoikov/VPIN, Black-Litterman/Min-CVaR/Vasicek/CIR/IRS/CDS, Lightweight ML & Target-before-SL barrier probabilities, PSR/DSR/PBO.
