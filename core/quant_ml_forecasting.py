"""Lightweight ML math (Trees, GBDT, SVM, K-Means, GMM EM, Drift, Shapley) and calibrated forecasting."""

from __future__ import annotations

from itertools import combinations
import math
from statistics import NormalDist

import numpy as np

from core.financial_analysis import number, series
from core.financial_distributions import integer, positive
from core.quant_core_math import _rect_matrix
from core.quant_statistics import logistic_regression

_NORMAL = NormalDist()


# ── Domain 23: Machine Learning Mathematics ───────────────────────────────────

def _impurity(y: np.ndarray, criterion: str) -> float:
    if len(y) == 0:
        return 0.0
    _, counts = np.unique(y, return_counts=True)
    probs = counts / len(y)
    if criterion == "gini":
        return float(1.0 - np.sum(probs * probs))
    if criterion == "entropy":
        mask = probs > 0
        return float(-np.sum(probs[mask] * np.log2(probs[mask])))
    raise ValueError("Criterion must be 'gini' or 'entropy'.")


def _fit_tree_cls(x: np.ndarray, y: np.ndarray, depth: int, max_depth: int, criterion: str):
    classes, counts = np.unique(y, return_counts=True)
    pred = int(classes[int(np.argmax(counts))])
    if depth >= max_depth or len(classes) == 1 or len(y) < 4:
        return {"leaf": True, "pred": pred, "prob_pos": float(np.mean(y == 1))}
    parent_imp = _impurity(y, criterion)
    best_gain, best_feat, best_thr = 0.0, -1, 0.0
    n = len(y)
    for j in range(x.shape[1]):
        vals = np.unique(x[:, j])
        for thr in 0.5 * (vals[:-1] + vals[1:]):
            left = x[:, j] <= thr
            if not np.any(left) or np.all(left):
                continue
            nl = int(np.sum(left))
            gain = parent_imp - (nl / n) * _impurity(y[left], criterion) - ((n - nl) / n) * _impurity(y[~left], criterion)
            if gain > best_gain:
                best_gain, best_feat, best_thr = gain, j, float(thr)
    if best_feat == -1:
        return {"leaf": True, "pred": pred, "prob_pos": float(np.mean(y == 1))}
    left = x[:, best_feat] <= best_thr
    return {
        "leaf": False,
        "feat": best_feat,
        "thr": best_thr,
        "left": _fit_tree_cls(x[left], y[left], depth + 1, max_depth, criterion),
        "right": _fit_tree_cls(x[~left], y[~left], depth + 1, max_depth, criterion),
    }


def _pred_tree(node: dict, row: np.ndarray) -> dict:
    while not node["leaf"]:
        node = node["left"] if row[node["feat"]] <= node["thr"] else node["right"]
    return node


def decision_tree_classify(
    train_x: list[list[float]],
    train_y: list[float],
    test_x: list[list[float]] | None = None,
    max_depth: int = 3,
    criterion: str = "gini",
) -> dict:
    """CART decision tree classifier using Gini impurity or Shannon information gain."""
    x = _rect_matrix(train_x, "Train features", max_rows=2000, max_cols=32)
    y = np.asarray(series(train_y, "Train labels", len(x)), dtype=int)
    if len(y) != x.shape[0]:
        raise ValueError("train_x and train_y length mismatch.")
    md = integer(max_depth, 1, 8, "max_depth")
    tree = _fit_tree_cls(x, y, 0, md, criterion)
    train_preds = [_pred_tree(tree, row)["pred"] for row in x]
    out: dict = {
        "criterion": criterion,
        "max_depth": md,
        "train_accuracy": float(np.mean(np.asarray(train_preds) == y)),
    }
    if test_x is not None:
        tx = _rect_matrix(test_x, "Test features", max_rows=2000, max_cols=x.shape[1])
        out["test_predictions"] = [_pred_tree(tree, row)["pred"] for row in tx]
    return out


def _fit_reg_tree(x: np.ndarray, y: np.ndarray, depth: int, max_depth: int):
    val = float(np.mean(y))
    if depth >= max_depth or len(y) < 4 or float(np.var(y)) < 1e-14:
        return {"leaf": True, "val": val}
    best_sse = float(np.sum((y - val) ** 2))
    best_feat, best_thr = -1, 0.0
    for j in range(x.shape[1]):
        vals = np.unique(x[:, j])
        for thr in 0.5 * (vals[:-1] + vals[1:]):
            left = x[:, j] <= thr
            if not np.any(left) or np.all(left):
                continue
            yl, yr = y[left], y[~left]
            sse = float(np.sum((yl - yl.mean()) ** 2) + np.sum((yr - yr.mean()) ** 2))
            if sse < best_sse - 1e-12:
                best_sse, best_feat, best_thr = sse, j, float(thr)
    if best_feat == -1:
        return {"leaf": True, "val": val}
    left = x[:, best_feat] <= best_thr
    return {
        "leaf": False, "feat": best_feat, "thr": best_thr,
        "left": _fit_reg_tree(x[left], y[left], depth + 1, max_depth),
        "right": _fit_reg_tree(x[~left], y[~left], depth + 1, max_depth),
    }


def _pred_reg_tree(node: dict, row: np.ndarray) -> float:
    while not node["leaf"]:
        node = node["left"] if row[node["feat"]] <= node["thr"] else node["right"]
    return node["val"]


