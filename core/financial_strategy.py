"""Bounded technical indicators and chronological research simulations."""

from math import expm1, fsum, log, log1p
from statistics import correlation, fmean, pstdev

from core.financial_analysis import number, series


def _window(value, label="Lookback", minimum=2, maximum=250):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer between {minimum} and {maximum}.")
    return value


def _rolling(values, window, fn):
    out = [None] * (window - 1)
    out.extend(fn(values[i-window+1:i+1]) for i in range(window - 1, len(values)))
    return out[:len(values)]


def _smooth(values, window, alpha):
    """Seed with the mean of the first complete contiguous window."""
    result = [None] * len(values)
    seed = []
    current = None
    for i, value in enumerate(values):
        if value is None:
            seed.clear()
            current = None
            continue
        if current is None:
            seed.append(value)
            if len(seed) == window:
                current = fmean(seed)
        else:
            current += alpha * (value - current)
        result[i] = current
    return result


def _divide(a, b):
    return None if a is None or b is None or b == 0 else a / b


def _bars(rows):
    if not isinstance(rows, list) or not 2 <= len(rows) <= 5000:
        raise ValueError("Supply 2–5,000 chronological OHLCV bars.")
    validated = []
    prev = -1
    for row in rows:
        if not isinstance(row, list) or len(row) != 6:
            raise ValueError("Each bar must be [UTC epoch seconds, open, high, low, close, volume].")
        stamp = number(row[0], "UTC epoch seconds")
        if not stamp.is_integer() or not 0 <= stamp <= 4102444800 or stamp <= prev:
            raise ValueError("Bar timestamps must be unique, increasing integer UTC epoch seconds.")
        stamp = int(stamp)
        opening, high, low, close, volume = (number(x, "OHLCV field") for x in row[1:])
        if not 0 < low <= min(opening, close) <= max(opening, close) <= high or volume < 0:
            raise ValueError("A bar has an invalid OHLC range or negative volume.")
        validated.append((stamp, opening, high, low, close, volume))
        prev = stamp
    return tuple(zip(*validated))


