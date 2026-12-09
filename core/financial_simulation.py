"""Cash-account portfolio research on aligned, chronological OHLCV bars."""

from collections import defaultdict, deque
from dataclasses import dataclass
from math import fsum, log, sqrt
import re
from statistics import stdev

from core.financial_analysis import number
from core.financial_strategy import _bars

_STRATEGIES = ("equal_weight", "cross_sectional_momentum", "inverse_volatility")
_SYMBOL = re.compile(r"[A-Za-z0-9][A-Za-z0-9:._&/-]{0,39}\Z")
_TOL = 1e-10


@dataclass(frozen=True)
class Market:
    symbols: tuple[str, ...]
    timestamps: tuple[int, ...]
    opens: tuple[tuple[float, ...], ...]
    closes: tuple[tuple[float, ...], ...]
    volumes: tuple[tuple[float, ...], ...]


def _bounded_integer(value, label, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{label} must be an integer between {lower} and {upper}.")
    return value


def _market(assets):
    if not isinstance(assets, list) or not 1 <= len(assets) <= 24:
        raise ValueError("Supply between 1 and 24 assets.")
    symbols, opens, closes, volumes = [], [], [], []
    timestamps = None
    for asset in assets:
        if not isinstance(asset, dict) or set(asset) != {"symbol", "bars"}:
            raise ValueError("Each asset must contain exactly symbol and bars.")
        symbol = asset["symbol"]
        if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol):
            raise ValueError("Asset symbols must be 1–40 ticker characters.")
        symbol = symbol.upper()
        if symbol in symbols:
            raise ValueError("Asset symbols must be unique.")
        stamps, opening, highs, lows, close, volume = _bars(asset["bars"])
        if min(lows) < 1e-9 or max(highs) > 1e12 or max(volume) > 1e15:
            raise ValueError("Prices must be between 1e-9 and 1e12 and volume at most 1e15.")
        if timestamps is not None and stamps != timestamps:
            raise ValueError("Assets must have identical ordered timestamps. Do not fill missing bars.")
        timestamps = stamps
        symbols.append(symbol)
        opens.append(opening)
        closes.append(close)
        volumes.append(volume)
    return Market(tuple(symbols), timestamps, tuple(opens), tuple(closes), tuple(volumes))


def _target_weights(values, length):
    if not isinstance(values, list) or len(values) != length:
        raise ValueError("A target must give one weight per asset in input order.")
    weights = [number(value, "Target weight") for value in values]
    if any(not 0 <= value <= 1 for value in weights):
        raise ValueError("Weights must be nonnegative and at most one.")
    total = fsum(weights)
    if total > 1 + _TOL:
        raise ValueError("Target weights may sum to at most one. The rest is cash.")
    return tuple(value / total for value in weights) if total > 1 else tuple(weights)


def _schedule(market, targets):
    if not isinstance(targets, list) or not 1 <= len(targets) < len(market.timestamps):
        raise ValueError("Provide at least one allocation decision and at most one per nonfinal bar.")
    indices = {timestamp: index for index, timestamp in enumerate(market.timestamps[:-1])}
    result = {}
    previous = -1
    for target in targets:
        if not isinstance(target, dict) or set(target) != {"timestamp", "weights"}:
            raise ValueError("Each target must contain exactly timestamp and weights.")
        stamp = number(target["timestamp"], "Decision timestamp")
        if not stamp.is_integer() or stamp not in indices or stamp <= previous:
            raise ValueError("Target timestamps must be increasing and match completed nonfinal bars.")
        previous = int(stamp)
        result[indices[stamp]] = _target_weights(target["weights"], len(market.symbols))
    return result


