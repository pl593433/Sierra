"""Extended probability theory, distributions, copulas, EVT, and measure tilting."""

from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np

from core.financial_analysis import beta_update, number, series
from core.financial_distributions import bounded, integer, positive

_NORMAL = NormalDist()


# ── Special functions (regularized incomplete gamma & beta) ───────────────────

def _gamma_p(a: float, x: float) -> float:
    """Lower regularized incomplete gamma P(a, x)."""
    if x <= 0:
        return 0.0
    if a <= 0:
        raise ValueError("Shape a must be positive.")
    lg_a = math.lgamma(a)
    if x < a + 1.0:
        ap = a
        summ = 1.0 / a
        delta = summ
        for _ in range(400):
            ap += 1.0
            delta *= x / ap
            summ += delta
            if abs(delta) <= abs(summ) * 1e-14:
                break
        return min(1.0, max(0.0, summ * math.exp(-x + a * math.log(x) - lg_a)))
    # Lentz continued fraction for upper Q(a, x), then return 1 - Q
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / max(abs(b), tiny) if b == 0 else 1.0 / b
    h = d
    for i in range(1, 400):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) <= 1e-14:
            break
    q = math.exp(-x + a * math.log(x) - lg_a) * h
    return min(1.0, max(0.0, 1.0 - q))


def _betacf(a: float, b: float, x: float) -> float:
    tiny = 1e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) <= 1e-14:
            break
    return h


