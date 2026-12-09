"""Signal processing (causal filters, PSD, Haar wavelets, cross-correlation) and information theory."""

from __future__ import annotations

import math

import numpy as np

from core.financial_analysis import number, series
from core.financial_distributions import integer, positive


def causal_filter(values: list[float], filter_type: str = "lowpass_ema",
                  alpha: float = 0.2, fast_alpha: float = 0.35, slow_alpha: float = 0.08) -> dict:
    """Strictly causal digital filters (zero look-ahead: output[t] uses only values[<=t])."""
    x = np.asarray(series(values, "Signal", 3), dtype=float)
    def _ema(a_val: float) -> np.ndarray:
        a = number(a_val, "EMA smoothing alpha")
        if not 0.0 < a <= 1.0:
            raise ValueError("Smoothing alpha must lie in (0, 1].")
        out = np.empty_like(x)
        out[0] = x[0]
        for t in range(1, len(x)):
            out[t] = a * x[t] + (1.0 - a) * out[t - 1]
        return out

    if filter_type == "lowpass_ema":
        filtered = _ema(alpha)
    elif filter_type == "highpass_ema":
        filtered = x - _ema(alpha)
    elif filter_type == "bandpass_ema":
        if not 0.0 < slow_alpha < fast_alpha <= 1.0:
            raise ValueError("Bandpass requires 0 < slow_alpha < fast_alpha <= 1.")
        filtered = _ema(fast_alpha) - _ema(slow_alpha)
    else:
        raise ValueError("filter_type must be lowpass_ema, highpass_ema, or bandpass_ema.")

    noise = x - filtered
    sig_var = float(np.var(filtered))
    noise_var = float(np.var(noise))
    return {
        "filter_type": filter_type,
        "causal": True,
        "filtered": filtered.tolist(),
        "residual_std": math.sqrt(noise_var),
        "snr_db": 10.0 * math.log10(sig_var / noise_var) if noise_var > 1e-16 and sig_var > 0 else None,
    }


