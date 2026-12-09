"""Read-only numerical, statistical and probability calculations."""

from collections import Counter
import math
from statistics import NormalDist

import numpy as np

from core.financial_analysis import series
from core.financial_distributions import bounded, integer, positive


def _vector(values, label="Observations", minimum=1):
    return np.asarray([bounded(v, label) for v in series(values, label, minimum)], dtype=float)


def _matrix(values, label="Matrix", max_rows=64, max_cols=64):
    if not isinstance(values, list) or not 1 <= len(values) <= max_rows:
        raise ValueError(f"{label} requires 1–{max_rows} rows.")
    width = len(values[0]) if isinstance(values[0], list) else 0
    if not 1 <= width <= max_cols or any(not isinstance(row, list) or len(row) != width for row in values):
        raise ValueError(f"{label} must be rectangular with 1–{max_cols} columns.")
    return np.stack([_vector(row, label) for row in values])


def matrix_operation(method, matrix, other=None, vector=None):
    a = _matrix(matrix)
    if method == "multiply":
        b = _matrix(other, "Second matrix")
        if a.shape[1] != b.shape[0]:
            raise ValueError("Matrix dimensions do not match for multiplication.")
        return {"matrix": (a @ b).tolist()}
    if method == "transpose":
        return {"matrix": a.T.tolist()}
    if method == "svd":
        u, singular, vh = np.linalg.svd(a, full_matrices=False)
        return {"left_vectors": u.tolist(), "singular_values": singular.tolist(),
                "right_vectors_transposed": vh.tolist()}
    if method == "qr":
        q, r = np.linalg.qr(a)
        return {"orthonormal": q.tolist(), "upper_triangular": r.tolist()}
    if method not in {"solve", "symmetric_eigen", "cholesky"} or a.shape[0] != a.shape[1]:
        raise ValueError("Choose a supported method and a square matrix for solve, eigen or Cholesky.")
    if method == "solve":
        b = _vector(vector, "Right-hand side")
        if len(b) != a.shape[0]:
            raise ValueError("Right-hand side must have one value per row.")
        if np.linalg.cond(a) > 1 / (np.finfo(float).eps * max(a.shape)):
            raise ValueError("Matrix is numerically singular.")
        return {"solution": np.linalg.solve(a, b).tolist()}
    if np.max(np.abs(a - a.T)) > np.max(np.abs(a)) * 1e-12:
        raise ValueError("Expected a real symmetric matrix.")
    a = a / 2 + a.T / 2
    if method == "cholesky":
        return {"lower_triangular": np.linalg.cholesky(a).tolist()}
    values, vectors = np.linalg.eigh(a)
    return {"ascending_eigenvalues": values.tolist(), "eigenvector_columns": vectors.tolist()}


def numerical_integral(values, coordinates):
    y, x = _vector(values, "Values", 2), _vector(coordinates, "Coordinates", 2)
    if len(y) != len(x) or np.any(np.diff(x) <= 0):
        raise ValueError("Coordinates must match values and be strictly increasing.")
    area = np.sum((y[1:] / 2 + y[:-1] / 2) * np.diff(x))
    return {"integral": float(area), "method": "composite_trapezoid", "subintervals": len(x) - 1}


def spectrum(values, sample_spacing=1):
    x = _vector(values, minimum=3)
    spacing = positive(sample_spacing, "Sample spacing")
    # Real-input FFT; report the strongest non-DC bins, including Nyquist where applicable.
    amplitudes = np.abs(np.fft.rfft(_centered(x))) / len(x)
    amplitudes[1:] *= 2
    if len(x) % 2 == 0:
        amplitudes[-1] /= 2
    frequency = np.fft.rfftfreq(len(x), spacing)
    order = np.argsort(-amplitudes[1:], kind="stable")[:12] + 1
    rows = [{"frequency": float(frequency[i]), "amplitude": float(amplitudes[i])}
            for i in order if amplitudes[i] > 0]
    return {"observations": len(x), "removed_mean": float(x.mean()), "peaks": rows,
            "frequency_units": "cycles per coordinate unit", "window": "rectangular",
            "assumptions": "Uniform spacing; spectral peaks do not establish seasonality."}


def combinatorics(n, k):
    n = integer(n, 0, 500, "Population")
    k = integer(k, 0, n, "Subset size")
    return {"combinations": math.comb(n, k), "permutations": math.perm(n, k)}