def _beta_inc(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log1p(-x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return min(1.0, max(0.0, bt * _betacf(a, b, x) / a))
    return min(1.0, max(0.0, 1.0 - bt * _betacf(b, a, 1.0 - x) / b))


def _invert_monotone_cdf(cdf_fn, p: float, lo: float, hi: float) -> float:
    if not 0.0 < p < 1.0:
        raise ValueError("Quantile probability must lie strictly in (0, 1).")
    while cdf_fn(lo) > p and lo > -1e100:
        lo = lo * 2.0 - 1.0 if lo < 0 else -1.0
    while cdf_fn(hi) < p and hi < 1e100:
        hi = hi * 2.0 + 1.0 if hi > 0 else 1.0
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if cdf_fn(mid) < p:
            lo = mid
        else:
            hi = mid
        if hi - lo <= 1e-12 * max(1.0, abs(mid)):
            break
    return 0.5 * (lo + hi)


# ── Domain 05: Probability Bounds, Conjugate Bayes & MGF/CF ───────────────────

def probability_bounds(kind: str, **kwargs) -> dict:
    """Classical probability inequalities: Markov, Chebyshev, Hoeffding, Chernoff, Jensen."""
    if kind == "markov":
        mean = positive(kwargs.get("mean"), "Positive mean E[X]")
        threshold = positive(kwargs.get("threshold"), "Threshold a")
        bound = min(1.0, mean / threshold)
        return {"bound_name": "markov", "upper_bound": bound,
                "statement": f"P(X >= {threshold}) <= {bound:.6g}",
                "assumptions": "Non-negative random variable with finite expectation."}
    if kind == "chebyshev":
        sd = positive(kwargs.get("sd"), "Standard deviation")
        deviation = positive(kwargs.get("deviation"), "Deviation eps")
        k = deviation / sd
        bound = min(1.0, 1.0 / (k * k))
        return {"bound_name": "chebyshev", "k_sigmas": k, "upper_bound": bound,
                "statement": f"P(|X - mu| >= {deviation}) <= {bound:.6g}"}
    if kind == "hoeffding":
        n = integer(kwargs.get("n"), 1, 10_000_000, "Sample size n")
        low = bounded(kwargs.get("low"), "Lower bound a")
        high = bounded(kwargs.get("high"), "Upper bound b")
        if low >= high:
            raise ValueError("Require low < high.")
        eps = positive(kwargs.get("deviation"), "Deviation eps")
        one_sided = math.exp(-2.0 * n * eps * eps / ((high - low) ** 2))
        return {"bound_name": "hoeffding", "one_sided_bound": min(1.0, one_sided),
                "two_sided_bound": min(1.0, 2.0 * one_sided)}
    if kind == "chernoff_bernoulli":
        mean_sum = positive(kwargs.get("expected_sum"), "Expected sum mu")
        delta = positive(kwargs.get("delta"), "Relative deviation delta > 0")
        upper = math.exp(mean_sum * (delta - (1.0 + delta) * math.log1p(delta)))
        out = {"bound_name": "chernoff_multiplicative", "upper_tail_bound": min(1.0, upper)}
        if delta < 1.0:
            lower = math.exp(mean_sum * (-delta - (1.0 - delta) * math.log1p(-delta)))
            out["lower_tail_bound"] = min(1.0, lower)
        return out
    if kind == "jensen_gap":
        vals = np.asarray(series(kwargs.get("values"), "Values", 2), dtype=float)
        fn = str(kwargs.get("convex_fn", "square"))
        if fn == "square":
            e_fx = float(np.mean(vals * vals))
            f_ex = float(np.mean(vals) ** 2)
        elif fn == "exp":
            if np.max(vals) > 500:
                raise ValueError("Values exceed exp bound.")
            e_fx = float(np.mean(np.exp(vals)))
            f_ex = float(math.exp(float(np.mean(vals))))
        elif fn == "neg_log":
            if np.min(vals) <= 0:
                raise ValueError("Values must be positive for -log(x).")
            e_fx = float(np.mean(-np.log(vals)))
            f_ex = float(-math.log(float(np.mean(vals))))
        else:
            raise ValueError("convex_fn must be 'square', 'exp', or 'neg_log'.")
        return {"bound_name": "jensen_inequality", "E_f_X": e_fx, "f_E_X": f_ex, "jensen_gap": e_fx - f_ex}
    raise ValueError("Bound kind must be markov, chebyshev, hoeffding, chernoff_bernoulli, or jensen_gap.")


def bayesian_conjugate(family: str, **kwargs) -> dict:
    """Exact conjugate Bayesian updating."""
    if family == "beta_bernoulli":
        return beta_update(
            kwargs.get("successes"), kwargs.get("failures"),
            kwargs.get("alpha", 1.0), kwargs.get("beta", 1.0),
        )
    if family == "normal_normal":
        obs = np.asarray(series(kwargs.get("observations"), "Observations", 1), dtype=float)
        sigma = positive(kwargs.get("known_sd"), "Known observation SD")
        mu0 = bounded(kwargs.get("prior_mean"), "Prior mean")
        s0 = positive(kwargs.get("prior_sd"), "Prior SD")
        prec0 = 1.0 / (s0 * s0)
        prec_data = len(obs) / (sigma * sigma)
        post_var = 1.0 / (prec0 + prec_data)
        post_mean = post_var * (prec0 * mu0 + prec_data * float(obs.mean()))
        return {
            "family": family,
            "posterior_mean": post_mean,
            "posterior_sd": math.sqrt(post_var),
            "observations": len(obs),
        }
    if family == "gamma_poisson":
        obs = np.asarray(series(kwargs.get("observations"), "Poisson counts", 1), dtype=float)
        if np.any(obs < 0) or np.any(obs != np.floor(obs)):
            raise ValueError("Poisson observations must be non-negative integers.")
        alpha0 = positive(kwargs.get("prior_shape"), "Prior shape alpha")
        beta0 = positive(kwargs.get("prior_rate"), "Prior rate beta")
        post_alpha = alpha0 + float(obs.sum())
        post_beta = beta0 + len(obs)
        return {
            "family": family,
            "posterior_shape": post_alpha,
            "posterior_rate": post_beta,
            "posterior_mean": post_alpha / post_beta,
        }
    if family == "dirichlet_multinomial":
        alphas = np.asarray(series(kwargs.get("prior_alphas"), "Prior alphas", 2), dtype=float)
        counts = np.asarray(series(kwargs.get("counts"), "Observed counts", 2), dtype=float)
        if len(alphas) != len(counts) or np.any(alphas <= 0) or np.any(counts < 0) or np.any(counts != np.floor(counts)):
            raise ValueError("Alphas (>0) and integer counts (>=0) must match in length.")
        post = alphas + counts
        total = float(post.sum())
        return {
            "family": family,
            "posterior_alphas": post.tolist(),
            "posterior_mean_probs": (post / total).tolist(),
        }
    raise ValueError("Conjugate family must be beta_bernoulli, normal_normal, gamma_poisson, or dirichlet_multinomial.")


def empirical_mgf_cf(values: list[float], t_values: list[float]) -> dict:
    """Empirical MGF, CGF, and characteristic function E[exp(i t X)]."""
    x = np.asarray(series(values, "Observations", 1), dtype=float)
    ts = series(t_values, "t values", 1)
    rows = []
    for t in ts:
        cf = np.mean(np.exp(1j * t * x))
        tx = t * x
        mgf = float(np.mean(np.exp(tx))) if np.max(tx) < 500 else None
        cgf = math.log(mgf) if mgf is not None and mgf > 0 else None
        rows.append({
            "t": t,
            "cf_real": float(cf.real),
            "cf_imag": float(cf.imag),
            "mgf": mgf,
            "cgf": cgf,
        })
    return {"observations": len(x), "evaluations": rows}


# ── Domain 06: Extended Distributions, Full CDF/Quantiles & GoF ─────────────────

def _dist_spec(name: str, params: list[float]):
    """Build (pdf/pmf, cdf, quantile, moments, sampler, kind) for extended families."""
    p = [number(v, "Parameter") for v in params]
    if name == "gamma":
        if len(p) != 2 or p[0] <= 0 or p[1] <= 0:
            raise ValueError("gamma requires [shape > 0, scale > 0].")
        k, theta = p
        norm = math.lgamma(k) + k * math.log(theta)
        pdf = lambda x: math.exp((k - 1) * math.log(x) - x / theta - norm) if x > 0 else 0.0
        cdf = lambda x: _gamma_p(k, x / theta) if x > 0 else 0.0
        q = lambda u: _invert_monotone_cdf(cdf, u, 1e-12, max(1.0, k * theta * 5))
        mom = {"mean": k * theta, "variance": k * theta * theta, "skewness": 2.0 / math.sqrt(k), "excess_kurtosis": 6.0 / k}
        return pdf, cdf, q, mom, lambda rng, n: rng.gamma(k, theta, n), "continuous"

    if name == "chi_square":
        if len(p) != 1 or p[0] <= 0:
            raise ValueError("chi_square requires [degrees_of_freedom > 0].")
        return _dist_spec("gamma", [p[0] / 2.0, 2.0])

    if name == "beta":
        if len(p) != 2 or p[0] <= 0 or p[1] <= 0:
            raise ValueError("beta requires [alpha > 0, beta > 0].")
        a, b = p
        lbeta = math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)
        pdf = lambda x: math.exp((a - 1) * math.log(x) + (b - 1) * math.log1p(-x) - lbeta) if 0 < x < 1 else 0.0
        cdf = lambda x: _beta_inc(a, b, x)
        q = lambda u: _invert_monotone_cdf(cdf, u, 1e-12, 1.0 - 1e-12)
        ab = a + b
        mom = {"mean": a / ab, "variance": (a * b) / (ab * ab * (ab + 1.0))}
        return pdf, cdf, q, mom, lambda rng, n: rng.beta(a, b, n), "continuous"

    if name == "student_t":
        if len(p) != 1 or p[0] <= 0:
            raise ValueError("student_t requires [df > 0].")
        df = p[0]
        lc = math.lgamma((df + 1.0) / 2.0) - math.lgamma(df / 2.0) - 0.5 * math.log(df * math.pi)
        pdf = lambda x: math.exp(lc - 0.5 * (df + 1.0) * math.log1p((x * x) / df))

        def cdf(x: float) -> float:
            if x == 0.0:
                return 0.5
            ib = _beta_inc(0.5 * df, 0.5, df / (df + x * x))
            return 1.0 - 0.5 * ib if x > 0 else 0.5 * ib

        q = lambda u: _invert_monotone_cdf(cdf, u, -10.0, 10.0)
        mom = {
            "mean": 0.0 if df > 1 else None,
            "variance": df / (df - 2.0) if df > 2 else None,
            "excess_kurtosis": 6.0 / (df - 4.0) if df > 4 else None,
        }
        return pdf, cdf, q, mom, lambda rng, n: rng.standard_t(df, n), "continuous"

    if name == "f":
        if len(p) != 2 or p[0] <= 0 or p[1] <= 0:
            raise ValueError("f requires [d1 > 0, d2 > 0].")
        d1, d2 = p
        a, b = d1 / 2.0, d2 / 2.0
        ratio = d1 / d2
        lc = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(ratio)
        pdf = lambda x: math.exp(lc + (a - 1.0) * math.log(x) - (a + b) * math.log1p(ratio * x)) if x > 0 else 0.0
        cdf = lambda x: _beta_inc(a, b, (d1 * x) / (d1 * x + d2)) if x > 0 else 0.0
        q = lambda u: _invert_monotone_cdf(cdf, u, 1e-12, 50.0)
        mom = {"mean": d2 / (d2 - 2.0) if d2 > 2 else None}
        return pdf, cdf, q, mom, lambda rng, n: rng.f(d1, d2, n), "continuous"

    if name == "poisson":
        if len(p) != 1 or p[0] <= 0:
            raise ValueError("poisson requires [rate > 0].")
        lam = p[0]
        pmf = lambda x: math.exp(x * math.log(lam) - lam - math.lgamma(x + 1)) if x >= 0 and float(x).is_integer() else 0.0
        cdf = lambda x: 1.0 - _gamma_p(math.floor(x) + 1.0, lam) if x >= 0 else 0.0

        def q(u: float) -> int:
            k = 0
            while cdf(k) < u and k < 100_000:
                k += 1
            return k

        return pmf, cdf, q, {"mean": lam, "variance": lam}, lambda rng, n: rng.poisson(lam, n), "discrete"

    if name == "logistic":
        if len(p) != 2 or p[1] <= 0:
            raise ValueError("logistic requires [loc, scale > 0].")
        mu, s = p
        pdf = lambda x: math.exp(-abs(x - mu) / s) / (s * ((1.0 + math.exp(-abs(x - mu) / s)) ** 2))
        cdf = lambda x: 1.0 / (1.0 + math.exp(-(x - mu) / s)) if (x - mu) / s > -700 else 0.0
        q = lambda u: mu + s * math.log(u / (1.0 - u))
        mom = {"mean": mu, "variance": (math.pi * s) ** 2 / 3.0, "skewness": 0.0, "excess_kurtosis": 1.2}
        return pdf, cdf, q, mom, lambda rng, n: rng.logistic(mu, s, n), "continuous"

    if name == "laplace":
        if len(p) != 2 or p[1] <= 0:
            raise ValueError("laplace requires [loc, scale > 0].")
        mu, b = p
        pdf = lambda x: math.exp(-abs(x - mu) / b) / (2.0 * b)
        cdf = lambda x: 0.5 * math.exp((x - mu) / b) if x < mu else 1.0 - 0.5 * math.exp(-(x - mu) / b)
        q = lambda u: mu + b * math.log(2.0 * u) if u < 0.5 else mu - b * math.log(2.0 * (1.0 - u))
        mom = {"mean": mu, "variance": 2.0 * b * b, "skewness": 0.0, "excess_kurtosis": 3.0}
        return pdf, cdf, q, mom, lambda rng, n: rng.laplace(mu, b, n), "continuous"

    if name == "rayleigh":
        if len(p) != 1 or p[0] <= 0:
            raise ValueError("rayleigh requires [scale > 0].")
        s = p[0]
        pdf = lambda x: (x / (s * s)) * math.exp(-(x * x) / (2.0 * s * s)) if x >= 0 else 0.0
        cdf = lambda x: -math.expm1(-(x * x) / (2.0 * s * s)) if x >= 0 else 0.0
        q = lambda u: s * math.sqrt(-2.0 * math.log1p(-u))
        mom = {"mean": s * math.sqrt(math.pi / 2.0), "variance": ((4.0 - math.pi) / 2.0) * s * s}
        return pdf, cdf, q, mom, lambda rng, n: rng.rayleigh(s, n), "continuous"

    if name == "gumbel":
        if len(p) != 2 or p[1] <= 0:
            raise ValueError("gumbel requires [loc, scale > 0].")
        mu, beta = p
        pdf = lambda x: (1.0 / beta) * math.exp(-((x - mu) / beta + math.exp(-(x - mu) / beta)))
        cdf = lambda x: math.exp(-math.exp(-(x - mu) / beta))
        q = lambda u: mu - beta * math.log(-math.log(u))
        mom = {"mean": mu + 0.5772156649015329 * beta, "variance": (math.pi * beta) ** 2 / 6.0}
        return pdf, cdf, q, mom, lambda rng, n: rng.gumbel(mu, beta, n), "continuous"

    if name == "frechet":
        if len(p) != 3 or p[0] <= 0 or p[1] <= 0:
            raise ValueError("frechet requires [shape > 0, scale > 0, loc].")
        alpha, s, m = p
        def pdf(x: float) -> float:
            if x <= m:
                return 0.0
            z = (x - m) / s
            return (alpha / s) * (z ** (-1.0 - alpha)) * math.exp(-(z ** (-alpha)))
        cdf = lambda x: math.exp(-(((x - m) / s) ** (-alpha))) if x > m else 0.0
        q = lambda u: m + s * ((-math.log(u)) ** (-1.0 / alpha))
        mom = {"mean": m + s * math.gamma(1.0 - 1.0 / alpha) if alpha > 1 else None}
        return pdf, cdf, q, mom, lambda rng, n: np.array([q(float(u)) for u in rng.uniform(1e-12, 1 - 1e-12, n)]), "continuous"

    if name == "gev":
        if len(p) != 3 or p[1] <= 0:
            raise ValueError("gev requires [loc, scale > 0, shape xi].")
        mu, sigma, xi = p
        def cdf(x: float) -> float:
            z = (x - mu) / sigma
            if abs(xi) < 1e-10:
                return math.exp(-math.exp(-z))
            t = 1.0 + xi * z
            if t <= 0:
                return 0.0 if xi > 0 else 1.0
            return math.exp(-(t ** (-1.0 / xi)))
        def pdf(x: float) -> float:
            z = (x - mu) / sigma
            if abs(xi) < 1e-10:
                return (1.0 / sigma) * math.exp(-z - math.exp(-z))
            t = 1.0 + xi * z
            if t <= 0:
                return 0.0
            return (1.0 / sigma) * (t ** (-1.0 / xi - 1.0)) * math.exp(-(t ** (-1.0 / xi)))
        def q(u: float) -> float:
            if abs(xi) < 1e-10:
                return mu - sigma * math.log(-math.log(u))
            return mu + (sigma / xi) * ((-math.log(u)) ** (-xi) - 1.0)
        return pdf, cdf, q, {"mean": None}, lambda rng, n: np.array([q(float(u)) for u in rng.uniform(1e-9, 1 - 1e-9, n)]), "continuous"

    if name == "gpd":
        if len(p) != 3 or p[1] <= 0:
            raise ValueError("gpd requires [loc, scale > 0, shape xi].")
        mu, sigma, xi = p
        def cdf(x: float) -> float:
            if x < mu:
                return 0.0
            z = (x - mu) / sigma
            if abs(xi) < 1e-10:
                return -math.expm1(-z)
            t = 1.0 + xi * z
            if t <= 0:
                return 1.0
            return 1.0 - (t ** (-1.0 / xi))
        def pdf(x: float) -> float:
            if x < mu:
                return 0.0
            z = (x - mu) / sigma
            if abs(xi) < 1e-10:
                return math.exp(-z) / sigma
            t = 1.0 + xi * z
            if t <= 0:
                return 0.0
            return (1.0 / sigma) * (t ** (-1.0 / xi - 1.0))
        def q(u: float) -> float:
            if abs(xi) < 1e-10:
                return mu - sigma * math.log1p(-u)
            return mu + (sigma / xi) * (((1.0 - u) ** (-xi)) - 1.0)
        mom = {"mean": mu + sigma / (1.0 - xi) if xi < 1.0 else None}
        return pdf, cdf, q, mom, lambda rng, n: np.array([q(float(u)) for u in rng.uniform(1e-9, 1 - 1e-9, n)]), "continuous"

    if name == "inverse_gaussian":
        if len(p) != 2 or p[0] <= 0 or p[1] <= 0:
            raise ValueError("inverse_gaussian requires [mean > 0, shape > 0].")
        mu, lam = p
        def pdf(x: float) -> float:
            if x <= 0:
                return 0.0
            return math.sqrt(lam / (2.0 * math.pi * (x ** 3))) * math.exp(-lam * ((x - mu) ** 2) / (2.0 * mu * mu * x))
        def cdf(x: float) -> float:
            if x <= 0:
                return 0.0
            s = math.sqrt(lam / x)
            return _NORMAL.cdf(s * (x / mu - 1.0)) + math.exp(2.0 * lam / mu) * _NORMAL.cdf(-s * (x / mu + 1.0))
        q = lambda u: _invert_monotone_cdf(cdf, u, 1e-9, mu * 10.0)
        mom = {"mean": mu, "variance": (mu ** 3) / lam}
        return pdf, cdf, q, mom, lambda rng, n: rng.wald(mu, lam, n), "continuous"

    if name == "inverse_gamma":
        if len(p) != 2 or p[0] <= 0 or p[1] <= 0:
            raise ValueError("inverse_gamma requires [shape > 0, scale > 0].")
        a, b = p
        lc = a * math.log(b) - math.lgamma(a)
        pdf = lambda x: math.exp(lc - (a + 1.0) * math.log(x) - b / x) if x > 0 else 0.0
        cdf = lambda x: 1.0 - _gamma_p(a, b / x) if x > 0 else 0.0
        q = lambda u: _invert_monotone_cdf(cdf, u, 1e-9, max(1.0, b * 10.0))
        mom = {"mean": b / (a - 1.0) if a > 1 else None, "variance": (b * b) / (((a - 1.0) ** 2) * (a - 2.0)) if a > 2 else None}
        return pdf, cdf, q, mom, lambda rng, n: 1.0 / rng.gamma(a, 1.0 / b, n), "continuous"

    if name == "skew_normal":
        if len(p) != 3 or p[1] <= 0:
            raise ValueError("skew_normal requires [loc, scale > 0, alpha].")
        xi, omega, alpha = p
        delta = alpha / math.sqrt(1.0 + alpha * alpha)
        pdf = lambda x: (2.0 / omega) * _NORMAL.pdf((x - xi) / omega) * _NORMAL.cdf(alpha * (x - xi) / omega)

        def _owens_t(h: float, a_val: float) -> float:
            # Gauss-Legendre 20-point quadrature for Owen's T(h, a)
            nodes, weights = np.polynomial.legendre.leggauss(20)
            t_grid = 0.5 * a_val * (nodes + 1.0)
            w_grid = 0.5 * a_val * weights
            integrand = np.exp(-0.5 * h * h * (1.0 + t_grid * t_grid)) / (1.0 + t_grid * t_grid)
            return float(np.sum(w_grid * integrand)) / (2.0 * math.pi)

        cdf = lambda x: _NORMAL.cdf((x - xi) / omega) - 2.0 * _owens_t((x - xi) / omega, alpha)
        q = lambda u: _invert_monotone_cdf(cdf, u, xi - 10 * omega, xi + 10 * omega)
        mom = {"mean": xi + omega * delta * math.sqrt(2.0 / math.pi),
               "variance": omega * omega * (1.0 - 2.0 * delta * delta / math.pi)}
        def sample_sn(rng, n):
            z0 = rng.standard_normal(n)
            z1 = rng.standard_normal(n)
            return xi + omega * (delta * np.abs(z0) + math.sqrt(1.0 - delta * delta) * z1)
        return pdf, cdf, q, mom, sample_sn, "continuous"

    if name == "truncated_normal":
        if len(p) != 4 or p[1] <= 0 or p[2] >= p[3]:
            raise ValueError("truncated_normal requires [mean, sd > 0, low, high] with low < high.")
        mu, sd, lo, hi = p
        a_std, b_std = (lo - mu) / sd, (hi - mu) / sd
        fa, fb = _NORMAL.cdf(a_std), _NORMAL.cdf(b_std)
        z_mass = fb - fa
        if z_mass <= 1e-15:
            raise ValueError("Truncation interval has negligible probability mass.")
        pdf = lambda x: (_NORMAL.pdf((x - mu) / sd) / sd) / z_mass if lo <= x <= hi else 0.0
        cdf = lambda x: 0.0 if x <= lo else 1.0 if x >= hi else (_NORMAL.cdf((x - mu) / sd) - fa) / z_mass
        q = lambda u: mu + sd * _NORMAL.inv_cdf(fa + u * z_mass)
        return pdf, cdf, q, {"mean": None}, lambda rng, n: np.array([q(float(u)) for u in rng.uniform(1e-12, 1 - 1e-12, n)]), "continuous"

    if name == "discrete_uniform":
        if len(p) != 2 or not p[0].is_integer() or not p[1].is_integer() or p[0] > p[1]:
            raise ValueError("discrete_uniform requires integer [low, high] with low <= high.")
        lo, hi = int(p[0]), int(p[1])
        m = hi - lo + 1
        pmf = lambda x: 1.0 / m if lo <= x <= hi and float(x).is_integer() else 0.0
        cdf = lambda x: 0.0 if x < lo else 1.0 if x >= hi else (math.floor(x) - lo + 1) / m
        q = lambda u: lo + min(m - 1, math.floor(u * m))
        return pmf, cdf, q, {"mean": 0.5 * (lo + hi), "variance": (m * m - 1.0) / 12.0}, lambda rng, n: rng.integers(lo, hi + 1, size=n), "discrete"

    if name == "beta_binomial":
        if len(p) != 3 or not p[0].is_integer() or p[0] < 1 or p[1] <= 0 or p[2] <= 0:
            raise ValueError("beta_binomial requires [n >= 1, alpha > 0, beta > 0].")
        nn, a, b = int(p[0]), p[1], p[2]
        def pmf(k: float) -> float:
            if not (0 <= k <= nn and float(k).is_integer()):
                return 0.0
            kk = int(k)
            lc = math.lgamma(nn + 1) - math.lgamma(kk + 1) - math.lgamma(nn - kk + 1)
            lnum = math.lgamma(kk + a) + math.lgamma(nn - kk + b) - math.lgamma(nn + a + b)
            lden = math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)
            return math.exp(lc + lnum - lden)
        masses = [pmf(k) for k in range(nn + 1)]
        cdf = lambda x: 0.0 if x < 0 else 1.0 if x >= nn else sum(masses[: math.floor(x) + 1])
        def q(u: float) -> int:
            acc = 0.0
            for k, mval in enumerate(masses):
                acc += mval
                if acc >= u:
                    return k
            return nn
        mom = {"mean": nn * a / (a + b),
               "variance": nn * a * b * (a + b + nn) / (((a + b) ** 2) * (a + b + 1.0))}
        return pmf, cdf, q, mom, lambda rng, n: rng.binomial(nn, rng.beta(a, b, n)), "discrete"

    if name == "negative_binomial":
        if len(p) != 2 or not p[0].is_integer() or p[0] < 1 or not 0.0 < p[1] < 1.0:
            raise ValueError("negative_binomial requires [r >= 1, 0 < p < 1].")
        r_succ, prob = int(p[0]), p[1]
        def pmf(k: float) -> float:
            if k < 0 or not float(k).is_integer():
                return 0.0
            kk = int(k)
            lc = math.lgamma(kk + r_succ) - math.lgamma(r_succ) - math.lgamma(kk + 1)
            return math.exp(lc + r_succ * math.log(prob) + kk * math.log1p(-prob))
        cdf = lambda x: _beta_inc(r_succ, math.floor(x) + 1.0, prob) if x >= 0 else 0.0
        def q(u: float) -> int:
            k = 0
            while cdf(k) < u and k < 50_000:
                k += 1
            return k
        mom = {"mean": r_succ * (1.0 - prob) / prob, "variance": r_succ * (1.0 - prob) / (prob * prob)}
        return pmf, cdf, q, mom, lambda rng, n: rng.negative_binomial(r_succ, prob, n), "discrete"

    if name == "skew_t":
        if len(p) != 4 or p[1] <= 0 or p[3] <= 0:
            raise ValueError("skew_t requires [loc, scale > 0, alpha, df > 0].")
        xi, omega, alpha, nu = p
        lc = math.lgamma((nu + 1.0) / 2.0) - math.lgamma(nu / 2.0) - 0.5 * math.log(nu * math.pi)
        def t_pdf_std(z: float) -> float:
            return math.exp(lc - 0.5 * (nu + 1.0) * math.log1p((z * z) / nu))
        _, t_cdf_nu1, _, _, _, _ = _dist_spec("student_t", [nu + 1.0])
        def pdf(x: float) -> float:
            z = (x - xi) / omega
            arg = alpha * z * math.sqrt((nu + 1.0) / (nu + z * z))
            return (2.0 / omega) * t_pdf_std(z) * t_cdf_nu1(arg)
        nodes, weights = np.polynomial.legendre.leggauss(24)
        def cdf(x: float) -> float:
            lo = min(x - 1e-6, xi - 12.0 * omega)
            if x <= lo:
                return 0.0
            mid, half = 0.5 * (lo + x), 0.5 * (x - lo)
            val = sum(float(w) * pdf(float(mid + half * nd)) for nd, w in zip(nodes, weights))
            return min(1.0, max(0.0, half * val))
        q = lambda u: _invert_monotone_cdf(cdf, u, xi - 8.0 * omega, xi + 8.0 * omega)
        delta = alpha / math.sqrt(1.0 + alpha * alpha)
        def sample_st(rng, n):
            z0 = rng.standard_normal(n)
            z1 = rng.standard_normal(n)
            sn = delta * np.abs(z0) + math.sqrt(1.0 - delta * delta) * z1
            chi = np.sqrt(rng.chisquare(nu, size=n) / nu)
            return xi + omega * sn / chi
        return pdf, cdf, q, {"mean": None}, sample_st, "continuous"

    if name == "levy_alpha_stable":
        if len(p) != 4 or not 0.2 <= p[0] <= 2.0 or not -1.0 <= p[1] <= 1.0 or p[2] <= 0:
            raise ValueError("levy_alpha_stable requires [0.2 <= alpha <= 2, -1 <= beta <= 1, scale > 0, loc].")
        alpha, beta, c_scale, mu = p
        # Characteristic function FFT density grid on [-L, L]
        def _cf(t: float) -> complex:
            if abs(t) < 1e-12:
                return 1.0 + 0j
            if abs(alpha - 1.0) < 1e-6:
                phi = - (2.0 / math.pi) * math.log(abs(t))
            else:
                phi = math.tan(0.5 * math.pi * alpha)
            sign_t = 1.0 if t >= 0 else -1.0
            return complex(math.exp(-((c_scale * abs(t)) ** alpha))) * np.exp(
                1j * (mu * t + beta * ((c_scale * abs(t)) ** alpha) * sign_t * phi)
            )
        nodes, weights = np.polynomial.legendre.leggauss(32)
        def pdf(x: float) -> float:
            # Fourier inversion on [0, 30 / c_scale]
            upper = 30.0 / max(c_scale, 0.1)
            half = 0.5 * upper
            acc = 0.0
            for nd, w in zip(nodes, weights):
                t = half * (float(nd) + 1.0)
                acc += float(w) * (np.exp(-1j * t * x) * _cf(t)).real
            return max(0.0, half * acc / math.pi)
        def cdf(x: float) -> float:
            # Gil-Pelaez inversion
            upper = 30.0 / max(c_scale, 0.1)
            half = 0.5 * upper
            acc = 0.0
            for nd, w in zip(nodes, weights):
                t = half * (float(nd) + 1.0)
                if t < 1e-9:
                    continue
                acc += float(w) * (np.exp(-1j * t * x) * _cf(t) / (1j * t)).real
            return min(1.0, max(0.0, 0.5 - half * acc / math.pi))
        q = lambda u: _invert_monotone_cdf(cdf, u, mu - 10.0 * c_scale, mu + 10.0 * c_scale)
        def sample_stable(rng, n):
            u = rng.uniform(-0.5 * math.pi + 1e-6, 0.5 * math.pi - 1e-6, size=n)
            w = rng.exponential(1.0, size=n)
            if abs(alpha - 1.0) < 1e-6:
                half_pi = 0.5 * math.pi
                b_u = half_pi + beta * u
                raw = (2.0 / math.pi) * (b_u * np.tan(u) - beta * np.log((half_pi * w * np.cos(u)) / np.maximum(b_u, 1e-12)))
                return mu + c_scale * raw + (2.0 / math.pi) * beta * c_scale * math.log(c_scale)
            zeta = -beta * math.tan(0.5 * math.pi * alpha)
            xi_s = math.atan(-zeta) / alpha
            s_a_b = (1.0 + zeta * zeta) ** (1.0 / (2.0 * alpha))
            num = np.sin(alpha * (u + xi_s))
            den = np.cos(u) ** (1.0 / alpha)
            term = (np.cos(u - alpha * (u + xi_s)) / w) ** ((1.0 - alpha) / alpha)
            return mu + c_scale * s_a_b * (num / den) * term
        return pdf, cdf, q, {"mean": mu if alpha > 1.0 else None}, sample_stable, "continuous"

    raise ValueError(f"Unsupported extended distribution '{name}'.")