def _strategy_schedule(market, strategy, lookback, rebalance_every, top_assets):
    if strategy not in _STRATEGIES:
        raise ValueError("Choose equal_weight, cross_sectional_momentum, or inverse_volatility.")
    steps = len(market.timestamps)
    interval = _bounded_integer(rebalance_every, "Rebalance interval", 1, 5000)
    assets = len(market.symbols)
    if strategy == "equal_weight":
        return {i: (1 / assets,) * assets for i in range(0, steps - 1, interval)}
    minimum = 2 if strategy == "inverse_volatility" else 1
    history = _bounded_integer(lookback, "Lookback", minimum, min(500, steps - 2))
    if strategy == "cross_sectional_momentum":
        limit = _bounded_integer(top_assets, "Top assets", 1, assets)
        scores = [tuple(log(value) for value in prices) for prices in market.closes]
    else:
        # Cache one-period log returns. At close i, returns up to i are known.
        scores = [tuple(log(b / a) for a, b in zip(prices, prices[1:])) for prices in market.closes]
    result = {}
    for i in range(history, steps - 1, interval):
        if strategy == "cross_sectional_momentum":
            # Stable input-order tie-breaking. A relative ranking can select
            # negative performers when all candidates are declining.
            ranking = sorted(range(assets), key=lambda j: scores[j][i] - scores[j][i-history], reverse=True)
            selected = set(ranking[:limit])
            result[i] = tuple(1 / limit if j in selected else 0.0 for j in range(assets))
        else:
            deviation = [stdev(values[i-history:i]) for values in scores]
            # Constant-price series have no usable inverse volatility.
            inverse = [1 / value if value > 1e-12 else 0.0 for value in deviation]
            total = fsum(inverse)
            result[i] = tuple(value / total if total else 0.0 for value in inverse)
    return result


@dataclass(frozen=True)
class Execution:
    participation: float
    commission: float
    slippage: float
    impact: float
    order_lifetime: int

    def quote(self, quantity, opening, previous_volume, side):
        # Participants and price impact are in units of the asset, not cash.
        slip = self.slippage + self.impact * sqrt(quantity / previous_volume)
        price = opening * (1 + slip if side == "buy" else 1 - slip)
        return price, quantity * price * self.commission


def _execution(participation, commission_bps, slippage_bps, impact_bps, order_lifetime):
    participation = number(participation, "Volume participation")
    if not 0 < participation <= 1:
        raise ValueError("Volume participation must be greater than zero and at most one.")
    costs = tuple(number(value, "One-way cost in basis points") / 10000
                  for value in (commission_bps, slippage_bps, impact_bps))
    if min(costs) < 0 or fsum(costs) >= 1:
        raise ValueError("One-way costs must be nonnegative and sum to under 10,000 basis points.")
    lifetime = _bounded_integer(order_lifetime, "Order lifetime", 1, 250)
    return Execution(participation, *costs, lifetime)


@dataclass
class Allocation:
    quantities: tuple[float, ...]
    decision_time: int
    attempts_left: int


@dataclass(frozen=True)
class ShareEvent:
    asset: int
    split: float
    dividend: float
    payout_bar: int | None


def _share_events(market, events):
    if not isinstance(events, list) or len(events) > 500:
        raise ValueError("Supply up to 500 explicitly sourced corporate events.")
    bars = {stamp: i for i, stamp in enumerate(market.timestamps)}
    assets = {symbol: i for i, symbol in enumerate(market.symbols)}
    grouped, seen = defaultdict(list), set()
    required = {"symbol", "ex_bar_timestamp", "ex_open_at", "known_at", "source"}
    optional = {"split_ratio", "cash_per_post_split_share", "payout_bar_timestamp"}
    for event in events:
        if not isinstance(event, dict) or not required <= event.keys() <= required | optional:
            raise ValueError("Each event needs an exact symbol, ex-bar, opening instant, known timestamp and source.")
        symbol, stamp = event["symbol"], event["ex_bar_timestamp"]
        ex_open, known, source = event["ex_open_at"], event["known_at"], event["source"]
        if not isinstance(symbol, str) or symbol not in assets or type(stamp) is not int or stamp not in bars:
            raise ValueError("Event symbol and ex-bar must match supplied raw bars.")
        bar = bars[stamp]
        if not (bar > 0 and type(ex_open) is int and type(known) is int
                and 0 < known <= ex_open and market.timestamps[bar - 1] < ex_open <= stamp):
            raise ValueError("Corporate action must be known by its explicitly supplied ex-open after the preceding close.")
        if not isinstance(source, str) or not 0 < len(source.strip()) <= 240 or not source.isprintable():
            raise ValueError("Supply a printable source for each event.")
        if (bar, symbol) in seen:
            raise ValueError("Supply one consolidated event per symbol and ex-bar.")
        seen.add((bar, symbol))
        split = number(event.get("split_ratio", 1), "Split ratio")
        dividend = number(event.get("cash_per_post_split_share", 0), "Cash dividend")
        payout = event.get("payout_bar_timestamp")
        if not (.001 <= split <= 1000 and 0 <= dividend <= 1e12 and (split != 1 or dividend)):
            raise ValueError("Supply a bounded share split or a positive post-split cash dividend.")
        if (dividend and (type(payout) is not int or payout < stamp
                          or payout <= market.timestamps[-1] and payout not in bars)) or (not dividend and payout is not None):
            raise ValueError("Cash dividends require an exact same or later payout bar, or a timestamp after the simulation.")
        grouped[bar].append(ShareEvent(assets[symbol], split, dividend, bars.get(payout)))
    return grouped


