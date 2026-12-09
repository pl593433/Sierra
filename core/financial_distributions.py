"""Bounded distribution evaluation, estimation and seeded synthetic sampling."""

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
import math
from statistics import NormalDist
from typing import Callable

import numpy as np

from core.financial_analysis import number, series

NORMAL = NormalDist()


@dataclass(frozen=True)
class Distribution:
    density: Callable | None
    tails: Callable | None
    quantile: Callable | None
    sample: Callable
    kind: str = "continuous"


def integer(value, minimum, maximum, label):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer from {minimum} to {maximum}.")
    return value


def bounded(value, label):
    value = number(value, label)
    if abs(value) > 1e100:
        raise ValueError(f"{label} must have magnitude at most 1e100.")
    return value


def positive(value, label):
    value = number(value, label)
    if not 1e-8 <= value <= 1e8:
        raise ValueError(f"{label} must be between 1e-8 and 1e8.")
    return value


def _prob(value, label, *, interior=False):
    value = number(value, label)
    if not 0 <= value <= 1 or (interior and not 0 < value < 1):
        raise ValueError(f"{label} is outside the supported probability range.")
    return value


def _halves(value):
    return value, 1 - value


def _normal_tails(z):
    return math.erfc(-z / math.sqrt(2)) / 2, math.erfc(z / math.sqrt(2)) / 2


def _normal(loc, scale):
    loc, scale = bounded(loc, "Mean"), positive(scale, "Standard deviation")
    return Distribution(
        lambda x: NORMAL.pdf((x - loc) / scale) / scale,
        lambda x: _normal_tails((x - loc) / scale),
        lambda p: loc + scale * NORMAL.inv_cdf(p),
        lambda rng, n: rng.normal(loc, scale, n),
    )


def _lognormal(loc, scale):
    base = _normal(loc, scale)
    return Distribution(
        lambda x: base.density(math.log(x)) / x if x > 0 else 0,
        lambda x: base.tails(math.log(x)) if x > 0 else (0, 1),
        lambda p: math.exp(base.quantile(p)),
        lambda rng, n: np.exp(base.sample(rng, n)),
    )


def _uniform(low, high):
    low, high = bounded(low, "Lower bound"), bounded(high, "Upper bound")
    if not low < high:
        raise ValueError("Require lower bound < upper bound.")
    width = high - low
    return Distribution(
        lambda x: 1 / width if low <= x <= high else 0,
        lambda x: (min(1, max(0, (x - low) / width)), min(1, max(0, (high - x) / width))),
        lambda p: low + p * width,
        lambda rng, n: rng.uniform(low, high, n),
    )


def _exponential(scale):
    scale = positive(scale, "Scale")
    return Distribution(
        lambda x: math.exp(-x / scale) / scale if x >= 0 else 0,
        lambda x: (-math.expm1(-x / scale), math.exp(-x / scale)) if x >= 0 else (0, 1),
        lambda p: -scale * math.log1p(-p),
        lambda rng, n: rng.exponential(scale, n),
    )


def _geometric(p):
    p = _prob(p, "Success probability", interior=True)
    log_survival = math.log1p(-p)
    return Distribution(
        lambda x: p * math.exp((x - 1) * log_survival) if x >= 1 and x.is_integer() else 0,
        lambda x: (-math.expm1(math.floor(x) * log_survival), math.exp(math.floor(x) * log_survival))
        if x >= 1 else (0, 1),
        lambda q: max(1, math.ceil(math.log1p(-q) / log_survival)),
        lambda rng, n: rng.geometric(p, n),
        "discrete",
    )


def _finite_discrete(start, masses, sample):
    masses = np.asarray(masses, dtype=float)
    masses = masses / masses.sum()
    left = np.cumsum(masses)
    right = np.cumsum(masses[::-1])[::-1]
    left[-1] = 1.0
    end = start + masses.size - 1

    def tails(x):
        k = math.floor(x)
        if k < start:
            return 0, 1
        if k >= end:
            return 1, 0
        at = k - start
        return float(min(1, left[at])), float(min(1, right[at + 1]))

    return Distribution(
        lambda x: float(masses[int(x) - start]) if start <= x <= end and x.is_integer() else 0,
        tails, lambda p: int(np.searchsorted(left, p)) + start, sample, "discrete",
    )