def extended_distribution(
    name: str,
    params: list[float],
    points: list[float] | None = None,
    probabilities: list[float] | None = None,
    sample_size: int | None = None,
    seed: int = 0,
) -> dict:
    """Evaluate PDF/PMF, CDF, SF, quantiles, moments, or seeded samples for extended families."""
    pdf, cdf, q, moments, sampler, kind = _dist_spec(name, params)
    out: dict = {"distribution": name, "kind": kind, "moments": moments}
    if points is not None:
        pts = series(points, "Evaluation points", 1)
        key = "pdf" if kind == "continuous" else "pmf"
        out["points"] = [
            {"x": x, key: pdf(x), "cdf": cdf(x), "survival": max(0.0, 1.0 - cdf(x))}
            for x in pts
        ]
    if probabilities is not None:
        qs = series(probabilities, "Quantile probabilities", 1)
        out["quantiles"] = [{"probability": u, "value": q(u)} for u in qs]
    if sample_size is not None:
        n = integer(sample_size, 1, 2000, "Sample size")
        seed = integer(seed, 0, 2**32 - 1, "Seed")
        out["samples"] = sampler(np.random.default_rng(seed), n).tolist()
        out["seed"] = seed
    return out


def mixture_normal_evaluate(weights: list[float], means: list[float], sds: list[float],
                            points: list[float], sample_size: int | None = None, seed: int = 0) -> dict:
    """Evaluate and sample a finite Gaussian mixture distribution."""
    w = np.asarray(series(weights, "Weights", 1), dtype=float)
    m = np.asarray(series(means, "Means", 1), dtype=float)
    s = np.asarray(series(sds, "SDs", 1), dtype=float)
    if not (len(w) == len(m) == len(s)) or np.any(w < 0) or np.any(s <= 0):
        raise ValueError("Matched weights (>=0), means, and sds (>0) required.")
    if not math.isclose(float(w.sum()), 1.0, abs_tol=1e-8):
        raise ValueError("Mixture weights must sum to 1.")
    pts = series(points, "Points", 1)
    rows = []
    for x in pts:
        pdf_val = sum(float(wi) * _NORMAL.pdf((x - float(mi)) / float(si)) / float(si) for wi, mi, si in zip(w, m, s))
        cdf_val = sum(float(wi) * _NORMAL.cdf((x - float(mi)) / float(si)) for wi, mi, si in zip(w, m, s))
        rows.append({"x": x, "pdf": pdf_val, "cdf": cdf_val, "survival": max(0.0, 1.0 - cdf_val)})
    out: dict = {"distribution": "mixture_normal", "points": rows}
    if sample_size is not None:
        n = integer(sample_size, 1, 2000, "Sample size")
        rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
        comps = rng.choice(len(w), size=n, p=w)
        out["samples"] = (m[comps] + s[comps] * rng.standard_normal(n)).tolist()
    return out


