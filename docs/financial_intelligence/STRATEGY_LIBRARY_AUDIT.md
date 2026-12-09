# Sierra Trading Strategy Library — Phase 00 Audit

## 1. Existing Infrastructure Audit

Inspected modules across `core/`, `actions/`, `config/`, and `tests/`:

- **Runtime & Environment**: Python 3.12.14 (`.venv`), `numpy 2.5.3`, Python stdlib (`math`, `statistics`, `zoneinfo`, `decimal`, `json`, `sqlite3`).
- **Baseline Tests**:
  - `tests/test_finan*.py`: 165/165 passing.
  - `tests/test_quant*.py`: 41/41 passing.
- **Security Gate (`core/financial_policy.py`)**:
  - `_READ_TOOLS` allowlist enforces read-only financial tool dispatch and blocks order placement, broker URLs, credentials, and mutations across `action_loader`, `plugin_loader`, `cognitive_engine`, and `main.py`.
- **Existing Strategy & Indicator Engines (Preserved Unchanged)**:
  - `core/financial_strategy.py`: `technical_profile` (SMA, EMA, RSI Wilder, ATR Wilder, ADX Wilder, MACD 12/26/9, Bollinger, Keltner, Donchian, Stochastic %K, rolling/anchored VWAP proxy, OBV, MFI, relative volume, opening gap return, candle body/wicks, `inside_bar`/`outside_bar`, range break, classic pivots, Amihud proxy), `backtest` & `walk_forward` for `("moving_average", "momentum", "breakout", "zscore_reversion")`, `quote_metrics`, `factor_association`.
  - `core/financial_analysis.py`: `moving_average_backtest`, `european_option`, `risk_summary`, `conditional_probability`, `brier_score`.
  - `core/financial_simulation.py`: `strategy_backtest` (`equal_weight`, `cross_sectional_momentum`, `inverse_volatility`), `rebalance_backtest`, `rebalance_with_actions`.
  - `core/financial_derivatives.py` & `core/quant_derivatives_ext.py`: IV inversion, IV slice arbitrage checks, futures basis, multi-leg expiry payoffs, 13 BSM Greeks, Black-76, Bachelier, CRR/Trinomial, PDE, LSM, Heston, SABR, SVI, IV rank, variance swaps, implied correlation.
  - `core/financial_microstructure.py` & `core/quant_strategies_hft.py`: L2 `depth_snapshot`, `replay_depth`, `trade_flow` (quote-signed delta, effective/realized spread), `pairs_spread_ou`, `factor_neutralize`, `alpha_decay_profile`, `strategy_capacity_estimate`, `queueing_metrics`, `orderbook_imbalance_ofi`, `microstructure_liquidity_metrics` (Roll, Kyle lambda, Amihud, VPIN, Hayashi-Yoshida), `almgren_chriss`, `avellaneda_stoikov`, `momentum_carry_rank`, `glosten_milgrom_spread`, `lee_ready_classify`, `epps_correlation_curve`, `simulate_exchange_lob`.
  - `core/financial_econometrics.py` & `core/quant_econometrics_ext.py`: ADF/KPSS, Engle-Granger & Johansen cointegration, Granger causality, Kalman filter, EKF/UKF, Markov transitions, ARIMA, HAR-RV, Hurst exponent, CUSUM, event study.
  - `core/financial_timeseries.py` & `core/financial_volatility.py` & `core/financial_dcc.py`: `descriptive_regime`, `range_volatility`, EWMA, GARCH/EGARCH/GJR-GARCH, DCC(1,1).
  - `core/quant_ml_forecasting.py`: Decision tree, GBDT, Linear/RBF SVM, MLP, K-Means, GMM, Shapley, PSI drift, Platt scaling, Brier decomposition, `breakout_reversal_probabilities`.
  - `core/quant_backtesting.py`: `extended_performance_metrics`, `trade_excursion_metrics`, `probabilistic_sharpe_ratio`, `deflated_sharpe_ratio`, `probability_backtest_overfitting`, `leakage_audit`, `parameter_sensitivity_grid`, `regime_performance_breakdown`, `survivorship_bias_check`.
  - `core/trading_alerts.py` & `actions/market_details.py` & `actions/market_briefing.py`: Read-only FYERS quotes, 1-min candles, options chain v3, market depth.