def gbdt_regress(
    train_x: list[list[float]],
    train_y: list[float],
    test_x: list[list[float]] | None = None,
    n_estimators: int = 25,
    learning_rate: float = 0.1,
    max_depth: int = 2,
) -> dict:
    """Lightweight squared-loss gradient boosted decision trees."""
    x = _rect_matrix(train_x, "Train features", max_rows=1000, max_cols=24)
    y = np.asarray(series(train_y, "Train targets", len(x)), dtype=float)
    if len(y) != x.shape[0]:
        raise ValueError("train_x and train_y length mismatch.")
    n_est = integer(n_estimators, 1, 100, "n_estimators")
    lr = positive(learning_rate, "Learning rate")
    md = integer(max_depth, 1, 5, "max_depth")
    base = float(np.mean(y))
    pred = np.full(len(y), base, dtype=float)
    trees = []
    for _ in range(n_est):
        resid = y - pred
        tr = _fit_reg_tree(x, resid, 0, md)
        trees.append(tr)
        pred += lr * np.array([_pred_reg_tree(tr, row) for row in x])
    out: dict = {"train_rmse": float(np.sqrt(np.mean((y - pred) ** 2))), "n_estimators": n_est}
    if test_x is not None:
        tx = _rect_matrix(test_x, "Test features", max_rows=1000, max_cols=x.shape[1])
        t_pred = np.full(tx.shape[0], base, dtype=float)
        for tr in trees:
            t_pred += lr * np.array([_pred_reg_tree(tr, row) for row in tx])
        out["test_predictions"] = t_pred.tolist()
    return out


def linear_svm(
    train_x: list[list[float]],
    train_y: list[float],
    test_x: list[list[float]] | None = None,
    c_reg: float = 1.0,
    epochs: int = 200,
    seed: int = 0,
) -> dict:
    """Linear soft-margin SVM via hinge-loss subgradient optimization on {0,1} or {-1,1} labels."""
    x = _rect_matrix(train_x, "Train features", max_rows=2000, max_cols=32)
    y_raw = np.asarray(series(train_y, "Labels", len(x)), dtype=float)
    if set(np.unique(y_raw)).issubset({0.0, 1.0}):
        y = np.where(y_raw == 1.0, 1.0, -1.0)
    elif set(np.unique(y_raw)).issubset({-1.0, 1.0}):
        y = y_raw
    else:
        raise ValueError("SVM labels must be binary {0, 1} or {-1, 1}.")
    c_v = positive(c_reg, "C regularization")
    ep = integer(epochs, 10, 1000, "Epochs")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))

    mean_x = x.mean(axis=0)
    std_x = np.where(x.std(axis=0) == 0, 1.0, x.std(axis=0))
    xs = (x - mean_x) / std_x
    w = np.zeros(x.shape[1], dtype=float)
    b = 0.0
    n = len(y)
    lam = 1.0 / (c_v * n)
    step = 0
    for _ in range(ep):
        for i in rng.permutation(n):
            step += 1
            eta = 1.0 / (lam * step + 10.0)
            margin = y[i] * (float(xs[i] @ w) + b)
            if margin < 1.0:
                w = (1.0 - eta * lam) * w + eta * y[i] * xs[i]
                b += eta * y[i]
            else:
                w = (1.0 - eta * lam) * w

    margins = xs @ w + b
    preds = np.where(margins >= 0, 1.0, -1.0)
    w_orig = w / std_x
    b_orig = b - float((mean_x / std_x) @ w)
    out: dict = {
        "weights": w_orig.tolist(),
        "bias": float(b_orig),
        "train_accuracy": float(np.mean(preds == y)),
    }
    if test_x is not None:
        tx = _rect_matrix(test_x, "Test features", max_rows=2000, max_cols=x.shape[1])
        scores = tx @ w_orig + b_orig
        out["test_scores"] = scores.tolist()
        out["test_predictions"] = [1 if s >= 0 else 0 for s in scores]
    return out


def kmeans_cluster(features: list[list[float]], k: int = 3, max_iter: int = 100, seed: int = 0) -> dict:
    """K-Means++ clustering with inertia and cluster assignments."""
    x = _rect_matrix(features, "Features", max_rows=2000, max_cols=32)
    kk = integer(k, 2, min(20, x.shape[0]), "Clusters k")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    centroids = [x[rng.integers(0, len(x))]]
    for _ in range(1, kk):
        d2 = np.min([np.sum((x - c) ** 2, axis=1) for c in centroids], axis=0)
        probs = d2 / max(float(d2.sum()), 1e-16)
        centroids.append(x[int(rng.choice(len(x), p=probs))])
    centers = np.asarray(centroids, dtype=float)
    labels = np.zeros(len(x), dtype=int)
    for _ in range(max_iter):
        dists = np.sum((x[:, None, :] - centers[None, :, :]) ** 2, axis=2)
        new_labels = np.argmin(dists, axis=1)
        new_centers = np.array([
            x[new_labels == j].mean(axis=0) if np.any(new_labels == j) else centers[j]
            for j in range(kk)
        ])
        if np.array_equal(new_labels, labels) and np.allclose(new_centers, centers, atol=1e-9):
            labels, centers = new_labels, new_centers
            break
        labels, centers = new_labels, new_centers
    inertia = float(sum(np.sum((x[labels == j] - centers[j]) ** 2) for j in range(kk)))
    return {"k": kk, "centers": centers.tolist(), "labels": labels.tolist(), "inertia": inertia, "seed": seed}