def multivariate_normal_or_t(
    family: str,
    mean: list[float],
    covariance: list[list[float]],
    points: list[list[float]] | None = None,
    df: float | None = None,
    sample_size: int | None = None,
    seed: int = 0,
) -> dict:
    """Evaluate log-PDF/PDF and sample Multivariate Normal or Multivariate Student-t."""
    mu = np.asarray(series(mean, "Mean vector", 1), dtype=float)
    d = len(mu)
    if not isinstance(covariance, list) or len(covariance) != d or any(len(r) != d for r in covariance):
        raise ValueError("Covariance must be d x d matching mean length.")
    cov = np.asarray([[number(v, "Covariance") for v in row] for row in covariance], dtype=float)
    cov = 0.5 * (cov + cov.T)
    chol = np.linalg.cholesky(cov)
    log_det = 2.0 * float(np.sum(np.log(np.diag(chol))))
    if family == "multivariate_t":
        nu = positive(df, "Degrees of freedom")

    out: dict = {"distribution": family, "dimension": d}
    if points is not None:
        pts_eval = []
        for row in points:
            x = np.asarray(series(row, "Point", d), dtype=float)
            if len(x) != d:
                raise ValueError("Point dimension mismatch.")
            diff = x - mu
            y = np.linalg.solve(chol, diff)
            maha = float(y @ y)
            if family == "multivariate_normal":
                log_pdf = -0.5 * (d * math.log(2.0 * math.pi) + log_det + maha)
            elif family == "multivariate_t":
                log_pdf = (
                    math.lgamma(0.5 * (nu + d)) - math.lgamma(0.5 * nu)
                    - 0.5 * d * math.log(nu * math.pi) - 0.5 * log_det
                    - 0.5 * (nu + d) * math.log1p(maha / nu)
                )
            else:
                raise ValueError("Choose multivariate_normal or multivariate_t.")
            pts_eval.append({"mahalanobis_sq": maha, "log_pdf": log_pdf, "pdf": math.exp(log_pdf)})
        out["points"] = pts_eval
    if sample_size is not None:
        n = integer(sample_size, 1, 2000, "Sample size")
        rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
        z = rng.standard_normal((n, d)) @ chol.T
        if family == "multivariate_normal":
            out["samples"] = (mu + z).tolist()
        else:
            chi2 = rng.chisquare(nu, size=n) / nu
            out["samples"] = (mu + z / np.sqrt(chi2)[:, None]).tolist()
    return out