def _entropy(p):
    p = p[p > 0]
    return -float(np.sum(p * np.log2(p)))


def probability_table(counts):
    x = _matrix(counts, "Joint counts", max_rows=16, max_cols=16)
    if np.any(x < 0) or np.any(x != np.floor(x)) or np.any(x > 1e12):
        raise ValueError("Each joint count must be an integer from 0 to 1e12.")
    if x.sum() == 0:
        raise ValueError("At least one joint count must be positive.")
    joint = x / x.sum()
    p = joint.sum(axis=1)
    q = joint.sum(axis=0)
    conditionals = [
        (row / total).tolist() if total > 0 else None for row, total in zip(joint, p)
    ]
    mutual = _entropy(p) + _entropy(q) - _entropy(joint)
    return {
        "observations": int(x.sum()), "joint_probability": joint.tolist(),
        "row_marginals": p.tolist(), "column_marginals": q.tolist(),
        "column_given_row": conditionals,
        "row_entropy_bits": _entropy(p), "column_entropy_bits": _entropy(q),
        "joint_entropy_bits": _entropy(joint),
        "mutual_information_bits": max(0, mutual),
        "assumptions": "Empirical finite table. No inference about population independence.",
    }


def bayes_hypotheses(priors, likelihoods):
    prior = _vector(priors, "Priors")
    likelihood = _vector(likelihoods, "Likelihoods")
    if len(prior) != len(likelihood) or len(prior) > 128:
        raise ValueError("Supply matched vectors of at most 128 hypotheses.")
    if np.any(prior < 0) or np.any(prior > 1) or not math.isclose(float(prior.sum()), 1, abs_tol=1e-12, rel_tol=0):
        raise ValueError("Priors must sum to one.")
    if np.any(likelihood < 0) or np.any(likelihood > 1):
        raise ValueError("Likelihoods of the same event must be in [0, 1].")
    products = prior * likelihood
    evidence = float(products.sum())
    if evidence == 0:
        return {"status": "PROBABILITY_UNAVAILABLE", "reason": "Zero probability for the conditioning event."}
    return {"evidence_probability": evidence, "posterior": (products / evidence).tolist(),
            "assumptions": "Hypotheses must be mutually exclusive and exhaustive."}


def _centered(x):
    # A constant array stays zero even when the floating-point mean rounds.
    shifted = x - x[0]
    return shifted - shifted.mean()


def _normed(x):
    centered = _centered(x)
    scale = np.max(np.abs(centered))
    if scale == 0:
        return None
    scaled = centered / scale
    return scaled / np.linalg.norm(scaled)


def describe(values, probabilities=None):
    x = _vector(values, minimum=2)
    probs = [.05, .25, .5, .75, .95] if probabilities is None else series(probabilities, "Quantiles")
    if len(probs) > 25 or any(not 0 <= p <= 1 for p in probs):
        raise ValueError("Supply at most 25 quantile probabilities in [0, 1].")
    counts = Counter(x.tolist())
    prevalence = max(counts.values())
    modes = sorted(value for value, count in counts.items() if count == prevalence) if prevalence > 1 else []
    unit = _normed(x)
    z = unit * math.sqrt(len(x)) if unit is not None else None
    centered = _centered(x)
    variance = float((centered @ centered) / (len(x) - 1))
    return {"observations": len(x), "mean": float(x.mean()), "median": float(np.median(x)),
            "min": float(x.min()), "max": float(x.max()), "modes": modes[:20], "mode_count": len(modes),
            "sample_variance": variance, "sample_sd": math.sqrt(variance),
            "moment_skew": float(np.mean(z ** 3)) if z is not None else None,
            "moment_excess_kurtosis": float(np.mean(z ** 4) - 3) if z is not None else None,
            "quantile_method": "linear",
            "quantiles": [{"probability": p, "value": float(v)} for p, v in zip(probs, np.quantile(x, probs))]}