def technical_profile(bars, lookback=14, recent=1, features=None):
    """Evaluate causal OHLCV features and expose bounded samples."""
    window = _window(lookback)
    recent = _window(recent, "Recent observations", 1, 100)
    stamps, opens, highs, lows, closes, volumes = _bars(bars)
    count = len(closes)
    typical = [(high + low + close) / 3 for high, low, close in zip(highs, lows, closes)]
    prior = [None, *closes[:-1]]
    delta = [None, *(b - a for a, b in zip(closes, closes[1:]))]
    true_range = [
        high - low if old is None else max(high - low, abs(high - old), abs(low - old))
        for high, low, old in zip(highs, lows, prior)
    ]
    up = [None, *(b - a for a, b in zip(highs, highs[1:]))]
    down = [None, *(a - b for a, b in zip(lows, lows[1:]))]
    plus_dm = [None if a is None else a if a > max(b, 0) else 0 for a, b in zip(up, down)]
    minus_dm = [None if b is None else b if b > max(a, 0) else 0 for a, b in zip(up, down)]
    gains = [None if change is None else max(change, 0) for change in delta]
    losses = [None if change is None else max(-change, 0) for change in delta]
    sma = _rolling(closes, window, fmean)
    ema = _smooth(closes, window, 2 / (window + 1))
    deviation = _rolling(closes, window, pstdev)
    atr = _smooth(true_range, window, 1 / window)
    pos = _smooth(gains, window, 1 / window)
    neg = _smooth(losses, window, 1 / window)
    rsi = [None if a is None else 50.0 if a + b == 0 else 100 * a / (a + b) for a, b in zip(pos, neg)]
    dm_pos = _smooth(plus_dm, window, 1 / window)
    dm_neg = _smooth(minus_dm, window, 1 / window)
    dx = [None if a is None else 0 if a + b == 0 else 100 * abs(a - b) / (a + b)
          for a, b in zip(dm_pos, dm_neg)]
    adx = _smooth(dx, window, 1 / window)
    upper = _rolling(highs, window, max)
    lower = _rolling(lows, window, min)
    stoch = [None if high is None else _divide(100 * (close - low), high - low)
             for close, high, low in zip(closes, upper, lower)]
    macd = [None if s is None else f - s for f, s in zip(_smooth(closes, 12, 2 / 13), _smooth(closes, 26, 2 / 27))]
    macd_signal = _smooth(macd, 9, 2 / 10)
    weighted = [price * vol for price, vol in zip(typical, volumes)]
    typical_change = [0, *(b - a for a, b in zip(typical, typical[1:]))]
    pos_money = [money if change > 0 else 0 for change, money in zip(typical_change, weighted)]
    neg_money = [money if change < 0 else 0 for change, money in zip(typical_change, weighted)]
    money_flow = [
        None if pos_sum is None or pos_sum + neg_sum == 0 else 100 * pos_sum / (pos_sum + neg_sum)
        for pos_sum, neg_sum in zip(_rolling(pos_money[1:], window, fsum), _rolling(neg_money[1:], window, fsum))
    ]
    obv = [0.0]
    for change, vol in zip(delta[1:], volumes[1:]):
        obv.append(obv[-1] + (vol if change > 0 else -vol if change < 0 else 0))
    prefix_weighted, prefix_volume = 0.0, 0.0
    anchored = []
    for money, vol in zip(weighted, volumes):
        prefix_weighted += money
        prefix_volume += vol
        anchored.append(_divide(prefix_weighted, prefix_volume))
    mean_volume = _rolling(volumes, window, fmean)
    bull_break = [None]
    bear_break = [None]
    patterns = [None]
    for i in range(1, count):
        bull_break.append(None if upper[i-1] is None else int(closes[i] > upper[i-1]))
        bear_break.append(None if lower[i-1] is None else int(closes[i] < lower[i-1]))
        if highs[i] < highs[i-1] and lows[i] > lows[i-1]:
            patterns.append("inside_bar")
        elif highs[i] > highs[i-1] and lows[i] < lows[i-1]:
            patterns.append("outside_bar")
        else:
            patterns.append(None)

    # Classic pivots are calculated from the previous completed bar.
    pivots = [None, *((h + l + c) / 3 for h, l, c in zip(highs[:-1], lows[:-1], closes[:-1]))]
    amihud_inputs = [
        abs(close / previous - 1) / (close * volume) if previous is not None and volume > 0 else None
        for close, previous, volume in zip(closes, prior, volumes)
    ]
    amihud = _rolling(amihud_inputs, window, lambda values: fmean(values) if None not in values else None)
    columns = {
        "sma": sma, "ema": ema, "rsi_wilder": rsi, "atr_wilder": atr, "adx_wilder": adx,
        "macd_12_26": macd, "macd_signal_9": macd_signal,
        "macd_histogram": [None if b is None else a - b for a, b in zip(macd, macd_signal)],
        "bollinger_upper": [None if m is None else m + 2 * s for m, s in zip(sma, deviation)],
        "bollinger_lower": [None if m is None else m - 2 * s for m, s in zip(sma, deviation)],
        "keltner_upper": [None if m is None else m + 2 * a for m, a in zip(ema, atr)],
        "keltner_lower": [None if m is None else m - 2 * a for m, a in zip(ema, atr)],
        "donchian_high": upper, "donchian_low": lower, "stochastic_percent_k": stoch,
        "rolling_vwap_proxy": [_divide(m, v) for m, v in zip(_rolling(weighted, window, fsum), _rolling(volumes, window, fsum))],
        "anchored_vwap_proxy": anchored,
        "obv": obv, "money_flow_index": [None, *money_flow],
        "relative_volume": [None, *(_divide(v, base) for v, base in zip(volumes[1:], mean_volume))],
        "opening_gap_return": [None if previous is None else opening / previous - 1 for opening, previous in zip(opens, prior)],
        "body": [c - o for c, o in zip(closes, opens)],
        "upper_wick": [h - max(o, c) for h, o, c in zip(highs, opens, closes)],
        "lower_wick": [min(o, c) - l for l, o, c in zip(lows, opens, closes)],
        "price_pattern": patterns, "close_above_previous_range": bull_break, "close_below_previous_range": bear_break,
        "previous_bar_pivot": pivots,
        "previous_bar_pivot_r1": [None, *(2 * pivot - low for pivot, low in zip(pivots[1:], lows))],
        "previous_bar_pivot_s1": [None, *(2 * pivot - high for pivot, high in zip(pivots[1:], highs))],
        "amihud_illiquidity_proxy": amihud,
    }
    if features is not None:
        if (not isinstance(features, list) or not features
                or any(not isinstance(item, str) or item not in columns for item in features)):
            raise ValueError("Unknown feature name; use a field from the technical profile.")
        columns = {name: columns[name] for name in dict.fromkeys(features)}
    return {
        "status": "historical_features", "lookback": window, "bars": count,
        "observations": [{"timestamp_utc_epoch": stamps[i], **{name: values[i] for name, values in columns.items()}}
                         for i in range(max(0, count - recent), count)],
        "conventions": (
            "Prices and volume use caller's units; null indicates insufficient history or a zero denominator. "
            "EMAs and Wilder averages use arithmetic-mean seeds. VWAP uses typical bar price weighted by volume, "
            "not actual trade prices. Anchored VWAP starts at the first supplied bar. Relative volume uses prior bars only. "
            "Patterns and range breaks are confirmed by the current bar close, not predictions. "
            "Amihud estimates absolute simple returns per price-times-volume unit; require a complete nonzero-volume window."
        ),
    }