def kolmogorov_smirnov_test(observations: list[float], dist_name: str, params: list[float]) -> dict:
    """One-sample Kolmogorov-Smirnov goodness-of-fit test against a continuous distribution."""
    x = np.sort(np.asarray(series(observations, "Observations", 5), dtype=float))
    _, cdf, _, _, _, kind = _dist_spec(dist_name, params)
    if kind != "continuous":
        raise ValueError("KS test requires a continuous distribution.")
    n = len(x)
    cdfs = np.array([cdf(float(v)) for v in x], dtype=float)
    d_plus = float(np.max(np.arange(1, n + 1) / n - cdfs))
    d_minus = float(np.max(cdfs - np.arange(0, n) / n))
    d_stat = max(d_plus, d_minus)
    # Asymptotic Kolmogorov series
    en = math.sqrt(n)
    lam = (en + 0.12 + 0.11 / en) * d_stat
    p_val = min(1.0, max(0.0, 2.0 * sum(((-1) ** (k - 1)) * math.exp(-2.0 * k * k * lam * lam) for k in range(1, 50))))
    return {"ks_statistic": d_stat, "asymptotic_p_value": p_val, "observations": n, "distribution": dist_name}


# ── Domain 07: Copulas, Extreme Value Theory & Measure Tilting ────────────────

