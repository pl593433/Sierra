# Sierra trading intelligence

The dashboard's **Trading Intelligence** button opens the latest local assessment. The background watcher is opt-in. It evaluates registered rules against completed numerical observations, tracks conditional outcomes, and can use the existing notification and local macOS speech paths. The final trading decision stays with the user.

## Get started

1. Run Sierra normally. Enter `Trading setup` in **Command Input** to create or locate `~/Desktop/Sierra Data/Trading/Alerts/Strategy/intelligence.json`.
2. If FYERS is disconnected, use the existing `Connect_FYERS.command`. Select an exact FYERS symbol and set `"enabled": true` in the local file. Changes take effect on the next polling cycle.
3. Use **Trading Intelligence** or type `Trading status`. Say “Show my latest trading intelligence” for a spoken assessment through the existing Live conversation.
4. For local chart labels, enable **Screen sharing** from the dashboard and enter `Trading screen`. This one-shot OCR command requires Tesseract on PATH. Chart identity and labelled close comparisons are shown when OCR and the matching structured observations are available.
5. Use `Proactive off` to silence proactive delivery or `Proactive voice on` for optional speech on macOS. Focus, Quiet, scheduled quiet hours, microphone mute and current speaking state affect delivery. Setting `enabled` to `false` in the watch file stops new polls. Assessments remain readable as historical records.

The sample below demonstrates the configuration format. Its levels and risk values are illustrative.

```json
{
  "enabled": true,
  "symbol": "NSE:SBIN-EQ",
  "timeframes": ["5m", "15m"],
  "poll_seconds": 30,
  "language": "hinglish",
  "session": ["09:15", "15:30"],
  "depth": true,
  "open_interest": false,
  "library": ["A01"],
  "strategies": [{
    "name": "Volume breakout",
    "side": "long",
    "rules": [
      {"field": "close", "op": ">", "value": "resistance"},
      {"field": "relative_volume", "op": ">=", "value": 1.5},
      {"field": "rsi", "op": ">", "value": 55, "required": false}
    ],
    "no_trade": [{"field": "relative_volume", "op": "<", "value": 0.5}],
    "invalidate": [{"field": "close", "op": "<", "value": 700}],
    "stop": 700,
    "target": 760,
    "min_rr": 1.5,
    "max_risk_pct": 4,
    "entry_min": 705,
    "entry_max": 725,
    "start": "09:25",
    "end": "15:20",
    "expiry_bars": 4,
    "outcome_bars": 10
  }]
}
```

The first timeframe governs personal strategies. Sierra can compare up to three of `1m`, `3m`, `5m` and `15m`. The built-in library evaluates explicitly selected IDs on compatible frames using its existing parameters and data requirements. Its research signals carry the library's validation status. The older chart-and-option alert appears as a dated historical observation when its symbol and one-minute timeframe match this watch.

Personal rules can read current and previous OHLCV, relative volume, price levels, ATR, EMA, SMA, RSI, ADX, MACD, Bollinger levels, a rolling VWAP proxy and open interest when supplied. Recent quote snapshots can contribute price, spread and basis at the completed-bar decision. Optional `regimes` list exact classified regime labels. `quantity`, `account_equity` and `max_position_risk_pct` are an optional group for position-risk checks. Quantity uses price units and must already account for contract multipliers.

An optional `calendar` can select an existing exchange schedule JSON file from Sierra's user files. Without one, the configured IST weekday window is indicative and has no holiday coverage. Set `continuous` only for an explicitly continuous feed. Depth uses the exact watch symbol. Use `option` with an exact `underlying`, `symbol` and `expiry` epoch for a chain snapshot. Use `basis_symbol` to compare a configured futures quote against the watch's spot quote. Basis is the price difference, with a matched quote timestamp and the user's chosen instruments.

Optional `reference_instruments` uses Sierra's existing `financial_observations` provider schema. For example, `[{"provider":"frankfurter","base":"EUR","currency":"INR"}]` adds a sourced FX reference rate. News and economic events can be supplied from a JSON `information_file` in **My Files** or **Given Data**. Each row has `kind` (`news` or `economic event`), `title`, `source`, and UTC epoch `known_at` and `event_at`. Sierra filters out future-known records. User-supplied source labels still require independent verification. Optional `news_feeds` accepts up to two public HTTPS RSS/Atom feeds. Only entries with timezone-aware publication timestamps in the current lookback appear. Feed titles do not participate in strategy confirmation.

