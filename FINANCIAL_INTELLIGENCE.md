# Sierra financial intelligence

## Project audit

Sierra is a Python desktop app with a Qt HUD, Gemini Live, local voice fallback,
a dynamically discovered action registry, a separate plugin registry, a
background task manager, JSON memory, SQLite operational storage, and local
document retrieval. The finance increment uses those entry points. No second
app or parallel finance hierarchy is needed.

| Existing capability | Audit status | Integration |
| --- | --- | --- |
| FYERS market data | Requires configuration and live verification | Existing quotes, candles, depth, option chain, and alerts. The adapter now rejects endpoints outside its four data routes. |
| FRED, World Bank, SEC, macro and market adapters | Requires provider-by-provider validation | Existing actions remain discoverable. No new credentials were requested or inspected. |
| Local knowledge and memory | Existing, requires finance corpus validation | Existing Given Data retrieval and memory remain available. No model training or source import ran. |
| Background alerts and research | Partially implemented | Existing workers remain. New calculations execute in the normal action path. |
| Financial math, option valuation, historical risk and simulations | Partially implemented | Five bounded deterministic operations under the existing action registry. |
| Forecast calibration, model governance, tick/HFT research and multi-asset portfolio simulation | Not implemented in this increment | Need point-in-time data, independent validation and dedicated design. |
| Broker and desktop restrictions | Partially implemented | New tool is credential-free and has an operation allowlist. FYERS requests use a GET allowlist and no redirects. The prompt prohibits financial execution. Other tools and plugins are not a sandbox. |

The environment is Apple Silicon with an existing Python 3.12 virtual
environment. No extra numerical library is required for this slice. SciPy
was not in the audited environment. Hardware RAM and provider entitlement
were not verified.

## Architecture and data sources

- `actions/financial_analysis.py` registers a bounded operation schema.
- `core/financial_analysis.py` computes from caller-supplied observations
  and has no network, broker, or credential interface.
- `core/trading_alerts.py` retains the existing FYERS market-data adapter.
- `config/financial_requirements.json` tracks each distinct bulleted topic
  across all 55 domain sections. IDs are stable for this extraction. Prose
  requirements outside the domain lists still require manual decomposition.
- `tests/test_financial_analysis.py` verifies reference values, input
  rejection, delayed fills, operation scope, and FYERS endpoint scope.

NPV discounts explicit time-zero cash flows. Beta–Bernoulli updates produce a
posterior conditional on caller-supplied counts and prior. European option
values and Greeks use Black–Scholes–Merton with a continuous dividend yield.
Historical risk assumes ordered, equal-interval simple returns. The
moving-average test uses data available through the previous close, then
simulates a fill at the next close with supplied one-way costs. The output is
marked as a simulation. Provider provenance and timestamps are not inferred
from bare arrays.

## Security and validation limits

The new tool accepts calculations and simulations only. It cannot take
broker credentials or an order operation. The FYERS adapter does not follow
redirects and cannot send orders through its allowlist. Existing broker
credentials were not inspected, changed, or certified read-only by scope.
The application's general-purpose browser, desktop, shell, and external
plugin paths do not yet form an enforced finance sandbox. No global
financial security guarantee is claimed. Leave live execution unavailable.

## Status, model registry and implementation order

No trained or operational forecast models are registered. The option
formula and backtest are research calculations rather than validated
forecast models. Registry rows distinguish tested partial implementations
from pending topics. Existing capabilities are audited above and are not
counted as newly validated topic implementations.

1. Audit and record requirements before extending the app.
2. Restrict the new route and FYERS data adapter. Complete authorization
   design for indirect automation before enabling financial agent workflows.
3. Add a timestamped instrument/data contract and provider freshness tests.
4. Expand numerical, probability and risk coverage with reference fixtures.
5. Add multi-asset simulations, model registry and forecast evaluation when
   point-in-time data and validation assumptions are available.
6. Integrate monitoring and reports only after the data and permissions
   contracts are validated.

## Changelog and testing

First increment adds the 55-domain registry, five read-only operations,
an endpoint allowlist and focused tests. The automated tests use synthetic
reference inputs and mock FYERS network calls. No live quote, order,
credential, or historical model validation is implied.

## Continuation increment

All 1,530 registered bullets from the 55 master domain sections were compared
in order against the original text. No ID or topic was removed.

Direct Sierra dispatch and the action/plugin registries now share a deterministic
financial policy. In a recognized financial request, tool selection is limited
to the read/research allowlist. Dispatch also checks tool names and nested
parameters for broker endpoints, explicit order/fund actions, and common
percent- and base64-encoded forms. There is no approval override. Fixtures
exercise direct, chained, encoded and indirect pathways without contacting a broker.

These checks are application-level, not an OS/network isolation boundary.
Unrecognized intent, an already-focused broker window with generic click
coordinates, custom code that starts outside the guarded registries, and arbitrary
plugins do not have a universal financial-effect proof. Closing that gap requires
binding GUI input to a verified target and isolating shell/plugins from broker
sessions, endpoints, and credentials. No live broker writes were attempted.