def power_spectral_density(values: list[float], sample_spacing: float = 1.0, segments: int = 1) -> dict:
    """Bartlett/Welch periodogram power spectral density estimate."""
    x = np.asarray(series(values, "Signal", 8), dtype=float)
    dt = positive(sample_spacing, "Sample spacing")
    k = integer(segments, 1, max(1, len(x) // 4), "Segments")
    seg_len = len(x) // k
    psd_acc = None
    for idx in range(k):
        seg = x[idx * seg_len: (idx + 1) * seg_len]
        seg = seg - seg.mean()
        window = np.hanning(seg_len) if seg_len >= 4 else np.ones(seg_len)
        norm = float(np.sum(window * window))
        fft_vals = np.fft.rfft(seg * window)
        p = (np.abs(fft_vals) ** 2) * dt / norm
        if seg_len % 2 == 0:
            p[1:-1] *= 2.0
        else:
            p[1:] *= 2.0
        psd_acc = p if psd_acc is None else (psd_acc + p)
    psd = psd_acc / k
    freqs = np.fft.rfftfreq(seg_len, d=dt)
    return {"frequencies": freqs.tolist(), "psd": psd.tolist(), "segments": k}


def haar_wavelet_transform(values: list[float]) -> dict:
    """Multi-level orthonormal Haar Discrete Wavelet Transform with reconstruction check."""
    x = np.asarray(series(values, "Signal", 4), dtype=float)
    n = len(x)
    pow2 = 1 << (n.bit_length() - 1)
    work = x[:pow2].copy()
    details = []
    cur = work.copy()
    inv_sqrt2 = 1.0 / math.sqrt(2.0)
    while len(cur) >= 2:
        approx = (cur[0::2] + cur[1::2]) * inv_sqrt2
        detail = (cur[0::2] - cur[1::2]) * inv_sqrt2
        details.append(detail.tolist())
        cur = approx
    # Reconstruct to verify energy/invertibility
    rec = cur.copy()
    for detail in reversed(details):
        d_arr = np.asarray(detail, dtype=float)
        up = np.empty(len(rec) * 2, dtype=float)
        up[0::2] = (rec + d_arr) * inv_sqrt2
        up[1::2] = (rec - d_arr) * inv_sqrt2
        rec = up
    return {
        "length_used": pow2,
        "approximation_coeff": cur.tolist(),
        "detail_levels": details,
        "reconstruction_error": float(np.max(np.abs(work - rec))),
    }


def cross_correlation(x_values: list[float], y_values: list[float], max_lag: int = 5) -> dict:
    """Sample cross-correlation Corr(X_{t+lag}, Y_t) for -max_lag..+max_lag."""
    x = np.asarray(series(x_values, "x", 6), dtype=float)
    y = np.asarray(series(y_values, "y", 6), dtype=float)
    if len(x) != len(y):
        raise ValueError("x and y must have equal length.")
    ml = integer(max_lag, 1, min(50, len(x) - 3), "max_lag")
    xc = x - x.mean()
    yc = y - y.mean()
    denom = math.sqrt(float((xc @ xc) * (yc @ yc)))
    if denom <= 1e-16:
        raise ValueError("Cross-correlation undefined for constant signal.")
    lags = []
    for lag in range(-ml, ml + 1):
        if lag < 0:
            val = float(xc[:lag] @ yc[-lag:]) / denom
        elif lag > 0:
            val = float(xc[lag:] @ yc[:-lag]) / denom
        else:
            val = float(xc @ yc) / denom
        lags.append({"lag": lag, "correlation": val})
    return {"lags": lags}


def information_metrics(metric: str, **kwargs) -> dict:
    """KL/JS divergences, differential/permutation/sample entropy, and transfer entropy."""
    if metric in {"kl_divergence", "jensen_shannon"}:
        p = np.asarray(series(kwargs.get("p"), "Distribution P", 2), dtype=float)
        q = np.asarray(series(kwargs.get("q"), "Distribution Q", 2), dtype=float)
        if len(p) != len(q) or np.any(p < 0) or np.any(q < 0):
            raise ValueError("Matched non-negative probability vectors required.")
        if not math.isclose(float(p.sum()), 1.0, abs_tol=1e-6) or not math.isclose(float(q.sum()), 1.0, abs_tol=1e-6):
            raise ValueError("P and Q must each sum to 1.")
        if metric == "kl_divergence":
            if np.any((p > 0) & (q == 0)):
                return {"metric": metric, "bits": math.inf}
            mask = p > 0
            val = float(np.sum(p[mask] * np.log2(p[mask] / q[mask])))
            return {"metric": metric, "bits": max(0.0, val)}
        m = 0.5 * (p + q)
        def _kl(a, b):
            mask = a > 0
            return float(np.sum(a[mask] * np.log2(a[mask] / b[mask])))
        js = 0.5 * _kl(p, m) + 0.5 * _kl(q, m)
        return {"metric": metric, "bits": max(0.0, js)}

    if metric == "permutation_entropy":
        x = np.asarray(series(kwargs.get("values"), "Series", 10), dtype=float)
        order = integer(kwargs.get("order", 3), 2, 6, "Embedding order")
        delay = integer(kwargs.get("delay", 1), 1, 10, "Delay")
        counts: dict[tuple[int, ...], int] = {}
        total = 0
        for i in range(len(x) - (order - 1) * delay):
            window = [x[i + j * delay] for j in range(order)]
            pat = tuple(np.argsort(window, kind="stable").tolist())
            counts[pat] = counts.get(pat, 0) + 1
            total += 1
        probs = np.asarray([c / total for c in counts.values()], dtype=float)
        h = -float(np.sum(probs * np.log2(probs)))
        h_max = math.log2(math.factorial(order))
        return {"metric": metric, "entropy_bits": h, "normalized_entropy": h / h_max if h_max > 0 else 0.0}

    if metric == "sample_entropy":
        x = np.asarray(series(kwargs.get("values"), "Series", 12), dtype=float)
        m = integer(kwargs.get("m", 2), 1, 4, "Template length m")
        sd = float(np.std(x, ddof=1))
        r = positive(kwargs.get("r", 0.2 * sd), "Tolerance r") if sd > 0 else positive(kwargs.get("r", 0.1), "Tolerance r")
        n = len(x)
        def _matches(dim: int) -> int:
            vecs = np.lib.stride_tricks.sliding_window_view(x, dim)
            cnt = 0
            for i in range(len(vecs) - 1):
                dists = np.max(np.abs(vecs[i + 1:] - vecs[i]), axis=1)
                cnt += int(np.sum(dists <= r))
            return cnt
        b = _matches(m)
        a = _matches(m + 1)
        if a == 0 or b == 0:
            return {"metric": metric, "sample_entropy": None, "reason": "Insufficient template matches at tolerance r."}
        return {"metric": metric, "sample_entropy": -math.log(a / b), "m": m, "r": r}

    if metric == "transfer_entropy":
        src = np.asarray(series(kwargs.get("source"), "Source series", 20), dtype=float)
        tgt = np.asarray(series(kwargs.get("target"), "Target series", 20), dtype=float)
        if len(src) != len(tgt):
            raise ValueError("Source and target must have equal length.")
        bins = integer(kwargs.get("bins", 4), 2, 10, "Quantile bins")
        def _digitize(arr: np.ndarray) -> np.ndarray:
            edges = np.quantile(arr, np.linspace(0.0, 1.0, bins + 1))
            edges = np.unique(edges)
            return np.clip(np.digitize(arr, edges[1:-1], right=False), 0, max(1, len(edges) - 2))
        sx = _digitize(src)
        sy = _digitize(tgt)
        triples: dict[tuple[int, int, int], int] = {}
        y_prev_next: dict[tuple[int, int], int] = {}
        y_prev_x: dict[tuple[int, int], int] = {}
        y_prev_only: dict[int, int] = {}
        n = len(src) - 1
        for t in range(n):
            yn, yp, xp = int(sy[t + 1]), int(sy[t]), int(sx[t])
            triples[(yn, yp, xp)] = triples.get((yn, yp, xp), 0) + 1
            y_prev_next[(yn, yp)] = y_prev_next.get((yn, yp), 0) + 1
            y_prev_x[(yp, xp)] = y_prev_x.get((yp, xp), 0) + 1
            y_prev_only[yp] = y_prev_only.get(yp, 0) + 1
        te = 0.0
        for (yn, yp, xp), c_all in triples.items():
            p_all = c_all / n
            p_yn_given_ypxp = c_all / y_prev_x[(yp, xp)]
            p_yn_given_yp = y_prev_next[(yn, yp)] / y_prev_only[yp]
            te += p_all * math.log2(p_yn_given_ypxp / p_yn_given_yp)
        return {"metric": metric, "transfer_entropy_bits": max(0.0, te), "observations": n, "bins": bins}

    if metric == "approximate_entropy":
        x = np.asarray(series(kwargs.get("values"), "Series", 12), dtype=float)
        m = integer(kwargs.get("m", 2), 1, 4, "Embedding m")
        sd = float(np.std(x, ddof=1))
        r = positive(kwargs.get("r", 0.2 * sd), "Tolerance r") if sd > 0 else positive(kwargs.get("r", 0.1), "Tolerance r")
        def _phi(dim: int) -> float:
            vecs = np.lib.stride_tricks.sliding_window_view(x, dim)
            vals = []
            for i in range(len(vecs)):
                c = float(np.mean(np.max(np.abs(vecs - vecs[i]), axis=1) <= r))
                vals.append(math.log(max(c, 1e-12)))
            return float(np.mean(vals))
        return {"metric": metric, "approximate_entropy": max(0.0, _phi(m) - _phi(m + 1)), "m": m, "r": r}

    if metric == "differential_entropy":
        x = np.sort(np.asarray(series(kwargs.get("values"), "Observations", 10), dtype=float))
        n = len(x)
        m = max(1, min(n // 4, int(math.sqrt(n))))
        # Vasicek (1976) m-spacing estimator (nats)
        vals = []
        for i in range(n):
            hi = x[min(n - 1, i + m)]
            lo = x[max(0, i - m)]
            diff = max(float(hi - lo), 1e-12)
            vals.append(math.log((n / (2.0 * m)) * diff))
        return {"metric": metric, "differential_entropy_nats": float(np.mean(vals)), "m": m}

    raise ValueError("Metric must be kl_divergence, jensen_shannon, permutation_entropy, sample_entropy, transfer_entropy, approximate_entropy, or differential_entropy.")


def laplace_z_transform(num_coeffs: list[float], den_coeffs: list[float],
                        eval_points: list[list[float]], kind: str = "z") -> dict:
    """Evaluate rational transfer function H(s) or H(z) = sum(b_k z^-k) / sum(a_k z^-k) and pole stability."""
    b = np.asarray(series(num_coeffs, "Numerator coeffs", 1), dtype=float)
    a = np.asarray(series(den_coeffs, "Denominator coeffs", 1), dtype=float)
    if a[0] == 0.0:
        raise ValueError("Leading denominator coefficient must be non-zero.")
    poles_raw = np.roots(a) if len(a) > 1 else np.array([], dtype=complex)
    if kind == "z":
        stable = bool(np.all(np.abs(poles_raw) < 1.0)) if len(poles_raw) else True
    elif kind == "laplace":
        stable = bool(np.all(np.real(poles_raw) < 0.0)) if len(poles_raw) else True
    else:
        raise ValueError("Transform kind must be 'z' or 'laplace'.")

    evals = []
    for pt in eval_points:
        if not isinstance(pt, (list, tuple)) or len(pt) != 2:
            raise ValueError("Each evaluation point must be [real, imag].")
        s_val = complex(number(pt[0], "Real"), number(pt[1], "Imag"))
        if kind == "z":
            if s_val == 0:
                raise ValueError("Z-transform cannot be evaluated at z=0.")
            num_v = sum(float(c) * (s_val ** (-k)) for k, c in enumerate(b))
            den_v = sum(float(c) * (s_val ** (-k)) for k, c in enumerate(a))
        else:
            num_v = sum(float(c) * (s_val ** (len(b) - 1 - k)) for k, c in enumerate(b))
            den_v = sum(float(c) * (s_val ** (len(a) - 1 - k)) for k, c in enumerate(a))
        if abs(den_v) < 1e-14:
            raise ValueError("Transfer function evaluated at a pole.")
        h_val = num_v / den_v
        evals.append({"real": float(h_val.real), "imag": float(h_val.imag), "magnitude": abs(h_val)})
    return {
        "kind": kind,
        "poles": [{"real": float(p.real), "imag": float(p.imag)} for p in poles_raw],
        "bibo_stable": stable,
        "evaluations": evals,
    }
