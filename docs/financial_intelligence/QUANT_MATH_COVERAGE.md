# Quantitative Mathematics Coverage Matrix (25 Domains)

Authoritative machine-readable registries:
- [quant_math_registry.json](file:///Users/vedant/Desktop/Sierra/config/quant_math_registry.json) (48 capability entries: 46 `COMPLETE`, 1 `KNOWLEDGE_ONLY`, 1 `DATA_REQUIRED`)
- [quant_formula_registry.json](file:///Users/vedant/Desktop/Sierra/config/quant_formula_registry.json) (26 centralized formula entries covering all 25 domains)
- Baseline upstream ledger (preserved unchanged): [financial_requirements.json](file:///Users/vedant/Desktop/Sierra/config/financial_requirements.json)

| Domain | Topic Group | Final Status | Implementation Module(s) |
| --- | --- | --- | --- |
| 01 Fundamental Mathematics | Arithmetic, progressions, polynomials, complex, logic, graphs, recurrences, combinatorics | COMPLETE | `core/financial_statistics.py`, `core/quant_core_math.py` |
| 02 Linear Algebra | Core ops + pinv, LU, rank, norms, projections, PCA, FastICA, Ledoit-Wolf, Higham PSD | COMPLETE | `core/financial_statistics.py`, `core/quant_core_math.py` |
| 03 Calculus & Differential Equations | Forward dual AD, symbolic diff, gradient, Jacobian, Hessian, RK4/RK45 ODE, Crank-Nicolson PDE | COMPLETE | `core/quant_core_math.py` |
| 04 Numerical Analysis | Bisection, Newton, Secant, Brent, Fixed-point, Cubic Spline, Lagrange, Adaptive Simpson, Gauss-Legendre | COMPLETE | `core/financial_statistics.py`, `core/quant_core_math.py` |
| 05 Probability Theory | Axioms, Bayes, Markov/Chebyshev/Jensen/Hoeffding/Chernoff, conjugate Bayes, MGF/CF | COMPLETE | `core/financial_statistics.py`, `core/financial_analysis.py`, `core/quant_probability.py` |
| 06 Probability Distributions | 19 base + full incomplete gamma/beta CDF/quantiles, KS-GoF, MVN/MVT, GEV/GPD/Skew/Mixture/Truncated | COMPLETE | `core/financial_distributions.py`, `core/quant_probability.py` |
| 07 Advanced Probability & Measure Theory | Gaussian/t/Clayton/Gumbel/Frank copulas, POT GPD EVT, Esscher tilting + registry axioms (`KNOWLEDGE_ONLY`) | COMPLETE / KNOWLEDGE_ONLY | `core/quant_probability.py`, `core/quant_registry.py` |
| 08 Statistics & Inference | OLS/corr/bootstrap + t/F/ANOVA/Chi2/JB/MWU, Ridge/Lasso/ElasticNet, Logistic, Quantile, Huber, VIF/BP, Block Bootstrap, KDE, Power | COMPLETE | `core/financial_statistics.py`, `core/quant_statistics.py` |
| 09 Stochastic Processes & Calculus | GBM/OU + CTMC, HMM, Hawkes, Merton JD, Heston, fBM, Euler-Maruyama/Milstein, Ito, barrier hitting | COMPLETE | `core/financial_timeseries.py`, `core/quant_stochastic.py` |
| 10 Mathematical Optimization | Two-phase Simplex LP, constrained QP, BFGS, L-BFGS, GD, Coord, SA, DE, PSO | COMPLETE | `core/quant_optimization.py` |
| 11 Financial Mathematics | TVM/NPV/IRR/XIRR/WACC/DCF + Kelly/fractional Kelly, CRRA/CARA/log utility, drawdown & leverage drag | COMPLETE | `core/financial_analysis.py`, `core/financial_risk.py`, `core/quant_finance_ext.py` |
| 12 Econometrics & Time-Series | ADF/KPSS/EG/VAR/GARCH/DCC/Kalman + PP, Johansen, Granger, ARIMA, HAR-RV, Holt-Winters, CUSUM, Hurst, DiD/2SLS | COMPLETE | `core/financial_econometrics.py`, `core/financial_volatility.py`, `core/quant_econometrics_ext.py` |
| 13 Signal Processing & Info Theory | FFT/MI + causal IIR/EMA filters, PSD, Haar DWT, cross-corr, KL/JS, permutation/sample/transfer entropy | COMPLETE | `core/financial_statistics.py`, `core/quant_signal.py` |
| 14 Derivatives Pricing | BSM/IV/basis + 13 Greeks, Black-76, Bachelier, CRR/Trinomial, PDE, LSM, Heston, SABR, Merton JD, Exotics | COMPLETE | `core/financial_derivatives.py`, `core/quant_derivatives_ext.py` |
| 15 Volatility Mathematics | EWMA/range/GARCH + Bipower/Jump variation, SVI fit & Durrleman g(k) arb check, IV rank, variance swap, implied corr | COMPLETE | `core/financial_timeseries.py`, `core/financial_volatility.py`, `core/quant_derivatives_ext.py` |
| 16 Quantitative Strategy Math | IC/backtest + Pairs hedge ratio, OU half-life, factor neutralization, alpha decay, square-root capacity | COMPLETE | `core/financial_strategy.py`, `core/quant_strategies_hft.py` |
| 17 Market Microstructure & HFT | L2 walk/trade flow + M/M/1 & M/M/c, OFI, Roll/Kyle/Amihud/VPIN, Almgren-Chriss, Avellaneda-Stoikov, HY cov (`DATA_REQUIRED` when tick data absent) | COMPLETE / DATA_REQUIRED | `core/financial_microstructure.py`, `core/quant_strategies_hft.py` |
| 18 Risk Mathematics | Hist VaR/ES/DD + Cornish-Fisher, Euler Component/Marginal VaR, Risk of Ruin, Merton PD, EE/PFE | COMPLETE | `core/financial_risk.py`, `core/quant_risk_portfolio_fi.py` |
| 19 Portfolio Mathematics | Risk budgeting/HRP + Efficient Frontier, Max Sharpe, Max Div, Black-Litterman, Min-CVaR LP, factor attribution | COMPLETE | `core/financial_allocation.py`, `core/quant_risk_portfolio_fi.py` |
| 20 Fixed Income & Rates | Bond/spot/bootstrap/Z-spread + IRS par rate/PV, CDS/hazard, Vasicek, CIR, nonlinear Nelson-Siegel calibration | COMPLETE | `core/financial_rates.py`, `core/quant_risk_portfolio_fi.py` |
| 21 Simulation & Comp Probability | Seeded MC + Sobol/Halton QMC, LHS, Stratified, Antithetic, Control variates, Metropolis-Hastings MCMC | COMPLETE | `core/financial_timeseries.py`, `core/quant_stochastic.py` |
| 22 Game Theory & Decision Math | Zero-sum Minimax LP, UCB1/Thompson/Eps-Greedy bandits, MDP Bellman Value Iteration, Prospect theory | COMPLETE | `core/quant_optimization.py` |
| 23 Machine Learning Math | CART Decision Tree, GBDT, Linear SVM, K-Means++, 1D GMM EM, Platt calibration, Shapley, PSI/KS drift | COMPLETE | `core/quant_ml_forecasting.py` |
| 24 Forecasting & Probability Math | Ledger/conformal/Brier + target-before-SL barrier prob, normalized 3-state scenario probs (`PROBABILITY_UNAVAILABLE` guard), Murphy Brier decomposition | COMPLETE | `core/financial_validation.py`, `core/quant_ml_forecasting.py` |
| 25 Backtesting & Performance Math | Purged/CPCV + Sortino/Calmar/Omega/Ulcer/IR/Alpha/Beta, PSR, DSR, PBO (CSCV), look-ahead leakage audit | COMPLETE | `core/financial_validation.py`, `core/quant_backtesting.py` |