def _log_comb(n, k):
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def _binomial(n, p):
    n = integer(n, 0, 5000, "Trials")
    p = _prob(p, "Success probability")
    if p in (0, 1):
        masses = [float(k == int(n * p)) for k in range(n + 1)]
    else:
        lp, lq = math.log(p), math.log1p(-p)
        masses = [math.exp(_log_comb(n, k) + k * lp + (n - k) * lq) for k in range(n + 1)]
    return _finite_discrete(0, masses, lambda rng, size: rng.binomial(n, p, size))


def _hypergeometric(population, successes, draws):
    population = integer(population, 1, 5000, "Population")
    successes = integer(successes, 0, population, "Successes")
    draws = integer(draws, 0, population, "Draws")
    failures = population - successes
    start, end = max(0, draws - failures), min(draws, successes)
    denominator = _log_comb(population, draws)
    masses = [math.exp(_log_comb(successes, k) + _log_comb(failures, draws - k) - denominator)
              for k in range(start, end + 1)]
    return _finite_discrete(start, masses, lambda rng, n: rng.hypergeometric(successes, failures, draws, n))


def _poisson(rate):
    rate = positive(rate, "Rate")

    def mass(x):
        return math.exp(x * math.log(rate) - rate - math.lgamma(x + 1)) if x >= 0 and x.is_integer() else 0

    # Closed-form mass and NumPy sampling. No approximate CDF advertised.
    return Distribution(mass, None, None, lambda rng, n: rng.poisson(rate, n), "discrete")


def _negative_binomial(successes, p):
    successes = integer(successes, 1, 5000, "Successes")
    p = _prob(p, "Success probability", interior=True)
    if p < 1e-8:
        raise ValueError("Success probability must be at least 1e-8 for this sampler.")

    def mass(x):
        return (math.exp(_log_comb(int(x) + successes - 1, successes - 1)
                         + successes * math.log(p) + x * math.log1p(-p))
                if x >= 0 and x.is_integer() else 0)

    return Distribution(mass, None, None, lambda rng, n: rng.negative_binomial(successes, p, n), "discrete")


def _weibull(shape, scale):
    shape, scale = positive(shape, "Shape"), positive(scale, "Scale")

    def tails(x):
        if x <= 0:
            return 0, 1
        # Larger powers have already underflowed in the survival function.
        power = math.exp(min(7, shape * (math.log(x) - math.log(scale))))
        return -math.expm1(-power), math.exp(-power)

    def density(x):
        if x < 0:
            return 0
        if x == 0:
            return None if shape < 1 else float(shape == 1) / scale
        scaled_log = math.log(x) - math.log(scale)
        exponent = shape * scaled_log
        if exponent > 7:
            return 0
        return math.exp(math.log(shape / scale) + (shape - 1) * scaled_log - math.exp(exponent))

    return Distribution(density, tails, lambda p: scale * (-math.log1p(-p)) ** (1 / shape),
                        lambda rng, n: scale * rng.weibull(shape, n))


def _cauchy(loc, scale):
    loc, scale = bounded(loc, "Location"), positive(scale, "Scale")

    def tails(x):
        z = (x - loc) / scale
        if z == 0:
            return .5, .5
        small = math.atan(1 / abs(z)) / math.pi
        return _halves(small) if z < 0 else (1 - small, small)

    def quantile(p):
        if p == .5:
            return loc
        return loc + math.copysign(scale / math.tan(math.pi * min(p, 1 - p)), p - .5)

    return Distribution(lambda x: (1 / math.pi / scale) / (1 + ((x - loc) / scale) ** 2),
                        tails, quantile,
                        lambda rng, n: loc + scale * rng.standard_cauchy(n))