def copula_evaluate(
    family: str,
    u_values: list[float],
    v_values: list[float],
    theta: float | None = None,
    df: float | None = None,
    sample_size: int | None = None,
    seed: int = 0,
) -> dict:
    """Evaluate bivariate copula CDF, density, tail dependence, and optional samples."""
    us = series(u_values, "u", 1)
    vs = series(v_values, "v", 1)
    if len(us) != len(vs) or any(not 0 < u < 1 or not 0 < v < 1 for u, v in zip(us, vs)):
        raise ValueError("Supply matched u and v values strictly inside (0, 1).")
    rows = []
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))

    if family == "gaussian":
        rho = number(theta, "Correlation rho")
        if not -0.9999 <= rho <= 0.9999:
            raise ValueError("Gaussian copula rho must lie in [-0.9999, 0.9999].")
        tau = (2.0 / math.pi) * math.asin(rho)
        lam_l = lam_u = 0.0
        for u, v in zip(us, vs):
            x, y = _NORMAL.inv_cdf(u), _NORMAL.inv_cdf(v)
            r2 = 1.0 - rho * rho
            dens = math.exp(-(rho * rho * (x * x + y * y) - 2.0 * rho * x * y) / (2.0 * r2)) / math.sqrt(r2)
            rows.append({"u": u, "v": v, "density": dens})
        samples = None
        if sample_size is not None:
            n = integer(sample_size, 1, 2000, "Sample size")
            z1 = rng.standard_normal(n)
            z2 = rho * z1 + math.sqrt(1.0 - rho * rho) * rng.standard_normal(n)
            samples = [[_NORMAL.cdf(float(a)), _NORMAL.cdf(float(b))] for a, b in zip(z1, z2)]

    elif family == "student_t":
        rho = number(theta, "Correlation rho")
        nu = positive(df, "Degrees of freedom")
        if not -0.9999 <= rho <= 0.9999:
            raise ValueError("Student-t copula rho must lie in [-0.9999, 0.9999].")
        tau = (2.0 / math.pi) * math.asin(rho)
        _, _, t_q, _, _, _ = _dist_spec("student_t", [nu])
        _, t_cdf, _, _, _, _ = _dist_spec("student_t", [nu])
        tail = 2.0 * t_cdf(-math.sqrt((nu + 1.0) * (1.0 - rho) / (1.0 + rho)))
        lam_l = lam_u = tail
        for u, v in zip(us, vs):
            x, y = t_q(u), t_q(v)
            maha = (x * x + y * y - 2.0 * rho * x * y) / (1.0 - rho * rho)
            c_2d = (
                math.lgamma(0.5 * (nu + 2.0)) + math.lgamma(0.5 * nu)
                - 2.0 * math.lgamma(0.5 * (nu + 1.0))
                - 0.5 * math.log(1.0 - rho * rho)
            )
            dens = math.exp(
                c_2d - 0.5 * (nu + 2.0) * math.log1p(maha / nu)
                + 0.5 * (nu + 1.0) * (math.log1p(x * x / nu) + math.log1p(y * y / nu))
            )
            rows.append({"u": u, "v": v, "density": dens})
        samples = None
        if sample_size is not None:
            n = integer(sample_size, 1, 2000, "Sample size")
            z1 = rng.standard_normal(n)
            z2 = rho * z1 + math.sqrt(1.0 - rho * rho) * rng.standard_normal(n)
            chi = np.sqrt(rng.chisquare(nu, size=n) / nu)
            samples = [[t_cdf(float(a / c)), t_cdf(float(b / c))] for a, b, c in zip(z1, z2, chi)]

    elif family == "clayton":
        th = positive(theta, "Clayton theta > 0")
        tau = th / (th + 2.0)
        lam_l, lam_u = 2.0 ** (-1.0 / th), 0.0
        for u, v in zip(us, vs):
            s = (u ** (-th)) + (v ** (-th)) - 1.0
            cdf_v = s ** (-1.0 / th)
            dens = (1.0 + th) * ((u * v) ** (-th - 1.0)) * (s ** (-2.0 - 1.0 / th))
            rows.append({"u": u, "v": v, "cdf": cdf_v, "density": dens})
        samples = None
        if sample_size is not None:
            n = integer(sample_size, 1, 2000, "Sample size")
            # Marshall-Olkin Gamma frailty sampler
            v_g = rng.gamma(1.0 / th, 1.0, size=n)
            e1, e2 = rng.exponential(1.0, size=n), rng.exponential(1.0, size=n)
            samples = [
                [float((1.0 + a / g) ** (-1.0 / th)), float((1.0 + b / g) ** (-1.0 / th))]
                for a, b, g in zip(e1, e2, v_g)
            ]

    elif family == "gumbel":
        th = number(theta, "Gumbel theta >= 1")
        if th < 1.0 or th > 50.0:
            raise ValueError("Gumbel theta must lie in [1, 50].")
        tau = 1.0 - 1.0 / th
        lam_l, lam_u = 0.0, 2.0 - (2.0 ** (1.0 / th))
        for u, v in zip(us, vs):
            lu, lv = -math.log(u), -math.log(v)
            a_sum = (lu ** th) + (lv ** th)
            a_root = a_sum ** (1.0 / th)
            cdf_v = math.exp(-a_root)
            dens = (
                cdf_v / (u * v)
                * (a_sum ** (-2.0 + 2.0 / th))
                * ((lu * lv) ** (th - 1.0))
                * (1.0 + (th - 1.0) * (a_sum ** (-1.0 / th)))
            )
            rows.append({"u": u, "v": v, "cdf": cdf_v, "density": dens})
        samples = None

    elif family == "frank":
        th = number(theta, "Frank theta != 0")
        if abs(th) < 1e-8 or abs(th) > 50.0:
            raise ValueError("Frank theta must satisfy 1e-8 <= |theta| <= 50.")
        tau = None
        lam_l = lam_u = 0.0
        for u, v in zip(us, vs):
            em = math.expm1(-th)
            eu, ev = math.expm1(-th * u), math.expm1(-th * v)
            cdf_v = -math.log1p(eu * ev / em) / th
            denom = (em + eu * ev) ** 2
            dens = -th * em * math.exp(-th * (u + v)) / denom
            rows.append({"u": u, "v": v, "cdf": cdf_v, "density": dens})
        samples = None
    else:
        raise ValueError("Copula family must be gaussian, student_t, clayton, gumbel, or frank.")

    out: dict = {
        "family": family,
        "kendalls_tau": tau,
        "lower_tail_dependence": lam_l,
        "upper_tail_dependence": lam_u,
        "evaluations": rows,
    }
    if samples is not None:
        out["samples"] = samples
    return out