class Ledger:
    """Virtual long-only account. Each event updates both cash and holdings."""

    def __init__(self, market, cash, execution, recent):
        self.market = market
        self.cash = cash
        self.execution = execution
        self.positions = [0.0] * len(market.symbols)
        self.fills = deque(maxlen=recent)
        self.nav = deque(maxlen=recent)
        self.trades = 0
        self.partial_attempts = 0
        self.commission_paid = 0.0
        self.slippage_cost = 0.0
        self.notional = 0.0
        self.receivable = 0.0
        self.dividends_paid = 0.0
        self.payouts = defaultdict(float)
        self.open_splits = {}

    def absorb_events(self, events, plan):
        self.open_splits = {event.asset: event.split for event in events}
        for event in events:
            self.positions[event.asset] *= event.split
            payment = self.positions[event.asset] * event.dividend
            if payment:
                self.receivable += payment
                self.payouts[event.payout_bar] += payment
        if plan is not None and events:
            plan.quantities = tuple(quantity * self.open_splits.get(asset, 1)
                                    for asset, quantity in enumerate(plan.quantities))

    def credit_dividends(self, index):
        payment = self.payouts.pop(index, 0)
        self.cash += payment
        self.receivable = fsum(self.payouts.values()) if payment else self.receivable
        self.dividends_paid += payment

    def _preceding_volume(self, asset, index):
        return self.market.volumes[asset][index - 1] * self.open_splits.get(asset, 1)

    def _mark(self, prices, index):
        return fsum((self.cash, self.receivable, *(units * values[index] for units, values in zip(self.positions, prices))))

    def plan(self, index, weights):
        nav = self._mark(self.market.closes, index)
        return Allocation(tuple(nav * w / prices[index] for w, prices in zip(weights, self.market.closes)),
                          self.market.timestamps[index], self.execution.order_lifetime)

    def mark_close(self, index):
        value = self._mark(self.market.closes, index)
        self.nav.append({"timestamp": self.market.timestamps[index], "cash": self.cash, "net_asset_value": value})
        return value

    def execute_open(self, plan, index):
        limits = [self.execution.participation * self._preceding_volume(asset, index)
                  for asset in range(len(self.positions))]
        # No bar data after this open enters the execution. Use previous-bar
        # volume to avoid inspecting the current day's final volume at its open.
        pending = [target - actual for target, actual in zip(plan.quantities, self.positions)]
        for asset, (demand, limit) in enumerate(zip(pending, limits)):
            if demand < 0 and limit > 0:
                self._fill(asset, min(-demand, limit), "sell", plan, index)
        buys = [(asset, min(demand, limit)) for asset, (demand, limit) in enumerate(zip(pending, limits))
                if demand > 0 and limit > 0]
        if buys and self.cash > 0:
            factor = self._affordable_scale(buys, index)
            for asset, demand in buys:
                self._fill(asset, demand * factor, "buy", plan, index)
        outstanding = any(abs(target - actual) > _TOL * max(1, target)
                          for target, actual in zip(plan.quantities, self.positions))
        if outstanding:
            self.partial_attempts += 1
        return outstanding

    def _quote(self, asset, quantity, side, index):
        return self.execution.quote(quantity, self.market.opens[asset][index],
                                    self._preceding_volume(asset, index), side)

    def _affordable_scale(self, buys, index):
        # For pro-rata sizing, impact cost scales as factor^1.5.
        # Precompute the two coefficients once rather than reprice every asset
        # on every bisection step.
        base, impact = [], []
        for asset, demand in buys:
            opening_notional = self.market.opens[asset][index] * demand
            previous_volume = self._preceding_volume(asset, index)
            fee_multiplier = 1 + self.execution.commission
            base.append(opening_notional * fee_multiplier * (1 + self.execution.slippage))
            impact.append(opening_notional * fee_multiplier * self.execution.impact
                          * sqrt(demand / previous_volume))
        linear, convex = fsum(base), fsum(impact)
        if linear + convex <= self.cash:
            return 1.0
        if not convex:
            return self.cash / linear

        def cost(factor):
            return factor * (linear + convex * sqrt(factor))
        low, high = 0.0, 1.0
        for _ in range(48):
            mid = (low + high) / 2
            if cost(mid) <= self.cash:
                low = mid
            else:
                high = mid
        return low

    def _fill(self, asset, units, side, plan, index):
        if units <= 0:
            return
        price, fee = self._quote(asset, units, side, index)
        gross = units * price
        opening = self.market.opens[asset][index]
        if side == "buy":
            # Clear harmless roundoff after the cash-constrained batch solve.
            self.cash = max(0.0, self.cash - gross - fee)
            self.positions[asset] += units
        else:
            self.cash += gross - fee
            self.positions[asset] -= units
        self.trades += 1
        self.commission_paid += fee
        self.slippage_cost += units * abs(price - opening)
        self.notional += gross
        self.fills.append({
            "symbol": self.market.symbols[asset], "side": side, "units": units, "price": price,
            "commission": fee, "decision_timestamp": plan.decision_time,
            "execution_bar_timestamp": self.market.timestamps[index],
        })