def _pareto(minimum, shape):
    minimum, shape = positive(minimum, "Minimum"), positive(shape, "Shape")

    def tails(x):
        if x < minimum:
            return 0, 1
        log_sf = shape * (math.log(minimum) - math.log(x))
        return -math.expm1(log_sf), math.exp(log_sf)

    return Distribution(lambda x: shape * tails(x)[1] / x if x >= minimum else 0,
                        tails, lambda p: minimum * math.exp(-math.log1p(-p) / shape),
                        lambda rng, n: minimum * (rng.pareto(shape, n) + 1))


def _gamma(shape, scale):
    shape, scale = positive(shape, "Shape"), positive(scale, "Scale")
    normalizer = math.lgamma(shape) + shape * math.log(scale)

    def density(x):
        if x < 0:
            return 0
        if x == 0:
            return None if shape < 1 else float(shape == 1) / scale
        return math.exp((shape - 1) * math.log(x) - x / scale - normalizer)

    return Distribution(density, None, None, lambda rng, n: rng.gamma(shape, scale, n))


def _beta(a, b):
    a, b = positive(a, "Alpha"), positive(b, "Beta")
    inverse_beta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)

    def density(x):
        if not 0 <= x <= 1:
            return 0
        if x == 0:
            return None if a < 1 else b if a == 1 else 0
        if x == 1:
            return None if b < 1 else a if b == 1 else 0
        return math.exp(inverse_beta + (a - 1) * math.log(x) + (b - 1) * math.log1p(-x))

    return Distribution(density, None, None, lambda rng, n: rng.beta(a, b, n))


def _student_t(df):
    df = positive(df, "Degrees of freedom")
    log_c = math.lgamma((df + 1) / 2) - math.lgamma(df / 2) - math.log(df * math.pi) / 2
    return Distribution(lambda x: math.exp(log_c - (df + 1) / 2 * math.log1p(x*x/df)),
                        None, None, lambda rng, n: rng.standard_t(df, n))


def _chi_square(df):
    df = positive(df, "Degrees of freedom")
    return _gamma(df / 2, 2)


def _f_dist(numerator, denominator):
    numerator = positive(numerator, "Numerator degrees of freedom")
    denominator = positive(denominator, "Denominator degrees of freedom")
    a, b = numerator / 2, denominator / 2
    ratio = numerator / denominator
    log_c = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(ratio)

    def density(x):
        if x < 0:
            return 0
        if x == 0:
            return None if a < 1 else float(a == 1)
        return math.exp(log_c + (a - 1) * math.log(x) - (a + b) * math.log1p(ratio * x))

    return Distribution(density, None, None, lambda rng, n: rng.f(numerator, denominator, n))


def _empirical(values):
    ordered = sorted(map(float, values))
    counts = Counter(ordered)
    size = len(ordered)
    return Distribution(
        lambda x: counts[x] / size,
        lambda x: (bisect_right(ordered, x) / size, (size - bisect_right(ordered, x)) / size),
        lambda p: ordered[max(0, math.ceil(p * size) - 1)],
        lambda rng, n: rng.choice(ordered, n), "empirical",
    )


_FAMILIES = {
    "bernoulli": (("p",), lambda p: _binomial(1, p), True),
    "binomial": (("trials", "p"), _binomial, True),
    "hypergeometric": (("population", "successes", "draws"), _hypergeometric, True),
    "geometric": (("p",), _geometric, True),
    "poisson": (("rate",), _poisson, False),
    "negative_binomial": (("successes", "p"), _negative_binomial, False),
    "normal": (("mean", "sd"), _normal, True),
    "lognormal": (("log_mean", "log_sd"), _lognormal, True),
    "uniform": (("low", "high"), _uniform, True),
    "exponential": (("scale",), _exponential, True),
    "weibull": (("shape", "scale"), _weibull, True),
    "cauchy": (("location", "scale"), _cauchy, True),
    "pareto": (("minimum", "shape"), _pareto, True),
    "gamma": (("shape", "scale"), _gamma, False),
    "beta": (("alpha", "beta"), _beta, False),
    "student_t": (("degrees_of_freedom",), _student_t, False),
    "chi_square": (("degrees_of_freedom",), _chi_square, False),
    "f": (("numerator_df", "denominator_df"), _f_dist, False),
    "empirical": (("observations...",), _empirical, True),
}