STRATEGIES = ("moving_average", "momentum", "breakout", "zscore_reversion")


def _targets(prices, strategy, lookback, fast, threshold):
    if strategy not in STRATEGIES:
        raise ValueError("Unknown research strategy.")
    _window(lookback)
    threshold = number(threshold, "Threshold")
    if not 0 < threshold <= 10:
        raise ValueError("Threshold must be positive and at most 10.")
    if strategy == "moving_average":
        _window(fast, "Fast average", 1, lookback - 1)
        return [None if slow is None else int(quick > slow)
                for quick, slow in zip(_rolling(prices, fast, fmean), _rolling(prices, lookback, fmean))]
    if strategy == "momentum":
        return ([None] * lookback + [int(now > old) for now, old in zip(prices[lookback:], prices)])[:len(prices)]
    if strategy == "breakout":
        return ([None] * lookback + [int(close > high)
                for close, high in zip(prices[lookback:], _rolling(prices, lookback, max)[lookback-1:])])[:len(prices)]
    mean = _rolling(prices, lookback, fmean)
    deviation = _rolling(prices, lookback, pstdev)
    return [None if center is None else int(sd > 0 and (close - center) / sd <= -threshold)
            for close, center, sd in zip(prices, mean, deviation)]


def _cost(cost_bps, slippage_bps):
    commission = number(cost_bps, "Cost in basis points")
    slippage = number(slippage_bps, "Slippage in basis points")
    if min(commission, slippage) < 0 or commission + slippage >= 10_000:
        raise ValueError("Nonnegative one-way costs must total less than 10,000 basis points.")
    return (commission + slippage) / 10_000


def _simulate(prices, targets, start, end, cost, liquidate):
    # start/end are execution close indices. A signal from close i-1 can
    # only fill at close i, so i's price movement cannot benefit that signal.
    pos, changes, invested = 0, 0, 0
    pnl = peak = drawdown = 0.0
    for i in range(start, end):
        signal = targets[i-1]
        if signal is None:
            raise ValueError("Simulation window lacks strategy warm-up data.")
        changed = abs(signal - pos)
        changes += changed
        invested += signal
        pnl += log1p(-cost) if changed else 0
        drawdown = max(drawdown, -expm1(pnl - peak))
        if signal:
            pnl += log(prices[i+1]) - log(prices[i])
        peak = max(peak, pnl)
        drawdown = max(drawdown, -expm1(pnl - peak))
        pos = signal
    if liquidate and pos:
        pnl += log1p(-cost)
        changes += 1
        drawdown = max(drawdown, -expm1(pnl - peak))
        pos = 0
    return {
        "return": expm1(pnl), "benchmark_return_before_costs": prices[end] / prices[start] - 1,
        "max_drawdown": drawdown, "position_changes": changes,
        "exposure_fraction": invested / (end - start), "final_position": pos,
    }


def _prices(values):
    prices = series(values, "Chronological closes", minimum=4)
    if min(prices) <= 0:
        raise ValueError("Every closing price must be positive.")
    return prices


def backtest(prices, strategy, lookback=20, fast=5, threshold=1.0, cost_bps=0, slippage_bps=0):
    prices = _prices(prices)
    targets = _targets(prices, strategy, lookback, fast, threshold)
    start = next((i + 1 for i, signal in enumerate(targets) if signal is not None), len(prices))
    if start >= len(prices) - 1:
        raise ValueError("Supply enough closes for warm-up and a subsequent return interval.")
    result = _simulate(prices, targets, start, len(prices) - 1, _cost(cost_bps, slippage_bps), liquidate=True)
    return {"status": "simulation", "strategy": strategy, "first_fill_index": start, **result,
            "conventions": "Long or cash; signals at prior close, fills at next close. Includes one-way costs on position changes and liquidation at final close. No partial fills, market impact, or borrowing."}