def _run(market, schedule, *, share_events=None, initial_cash=100000, max_participation=.05, commission_bps=0,
         slippage_bps=0, impact_bps=0, order_lifetime=1, recent=10):
    cash = number(initial_cash, "Initial cash")
    if not 0 < cash <= 1e16:
        raise ValueError("Initial cash must be positive and at most 1e16.")
    recent = _bounded_integer(recent, "Recent audit rows", 1, 100)
    execution = _execution(max_participation, commission_bps, slippage_bps, impact_bps, order_lifetime)
    ledger = Ledger(market, cash, execution, recent)
    plan = None
    expired = superseded = 0
    peak, max_drawdown = cash, 0.0
    for i in range(len(market.timestamps)):
        if share_events is not None:
            ledger.absorb_events(share_events.get(i, ()), plan)
        if plan is not None:
            outstanding = ledger.execute_open(plan, i)
            plan.attempts_left -= 1
            if not outstanding or not plan.attempts_left:
                expired += int(outstanding)
                plan = None
        if share_events is not None:
            ledger.credit_dividends(i)
        nav = ledger.mark_close(i)
        if not (0 <= nav < 1e100):
            raise ValueError("Replayed corporate events or prices exceed the supported NAV range.")
        peak = max(peak, nav)
        max_drawdown = max(max_drawdown, 1 - nav / peak)
        if i in schedule:
            superseded += int(plan is not None)
            plan = ledger.plan(i, schedule[i])
    first_fill_bar = min(schedule) + 1
    if share_events:
        benchmark_units = [1 / opening[first_fill_bar] for opening in market.opens]
        benchmark_dividends = 0.0
        for i, events in sorted(share_events.items()):
            if i > first_fill_bar:
                for event in events:
                    benchmark_units[event.asset] *= event.split
                    benchmark_dividends += benchmark_units[event.asset] * event.dividend
        benchmark = fsum([benchmark_dividends, *(units * prices[-1]
                         for units, prices in zip(benchmark_units, market.closes))]) / len(market.symbols)
    else:
        benchmark = fsum(prices[-1] / opening[first_fill_bar]
                         for prices, opening in zip(market.closes, market.opens)) / len(market.symbols)
    result = {
        "status": "historical_simulation", "bars": len(market.timestamps), "assets": list(market.symbols),
        "allocation_decisions": len(schedule), "simulated_fills": ledger.trades,
        "attempts_with_unfilled_qty": ledger.partial_attempts, "expired_allocations": expired,
        "superseded_allocations": superseded, "pending_allocation_at_end": plan is not None,
        "initial_cash": cash, "final_cash": ledger.cash, "final_net_asset_value": nav,
        "total_return": nav / cash - 1, "equal_weight_hold_before_costs_return": benchmark - 1,
        "max_close_drawdown": max_drawdown, "gross_traded_notional": ledger.notional,
        "commission_paid": ledger.commission_paid, "slippage_and_impact_cost": ledger.slippage_cost,
        "final_units": dict(zip(market.symbols, ledger.positions)),
        "recent_close_nav": list(ledger.nav), "recent_simulated_fills": list(ledger.fills),
        "assumptions": (
            "Aligned bars in one currency with caller-verified corporate actions and sessions. "
            "Decision timestamps are bar closes; fills are at the following bar's open, with timestamps identifying the execution bar. "
            "Targets are quantities fixed using decision-close NAV/prices; a later allocation supersedes outstanding quantities. "
            "Each open caps filled units by a fraction of previous completed-bar volume. Historical volume is not a liquidity guarantee. "
            "Sells precede buys, buys are scaled pro rata to cash, and units can be fractional. "
            "One-way slippage and square-root impact use prior volume; the bar open is an indicative fill reference. "
            "Equity is marked at closes with no forced final liquidation. The frictionless equal-weight hold begins at the first eligible open. "
            "No corporate-action inference, spread history, leverage, borrow, margin or tick-level fills."
        ),
    }
    if share_events is not None:
        result.update(final_dividends_receivable=ledger.receivable, total_dividend_cash_paid=ledger.dividends_paid,
                      corporate_action_count=sum(map(len, share_events.values())))
        result["assumptions"] = result["assumptions"].replace(
            "No corporate-action inference, spread history, leverage, borrow, margin or tick-level fills.",
            "Supplied share events are applied at the ex-open before fills. Splits rescale positions, pending targets, "
            "and the prior-volume cap. Gross dividends accrue on pre-open holdings after the split, enter NAV as "
            "receivables, and fund trades only after the declared payout bar closes. The benchmark accrues without "
            "reinvestment. Source completeness, exact timestamps and unadjusted bars require independent verification. "
            "No cash-in-lieu, tax, rights, leverage, borrow, margin or tick-level fills."
        )
    return result