FYERS daily cash history now uses a narrow NSE/BSE resolver and SQLite cache
under the existing Trading directory. Only explicitly requested refreshes fetch
data. Records are historical and carry source, timestamp, ingestion timestamp,
currency, and a compact validation status. Exact duplicates collapse and invalid
or conflicting candle batches do not overwrite cached observations. Market
calendars, streaming, revision history, failover and live data entitlement checks
remain pending. FRED, World Bank, and news integrations were inspected at their
action entry points and preserved without secret access.

The numerical increment adds empirical conditional probability with a Wilson
interval and binary Brier scoring. Missing conditioning data returns
PROBABILITY_UNAVAILABLE. European Greeks have finite-difference checks;
existing NPV, Bayesian, historical risk and simulation reference tests also run.
No forecast model was promoted, and no existing statistical model was
validated against future or live market outcomes.

## Engine acceleration

Six additional callable research engines use the existing action registry.
Each accepts explicit inputs and rejects operations outside its schema.
No provider or dependency was added.

| New tool | Implemented scope | Limitations |
| --- | --- | --- |
| financial_statistics | Matrix operations, sampled integration, FFT, finite Bayes, 19 distribution families, descriptive and inferential statistics, regression and resampling | Twelve families have CDF/survival/quantile and six have MLE; no general goodness-of-fit or symbolic engine |
| financial_strategy | Shared OHLCV features, next-close strategies, rolling and expanding walk-forward testing, factor associations and top-of-book diagnostics | Single-series simulation, bar-price VWAP proxy, no tick execution or empirical validation |
| financial_risk | Covariance/shrinkage, long-only minimum variance, stress and tail risk, performance, bond/curve math, valuation and retrospective forecast scoring | Supplied aligned inputs; no trained production forecast |
| financial_timeseries | ACF, rolling AR holdout, EWMA, OHLC range volatility, descriptive regimes, and Brownian/GBM/OU simulations | Equally spaced inputs and fixed parameter research; no empirical calibration |
| financial_observations | Read-only quote snapshots over existing Finnhub, Alpha Vantage, CoinGecko and Frankfurter adapters | Explicit symbols and sources, no source substitution. Date-only observations give no intraday freshness guarantee |
| financial_derivatives | European IV inversion, single-expiry diagnostics, futures carry, and expiry payoff scenarios | Model prices and supplied premiums. Midpoint violations do not establish executable arbitrage |

The requirements registry preserves all 55 domains and 1,530 IDs. The maturity
field on updated records distinguishes software checks from numerical reference
validation of the supported subset. Four narrowly defined computations are
marked complete within their documented scope. No market-predictive or
operational maturity is claimed.

### Destinations and data

Mac raw click and drag verify an approved app, active window, pointer ownership
and Accessibility hit PID. Screenshot clicks pin the original window. Raw
keystrokes require an approved native app. Use browser_control for supported
web controls. Playwright checks the current HTTP(S) page, title and URL stability
before mutations and again after confirmation. Known broker domains, financial
titles, and ambiguous destinations are refused. These checks do not isolate
arbitrary shell code, custom plugins, unknown sites, app-internal interfaces
or other platforms. The financial research tools remain read-only.