def outliers(values, method="iqr", cutoff=None):
    x = _vector(values, minimum=4)
    if method == "iqr":
        cutoff = 1.5 if cutoff is None else positive(cutoff, "IQR multiplier")
        q1, q3 = np.quantile(x, [.25, .75])
        spread = q3 - q1
        lo, hi = float(q1 - cutoff * spread), float(q3 + cutoff * spread)
    elif method == "z_score":
        cutoff = 3 if cutoff is None else positive(cutoff, "Absolute Z-score threshold")
        centered = _centered(x)
        width = math.sqrt(float(centered @ centered) / (len(x) - 1)) * cutoff
        lo, hi = float(x.mean() - width), float(x.mean() + width)
        if width == 0:
            lo = hi = float(x[0])
    else:
        raise ValueError("Choose iqr or z_score.")
    indices = np.flatnonzero((x < lo) | (x > hi))
    return {"method": method, "lower_fence": lo, "upper_fence": hi,
            "zero_based_indices": indices[:128].tolist(), "outlier_count": len(indices),
            "assumptions": "Exploratory flags on supplied data, not proof of an observation error."}


def _ranks(x):
    _, inverse, counts = np.unique(x, return_inverse=True, return_counts=True)
    midpoint = np.cumsum(counts) - (counts - 1) / 2
    return midpoint[inverse]


def association(values, paired_values, method="pearson", controls=None):
    x = _vector(values, minimum=3)
    y = _vector(paired_values, "Paired values", 3)
    if len(x) != len(y):
        raise ValueError("Paired samples must have equal length.")
    if method not in ("pearson", "spearman", "kendall", "partial"):
        raise ValueError("Choose pearson, spearman, kendall or partial.")
    if controls is not None and method != "partial":
        raise ValueError("Controls are only accepted for partial correlation.")
    if method == "kendall":
        if len(x) > 1024:
            raise ValueError("Kendall tau-b accepts at most 1,024 aligned pairs.")
        concordant_minus_discordant = nx = ny = 0
        for i in range(len(x) - 1):
            first = np.sign(x[i + 1:] - x[i])
            second = np.sign(y[i + 1:] - y[i])
            concordant_minus_discordant += int(first @ second)
            nx += int(np.count_nonzero(first))
            ny += int(np.count_nonzero(second))
        if not nx or not ny:
            raise ValueError("Correlation is undefined for a constant sample.")
        value = concordant_minus_discordant / math.sqrt(nx * ny)
        return {"method": "kendall_tau_b", "correlation": value, "observations": len(x),
                "assumptions": "Aligned samples; ties are included in the tau-b denominator."}
    if method == "spearman":
        x, y = _ranks(x), _ranks(y)
    if method == "partial":
        design = _design(controls, len(x))
        observables = np.column_stack((x, y))
        estimates = _coefficients(design, observables)
        residuals = observables - design @ estimates
        for index in range(2):
            centered = _centered(observables[:, index])
            if np.linalg.norm(residuals[:, index]) <= np.linalg.norm(centered) * 1e-12:
                raise ValueError("A controlled series has no identifiable residual variation.")
        x, y = residuals[:, 0], residuals[:, 1]
    a, b = _normed(x), _normed(y)
    if a is None or b is None:
        raise ValueError("Correlation is undefined for a constant sample.")
    return {"method": method, "correlation": float(np.clip(a @ b, -1, 1)), "observations": len(x),
            "assumptions": "Rows are aligned observations. Correlation does not establish causation."}


def _design(features, n):
    features = _matrix(features, "Regressor rows", max_rows=5000, max_cols=16)
    if features.shape[0] != n or n <= features.shape[1] + 1:
        raise ValueError("Regressor rows must match observations and permit positive residual degrees of freedom.")
    return np.column_stack((np.ones(n), features))


def _coefficients(design, targets):
    scale = np.max(np.abs(design), axis=0)
    scale[scale == 0] = 1.0
    coefficients, _, rank, _ = np.linalg.lstsq(design / scale, targets, rcond=None)
    if rank < design.shape[1]:
        raise ValueError("Regressors are numerically rank deficient.")
    return coefficients / scale if targets.ndim == 1 else coefficients / scale[:, None]


def regression(target, features):
    y = _vector(target, "Target", 3)
    design = _design(features, len(y))
    coefficients = _coefficients(design, y)
    residual = y - design @ coefficients
    total = float(np.sum(_centered(y) ** 2))
    rss = float(residual @ residual)
    dof = len(y) - design.shape[1]
    return {"observations": len(y), "intercept": float(coefficients[0]),
            "coefficients": coefficients[1:].tolist(), "residual_degrees_of_freedom": dof,
            "residual_standard_error": math.sqrt(rss / dof),
            "in_sample_r_squared": 1 - rss / total if total else None,
            "assumptions": "OLS with intercept. In-sample fit is not out-of-sample validation."}