def walk_forward(prices, strategy, lookbacks, train_bars, test_bars, fast=5, threshold=1.0, cost_bps=0, slippage_bps=0, expanding=False):
    prices = _prices(prices)
    if not isinstance(lookbacks, list) or not 2 <= len(lookbacks) <= 12:
        raise ValueError("Supply 2–12 candidate lookbacks.")
    lookbacks = sorted({_window(value) for value in lookbacks})
    if len(lookbacks) < 2:
        raise ValueError("Candidate lookbacks must include two distinct values.")
    train_bars = _window(train_bars, "Training intervals", 4, 4500)
    test_bars = _window(test_bars, "Test intervals", 1, 1000)
    if type(expanding) is not bool:
        raise ValueError("Expanding must be true or false.")
    cost = _cost(cost_bps, slippage_bps)
    targets = {k: _targets(prices, strategy, k, fast, threshold) for k in lookbacks}
    start = max(lookbacks) + 1
    first_test = start + train_bars + 1
    end_of_prices = len(prices) - 1
    fold_count = (end_of_prices - first_test) // test_bars
    if not 1 <= fold_count <= 100:
        raise ValueError("Require 1–100 complete test folds after warm-up, training, and a one-interval gap.")
    folds = []
    test_log = benchmark_log = 0.0
    previous_end = first_test
    for test_start in range(first_test, first_test + fold_count * test_bars, test_bars):
        train_end = test_start - 1
        train_start = start if expanding else train_end - train_bars
        candidate_results = {k: _simulate(prices, v, train_start, train_end, cost, liquidate=True)
                             for k, v in targets.items()}
        best = max(lookbacks, key=lambda k: candidate_results[k]["return"])
        test_end = test_start + test_bars
        test_result = _simulate(prices, targets[best], test_start, test_end, cost, liquidate=True)
        test_log += log1p(test_result["return"])
        benchmark_log += log1p(test_result["benchmark_return_before_costs"])
        folds.append({"training_close_indices": [train_start, train_end],
                      "test_close_indices": [test_start, test_end], "selected_lookback": best,
                      "training_candidates": {k: row["return"] for k, row in candidate_results.items()},
                      "out_of_sample": test_result})
        previous_end = test_end
    return {"status": "walk_forward_simulation", "strategy": strategy, "folds": folds,
            "aggregate_test_return": expm1(test_log), "aggregate_benchmark_return_before_costs": expm1(benchmark_log),
            "unused_trailing_intervals": end_of_prices - previous_end,
            "conventions": "Optimize a bounded candidate grid on training net return; smallest lookback wins ties. One unused return interval between training and test. Test folds do not overlap in returns. Every fold starts in cash and includes exit costs. Results remain conditional on the supplied data and strategy family."}


def quote_metrics(bid, ask, bid_size, ask_size):
    bid, ask, bid_size, ask_size = (number(value, label) for value, label in zip(
        (bid, ask, bid_size, ask_size), ("Bid", "Ask", "Bid size", "Ask size")))
    if not 0 < bid <= ask or min(bid_size, ask_size) < 0 or bid_size + ask_size <= 0:
        raise ValueError("Require positive uncrossed quotes and nonnegative sizes with positive total.")
    midpoint = bid + (ask - bid) / 2
    bid_weight = bid_size / (bid_size + ask_size)
    return {"midpoint": midpoint, "spread": ask - bid, "relative_spread_bps": (ask - bid) / midpoint * 10_000,
            "top_level_size_imbalance": 2 * bid_weight - 1, "size_weighted_microprice": bid + bid_weight * (ask - bid),
            "conventions": "One caller-supplied top-of-book snapshot. Sizes are displayed depth and do not measure executions or aggressor flow."}


def _ranks(values):
    ordered = sorted(range(len(values)), key=values.__getitem__)
    result = [0.0] * len(values)
    start = 0
    while start < len(ordered):
        end = start + 1
        while end < len(ordered) and values[ordered[end]] == values[ordered[start]]:
            end += 1
        for i in ordered[start:end]:
            result[i] = (start + 1 + end) / 2
        start = end
    return result


def factor_association(scores, forward_returns):
    scores = series(scores, "Factor scores", minimum=3)
    returns = series(forward_returns, "Forward returns", minimum=3)
    if len(scores) != len(returns):
        raise ValueError("Factor scores and forward returns must be matched observations.")
    rank_x = _ranks(scores)
    rank_y = _ranks(returns)
    valid = len(set(scores)) > 1 and len(set(returns)) > 1
    return {"status": "historical_association" if valid else "UNDEFINED_CONSTANT_INPUT",
            "observations": len(scores), "pearson_information_coefficient": correlation(scores, returns) if valid else None,
            "spearman_rank_information_coefficient": correlation(rank_x, rank_y) if valid else None,
            "factor_percentile_ranks_first_20": [(value - 1) / (len(scores) - 1) for value in rank_x[:20]],
            "conventions": "Ranks average ties. Inputs must match by instrument and evaluation period, with scores fixed before returns. This tool does not validate timestamps or forecast performance."}