FYERS daily history preserves separately ingested versions when candle values
change. As-of queries select only locally retained versions known at the cutoff.
The original cache seeds its last retained observations on first refresh;
previously overwritten versions cannot be recovered. FRED supports requesting
observations and metadata as known on a publication date. See the
[FRED observations API](https://fred.stlouisfed.org/docs/api/fred/series_observations.html).
No live credentials or provider entitlements were checked.


The observation batch normalizes instrument identity, source, timestamps,
currency when the provider actually returns it, and per-record errors.
Provider discovery is local. No quote is labelled real-time by assumption.
Descriptive regimes and OHLC range estimates are historical measurements.

Current registry totals are 4 complete, 295 partial, 1,231 pending. There
is no empirical model validation or production promotion in this batch.

## Point-in-time research, simulation, and validation

| Entry point | Supported research | Evidence and limits |
| --- | --- | --- |
| `financial_calendar` and `financial_history` | Use supplied exchange calendars to report expected cash sessions and gaps. Join revision-aware observations on exact UTC timestamps at a cutoff. | DST, unknown coverage, and known-at timestamps tested. Exchange calendars and availability timestamps require provenance. |
| `sec_edgar` and `financial_fundamentals` | Select a filing concept as of an exact date and period. Calculate dated statement ratios, Piotroski scores, and comparable multiples. | SEC responses mocked. Statement normalization and empirical validation remain open. [SEC API](https://www.sec.gov/search-filings/edgar-application-programming-interfaces), [Piotroski paper](https://www.ivey.uwo.ca/media/3775523/value_investing_the_use_of_historical_financial_statement_information.pdf) |
| `financial_econometrics` | Bounded stationarity and cointegration checks, robust regression, VAR and Granger diagnostics, break estimation, Kalman filters, and transition counts. | Deterministic references and approximate diagnostics. Market model selection and empirical validation remain open. |
| `financial_simulation` | Long-only, single-currency multi-asset simulation with close decisions, next-open pricing and prior completed-bar liquidity. | Synthetic fixtures cover costs and partial fills. Live execution quality and exchange matching are outside the scope. |
| `financial_validation` | Purged and embargoed splits, dated split-conformal intervals, local experimental forecast history with outcome cohorts, and moving-block Brier diagnostics. | Chronological rules tested. Statistical coverage on market data and model promotion remain open. |
| `financial_microstructure` | Replay contiguous supplied L2 depth, analyze displayed liquidity and trade flow, estimate signing from strictly prior quotes, and calculate retrospective spreads. | Synthetic fixtures cover crossed books, stale quotes and sequence gaps. Exchange feed validation and order-level matching remain open. |
| `financial_risk` | Exact cash-flow curve bootstrap, interpolated curve PV and rate sensitivities, Z-spreads, and fixed-decay Nelson–Siegel and Svensson fits. | Synthetic references. Use common settlement and currency, explicit full prices and cash flows, and stated compounding. Market conventions and empirical curve validation remain open. [Federal Reserve term-structure research](https://www.federalreserve.gov/econres/feds/the-us-treasury-yield-curve-1961-to-the-present.htm) |

Browser control also checks resolved control destinations and rechecks the target
following approval. User code and dependency installers receive a child environment
with recognized broker-prefixed credentials filtered. Arbitrary filesystem and
network access still require OS enforcement. Live financial execution remains
permanently prohibited.

### Investment universe, corporate actions, volatility and allocation

`financial_observations resolve_metadata` resolves supplied provider, venue
and symbol mappings using an effective date and cutoff. Futures and options
require explicit expiry, multiplier and tick size, and options include a strike
and side. Overlapping mappings are rejected. Provider identity and terms still
require verification against the source.

`financial_history adjust_supplied` accepts the supplied raw candles and a
matching event log directly or from an approved user JSON file. The log must
cover the included bar dates at the cutoff. It preserves raw OHLCV, reports
split-adjusted OHLCV, and computes separate cash total returns using dividends
per post-split share, with ex-date reinvestment and no taxes. The prior session
price must be available for ex-date returns, and an included ex-date without a
candle causes an error. The optional calendar enforces exact expected sessions
and verifies bar availability is at or after the expected close. Use the same
availability and source discipline for every decision cutoff in a backtest.
[Corporate actions at NSE](https://www.nse.in/static/investor-relations/corporate-actions)

`financial_validation feature_panel` replays explicitly supplied membership
and observation revisions at each snapshot. It excludes observations received
after the snapshot and reports missing or stale data. It applies cross-sectional
transforms to records with matching feature units and observation dates. Forward
labels use a separate cutoff. The registered membership history must include
entries and exits to support a survivorship-sensitive study.

`financial_timeseries` fits and filters (1,1) GARCH, EGARCH and GJR-GARCH on
equally spaced returns. Outputs describe optimizer convergence and optional
causal holdout performance. Forecasts are conditional model estimates, with
deterministic fixtures and independent numerical references for selected variants.
[ARCH model forecasting](https://arch.readthedocs.io/en/latest/univariate/forecasting.html)

`financial_risk` adds long-only risk budgeting and hierarchical risk parity on
supplied covariance. Weights and risk contributions were verified against
numerical references. Portfolio risk forecasts and trading feasibility require
separate evidence.

### Event-aware simulation and additional research

`financial_simulation rebalance_with_actions` uses unadjusted supplied bars
and corporate-action events known by the declared ex-open. Splits update
positions, outstanding target quantities and the last completed bar's volume
units. Dividends accrue on pre-open holdings after any split, appear in NAV as
receivables, and become spendable after the declared payout bar closes. The
same-currency benchmark accrues dividend cash without reinvestment. The original
simulation operations remain available with their existing inputs.

`financial_observations translate_fx_panel` takes explicitly aligned marks and
known FX versions, converts direct or inverse pairs, and separates the local,
FX and interaction contribution to return. It reports stale and missing rates
without filling return gaps or asserting FX execution.

`financial_econometrics event_study` takes explicit release times and aligned
returns. It estimates expected return using data known before the event window
and reports descriptive AR, CAR, AAR and CAAR. It excludes straddling intervals,
overlapping event windows and unavailable inputs. No significance or causal
interpretation is implied. [MacKinlay's event-study methodology](https://www.bu.edu/econ/files/2011/01/MacKinlay-1996-Event-Studies-in-Economics-and-Finance.pdf)

`financial_timeseries fit_dcc` and `filter_dcc` estimate conditional correlation
on supplied standardized residuals. The fit estimates its target from training
only and evaluates an optional holdout with frozen parameters. Its next-step
matrix is a model estimate under stated assumptions. [Engle's DCC paper](https://doi.org/10.1198/073500102288618487)