def resample(values, method, seed=0, repetitions=1000, confidence=None, paired_values=None):
    x = _vector(values, "First sample", 2)
    repetitions = integer(repetitions, 20, 10000, "Replications")
    seed = integer(seed, 0, 2**32 - 1, "Seed")
    rng = np.random.default_rng(seed)
    if method == "bootstrap_mean":
        confidence = .95 if confidence is None else bounded(confidence, "Confidence")
        if not .5 < confidence < 1:
            raise ValueError("Confidence must exceed 0.5 and be below 1.")
        if paired_values is not None:
            raise ValueError("Bootstrap mean takes one sample.")
        if len(x) * repetitions > 2_000_000:
            raise ValueError("At most 2,000,000 draws per request.")
        means = np.empty(repetitions)
        for start in range(0, repetitions, 128):
            end = min(start + 128, repetitions)
            means[start:end] = rng.choice(x, (end - start, len(x))).mean(axis=1)
        tail = (1 - confidence) / 2
        return {"sample_mean": float(x.mean()), "percentile_interval": np.quantile(means, [tail, 1 - tail]).tolist(),
                "confidence": confidence, "seed": seed, "replications": repetitions,
                "assumptions": "IID observations; not a block bootstrap or a forecast."}
    if method == "permutation_mean_difference":
        if confidence is not None:
            raise ValueError("Confidence is only accepted for bootstrap_mean.")
        y = _vector(paired_values, "Second independent sample", 2)
        merged = np.concatenate((x, y))
        if len(merged) * repetitions > 2_000_000:
            raise ValueError("At most 2,000,000 sampled labels per request.")
        observed = float(x.mean() - y.mean())
        # Allow for harmless floating summation differences at tied statistics.
        tolerance = np.finfo(float).eps * 16 * max(np.max(np.abs(merged)), 1e-100)
        count = 0
        for _ in range(repetitions):
            shuffle = rng.permutation(merged)
            diff = shuffle[:len(x)].mean() - shuffle[len(x):].mean()
            count += abs(diff) >= abs(observed) - tolerance
        return {"mean_difference": observed, "two_sided_monte_carlo_p": float((count + 1) / (repetitions + 1)),
                "seed": seed, "replications": repetitions,
                "assumptions": "Independent observations and exchangeable group labels under the null."}
    raise ValueError("Choose bootstrap_mean or permutation_mean_difference.")


def adjusted_p(values, method="holm"):
    p = _vector(values, "P-values")
    if np.any(p < 0) or np.any(p > 1):
        raise ValueError("P-values must be in [0, 1].")
    order = np.argsort(p, kind="stable")
    ranked = p[order]
    n = len(p)
    if method == "bonferroni":
        adjusted = ranked * n
        context = "Family-wise error control under arbitrary dependence."
    elif method == "holm":
        adjusted = np.maximum.accumulate(ranked * np.arange(n, 0, -1))
        context = "Family-wise error control under arbitrary dependence."
    elif method == "benjamini_hochberg":
        adjusted = np.minimum.accumulate((ranked * n / np.arange(1, n + 1))[::-1])[::-1]
        context = "False-discovery rate procedure; standard guarantees need independence or suitable positive dependence."
    else:
        raise ValueError("Choose bonferroni, holm or benjamini_hochberg.")
    result = np.empty(n)
    result[order] = adjusted.clip(0, 1)
    return {"method": method, "adjusted_p": result.tolist(), "assumptions": context}


def z_test_mean(values, population_sd, null_mean=0, confidence=.95):
    x = _vector(values, minimum=2)
    sd = positive(population_sd, "Known population SD")
    null_mean = bounded(null_mean, "Null mean")
    confidence = bounded(confidence, "Confidence")
    if not .5 < confidence < 1:
        raise ValueError("Confidence must exceed 0.5 and be below 1.")
    estimate = float(x.mean())
    se = sd / math.sqrt(len(x))
    z = (estimate - null_mean) / se
    width = -NormalDist().inv_cdf((1 - confidence) / 2) * se
    return {"sample_mean": estimate, "null_mean": null_mean, "z": z,
            "two_sided_p": math.erfc(abs(z) / math.sqrt(2)),
            "confidence_interval": [estimate - width, estimate + width], "confidence": confidence,
            "assumptions": "Independent observations, known population SD, normal sampling distribution or a justified large-sample approximation."}