def evt_pot_gpd(losses: list[float], threshold: float, confidence: float = 0.99) -> dict:
    """Peaks-Over-Threshold Generalized Pareto tail model via Probability Weighted Moments."""
    x = np.asarray(series(losses, "Loss observations", 20), dtype=float)
    u = number(threshold, "Threshold")
    conf = number(confidence, "Confidence")
    if not 0.5 < conf < 1.0:
        raise ValueError("Confidence must lie in (0.5, 1).")
    exceedances = np.sort(x[x > u] - u)
    k = len(exceedances)
    if k < 10:
        raise ValueError("Need at least 10 threshold exceedances for GPD fit.")
    # Hosking-Wallis (1987) Probability Weighted Moments estimator
    b0 = float(exceedances.mean())
    weights = (np.arange(k, dtype=float) + 0.35) / k
    b1 = float(np.mean((1.0 - weights) * exceedances))
    denom = 2.0 * b1 - b0
    if abs(denom) < 1e-12:
        xi = 0.0
        sigma = b0
    else:
        xi = 2.0 - b0 / denom
        xi = max(-0.45, min(0.45, xi))
        sigma = 2.0 * b0 * b1 / (b0 - 2.0 * b1) if b0 > 2.0 * b1 else b0 * (1.0 - xi)
    sigma = max(1e-8, sigma)
    p_exceed = k / len(x)
    tail_prob = 1.0 - conf
    if tail_prob >= p_exceed:
        raise ValueError("Confidence threshold must lie above empirical exceedance quantile.")
    ratio = p_exceed / tail_prob
    if abs(xi) < 1e-8:
        var = u + sigma * math.log(ratio)
        es = var + sigma
    else:
        var = u + (sigma / xi) * (ratio ** xi - 1.0)
        es = (var + sigma - xi * u) / (1.0 - xi)
    return {
        "threshold": u,
        "exceedances": k,
        "exceedance_rate": p_exceed,
        "gpd_shape_xi": xi,
        "gpd_scale_sigma": sigma,
        "confidence": conf,
        "evt_var": var,
        "evt_expected_shortfall": es,
        "assumptions": "Peaks-over-threshold exceedances assumed approximately IID GPD.",
    }


def esscher_tilt(returns: list[float], theta: float) -> dict:
    """Radon-Nikodym Esscher exponential change of measure weights."""
    r = np.asarray(series(returns, "Returns", 2), dtype=float)
    th = number(theta, "Tilt parameter theta")
    arg = th * r
    arg_shifted = arg - np.max(arg)
    weights = np.exp(arg_shifted)
    weights = weights / np.sum(weights)
    q_mean = float(weights @ r)
    p_mean = float(np.mean(r))
    return {
        "theta": th,
        "physical_mean": p_mean,
        "tilted_mean": q_mean,
        "radon_nikodym_weights": weights.tolist(),
        "effective_sample_size": float(1.0 / np.sum(weights * weights)),
    }


def multinomial_evaluate(trials: int, probs: list[float], counts_list: list[list[int]] | None = None,
                         sample_size: int | None = None, seed: int = 0) -> dict:
    """Multinomial PMF evaluation and seeded synthetic sampling."""
    n = integer(trials, 1, 10_000, "Trials n")
    p = np.asarray(series(probs, "Category probabilities", 2), dtype=float)
    if np.any(p < 0) or not math.isclose(float(p.sum()), 1.0, abs_tol=1e-8):
        raise ValueError("Probabilities must be non-negative and sum to 1.")
    out: dict = {"trials": n, "categories": len(p), "mean": (n * p).tolist()}
    if counts_list is not None:
        pmfs = []
        for row in counts_list:
            if len(row) != len(p) or any(type(c) is not int or c < 0 for c in row) or sum(row) != n:
                raise ValueError("Each count vector must be non-negative integers summing to trials.")
            log_pmf = math.lgamma(n + 1) - sum(math.lgamma(c + 1) for c in row) + sum(
                c * math.log(max(float(pv), 1e-300)) for c, pv in zip(row, p) if c > 0
            )
            pmfs.append(math.exp(log_pmf))
        out["pmfs"] = pmfs
    if sample_size is not None:
        sz = integer(sample_size, 1, 1000, "Sample size")
        rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
        out["samples"] = rng.multinomial(n, p, size=sz).tolist()
        out["seed"] = seed
    return out