def gmm_em(values: list[float], k: int = 2, max_iter: int = 100, seed: int = 0) -> dict:
    """1D Gaussian Mixture Model via Expectation-Maximization."""
    x = np.asarray(series(values, "Observations", 6), dtype=float)
    kk = integer(k, 2, min(8, len(x) // 3), "Components k")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    weights = np.full(kk, 1.0 / kk)
    means = np.quantile(x, np.linspace(0.15, 0.85, kk)) + rng.normal(0, 1e-4, size=kk)
    vars_k = np.full(kk, max(float(np.var(x)), 1e-4))
    prev_ll = -math.inf
    converged = False
    for _ in range(max_iter):
        log_resp = np.empty((len(x), kk), dtype=float)
        for j in range(kk):
            log_resp[:, j] = math.log(max(weights[j], 1e-12)) - 0.5 * (
                math.log(2.0 * math.pi * vars_k[j]) + ((x - means[j]) ** 2) / vars_k[j]
            )
        max_lr = np.max(log_resp, axis=1, keepdims=True)
        resp_unnorm = np.exp(log_resp - max_lr)
        row_sums = np.sum(resp_unnorm, axis=1, keepdims=True)
        ll = float(np.sum(max_lr[:, 0] + np.log(row_sums[:, 0])))
        resp = resp_unnorm / row_sums
        nk = np.sum(resp, axis=0)
        weights = nk / len(x)
        means = (resp.T @ x) / np.maximum(nk, 1e-12)
        vars_k = np.maximum((resp.T @ ((x[:, None] - means[None, :]) ** 2)).diagonal() if False else np.sum(resp * ((x[:, None] - means[None, :]) ** 2), axis=0) / np.maximum(nk, 1e-12), 1e-6)
        if abs(ll - prev_ll) < 1e-6:
            converged = True
            break
        prev_ll = ll
    order = np.argsort(means)
    return {
        "components": kk,
        "weights": weights[order].tolist(),
        "means": means[order].tolist(),
        "sds": np.sqrt(vars_k[order]).tolist(),
        "log_likelihood": prev_ll,
        "converged": converged,
    }


def concept_drift_psi(baseline: list[float], current: list[float], bins: int = 10) -> dict:
    """Population Stability Index (PSI) and two-sample KS statistic for concept/covariate drift."""
    base = np.asarray(series(baseline, "Baseline", 10), dtype=float)
    curr = np.asarray(series(current, "Current", 10), dtype=float)
    nb = integer(bins, 3, 25, "Bins")
    edges = np.unique(np.quantile(base, np.linspace(0.0, 1.0, nb + 1)))
    if len(edges) < 3:
        raise ValueError("Baseline lacks sufficient variation for PSI binning.")
    edges[0], edges[-1] = -math.inf, math.inf
    b_cnt, _ = np.histogram(base, bins=edges)
    c_cnt, _ = np.histogram(curr, bins=edges)
    bp = np.maximum(b_cnt / len(base), 1e-6)
    cp = np.maximum(c_cnt / len(curr), 1e-6)
    psi = float(np.sum((cp - bp) * np.log(cp / bp)))
    # Two-sample KS
    all_v = np.sort(np.concatenate((base, curr)))
    cdf_b = np.searchsorted(np.sort(base), all_v, side="right") / len(base)
    cdf_c = np.searchsorted(np.sort(curr), all_v, side="right") / len(curr)
    ks = float(np.max(np.abs(cdf_b - cdf_c)))
    return {
        "psi": psi,
        "ks_two_sample": ks,
        "drift_level": "significant" if psi >= 0.25 else "moderate" if psi >= 0.1 else "low",
    }


def shapley_linear_attribution(weights: list[float], feature_values: list[float],
                               baseline_means: list[float], intercept: float = 0.0) -> dict:
    """Exact Shapley value attribution for linear/additive scoring models."""
    w = np.asarray(series(weights, "Model weights", 1), dtype=float)
    x = np.asarray(series(feature_values, "Feature values", len(w)), dtype=float)
    m = np.asarray(series(baseline_means, "Baseline means", len(w)), dtype=float)
    if not (len(w) == len(x) == len(m)):
        raise ValueError("weights, feature_values, and baseline_means must have equal length.")
    b = number(intercept, "Intercept")
    phi = w * (x - m)
    fx = b + float(w @ x)
    efx = b + float(w @ m)
    return {
        "prediction": fx,
        "baseline_prediction": efx,
        "shapley_values": phi.tolist(),
        "efficiency_gap": abs((fx - efx) - float(np.sum(phi))),
    }


# ── Domain 24: Forecasting and Probability Mathematics ────────────────────────

def directional_scenario_probabilities(
    expected_return: float | None = None,
    volatility: float | None = None,
    horizon_days: int = 1,
    periods_per_year: int = 252,
    up_threshold: float = 0.005,
    down_threshold: float = -0.005,
) -> dict:
    """Mutually exclusive & exhaustive (bullish, sideways, bearish) normal-log-return probabilities."""
    if expected_return is None or volatility is None:
        return {"status": "PROBABILITY_UNAVAILABLE", "reason": "Calibrated expected_return and positive volatility are required."}
    mu_ann = number(expected_return, "Annualized expected return")
    vol_ann = positive(volatility, "Annualized volatility")
    h = integer(horizon_days, 1, 2520, "Horizon days")
    ppy = integer(periods_per_year, 1, 8784, "Periods per year")
    up = number(up_threshold, "Up threshold")
    dn = number(down_threshold, "Down threshold")
    if dn >= up:
        raise ValueError("Require down_threshold < up_threshold.")

    t = h / ppy
    mu_t = (mu_ann - 0.5 * vol_ann * vol_ann) * t
    sd_t = vol_ann * math.sqrt(t)
    lu, ld = math.log1p(up), math.log1p(dn)
    p_bear = _NORMAL.cdf((ld - mu_t) / sd_t)
    p_bull = 1.0 - _NORMAL.cdf((lu - mu_t) / sd_t)
    p_side = max(0.0, 1.0 - p_bear - p_bull)
    return {
        "status": "model_conditional",
        "bullish_prob": p_bull,
        "sideways_prob": p_side,
        "bearish_prob": p_bear,
        "probability_sum": p_bull + p_side + p_bear,
        "assumptions": "Log-normal return model conditional on supplied drift and volatility.",
    }


def expected_price_range(spot: float, volatility: float, horizon_days: int = 1,
                         periods_per_year: int = 252, confidence: float = 0.68268949,
                         expected_return: float = 0.0) -> dict:
    """Model-conditional expected price interval over horizon_days."""
    s = positive(spot, "Spot price")
    vol = positive(volatility, "Annualized volatility")
    h = integer(horizon_days, 1, 2520, "Horizon days")
    ppy = integer(periods_per_year, 1, 8784, "Periods per year")
    conf = number(confidence, "Confidence")
    mu = number(expected_return, "Annualized expected return")
    if not 0.1 < conf < 0.9999:
        raise ValueError("Confidence must lie in (0.1, 0.9999).")
    t = h / ppy
    z = _NORMAL.inv_cdf(0.5 + 0.5 * conf)
    mu_t = (mu - 0.5 * vol * vol) * t
    sd_t = vol * math.sqrt(t)
    return {
        "spot": s,
        "horizon_days": h,
        "confidence": conf,
        "lower_price": s * math.exp(mu_t - z * sd_t),
        "median_price": s * math.exp(mu_t),
        "upper_price": s * math.exp(mu_t + z * sd_t),
        "assumptions": "Lognormal constant-volatility diffusion conditional on supplied parameters.",
    }


def brier_decomposition_reliability(probabilities: list[float], outcomes: list[float], bins: int = 5) -> dict:
    """Murphy (1973) Brier score decomposition (reliability, resolution, uncertainty) and ECE."""
    ps = np.asarray(series(probabilities, "Probabilities", 5), dtype=float)
    ys = np.asarray(series(outcomes, "Binary outcomes", len(ps)), dtype=float)
    if len(ps) != len(ys) or np.any(ps < 0) or np.any(ps > 1) or np.any((ys != 0) & (ys != 1)):
        raise ValueError("Matched probabilities in [0,1] and binary {0,1} outcomes required.")
    nb = integer(bins, 2, 20, "Bins")
    n = len(ps)
    o_bar = float(np.mean(ys))
    uncertainty = o_bar * (1.0 - o_bar)
    edges = np.linspace(0.0, 1.0, nb + 1)
    reliability = resolution = ece = within_bin_var = 0.0
    diagram = []
    for i in range(nb):
        lo, hi = edges[i], edges[i + 1]
        mask = (ps >= lo) & (ps <= hi if i == nb - 1 else ps < hi)
        cnt = int(np.sum(mask))
        if cnt == 0:
            continue
        mp = float(np.mean(ps[mask]))
        mo = float(np.mean(ys[mask]))
        reliability += (cnt / n) * ((mp - mo) ** 2)
        resolution += (cnt / n) * ((mo - o_bar) ** 2)
        within_bin_var += float(np.sum((ps[mask] - mp) ** 2)) / n
        ece += (cnt / n) * abs(mp - mo)
        diagram.append({"bin": [float(lo), float(hi)], "count": cnt, "mean_prob": mp, "observed_freq": mo})
    brier = float(np.mean((ps - ys) ** 2))
    eps = 1e-12
    log_loss = -float(np.mean(ys * np.log(np.clip(ps, eps, 1 - eps)) + (1 - ys) * np.log(np.clip(1 - ps, eps, 1 - eps))))
    return {
        "brier_score": brier,
        "reliability": reliability,
        "resolution": resolution,
        "uncertainty": uncertainty,
        "within_bin_variance": within_bin_var,
        "decomposition_check": reliability - resolution + uncertainty + within_bin_var,
        "ece": ece,
        "log_loss": log_loss,
        "reliability_bins": diagram,
    }


def platt_scaling(raw_scores: list[float], outcomes: list[float], query_scores: list[float] | None = None) -> dict:
    """Calibrate raw model scores into probabilities via logistic Platt scaling."""
    s = np.asarray(series(raw_scores, "Raw scores", 6), dtype=float)
    y = np.asarray(series(outcomes, "Binary outcomes", len(s)), dtype=float)
    fit = logistic_regression(y.tolist(), [[float(v)] for v in s], l2=1e-4)
    a, b = fit["coefficients"][0], fit["intercept"]
    out = {"slope": a, "intercept": b, "calibrated_train_probs": fit["probabilities"]}
    if query_scores is not None:
        qs = np.asarray(series(query_scores, "Query scores", 1), dtype=float)
        out["calibrated_query_probs"] = (1.0 / (1.0 + np.exp(-np.clip(a * qs + b, -30.0, 30.0)))).tolist()
    return out


def kernel_svm_rbf(
    features: list[list[float]],
    target: list[float],
    gamma: float = 0.5,
    c_reg: float = 1.0,
    query_features: list[list[float]] | None = None,
    max_iter: int = 300,
) -> dict:
    """Dual SMO RBF-kernel Support Vector Machine binary classifier."""
    x = _rect_matrix(features, "Features", max_rows=500, max_cols=64)
    n, d = x.shape
    y_raw = np.asarray(series(target, "Target", n), dtype=float)
    if len(y_raw) != n or n < 4:
        raise ValueError("Target length must match features (>= 4 rows).")
    uniq = set(np.unique(y_raw).tolist())
    if uniq <= {0.0, 1.0}:
        y = np.where(y_raw > 0.5, 1.0, -1.0)
    elif uniq <= {-1.0, 1.0}:
        y = y_raw.copy()
    else:
        raise ValueError("Binary target must use {0, 1} or {-1, +1}.")
    if len(np.unique(y)) < 2:
        raise ValueError("Both classes must be present in target.")
    gam = positive(gamma, "RBF gamma")
    c_val = positive(c_reg, "Regularization C")
    iters = integer(max_iter, 10, 5000, "Max iterations")

    sq_dists = np.sum((x[:, None, :] - x[None, :, :]) ** 2, axis=2)
    k_mat = np.exp(-gam * sq_dists)
    alphas = np.zeros(n, dtype=float)
    b = 0.0
    tol = 1e-4
    for _ in range(iters):
        changed = 0
        for i in range(n):
            f_i = float((alphas * y) @ k_mat[:, i] + b)
            e_i = f_i - y[i]
            if (y[i] * e_i < -tol and alphas[i] < c_val) or (y[i] * e_i > tol and alphas[i] > 0.0):
                j = (i + 1 + (i % max(1, n - 1))) % n
                if j == i:
                    j = (i + 1) % n
                f_j = float((alphas * y) @ k_mat[:, j] + b)
                e_j = f_j - y[j]
                ai_old, aj_old = alphas[i], alphas[j]
                if y[i] != y[j]:
                    lo = max(0.0, aj_old - ai_old)
                    hi = min(c_val, c_val + aj_old - ai_old)
                else:
                    lo = max(0.0, ai_old + aj_old - c_val)
                    hi = min(c_val, ai_old + aj_old)
                if hi - lo < 1e-12:
                    continue
                eta = 2.0 * k_mat[i, j] - k_mat[i, i] - k_mat[j, j]
                if eta >= -1e-12:
                    continue
                aj_new = float(np.clip(aj_old - y[j] * (e_i - e_j) / eta, lo, hi))
                if abs(aj_new - aj_old) < 1e-7:
                    continue
                ai_new = ai_old + y[i] * y[j] * (aj_old - aj_new)
                b1 = b - e_i - y[i] * (ai_new - ai_old) * k_mat[i, i] - y[j] * (aj_new - aj_old) * k_mat[i, j]
                b2 = b - e_j - y[i] * (ai_new - ai_old) * k_mat[i, j] - y[j] * (aj_new - aj_old) * k_mat[j, j]
                if 0.0 < ai_new < c_val:
                    b = float(b1)
                elif 0.0 < aj_new < c_val:
                    b = float(b2)
                else:
                    b = 0.5 * float(b1 + b2)
                alphas[i] = ai_new
                alphas[j] = aj_new
                changed += 1
        if changed == 0:
            break

    margins = (alphas * y) @ k_mat + b
    preds = np.where(margins >= 0.0, 1.0, -1.0)
    acc = float(np.mean(preds == y))
    sv_mask = alphas > 1e-6
    out = {
        "train_accuracy": acc,
        "bias": float(b),
        "support_vector_count": int(np.sum(sv_mask)),
        "alphas": [float(v) for v in alphas],
    }
    if query_features is not None:
        xq = _rect_matrix(query_features, "Query features", max_rows=500, max_cols=d)
        if xq.shape[1] != d:
            raise ValueError("Query feature count must match training features.")
        q_dist = np.sum((xq[:, None, :] - x[None, :, :]) ** 2, axis=2)
        q_k = np.exp(-gam * q_dist)
        q_scores = q_k @ (alphas * y) + b
        out["query_scores"] = [float(v) for v in q_scores]
        out["query_predictions"] = [1 if s >= 0.0 else 0 for s in q_scores]
    return out


def mlp_backprop(
    features: list[list[float]],
    target: list[float],
    hidden_units: int = 8,
    epochs: int = 250,
    learning_rate: float = 0.05,
    query_features: list[list[float]] | None = None,
    seed: int = 42,
) -> dict:
    """One-hidden-layer tanh neural network trained via exact backpropagation."""
    x = _rect_matrix(features, "Features", max_rows=1000, max_cols=64)
    n, d = x.shape
    y = np.asarray(series(target, "Target", n), dtype=float)
    if len(y) != n or n < 4:
        raise ValueError("Target length must match features (>= 4 rows).")
    h_dim = integer(hidden_units, 1, 64, "Hidden units")
    n_ep = integer(epochs, 10, 5000, "Epochs")
    lr = positive(learning_rate, "Learning rate")
    s_val = integer(seed, 0, 2**31 - 1, "Seed")

    mean_x = np.mean(x, axis=0)
    std_x = np.where(np.std(x, axis=0) > 1e-12, np.std(x, axis=0), 1.0)
    xs = (x - mean_x) / std_x

    is_binary = set(np.unique(y).tolist()) <= {0.0, 1.0} and len(np.unique(y)) == 2
    rng = np.random.default_rng(s_val)
    w1 = rng.normal(0.0, math.sqrt(1.0 / d), size=(d, h_dim))
    b1 = np.zeros(h_dim)
    w2 = rng.normal(0.0, math.sqrt(1.0 / h_dim), size=(h_dim, 1))
    b2 = np.zeros(1)
    y_col = y.reshape(-1, 1)

    loss_val = 0.0
    for _ in range(n_ep):
        z1 = xs @ w1 + b1
        a1 = np.tanh(z1)
        z2 = a1 @ w2 + b2
        if is_binary:
            p = 1.0 / (1.0 + np.exp(-np.clip(z2, -30.0, 30.0)))
            eps = 1e-12
            loss_val = float(-np.mean(y_col * np.log(p + eps) + (1.0 - y_col) * np.log(1.0 - p + eps)))
            dz2 = (p - y_col) / n
        else:
            err = z2 - y_col
            loss_val = float(0.5 * np.mean(err ** 2))
            dz2 = err / n
        dw2 = a1.T @ dz2
        db2 = np.sum(dz2, axis=0)
        da1 = dz2 @ w2.T
        dz1 = da1 * (1.0 - a1 * a1)
        dw1 = xs.T @ dz1
        db1 = np.sum(dz1, axis=0)

        w2 -= lr * dw2
        b2 -= lr * db2
        w1 -= lr * dw1
        b1 -= lr * db1

    z1_f = np.tanh(xs @ w1 + b1)
    z2_f = z1_f @ w2 + b2
    grad_norm = float(math.sqrt(np.sum(dw1 ** 2) + np.sum(dw2 ** 2)))
    out: dict = {
        "task": "binary_classification" if is_binary else "regression",
        "final_loss": loss_val,
        "final_grad_norm": grad_norm,
    }
    if is_binary:
        probs = (1.0 / (1.0 + np.exp(-np.clip(z2_f, -30.0, 30.0)))).ravel()
        out["train_accuracy"] = float(np.mean((probs >= 0.5) == (y >= 0.5)))
        out["train_predictions"] = [float(v) for v in probs]
    else:
        preds = z2_f.ravel()
        ss_tot = float(np.sum((y - np.mean(y)) ** 2))
        ss_res = float(np.sum((y - preds) ** 2))
        out["train_r2"] = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 0.0
        out["train_predictions"] = [float(v) for v in preds]

    if query_features is not None:
        xq = _rect_matrix(query_features, "Query features", max_rows=500, max_cols=d)
        if xq.shape[1] != d:
            raise ValueError("Query feature dimension mismatch.")
        xqs = (xq - mean_x) / std_x
        qz2 = (np.tanh(xqs @ w1 + b1) @ w2 + b2).ravel()
        if is_binary:
            qprobs = 1.0 / (1.0 + np.exp(-np.clip(qz2, -30.0, 30.0)))
            out["query_predictions"] = [float(v) for v in qprobs]
        else:
            out["query_predictions"] = [float(v) for v in qz2]
    return out


def scaled_dot_product_attention(
    queries: list[list[float]],
    keys: list[list[float]],
    values: list[list[float]],
) -> dict:
    """Transformer scaled dot-product attention: softmax(Q K^T / sqrt(d_k)) V."""
    q = _rect_matrix(queries, "Queries", max_rows=128, max_cols=128)
    k = _rect_matrix(keys, "Keys", max_rows=128, max_cols=128)
    v = _rect_matrix(values, "Values", max_rows=128, max_cols=128)
    if q.shape[1] != k.shape[1]:
        raise ValueError("Queries and Keys must share key dimension d_k.")
    if k.shape[0] != v.shape[0]:
        raise ValueError("Keys and Values must have the same sequence length.")
    d_k = q.shape[1]
    scores = (q @ k.T) / math.sqrt(float(d_k))
    shifted = scores - np.max(scores, axis=1, keepdims=True)
    exp_s = np.exp(shifted)
    weights = exp_s / np.sum(exp_s, axis=1, keepdims=True)
    output = weights @ v
    return {
        "attention_weights": weights.tolist(),
        "output": output.tolist(),
    }


def gmm_multidim_em(
    data: list[list[float]],
    n_components: int = 2,
    max_iter: int = 100,
    reg_covar: float = 1e-5,
    seed: int = 42,
) -> dict:
    """Multivariate Gaussian Mixture Model fitted via Expectation-Maximization."""
    x = _rect_matrix(data, "Data matrix", max_rows=1000, max_cols=32)
    n, d = x.shape
    k = integer(n_components, 2, min(10, n), "Number of components")
    iters = integer(max_iter, 5, 1000, "Max iterations")
    reg = positive(reg_covar, "Covariance regularization")
    s_val = integer(seed, 0, 2**31 - 1, "Seed")
    rng = np.random.default_rng(s_val)

    idx = rng.choice(n, size=k, replace=False)
    means = x[idx].copy()
    base_cov = np.cov(x.T, ddof=0) if n > 1 else np.eye(d)
    if d == 1:
        base_cov = np.array([[float(base_cov)]])
    covs = np.array([base_cov + reg * np.eye(d) for _ in range(k)])
    weights = np.full(k, 1.0 / k)

    log_lik_hist = []
    resp = np.full((n, k), 1.0 / k)
    const = -0.5 * d * math.log(2.0 * math.pi)
    for _ in range(iters):
        log_prob = np.zeros((n, k))
        for j in range(k):
            cov_j = covs[j] + reg * np.eye(d)
            sign, logdet = np.linalg.slogdet(cov_j)
            if sign <= 0.0:
                cov_j = base_cov + (reg * 10.0) * np.eye(d)
                _, logdet = np.linalg.slogdet(cov_j)
            inv_cov = np.linalg.inv(cov_j)
            diff = x - means[j]
            maha = np.sum((diff @ inv_cov) * diff, axis=1)
            log_prob[:, j] = math.log(max(weights[j], 1e-12)) + const - 0.5 * float(logdet) - 0.5 * maha

        row_max = np.max(log_prob, axis=1, keepdims=True)
        log_sum = row_max + np.log(np.sum(np.exp(log_prob - row_max), axis=1, keepdims=True))
        ll = float(np.sum(log_sum))
        resp = np.exp(log_prob - log_sum)
        if log_lik_hist and abs(ll - log_lik_hist[-1]) < 1e-7:
            log_lik_hist.append(ll)
            break
        log_lik_hist.append(ll)

        nk = np.sum(resp, axis=0)
        for j in range(k):
            if nk[j] < 1e-8:
                continue
            weights[j] = nk[j] / n
            means[j] = (resp[:, j] @ x) / nk[j]
            diff = x - means[j]
            covs[j] = ((diff.T * resp[:, j]) @ diff) / nk[j] + reg * np.eye(d)
        weights /= np.sum(weights)

    n_params = k * (d + d * (d + 1) / 2.0) + (k - 1)
    ll_final = log_lik_hist[-1]
    return {
        "weights": weights.tolist(),
        "means": means.tolist(),
        "covariances": covs.tolist(),
        "log_likelihood": ll_final,
        "aic": float(2.0 * n_params - 2.0 * ll_final),
        "bic": float(n_params * math.log(n) - 2.0 * ll_final),
        "assignments": [int(c) for c in np.argmax(resp, axis=1)],
        "iterations": len(log_lik_hist),
    }


def q_learning_tabular(
    transitions: list[list],
    n_states: int,
    n_actions: int,
    gamma: float = 0.95,
    alpha: float = 0.2,
    epochs: int = 200,
) -> dict:
    """Offline tabular Q-learning TD(0) update over fixed transition tuples."""
    ns = integer(n_states, 2, 100, "Number of states")
    na = integer(n_actions, 1, 32, "Number of actions")
    gam = number(gamma, "Discount gamma")
    lr = positive(alpha, "Learning rate alpha")
    if not 0.0 <= gam < 1.0 or lr > 1.0:
        raise ValueError("Require 0 <= gamma < 1 and 0 < alpha <= 1.")
    n_ep = integer(epochs, 1, 5000, "Epochs")
    if not isinstance(transitions, list) or len(transitions) == 0:
        raise ValueError("transitions must be a non-empty list of [s, a, r, s_next, done].")

    parsed = []
    for row in transitions:
        if not isinstance(row, (list, tuple)) or len(row) < 4:
            raise ValueError("Each transition requires [s, a, reward, s_next, (optional done)].")
        s = integer(row[0], 0, ns - 1, "State")
        a = integer(row[1], 0, na - 1, "Action")
        r = number(row[2], "Reward")
        s_next = integer(row[3], 0, ns - 1, "Next state")
        done = bool(row[4]) if len(row) > 4 else False
        parsed.append((s, a, r, s_next, done))

    q_tab = np.zeros((ns, na), dtype=float)
    max_delta = 0.0
    for _ in range(n_ep):
        max_delta = 0.0
        for s, a, r, s_next, done in parsed:
            target = r if done else r + gam * float(np.max(q_tab[s_next]))
            td_err = target - q_tab[s, a]
            q_tab[s, a] += lr * td_err
            max_delta = max(max_delta, abs(td_err))

    return {
        "q_table": q_tab.tolist(),
        "greedy_policy": [int(v) for v in np.argmax(q_tab, axis=1)],
        "state_values": [float(v) for v in np.max(q_tab, axis=1)],
        "final_max_td_error": max_delta,
    }


def bias_variance_bootstrap(
    x_values: list[float],
    y_values: list[float],
    degrees: list[int] | None = None,
    n_bootstrap: int = 40,
    seed: int = 42,
) -> dict:
    """Empirical Bias^2-Variance decomposition across polynomial degrees via bootstrap."""
    x = np.asarray(series(x_values, "X values", 12), dtype=float)
    y = np.asarray(series(y_values, "Y values", len(x)), dtype=float)
    if len(y) != len(x):
        raise ValueError("x_values and y_values must have equal length.")
    degs = [integer(int(d), 0, 8, "Degree") for d in (degrees or [1, 2, 3])]
    nb = integer(n_bootstrap, 5, 200, "Bootstrap samples")
    s_val = integer(seed, 0, 2**31 - 1, "Seed")
    rng = np.random.default_rng(s_val)

    split = max(4, int(0.75 * len(x)))
    x_tr, y_tr = x[:split], y[:split]
    x_te, y_te = x[split:], y[split:]
    if len(x_te) < 3:
        raise ValueError("Need more samples for holdout split.")
    x_mean = float(np.mean(x_tr))
    x_std = max(float(np.std(x_tr)), 1e-12)
    z_tr = (x_tr - x_mean) / x_std
    z_te = (x_te - x_mean) / x_std

    results = []
    for deg in degs:
        preds = np.zeros((nb, len(z_te)), dtype=float)
        for b in range(nb):
            idx = rng.integers(0, len(z_tr), size=len(z_tr))
            design_tr = np.column_stack([z_tr[idx] ** p for p in range(deg + 1)])
            design_te = np.column_stack([z_te ** p for p in range(deg + 1)])
            coef, _, _, _ = np.linalg.lstsq(design_tr, y_tr[idx], rcond=None)
            preds[b] = design_te @ coef
        mean_pred = np.mean(preds, axis=0)
        bias_sq = float(np.mean((mean_pred - y_te) ** 2))
        var = float(np.mean(np.var(preds, axis=0)))
        mse = float(np.mean((preds - y_te[None, :]) ** 2))
        results.append({
            "degree": deg,
            "mse": mse,
            "bias_squared": bias_sq,
            "variance": var,
            "decomposition_gap": abs(mse - (bias_sq + var)),
        })
    return {"holdout_size": len(x_te), "n_bootstrap": nb, "decomposition": results}


def breakout_reversal_probabilities(
    prices: list[float] | None = None,
    resistance: float | None = None,
    support: float | None = None,
    horizon_bars: int = 10,
) -> dict:
    """Barrier-calibrated breakout/breakdown/sideways probabilities; returns PROBABILITY_UNAVAILABLE if invalid."""
    if prices is None or len(prices) < 20 or (resistance is None and support is None):
        return {
            "status": "PROBABILITY_UNAVAILABLE",
            "reason": "At least 20 historical prices and resistance/support levels are required.",
        }
    px = np.asarray(series(prices, "Prices", 20), dtype=float)
    if np.any(px <= 0.0):
        return {"status": "PROBABILITY_UNAVAILABLE", "reason": "Prices must be strictly positive."}
    s0 = float(px[-1])
    h = integer(horizon_bars, 1, 252, "Horizon bars")
    res = positive(resistance, "Resistance") if resistance is not None else None
    sup = positive(support, "Support") if support is not None else None
    if res is not None and res <= s0:
        return {"status": "PROBABILITY_UNAVAILABLE", "reason": "Resistance must exceed current price."}
    if sup is not None and sup >= s0:
        return {"status": "PROBABILITY_UNAVAILABLE", "reason": "Support must lie below current price."}

    rets = np.diff(np.log(px))
    mu = float(np.mean(rets))
    sigma = float(np.std(rets, ddof=1))
    if sigma <= 1e-12:
        return {"status": "PROBABILITY_UNAVAILABLE", "reason": "Historical volatility is zero."}

    # Monte Carlo calibrated geometric Brownian paths over exact horizon bars for mutually exclusive hitting events
    rng = np.random.default_rng(12345)
    n_paths = 4000
    drift = mu - 0.5 * sigma * sigma
    shocks = rng.normal(drift, sigma, size=(n_paths, h))
    paths = s0 * np.exp(np.cumsum(shocks, axis=1))

    hit_up = 0
    hit_dn = 0
    neither = 0
    for path in paths:
        t_up = int(np.argmax(path >= res)) if res is not None and np.any(path >= res) else h + 1
        t_dn = int(np.argmax(path <= sup)) if sup is not None and np.any(path <= sup) else h + 1
        if t_up <= h and (t_up < t_dn):
            hit_up += 1
        elif t_dn <= h and (t_dn < t_up):
            hit_dn += 1
        elif t_up <= h and t_dn <= h:
            hit_up += 1
        else:
            neither += 1

    p_up = hit_up / n_paths
    p_dn = hit_dn / n_paths
    p_range = neither / n_paths
    rho_lag1 = float(np.corrcoef(rets[:-1], rets[1:])[0, 1]) if len(rets) > 3 and np.std(rets[1:]) > 1e-12 else 0.0
    continuation_bias = max(0.05, min(0.95, 0.5 + 0.5 * rho_lag1))
    return {
        "status": "calibrated",
        "current_price": s0,
        "resistance": res,
        "support": sup,
        "horizon_bars": h,
        "breakout_above_resistance_prob": p_up,
        "breakdown_below_support_prob": p_dn,
        "range_bound_prob": p_range,
        "probability_sum": p_up + p_dn + p_range,
        "trend_continuation_prob": continuation_bias,
        "reversal_prob": 1.0 - continuation_bias,
    }