## What-if and replay

Ask “What if the next candle closes at 725 and relative volume is 1.6?” Sierra re-evaluates the configured rules with the supplied assumptions and the recorded baseline. It keeps the assumptions out of market history. A completed-candle sensitivity check holds other baseline fields fixed. It may differ from a full future candle with newly computed indicators.

Use the Live tool's `replay` operation with the exact configured strategy name, timeframe and a JSON filename in **My Files** or **Given Data**. The file contains the watch `symbol`, `timeframe`, `source`, UTC epoch `as_of` and `bars` as arrays of `[start_epoch, open, high, low, close, volume]` with optional open interest. The replay accepts at most 5,000 rows and keeps its results separate from prospective observations. For example, “Replay Volume breakout on the 5-minute candles in sbin-replay.json.”

Use `Trading correction data mismatch`, `Trading correction false alert`, `Trading correction missed setup` or `Trading correction outcome disputed` to flag the last assessment. Corrections are retained for review. They leave the raw observations, prediction outcomes, strategy versions and estimator parameters intact.

## Evidence and statistics

- The watch takes completed candles from FYERS History and checks the latest expected candle close. Quote snapshots carry the provider timestamp and retrieval context. Displayed depth and option chains are separate retrieval snapshots. Their event-time freshness is unknown when the response omits it. FYERS stamps candles at the start of their interval. [FYERS History API](https://support.fyers.in/portal/en/kb/articles/how-can-i-get-historical-data-for-a-symbol-over-a-specific-date-range-using-the-history-api) [FYERS Quotes API](https://fyers.in/api-docs/v3/api/market-data/quotes/)
- SQLite stores completed bars, the current assessment, alert candidates and prospective predictions with exact rule fingerprints. A confirmed event can be followed from the first fully observable candle after issue. A bar touching stop and target or a data gap produces a censored result. A fully observed horizon without a target counts as a target failure. The recorded close is a reference price and realized fills, slippage and transaction costs are outside the estimate.
- Formation probability, target-before-stop probability and next-close false breakout probability each use a defined outcome and horizon. Cohorts match the watch, rule version and observed trend/volatility regime. Below 30 resolved matches the estimator returns unavailable. It reports the empirical rate, a 95% Wilson interval, a uniform-prior Beta–Bernoulli posterior mean and a Brier score with observed reliability buckets when forecast histories support them. Wilson intervals assume independent observations, which market regimes may violate. The reported resolved payoff in R excludes censored and timed-out cases.
- Replay uses a chronological 70/30 split and expanding prior cohorts within the tail. It requires rules developed independently of that tail. It cannot establish point-in-time vendor revisions, eliminate survivorship bias or validate broker fills. Neither historical simulations nor new verified outcomes automatically promote a model or modify a strategy.

## Initial release boundaries and verification

The advanced monitoring section below records follow-up changes to these initial capabilities.

- **Existing modules reused.** FYERS read-only market data and option parsing, financial observations, schedule and depth logic, market alert history, causal indicators and the strategy registry, the financial probability and scoring engines, local SQLite, awareness state, protected desktop capture, offline voice and the Qt HUD.
- **New files.** `core/trading_intelligence.py`, `core/trading_monitor.py`, `core/trading_evidence.py`, `core/trading_dashboard.py`, `core/trading_screen.py`, `actions/trading_intelligence.py` and `tests/test_trading_intelligence.py`. Modified `main.py`, `ui.py`, `core/awareness.py`, `core/strategy_engine.py` and `core/financial_policy.py`.
- **Live verification.** The public EUR/INR Frankfurter adapter returned a dated reference for 11 December 2026. An authenticated FYERS session was unavailable, so candle, depth and option-chain monitoring are verified by provider-shaped fixtures and synthetic replay. Interactive desktop capture and speech playback require verification on an actual run with the corresponding permissions and voice installed. OCR label parsing and privacy revocation are covered by fixtures.
- **Visual scope.** Numerical candle analysis provides patterns, swings, trendline candidates, consolidation, structure breaks and retests. Local screen OCR extracts explicit chart labels and checks for disagreements. General visual geometry, candles inferred from pixels, broad chart-platform recognition and continuous chart discovery remain pending.
- **Data scope.** The background watch polls one FYERS instrument and optional auxiliaries. It currently lacks Data WebSocket ingestion, continuous multi-instrument surveillance, automated economic-calendar ingestion and independent verification of headline relevance and independent alternative OHLCV providers. Existing equity, currency and crypto adapters provide reference observations. Option-chain Greeks and IV are dashboard evidence when timestamps are unverified. Cross-expiry history, order-book replay in the watcher and historically validated adaptive Monte Carlo predictions remain pending.
- **Execution and privacy.** The watcher has no order operations. Its FYERS adapter permits only four market-data GET routes and rejects redirects. The existing financial policy still checks dispatch for identifiable execution across automation, supported tools and plugins, including common encodings. Added checks recognize additional broker mutation forms. The broader application policy does not establish isolation against opaque scripts, unknown brokers, or external code running with the user's permissions. Background analysis makes no LLM calls. Trading dashboard and OCR output use the existing private-panel capture protection. The screen command uses the current dashboard permission ticket and checks it after capture and OCR. It stores no screen image or OCR text.

## Test commands

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -p 'test_trading_intelligence.py'
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests
```

The 18 trading tests passed. The final focused run of 264 trading, finance, awareness, privacy, camera, strategy and alert tests passed. The full discovery run ran 589 tests with 10 skips. It reported one environment error when the sandbox denied the Google OAuth loopback test permission to bind a localhost socket. All 13 Google integration tests passed in a separate run with localhost access.

## Advanced real-time monitoring

The follow-up adds an opt-in sampled intrabar path alongside the existing completed-candle monitor. Enable it with `"intrabar": true` in the same local configuration. Use `"streaming": true` to request the FYERS Data Socket. The watch batches quote fallback and keeps completed candles authoritative. Set false or omit both fields to use the original monitoring mode.

For example, the following fields broaden the same watch. The labels describe the intended relationships and do not change how Sierra identifies exchange symbols.

```json
{
  "enabled": true,
  "symbol": "NSE:NIFTY50-INDEX",
  "timeframes": ["1m", "5m", "15m"],
  "intrabar": true,
  "streaming": true,
  "watchlist": {
    "NSE:NIFTYBANK-INDEX": "sector",
    "NSE:SBIN-EQ": "reference"
  }
}
```

Sierra supports one data connection with up to 16 configured symbols including auxiliaries. The SDK runs in a separate virtual environment because its pinned networking libraries conflict with those used by Sierra's Google and other integrations. The current workspace has that environment prepared. To reproduce it on macOS with the project's Python 3.12:

```bash
.venv/bin/python -m venv .venv/fyers-stream
.venv/fyers-stream/bin/python -m pip install 'fyers-apiv3==3.3.0'
```

- **Developing candles.** Sierra displays observed OHLC, time to the end of the interval, body and wicks, velocity and acceleration, volume change between observed samples, relative volume, and ATR-based range context. Upticks, midpoint comparison and rejection with elevated volume are proxies. The standard socket does not guarantee a sequence of every trade. A polled quote or gappy sample path can describe a developing candle. It cannot qualify a new intrabar probability forecast.
- **Setup anticipation.** The provisional checklist shows current and unknown rules, the comparison and distance to the confirmation level, a qualifying observed cross or retest sequence, and risk if the candle closed there. The existing completed-candle evaluation is the only path that can mark a close-dependent strategy confirmed. Stream subscription changes invalidate samples from the old connection.
- **Statistical estimates.** Formation and target-before-stop remain separate. Additional estimates cover closing beyond a frozen confirmation level, extending an observed breakout, false breakout after an observed attempt, successful retest after a sampled revisit and rebound, and closing beyond the configured stop. The model records one prediction per event, strategy and candle at its eligible checkpoint. Matching conditions include the strategy version, timeframe, market regime, direction, distance and checkpoint band. The ledger stores the issue timestamp, then-available evidence, horizon, model version, and outcome when the authoritative bar arrives. Minimum matching counts, Wilson intervals, and Beta–Bernoulli estimates remain in force.
- **Validation.** Enter `Trading validation` or ask for the prospective scorecard. It reports chronological Brier and log loss, precision and recall, false-positive and false-negative rates in the structured result, reliability bins, matched expanding base-rate comparisons, and recent score and base-rate changes once the cohort is large enough. Scores are grouped by instrument, timeframe, event and regime. These scores evaluate issued forecasts and cannot approve or promote a model.
- **Replay.** Ask for an **intrabar replay** with a configured strategy, timeframe and local JSON filename. Start with the existing replay envelope. Provide `bars` entries as objects with `bar` (an OHLCV row) and UTC `known_at`. Add `samples` as arrays in the form `[exchange_epoch, known_at, price, cumulative_volume_or_null]`. The scorer uses the last 30% by time as its evaluation tail and learns each comparison only from outcomes available before the corresponding forecast. An isolated replay ledger leaves live forecast history alone.
- **Cross-market evidence.** Configured underlyings, futures, options, sectors and references show contemporaneous sampled returns where timestamps support comparison. Exact overlapping socket sample timestamps can produce descriptive return correlation and an observation count. Existing basis, bid–ask, displayed depth, open-interest changes, IV and Greeks remain available. Option positioning shows put/call open interest over the displayed strike subset. Neither price co-movement nor displayed liquidity establishes causation, trade aggressor, or hidden flow.
- **Screen charts.** `Trading screen` uses the pre-existing screen permission, one explicit capture, and local OpenCV. It finds candidate red/green bodies and wicks across multiple panels, axes, horizontal and trendline segments, volume bands, and selected pixel patterns. Optional Tesseract adds literal price/time labels and instrument/timeframe recognition. Numerical disagreement reduces visual confidence and never changes deterministic strategy inputs. The detector avoids pricing ambiguous pixels and cannot reliably assign every panel or custom theme to an instrument. Interactive screen inspection requires the usual OS permission. Sierra stores no screen images.
- **Alerts.** The dashboard and existing local macOS voice handle material intrabar state, stale data and risk changes under existing Quiet, Focus and Proactive settings. Normal tick traffic stays in the local buffer. The analysis introduces no LLM polling.
- **Execution audit.** The SDK worker is data-socket-only, with allowlisted metadata HTTP routes, blocked redirects, and credentials sent over a private stdin pipe. The isolated programming runner now checks source and input before it launches a child. Browser form snapshots, broker SDK signatures and ambiguous native editor focus have stronger checks. Detected financial execution or an identifiable but opaque financial handoff is refused. Unrelated arbitrary user code and unknown external sessions still lack an application-enforced host sandbox.

Sources for the provider contract. [FYERS Symbol Updates](https://fyers.in/api-docs/v3/api/websockets/data-socket/data-socket-symbol-update/) · [FYERS Data Socket overview](https://fyers.in/api-docs/v3/api/websockets/data-socket/overview) · [FYERS Python SDK](https://pypi.org/project/fyers-apiv3/3.3.0/)

### Follow-up verification

- The isolated official FYERS SDK passed an offline construction and shutdown check. No credentials or network requests were used in that check. Synthetic provider messages exercised subscription changes, reconnect backoff, duplicate and stale timestamps, multi-instrument observations and quote fallback.
- The available Keychain and environment returned no FYERS session. Authenticated quotes and WebSocket traffic were therefore unavailable. The vision tests used generated chart images and the voice tests checked local delivery with a playback fixture. No live screen or audible speech test ran. No order request was sent.
- Remaining scope includes exchange-sequence-certified tick coverage, per-instrument venue calendars in a mixed-session watch, full visual recognition for arbitrary chart platforms and themes, and enough authenticated prospective outcomes to validate forecast performance and drift. SDK entitlement and provider behavior still need confirmation on a live session.

### Advanced follow-up files and tests

- Added `core/fyers_data_socket.py`, `core/trading_stream.py`, `core/trading_intrabar.py`, `core/trading_chart_geometry.py`, `core/trading_replay.py`, and `tests/test_trading_advanced.py`.
- Extended the existing trading monitor, evidence ledger, chart/rule evaluator, dashboard and screen inspection, plus the main app, Qt panel, action schema, financial policy and target guards, and isolated programming runner.
- Focused trading discovery covers 31 cases. The final offscreen regression run completed 601 cases with 10 skips after excluding the sandbox-blocked OAuth loopback case. All 13 Google integration tests, including the loopback case, passed separately with localhost permission.