def block_maxima_gev_fit(block_maxima: list[float], return_periods: list[float] | None = None) -> dict:
    """Hosking-Wallis PWM Generalized Extreme Value (GEV) fit on block maxima."""
    x = np.sort(np.asarray(series(block_maxima, "Block maxima", 10), dtype=float))
    n = len(x)
    b0 = float(np.mean(x))
    p_idx = np.arange(n, dtype=float)
    b1 = float(np.mean((p_idx / max(1, n - 1)) * x))
    b2 = float(np.mean((p_idx * (p_idx - 1.0) / max(1, (n - 1) * (n - 2))) * x))
    denom = 3.0 * b2 - b0
    if abs(denom) < 1e-12:
        k = 0.0
    else:
        c_val = (2.0 * b1 - b0) / denom - math.log(2.0) / math.log(3.0)
        k = max(-0.45, min(0.45, 7.8590 * c_val + 2.9554 * c_val * c_val))
    xi = -k
    if abs(k) < 1e-5:
        sigma = (2.0 * b1 - b0) / math.log(2.0)
        mu = b0 - 0.5772156649015329 * sigma
    else:
        g1 = math.gamma(1.0 + k)
        denom_k = g1 * (1.0 - 2.0 ** (-k))
        sigma = ((2.0 * b1 - b0) * k) / denom_k if abs(denom_k) > 1e-12 else (2.0 * b1 - b0) / math.log(2.0)
        mu = b0 - sigma * (1.0 - g1) / k
    sigma = max(1e-8, sigma)
    out: dict = {"loc_mu": mu, "scale_sigma": sigma, "shape_xi": xi, "observations": n}
    if return_periods is not None:
        rps = series(return_periods, "Return periods", 1)
        levels = []
        for rp in rps:
            if rp <= 1.0:
                raise ValueError("Return periods must exceed 1.")
            p_ret = 1.0 - 1.0 / rp
            lvl = mu - sigma * math.log(-math.log(p_ret)) if abs(xi) < 1e-6 else mu + (sigma / xi) * ((-math.log(p_ret)) ** (-xi) - 1.0)
            levels.append({"return_period": rp, "return_level": lvl})
        out["return_levels"] = levels
    return out


def vine_copula_3d(u_matrix: list[list[float]], pair_families: list[str], pair_thetas: list[float]) -> dict:
    """3-dimensional C-Vine copula log-likelihood and h-function conditional evaluation.

    pair_families = [c12, c13, c23|1], pair_thetas = [th12, th13, th23|1].
    """
    from core.quant_core_math import _rect_matrix
    u = _rect_matrix(u_matrix, "Uniform matrix (N x 3)", max_rows=1000, max_cols=3)
    if u.shape[1] != 3 or np.any(u <= 0) or np.any(u >= 1):
        raise ValueError("Supply N x 3 uniforms strictly in (0, 1).")
    if len(pair_families) != 3 or len(pair_thetas) != 3:
        raise ValueError("Supply 3 pair families and 3 parameters for 3D C-Vine.")

    def _pair_dens_h(fam: str, th: float, u1: float, u2: float) -> tuple[float, float]:
        if fam == "clayton":
            res = copula_evaluate("clayton", [u1], [u2], theta=th)["evaluations"][0]
            s = u1 ** (-th) + u2 ** (-th) - 1.0
            h_val = (u1 ** (-th - 1.0)) * (s ** (-1.0 - 1.0 / th))
            return res["density"], min(0.999999, max(1e-6, h_val))
        if fam == "gaussian":
            res = copula_evaluate("gaussian", [u1], [u2], theta=th)["evaluations"][0]
            z1, z2 = _NORMAL.inv_cdf(u1), _NORMAL.inv_cdf(u2)
            h_val = _NORMAL.cdf((z2 - th * z1) / math.sqrt(max(1e-8, 1.0 - th * th)))
            return res["density"], min(0.999999, max(1e-6, h_val))
        raise ValueError("Vine pair families support 'clayton' and 'gaussian'.")

    ll = 0.0
    for row in u:
        u1, u2, u3 = float(row[0]), float(row[1]), float(row[2])
        d12, h12 = _pair_dens_h(pair_families[0], pair_thetas[0], u1, u2)
        d13, h13 = _pair_dens_h(pair_families[1], pair_thetas[1], u1, u3)
        d23_1, _ = _pair_dens_h(pair_families[2], pair_thetas[2], h12, h13)
        ll += math.log(max(d12, 1e-300)) + math.log(max(d13, 1e-300)) + math.log(max(d23_1, 1e-300))
    return {"vine_type": "3d_c_vine", "observations": len(u), "log_likelihood": ll}


def copula_portfolio_sim(marginals: list[dict], corr_matrix: list[list[float]],
                         family: str = "gaussian", df: float = 5.0,
                         n_sims: int = 1000, seed: int = 0) -> dict:
    """Multi-asset correlated Monte Carlo simulation using Gaussian or Student-t copula."""
    from core.quant_core_math import _rect_matrix
    d = len(marginals)
    if not 2 <= d <= 16:
        raise ValueError("Supply 2–16 marginals.")
    corr = _rect_matrix(corr_matrix, "Correlation matrix", max_rows=d, max_cols=d)
    if corr.shape != (d, d):
        raise ValueError("Correlation matrix shape mismatch.")
    chol = np.linalg.cholesky(0.5 * (corr + corr.T))
    n = integer(n_sims, 50, 10_000, "n_sims")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    z = rng.standard_normal((n, d)) @ chol.T
    if family == "gaussian":
        u = np.vectorize(_NORMAL.cdf)(z)
    elif family == "student_t":
        nu = positive(df, "Degrees of freedom")
        _, t_cdf, _, _, _, _ = _dist_spec("student_t", [nu])
        chi = np.sqrt(rng.chisquare(nu, size=n) / nu)[:, None]
        u = np.vectorize(t_cdf)(z / chi)
    else:
        raise ValueError("Copula family must be gaussian or student_t.")

    u = np.clip(u, 1e-6, 1.0 - 1e-6)
    sim_mat = np.empty_like(u)
    for j, m in enumerate(marginals):
        dist = str(m["name"])
        params = m["params"]
        if dist == "normal":
            mu_j, sd_j = float(params[0]), float(params[1])
            sim_mat[:, j] = mu_j + sd_j * np.vectorize(_NORMAL.inv_cdf)(u[:, j])
        else:
            _, _, q_fn, _, _, _ = _dist_spec(dist, params)
            sim_mat[:, j] = [q_fn(float(uv)) for uv in u[:, j]]

    return {
        "family": family,
        "status": "synthetic",
        "simulations": n,
        "simulated_means": sim_mat.mean(axis=0).tolist(),
        "simulated_sds": sim_mat.std(axis=0, ddof=1).tolist(),
        "simulated_corr": np.corrcoef(sim_mat, rowvar=False).tolist(),
        "seed": seed,
    }
