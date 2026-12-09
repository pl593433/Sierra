# X market research without paid API access

Create a local watchlist with a name, public topic, and region. For example, create “Nifty exchange notices” with the topic “Nifty 50 index review” and the India source set. Say “Run the Nifty exchange notices watchlist” to run one background check. Watchlists can be edited by saving the same name, listed, or deleted locally.

The India source set includes NSE, BSE, SEBI and RBI. The Global set includes the Federal Reserve, BLS, BEA, EIA and IMF. Each run uses Sierra's existing public search backend, accepts HTTPS results only from the intended domain, and displays source URLs. Ask to save a report to create a source-linked note in Sierra Research. If the search returns no matching primary links, Sierra reports that outcome.

Treat search-index snippets as leads. Open the source to confirm the exact claim, time, instrument and scope. X posts are neither fetched nor monitored automatically, and these operations do not place trades.

## Files

Created: Connect_X_Personal.command, core/x_personal.py, core/x_market_watchlists.py, actions/x_personal.py, tests/test_x_personal.py, X_SETUP.md, X_CAPABILITIES.md, X_MARKET_INTELLIGENCE.md.

Modified: actions/web_search.py, actions/open_app.py, main.py, ui.py and core/prompt.txt.