## 2. Category Coverage Audit (127 Strategies: A01–H16)

| Category | Count | Existing Coverage at Baseline | Action Required |
|---|---|---|---|
| A — Price Action (`A01`–`A16`) | 16 | `technical_profile` has basic `inside_bar`, `outside_bar`, `opening_gap_return`, `body`/`wicks`, `close_above/below_previous_range`. No executable strategy rules or signal schema. | Implement shared structure/swing/breakout/retest/sweep primitives + all 16 strategies (`A01`–`A16`). |
| B — SMC & ICT (`B01`–`B20`) | 20 | None as executable strategies (reuses `A11` sweep logic once built). | Implement explicit, versioned, configurable definitions for all 20 strategies (`B01`–`B20`) framed as research hypotheses. |
| C — Technical Indicators (`C01`–`C14`) | 14 | `C01` (SMA only), `C12` (close > high only) in `financial_strategy.backtest`; indicator arrays in `technical_profile`. | Reuse existing indicators/backtest; extend `C01`/`C12` and implement `C02`–`C11`, `C13`, `C14` with causal no-leakage guarantees. |
| D — Indian F&O (`D01`–`D13`) | 13 | FYERS read-only data adapters + option pricing/Greeks/payoff/basis math in `financial_derivatives` & `quant_derivatives_ext`. | Implement all 13 strategies composing A/C/derivatives engines + NSE/BSE/MCX specs & costs; mark `D11` institutional flow `DATA_REQUIRED` when absent. |
| E — Global Forex (`E01`–`E19`) | 19 | `frankfurter` / `financial_fx_panel` translation, `financial_econometrics` correlation/cointegration. | Implement all 19 strategies with session/pip/swap/spread modeling; mark macro/rate/COT/news inputs `DATA_REQUIRED` when absent. |
| F — Gold & Commodities (`F01`–`F12`) | 12 | `futures_basis`, `range_volatility`, `event_study`, `cointegration`. | Implement all 12 strategies reusing FX/session/breakout/basis engines; mark real-yield/COMEX-OI/inventory inputs `DATA_REQUIRED` when absent. |
| G — Quantitative (`G01`–`G17`) | 17 | Core math/models exist for `G01`, `G03`, `G04`, `G05`, `G07`–`G15` in `quant_strategies_hft`, `quant_ml_forecasting`, `financial_strategy`, `financial_econometrics`, `quant_derivatives_ext`. | Preserve underlying math; wrap and integrate all 17 strategies (`G01`–`G17`) into unified signal & backtest pipeline, adding `G02`, `G06`, `G16`, `G17`. |
| H — Order Flow & HFT Research (`H01`–`H16`) | 16 | Core math/replay exist for `H01`–`H03`, `H10`–`H13`, `H16` in `financial_microstructure` & `quant_strategies_hft`. | Implement `H04`–`H09`, `H14`, `H15` & unified wrappers for all 16; enforce `DATA_REQUIRED` when tick/L2/footprint/cross-venue feeds are omitted and strictly offline `simulation_only`. |

## 3. Blockers & Data Availability

- Historical tick-by-tick, L2 order-book, footprint, FII/DII participant OI, COT positioning, economic surprise consensus, real yield series, and inventory surprise series are **not bundled** locally.
- Any strategy whose live/historical evaluation requires these feeds supports caller-supplied inputs for deterministic computation and explicitly fails closed with `DATA_REQUIRED` (or `INSUFFICIENT_DATA` signal state) when omitted.
- All newly implemented strategies start with `validation_status = "UNVALIDATED"` (unit-tested on deterministic synthetic fixtures, not empirically validated for live profitability).