def rebalance_with_actions(assets, targets, corporate_actions, price_basis, **execution):
    """Replay explicit scheduled equity actions against a virtual account on raw bars."""
    if price_basis != "unadjusted":
        raise ValueError("Supply explicitly unadjusted OHLCV for corporate-action accounting.")
    market = _market(assets)
    return _run(market, _schedule(market, targets), share_events=_share_events(market, corporate_actions), **execution)


def rebalance_backtest(assets, targets, **execution):
    """Replay caller-provided allocation decisions in a virtual cash account."""
    market = _market(assets)
    return _run(market, _schedule(market, targets), **execution)


def strategy_backtest(assets, strategy, lookback=20, rebalance_every=5, top_assets=1, **execution):
    """Form allocations causally from shared cross-asset research rules."""
    market = _market(assets)
    schedule = _strategy_schedule(market, strategy, lookback, rebalance_every, top_assets)
    result = _run(market, schedule, **execution)
    result["strategy"] = strategy
    result["signal_assumptions"] = {
        "equal_weight": "Allocate equally at each scheduled decision.",
        "cross_sectional_momentum": "Equal-weight the strongest trailing log returns, breaking ties by input order.",
        "inverse_volatility": "Weight inverse sample volatility of trailing log returns; constant assets receive no weight.",
    }[strategy]
    return result