def catalog():
    return {name: {"parameter_order": list(labels),
                   "evaluate": ["pmf_or_pdf", "cdf", "survival", "quantile"] if full else ["pmf_or_pdf"],
                   "seeded_sampling": True, "fit_mle": name in _FIT}
            for name, (labels, _, full) in _FAMILIES.items()}


def _build(name, params):
    if not isinstance(name, str) or name not in _FAMILIES:
        raise ValueError("Unknown distribution. Use distribution_catalog for supported families.")
    labels, build, _ = _FAMILIES[name]
    if name == "empirical":
        return build(series(params, "Observations"))
    if not isinstance(params, list) or len(params) != len(labels):
        raise ValueError(f"{name} parameter order: {', '.join(labels)}.")
    return build(*params)


def evaluate(name, params, points=None, probabilities=None):
    law = _build(name, params)
    if points is None and probabilities is None:
        raise ValueError("Supply evaluation points or quantile probabilities.")
    result = {"distribution": name, "kind": law.kind, "tail_definition": "P(X > x)"}
    if points is not None:
        points = series(points, "Evaluation points")
        if len(points) > 128:
            raise ValueError("Evaluate at most 128 points per request.")
        result["points"] = []
        result["null_density"] = "Unbounded endpoint density if null."
        key = "pdf" if law.kind == "continuous" else "pmf"
        for x in points:
            x = bounded(x, "Point")
            row = {"x": x, key: law.density(x)}
            if law.tails is not None:
                row["cdf"], row["survival"] = law.tails(x)
            result["points"].append(row)
    if probabilities is not None:
        if law.quantile is None:
            raise ValueError("Quantiles are unavailable for this distribution.")
        qs = series(probabilities, "Probabilities")
        if len(qs) > 128:
            raise ValueError("Request at most 128 quantiles.")
        result["quantiles"] = [{"probability": p, "value": law.quantile(_prob(p, "Quantile", interior=True))} for p in qs]
    return result


def sample(name, params, size=100, seed=0):
    law = _build(name, params)
    size = integer(size, 1, 512, "Sample size")
    seed = integer(seed, 0, 2**32 - 1, "Seed")
    with np.errstate(over="raise", invalid="raise"):
        values = law.sample(np.random.default_rng(seed), size)
    if not np.all(np.isfinite(values)):
        raise ValueError("Non-finite draws; use less extreme parameters.")
    return {"distribution": name, "status": "synthetic", "seed": seed, "samples": values.tolist()}


def _fit_normal(x):
    return [float(x.mean()), float((x - x[0]).std())]


def _fit_lognormal(x):
    if min(x) <= 0:
        raise ValueError("Lognormal fit requires positive observations.")
    return _fit_normal(np.log(x))


def _fit_discrete(x, *, binary=False):
    if np.any(x < 0) or np.any(x != np.floor(x)) or (binary and np.any(x > 1)):
        raise ValueError("Expect nonnegative integer observations, binary for Bernoulli.")
    return [float(x.mean())]


_FIT = {
    "normal": _fit_normal,
    "lognormal": _fit_lognormal,
    "uniform": lambda x: [float(x.min()), float(x.max())],
    "exponential": lambda x: [float(x.mean())] if x.min() >= 0 else None,
    "bernoulli": lambda x: _fit_discrete(x, binary=True),
    "poisson": _fit_discrete,
}


def fit(name, observations):
    if not isinstance(name, str) or name not in _FIT:
        raise ValueError("Fitting is unavailable for this distribution.")
    x = np.asarray([bounded(v, "Observation") for v in series(observations, "Observations", 2)])
    params = _FIT[name](x)
    if params is None:
        raise ValueError("The observations are outside the distribution support.")
    _build(name, params)
    return {"distribution": name, "params": params, "observations": len(x),
            "estimator": "maximum_likelihood", "likelihood_assumptions": "IID observations; no goodness-of-fit conclusion."}
