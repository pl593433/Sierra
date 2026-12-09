# Sierra Trading Strategy Library — Coverage Matrix (A01–H16)

Authoritative machine-readable registry: [strategy_library_registry.json](file:///Users/vedant/Desktop/Sierra/config/strategy_library_registry.json)

- **Total strategies**: 127 across 8 categories
- **Implementation statuses**: {'UNVALIDATED': 96, 'DATA_REQUIRED': 31}
- **Empirical validation statuses**: {'UNVALIDATED': 127} (unit-tested on deterministic fixtures; empirical market validation pending)

| ID | Name | Category | Status | Empirical Validation | Implementation Location | Shared Dependencies | Required Data |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A01 | Support and Resistance | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/strategy_engine.py:causal_swings, core/strategy_engine.py:cluster_sr_levels` | OHLCV |
| A02 | Breakout and Retest | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/strategy_engine.py:detect_breakout_retest, core/financial_strategy.py:technical_profile` | OHLCV |
| A03 | False Breakout | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/strategy_engine.py:detect_breakout_retest` | OHLCV |
| A04 | Trend Pullback | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/strategy_engine.py:causal_swings, core/strategy_engine.py:ema_series` | OHLCV |
| A05 | Inside Bar | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/financial_strategy.py:technical_profile` | OHLCV |
| A06 | Outside Bar | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/financial_strategy.py:technical_profile` | OHLCV |
| A07 | Pin Bar | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/strategy_engine.py` | OHLCV |
| A08 | Engulfing | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/strategy_engine.py` | OHLCV |
| A09 | Range Trading | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/strategy_engine.py` | OHLCV |
| A10 | Supply and Demand | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/strategy_engine.py` | OHLCV |
| A11 | Liquidity Sweep | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/strategy_engine.py:detect_liquidity_sweep` | OHLCV |
| A12 | Opening Range Breakout | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/strategy_engine.py:session_mask, core/strategy_engine.py:detect_breakout_retest` | OHLCV (intraday with timestamps) |
| A13 | Gap Filling | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/financial_strategy.py:technical_profile` | OHLCV |
| A14 | Gap and Go | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/strategy_engine.py` | OHLCV |
| A15 | Previous Day High/Low Breakout | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/strategy_engine.py:detect_breakout_retest` | OHLCV (intraday or daily) |
| A16 | Multi-Timeframe Confirmation | Price Action Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_price_action.py` | `core/strategy_engine.py` | OHLCV (multi-timeframe or resampled) |
| B01 | Order Block | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV |
| B02 | Breaker Block | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV |
| B03 | Mitigation Block | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV |
| B04 | Fair Value Gap | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV |
| B05 | Inverse Fair Value Gap | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV |
| B06 | Liquidity Grab | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py:detect_liquidity_sweep` | OHLCV |
| B07 | ICT Liquidity Sweep | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py:detect_liquidity_sweep, core/strategies_price_action.py` | OHLCV |
| B08 | Break of Structure | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV |
| B09 | Change of Character | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV |
| B10 | Market Structure Shift | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV |
| B11 | Optimal Trade Entry | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV |
| B12 | Premium and Discount | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV |
| B13 | Power of Three | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV (intraday) |
| B14 | Judas Swing | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV (intraday) |
| B15 | Silver Bullet | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py:session_mask` | OHLCV (intraday) |
| B16 | Kill Zone | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py:session_mask` | OHLCV (intraday) |
| B17 | SMT Divergence | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV (2 correlated instruments) |
| B18 | Turtle Soup | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py:detect_liquidity_sweep` | OHLCV |
| B19 | Displacement | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV |
| B20 | Liquidity Void | Smart Money Concepts and ICT Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_smc_ict.py` | `core/strategy_engine.py` | OHLCV |
| C01 | Moving Average Crossover | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/financial_analysis.py:moving_average_backtest, core/financial_strategy.py:backtest, core/quant_backtesting.py:parameter_sensitivity_grid` | OHLCV or closes |
| C02 | Trend Following | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/financial_strategy.py:technical_profile` | OHLCV |
| C03 | RSI Momentum Reversal | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/financial_strategy.py:technical_profile` | OHLCV |
| C04 | MACD Strategy | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/financial_strategy.py:technical_profile` | OHLCV |
| C05 | ATR Volatility Breakout | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/financial_strategy.py:technical_profile` | OHLCV |
| C06 | Bollinger Mean Reversion | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/financial_strategy.py:technical_profile` | OHLCV |
| C07 | Squeeze Breakout | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/financial_strategy.py:technical_profile` | OHLCV |
| C08 | VWAP Reversion | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/financial_strategy.py:technical_profile` | OHLCV |
| C09 | VWAP Continuation | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/financial_strategy.py:technical_profile` | OHLCV |
| C10 | Supertrend Strategy | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/strategy_engine.py` | OHLCV |
| C11 | Ichimoku Strategy | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/strategy_engine.py` | OHLCV |
| C12 | Donchian Breakout | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/financial_strategy.py:backtest` | OHLCV |
| C13 | Turtle Trading | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/financial_strategy.py:technical_profile` | OHLCV |
| C14 | Multi-Indicator Strategy | Technical Indicator Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indicators.py` | `core/strategy_engine.py` | OHLCV |
| D01 | Indian Intraday Strategies | Indian F&O Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indian_fno.py` | `core/strategies_price_action.py, core/strategies_indicators.py` | OHLCV (IST intraday) |
| D02 | Open Interest Strategies | Indian F&O Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_indian_fno.py` | `core/strategy_engine.py` | OHLCV + Open Interest (and optional option chain) |
| D03 | Option Buying Strategies | Indian F&O Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_indian_fno.py` | `core/financial_derivatives.py, core/quant_derivatives_ext.py` | OHLCV + Option Chain / IV |
| D04 | Option Selling Strategies | Indian F&O Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_indian_fno.py` | `core/financial_derivatives.py, core/quant_derivatives_ext.py, core/quant_risk_portfolio_fi.py` | OHLCV + Option Chain / IV |
| D05 | Expiry Strategies | Indian F&O Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_indian_fno.py` | `core/quant_derivatives_ext.py:bsm_full_greeks` | OHLCV + Option Chain (expiry day) |
| D06 | Directional Options Strategies | Indian F&O Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indian_fno.py` | `core/financial_derivatives.py:option_payoff, core/quant_derivatives_ext.py:portfolio_greeks` | Spot/Underlying + Option legs or chain |
| D07 | Neutral Options Strategies | Indian F&O Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indian_fno.py` | `core/financial_derivatives.py:option_payoff, core/quant_derivatives_ext.py:portfolio_greeks` | Spot/Underlying + Option legs or chain |
| D08 | Volatility Options Strategies | Indian F&O Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indian_fno.py` | `core/financial_derivatives.py:option_payoff, core/quant_derivatives_ext.py:portfolio_greeks` | Spot/Underlying + Option legs or IV surface |
| D09 | Hedging Strategies | Indian F&O Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indian_fno.py` | `core/quant_derivatives_ext.py:bsm_full_greeks, core/financial_risk.py` | Portfolio/Spot + Option/Futures specs |
| D10 | Relative Value Strategies | Indian F&O Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indian_fno.py` | `core/financial_derivatives.py:futures_basis, core/quant_derivatives_ext.py:svi_check_arbitrage` | Spot + Futures + Option prices |
| D11 | Institutional Positioning Strategies | Indian F&O Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_indian_fno.py` | `core/strategy_engine.py` | Dated FII/DII/Participant OI series + Price |
| D12 | Sector Rotation Strategies | Indian F&O Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_indian_fno.py` | `core/financial_simulation.py:strategy_backtest, core/quant_strategies_hft.py:momentum_carry_rank` | Multi-sector OHLCV panel |
| D13 | Index Intelligence Strategies | Indian F&O Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_indian_fno.py` | `core/strategy_engine.py` | Index OHLCV + Constituent returns/weights |
| E01 | London Breakout | Global Forex Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py:session_mask, core/strategy_engine.py:detect_breakout_retest` | OHLCV (FX intraday) |
| E02 | Asian Range Breakout | Global Forex Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py:session_mask, core/strategy_engine.py:detect_breakout_retest` | OHLCV (FX intraday) |
| E03 | New York Reversal | Global Forex Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py:session_mask` | OHLCV (FX intraday) |
| E04 | London-New York Overlap | Global Forex Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py:session_mask` | OHLCV (FX intraday) |
| E05 | Session Liquidity Sweep | Global Forex Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py:detect_liquidity_sweep, core/strategy_engine.py:session_mask` | OHLCV (FX intraday) |
| E06 | Currency Strength | Global Forex Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py` | Multi-pair FX OHLCV panel |
| E07 | Currency Momentum | Global Forex Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_forex.py` | `core/quant_strategies_hft.py:momentum_carry_rank` | FX OHLCV (single or multi-pair) |
| E08 | Carry Trade | Global Forex Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py` | FX prices + Interest rates / forward points |
| E09 | Interest Rate Differential | Global Forex Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py` | FX prices + Yield differential series |
| E10 | Monetary Policy Divergence | Global Forex Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py` | FX prices + Central bank policy rates/guidance |
| E11 | Economic Surprise | Global Forex Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py` | FX prices + Economic actual/consensus history |
| E12 | COT Positioning | Global Forex Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py` | FX prices + Dated CFTC COT reports |
| E13 | Cross-Currency Divergence | Global Forex Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_forex.py` | `core/financial_econometrics.py:cointegration` | 2 FX OHLCV series |
| E14 | Weekend Gap | Global Forex Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py` | FX OHLCV with weekend timestamps |
| E15 | Forex Mean Reversion | Global Forex Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py` | FX OHLCV |
| E16 | Forex Trend Following | Global Forex Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py` | FX OHLCV |
| E17 | News Event Research | Global Forex Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_forex.py` | `core/financial_event_study.py:event_study` | FX prices + Event timestamps/surprises + Spreads |
| E18 | Triangular Arbitrage Research | Global Forex Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py` | Synchronized bid/ask quotes for 3 FX pairs |
| E19 | Currency Relative Value | Global Forex Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_forex.py` | `core/strategy_engine.py` | Multi-pair FX prices + Macro/rate panel |
| F01 | Gold-Dollar Divergence | Gold and Commodity Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_commodities.py` | `core/strategy_engine.py` | Gold OHLCV + DXY OHLCV |
| F02 | Gold-Real Yield Divergence | Gold and Commodity Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_commodities.py` | `core/strategy_engine.py` | Gold prices + Real yield series |
| F03 | Gold-Silver Ratio | Gold and Commodity Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_commodities.py` | `core/financial_econometrics.py:cointegration` | Gold OHLCV + Silver OHLCV |
| F04 | London Gold Breakout | Gold and Commodity Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_commodities.py` | `core/strategies_forex.py, core/strategy_engine.py:session_mask` | XAUUSD intraday OHLCV |
| F05 | New York Gold Momentum | Gold and Commodity Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_commodities.py` | `core/strategy_engine.py:session_mask` | XAUUSD intraday OHLCV |
| F06 | COMEX Session Analysis | Gold and Commodity Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_commodities.py` | `core/strategy_engine.py` | COMEX Futures OHLCV + OI + Spot |
| F07 | Gold Volatility Breakout | Gold and Commodity Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_commodities.py` | `core/financial_timeseries.py:range_volatility` | Gold OHLCV |
| F08 | Economic Event Reaction | Gold and Commodity Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_commodities.py` | `core/financial_event_study.py:event_study` | Commodity prices + Dated macro events (CPI/NFP/FOMC) |
| F09 | Commodity Seasonality | Gold and Commodity Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_commodities.py` | `core/strategy_engine.py` | Dated commodity OHLCV (multi-year preferred) |
| F10 | Commodity Term Structure | Gold and Commodity Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_commodities.py` | `core/financial_derivatives.py:futures_basis` | Front & deferred futures prices + maturities |
| F11 | Inventory Surprise | Gold and Commodity Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_commodities.py` | `core/strategy_engine.py` | Commodity prices + Inventory actual/consensus |
| F12 | Spot-Futures Relative Value | Gold and Commodity Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_commodities.py` | `core/financial_derivatives.py:futures_basis` | Spot + Futures + Rate + Storage + optional FX |
| G01 | Pairs Trading | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/quant_strategies_hft.py:pairs_spread_ou, core/financial_econometrics.py:cointegration` | 2 price series |
| G02 | Statistical Arbitrage | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/quant_core_math.py:linear_algebra_ext, core/quant_strategies_hft.py:factor_neutralize, core/quant_strategies_hft.py:strategy_capacity_estimate` | Multi-asset returns/prices matrix |
| G03 | Ornstein-Uhlenbeck Mean Reversion | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/quant_strategies_hft.py:pairs_spread_ou, core/quant_stochastic.py:barrier_hitting_probability` | Price or spread series |
| G04 | Z-Score Trading | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/financial_strategy.py:backtest, core/quant_statistics.py:robust_stats` | Price or spread series |
| G05 | Momentum Strategies | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/financial_strategy.py:backtest, core/financial_simulation.py:strategy_backtest, core/quant_strategies_hft.py:momentum_carry_rank` | Single or multi-asset return/price series |
| G06 | Factor Investing | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/quant_risk_portfolio_fi.py:factor_attribution, core/quant_strategies_hft.py:factor_neutralize` | Cross-sectional factor scores + asset returns |
| G07 | Residual Trading | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/quant_strategies_hft.py:factor_neutralize, core/financial_econometrics.py:stationarity` | Asset returns + Factor returns |
| G08 | Kalman Filter Strategy | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/financial_econometrics.py:kalman_filter` | 2 price series |
| G09 | Regime Switching | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/quant_stochastic.py:hmm_forward_viterbi, core/financial_timeseries.py:descriptive_regime, core/quant_backtesting.py:regime_performance_breakdown` | Returns or OHLCV |
| G10 | Volatility Trading | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/financial_volatility.py, core/quant_derivatives_ext.py` | Returns/OHLCV + optional IV/option slice |
| G11 | Dispersion Trading | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/quant_derivatives_ext.py:implied_correlation, core/quant_derivatives_ext.py:portfolio_greeks` | Index IV/returns + Constituent IVs/weights/returns |
| G12 | Market-Neutral Strategies | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/quant_strategies_hft.py:factor_neutralize, core/quant_risk_portfolio_fi.py:robust_turnover_mvo` | Alpha scores + Factor exposures + Covariance |
| G13 | Cross-Sectional Ranking | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/quant_strategies_hft.py:momentum_carry_rank, core/financial_feature_panel.py` | Feature panel + forward returns |
| G14 | Bayesian Strategies | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/financial_analysis.py:beta_update, core/quant_probability.py:bayesian_conjugate` | Observed signal/return outcomes + prior |
| G15 | Machine Learning Strategies | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/quant_ml_forecasting.py, core/financial_validation.py` | Feature matrix + aligned forward labels (sufficient sample size) |
| G16 | Ensemble Strategies | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/strategy_engine.py` | Multiple strategy/model signal series + aligned returns |
| G17 | Adaptive Strategies | Quantitative Trading Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_quant.py` | `core/quant_strategies_hft.py:alpha_decay_profile, core/quant_backtesting.py:regime_performance_breakdown` | OHLCV / strategy return histories |
| H01 | Order Book Imbalance | Order Flow and HFT Research Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/financial_microstructure.py:depth_snapshot, core/quant_strategies_hft.py:orderbook_imbalance_ofi` | L2 Order Book snapshots (bids, asks) |
| H02 | Order Flow Imbalance | Order Flow and HFT Research Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/quant_strategies_hft.py:orderbook_imbalance_ofi, core/financial_microstructure.py:trade_flow` | Sequential L1/L2 quote snapshots or trade flow |
| H03 | Cumulative Volume Delta Divergence | Order Flow and HFT Research Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/financial_microstructure.py:trade_flow, core/quant_strategies_hft.py:lee_ready_classify` | Timestamped trades + quotes (or signed trade volume) |
| H04 | Footprint Imbalance | Order Flow and HFT Research Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/strategy_engine.py` | Footprint bars (price-level bid_vol, ask_vol) |
| H05 | Absorption | Order Flow and HFT Research Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/strategy_engine.py` | Bars + signed trade flow / volume delta |
| H06 | Exhaustion | Order Flow and HFT Research Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/strategy_engine.py` | Bars + signed trade flow / volume delta |
| H07 | Liquidity Migration | Order Flow and HFT Research Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/financial_microstructure.py:replay_depth` | Sequential L2 depth snapshots |
| H08 | Volume Profile Reversion | Order Flow and HFT Research Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/strategy_engine.py` | Volume-at-price profile or OHLCV proxy |
| H09 | Auction Failure | Order Flow and HFT Research Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/strategy_engine.py` | OHLCV + Value Area (VAH/VAL) or profile |
| H10 | Microprice Prediction | Order Flow and HFT Research Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/financial_strategy.py:quote_metrics, core/quant_strategies_hft.py:orderbook_imbalance_ofi` | Top-of-book quotes (bid, ask, bid_size, ask_size) |
| H11 | Queue Imbalance | Order Flow and HFT Research Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/quant_strategies_hft.py:queueing_metrics, core/quant_strategies_hft.py:orderbook_imbalance_ofi` | Top-of-book queue sizes + arrival/cancel rates |
| H12 | Market Making Simulation | Order Flow and HFT Research Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/quant_strategies_hft.py:simulate_exchange_lob, core/quant_strategies_hft.py:glosten_milgrom_spread` | Simulated/historical midprice path + parameters |
| H13 | Inventory-Based Market Making | Order Flow and HFT Research Strategies | UNVALIDATED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/quant_strategies_hft.py:avellaneda_stoikov` | Midprice / volatility / risk_aversion / order_intensity_k |
| H14 | Short-Horizon Statistical Arbitrage | Order Flow and HFT Research Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/quant_strategies_hft.py:microstructure_liquidity_metrics, core/quant_strategies_hft.py:epps_correlation_curve` | Asynchronous tick series (times1, vals1, times2, vals2) |
| H15 | Cross-Venue Relative Value | Order Flow and HFT Research Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/strategy_engine.py` | Synchronized multi-venue quotes (venue_a, venue_b) |
| H16 | Adverse Selection Modelling | Order Flow and HFT Research Strategies | DATA_REQUIRED | UNVALIDATED | `core/strategies_orderflow_hft.py` | `core/financial_microstructure.py:trade_flow, core/quant_strategies_hft.py:microstructure_liquidity_metrics, core/quant_strategies_hft.py:glosten_milgrom_spread` | Timestamped trades + prior & markout quotes |
