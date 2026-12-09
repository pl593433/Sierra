"""Core mathematics: fundamental math, extended linear algebra, calculus/ODE/PDE, and numerical methods."""

from __future__ import annotations

import ast
import cmath
from collections import deque
from dataclasses import dataclass
import heapq
import math
import re
from typing import Callable

import numpy as np

from core.financial_analysis import number, series


# ── Safe AST expression & forward-mode dual-number AD engine ──────────────────

@dataclass(frozen=True)
class _Dual:
    val: float
    der: float = 0.0

    def __add__(self, other):
        o = other if isinstance(other, _Dual) else _Dual(float(other), 0.0)
        return _Dual(self.val + o.val, self.der + o.der)

    def __radd__(self, other):
        return self.__add__(other)

    def __sub__(self, other):
        o = other if isinstance(other, _Dual) else _Dual(float(other), 0.0)
        return _Dual(self.val - o.val, self.der - o.der)

    def __rsub__(self, other):
        o = other if isinstance(other, _Dual) else _Dual(float(other), 0.0)
        return _Dual(o.val - self.val, o.der - self.der)

    def __neg__(self):
        return _Dual(-self.val, -self.der)

    def __pos__(self):
        return self

    def __mul__(self, other):
        o = other if isinstance(other, _Dual) else _Dual(float(other), 0.0)
        return _Dual(self.val * o.val, self.val * o.der + self.der * o.val)

    def __rmul__(self, other):
        return self.__mul__(other)

    def __truediv__(self, other):
        o = other if isinstance(other, _Dual) else _Dual(float(other), 0.0)
        if o.val == 0:
            raise ZeroDivisionError("Division by zero in expression.")
        return _Dual(self.val / o.val, (self.der * o.val - self.val * o.der) / (o.val * o.val))

    def __rtruediv__(self, other):
        o = other if isinstance(other, _Dual) else _Dual(float(other), 0.0)
        return o.__truediv__(self)

    def __pow__(self, other):
        if isinstance(other, _Dual):
            if other.der == 0:
                p = other.val
                val = self.val ** p
                der = 0.0 if p == 0 else p * (self.val ** (p - 1)) * self.der
                return _Dual(val, der)
            if self.val <= 0:
                raise ValueError("Base must be positive when differentiating exponent.")
            val = self.val ** other.val
            der = val * (other.der * math.log(self.val) + other.val * self.der / self.val)
            return _Dual(val, der)
        p = float(other)
        val = self.val ** p
        der = 0.0 if p == 0 else p * (self.val ** (p - 1)) * self.der
        return _Dual(val, der)

    def __rpow__(self, other):
        base = float(other)
        if base <= 0:
            raise ValueError("Base must be positive when differentiating exponent.")
        val = base ** self.val
        return _Dual(val, val * math.log(base) * self.der)


def _d_sin(x):
    return _Dual(math.sin(x.val), math.cos(x.val) * x.der) if isinstance(x, _Dual) else math.sin(x)


def _d_cos(x):
    return _Dual(math.cos(x.val), -math.sin(x.val) * x.der) if isinstance(x, _Dual) else math.cos(x)


def _d_tan(x):
    if isinstance(x, _Dual):
        c = math.cos(x.val)
        return _Dual(math.tan(x.val), x.der / (c * c))
    return math.tan(x)


def _d_exp(x):
    if isinstance(x, _Dual):
        e = math.exp(x.val)
        return _Dual(e, e * x.der)
    return math.exp(x)


def _d_log(x):
    if isinstance(x, _Dual):
        if x.val <= 0:
            raise ValueError("Logarithm requires positive input.")
        return _Dual(math.log(x.val), x.der / x.val)
    if x <= 0:
        raise ValueError("Logarithm requires positive input.")
    return math.log(x)


def _d_sqrt(x):
    if isinstance(x, _Dual):
        if x.val < 0:
            raise ValueError("Square root requires non-negative input.")
        s = math.sqrt(x.val)
        if s == 0:
            raise ZeroDivisionError("Derivative of sqrt(0) is singular.")
        return _Dual(s, x.der / (2.0 * s))
    return math.sqrt(x)


def _d_abs(x):
    if isinstance(x, _Dual):
        return _Dual(abs(x.val), (1.0 if x.val > 0 else -1.0 if x.val < 0 else 0.0) * x.der)
    return abs(x)


def _d_erf(x):
    if isinstance(x, _Dual):
        return _Dual(math.erf(x.val), (2.0 / math.sqrt(math.pi)) * math.exp(-x.val * x.val) * x.der)
    return math.erf(x)


_MATH_FUNCS = {
    "sin": _d_sin, "cos": _d_cos, "tan": _d_tan, "exp": _d_exp,
    "log": _d_log, "ln": _d_log, "sqrt": _d_sqrt, "abs": _d_abs, "erf": _d_erf,
}
_MATH_CONSTS = {"pi": math.pi, "e": math.e}


def _parse_expr(expression: str) -> ast.AST:
    if not isinstance(expression, str) or not 1 <= len(expression) <= 500:
        raise ValueError("Expression must be a non-empty string of at most 500 characters.")
    cleaned = expression.strip().replace("^", "**")
    return ast.parse(cleaned, mode="eval").body


def _eval_ast(node: ast.AST, env: dict):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in _MATH_CONSTS:
            return _MATH_CONSTS[node.id]
        raise ValueError(f"Unknown symbol '{node.id}' in expression.")
    if isinstance(node, ast.UnaryOp):
        val = _eval_ast(node.operand, env)
        if isinstance(node.op, ast.USub):
            return -val
        if isinstance(node.op, ast.UAdd):
            return +val
        raise ValueError("Unsupported unary operator.")
    if isinstance(node, ast.BinOp):
        left = _eval_ast(node.left, env)
        right = _eval_ast(node.right, env)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.Pow):
            return left ** right
        raise ValueError("Unsupported binary operator.")
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn = _MATH_FUNCS.get(node.func.id)
        if fn is None or len(node.args) != 1 or node.keywords:
            raise ValueError(f"Unsupported function call '{node.func.id}'.")
        return fn(_eval_ast(node.args[0], env))
    raise ValueError("Unsupported syntax in mathematical expression.")


def evaluate_expression(expression: str, variables: dict[str, float] | None = None) -> float:
    node = _parse_expr(expression)
    env = {str(k): number(v, f"Variable {k}") for k, v in (variables or {}).items()}
    val = float(_eval_ast(node, env))
    if not math.isfinite(val):
        raise ValueError("Expression evaluated to a non-finite value.")
    return val


# ── Domain 01: Fundamental Mathematics ────────────────────────────────────────

def progression_analysis(kind: str, first_term: float, param: float, terms: int) -> dict:
    """Arithmetic or geometric progression nth term and partial sum."""
    a0 = number(first_term, "First term")
    p = number(param, "Step or ratio")
    if type(terms) is not int or not 1 <= terms <= 10_000:
        raise ValueError("Terms must be an integer in [1, 10000].")
    if kind == "arithmetic":
        nth = a0 + (terms - 1) * p
        total = terms * (a0 + nth) / 2.0
        return {"kind": kind, "nth_term": nth, "partial_sum": total}
    if kind == "geometric":
        nth = a0 * (p ** (terms - 1))
        if p == 1.0:
            total = a0 * terms
        else:
            total = a0 * (1.0 - p ** terms) / (1.0 - p)
        inf_sum = a0 / (1.0 - p) if abs(p) < 1.0 else None
        return {"kind": kind, "nth_term": nth, "partial_sum": total, "infinite_sum": inf_sum}
    raise ValueError("Progression kind must be 'arithmetic' or 'geometric'.")


def polynomial_eval_roots(coefficients: list[float], x: float | None = None) -> dict:
    """Evaluate polynomial (descending powers) and compute derivative and roots."""
    coeffs = [number(c, "Polynomial coefficient") for c in series(coefficients, "Coefficients", 1)]
    if len(coeffs) > 64:
        raise ValueError("Polynomial degree must be at most 63.")
    if coeffs[0] == 0 and len(coeffs) > 1:
        # Trim leading zeros while retaining at least constant term.
        while len(coeffs) > 1 and coeffs[0] == 0:
            coeffs.pop(0)
    deriv = [coeffs[i] * (len(coeffs) - 1 - i) for i in range(len(coeffs) - 1)] or [0.0]
    roots_raw = np.roots(coeffs) if len(coeffs) > 1 else np.array([], dtype=complex)
    roots = [{"real": float(r.real), "imag": float(r.imag)} for r in roots_raw]
    out: dict = {
        "degree": len(coeffs) - 1,
        "derivative_coefficients": deriv,
        "roots": roots,
    }
    if x is not None:
        xv = number(x, "Evaluation point")
        val = 0.0
        for c in coeffs:
            val = val * xv + c
        out["x"] = xv
        out["value"] = val
    return out


def complex_operation(op: str, z1: list[float] | dict, z2: list[float] | dict | None = None) -> dict:
    """Complex arithmetic and polar conversions."""
    def _to_complex(z, label):
        if isinstance(z, dict):
            return complex(number(z.get("real"), label), number(z.get("imag", 0.0), label))
        if isinstance(z, (list, tuple)) and len(z) == 2:
            return complex(number(z[0], label), number(z[1], label))
        raise ValueError(f"{label} must be [real, imag] or {{'real': ..., 'imag': ...}}.")

    a = _to_complex(z1, "z1")
    if op == "polar":
        r, phi = cmath.polar(a)
        return {"magnitude": r, "phase_radians": phi}
    if op in {"exp", "log", "sqrt"}:
        res = getattr(cmath, op)(a)
        return {"real": float(res.real), "imag": float(res.imag)}
    b = _to_complex(z2, "z2")
    if op == "add":
        res = a + b
    elif op == "sub":
        res = a - b
    elif op == "mul":
        res = a * b
    elif op == "div":
        if b == 0:
            raise ValueError("Complex division by zero.")
        res = a / b
    elif op == "pow":
        res = a ** b
    else:
        raise ValueError("Supported complex ops: add, sub, mul, div, pow, polar, exp, log, sqrt.")
    return {"real": float(res.real), "imag": float(res.imag)}


def logic_truth_table(variables: list[str], expression: str) -> dict:
    """Evaluate a propositional logic formula across all 2^n assignments (n <= 8)."""
    if not isinstance(variables, list) or not 1 <= len(variables) <= 8:
        raise ValueError("Supply 1–8 boolean variable names.")
    vars_clean = [str(v).strip() for v in variables]
    if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", v) for v in vars_clean):
        raise ValueError("Variable names must be valid identifiers.")
    # Parse boolean operators using Python AST with safe bitwise/boolean nodes.
    expr_py = expression.strip()
    expr_py = expr_py.replace("!", " not ").replace("&&", " and ").replace("||", " or ")
    node = ast.parse(expr_py, mode="eval").body

    def _eval_bool(n: ast.AST, env: dict[str, bool]) -> bool:
        if isinstance(n, ast.Constant) and isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.Name) and n.id in env:
            return env[n.id]
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            return not _eval_bool(n.operand, env)
        if isinstance(n, ast.BoolOp):
            vals = [_eval_bool(v, env) for v in n.values]
            return all(vals) if isinstance(n.op, ast.And) else any(vals)
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitXor):
            return _eval_bool(n.left, env) ^ _eval_bool(n.right, env)
        raise ValueError("Use boolean variables, and, or, not, ^ (xor).")

    rows = []
    true_count = 0
    for mask in range(1 << len(vars_clean)):
        env = {var: bool((mask >> (len(vars_clean) - 1 - i)) & 1) for i, var in enumerate(vars_clean)}
        out = _eval_bool(node, env)
        true_count += int(out)
        rows.append({**env, "result": out})
    return {
        "variables": vars_clean,
        "rows": rows,
        "tautology": true_count == len(rows),
        "contradiction": true_count == 0,
        "satisfiable": true_count > 0,
    }


def graph_analysis(
    nodes: list[str],
    edges: list[list],
    source: str,
    target: str | None = None,
    directed: bool = False,
) -> dict:
    """Dijkstra shortest paths, BFS reachability, and DAG topological order."""
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= 512:
        raise ValueError("Supply 1–512 graph nodes.")
    node_set = {str(n) for n in nodes}
    if str(source) not in node_set:
        raise ValueError("Source node must be in nodes.")
    adj: dict[str, list[tuple[str, float]]] = {n: [] for n in node_set}
    indeg: dict[str, int] = {n: 0 for n in node_set}
    for edge in edges:
        if not isinstance(edge, (list, tuple)) or len(edge) not in (2, 3):
            raise ValueError("Each edge must be [u, v] or [u, v, weight].")
        u, v = str(edge[0]), str(edge[1])
        w = float(number(edge[2], "Edge weight")) if len(edge) == 3 else 1.0
        if u not in node_set or v not in node_set or w < 0:
            raise ValueError("Edges must reference valid nodes with non-negative weights.")
        adj[u].append((v, w))
        indeg[v] += 1
        if not directed:
            adj[v].append((u, w))

    dist = {n: math.inf for n in node_set}
    parent: dict[str, str | None] = {str(source): None}
    dist[str(source)] = 0.0
    pq = [(0.0, str(source))]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist[u]:
            continue
        for v, w in adj[u]:
            nd = d + w
            if nd < dist[v]:
                dist[v] = nd
                parent[v] = u
                heapq.heappush(pq, (nd, v))

    out: dict = {
        "source": str(source),
        "directed": bool(directed),
        "distances": {k: (v if math.isfinite(v) else None) for k, v in sorted(dist.items())},
        "reachable": sorted(k for k, v in dist.items() if math.isfinite(v)),
    }
    if target is not None:
        t = str(target)
        if t not in node_set:
            raise ValueError("Target node must be in nodes.")
        path = []
        if math.isfinite(dist[t]):
            cur: str | None = t
            while cur is not None:
                path.append(cur)
                cur = parent.get(cur)
            path.reverse()
        out["target"] = t
        out["target_distance"] = dist[t] if math.isfinite(dist[t]) else None
        out["shortest_path"] = path

    if directed:
        q = deque(sorted(n for n, d in indeg.items() if d == 0))
        topo = []
        indeg_copy = dict(indeg)
        while q:
            u = q.popleft()
            topo.append(u)
            for v, _ in adj[u]:
                indeg_copy[v] -= 1
                if indeg_copy[v] == 0:
                    q.append(v)
        out["is_dag"] = len(topo) == len(node_set)
        if out["is_dag"]:
            out["topological_order"] = topo
    return out


def linear_recurrence(coefficients: list[float], initial_terms: list[float], n: int) -> dict:
    """Compute terms x_0..x_n for x_k = sum_i c_i * x_{k-1-i}."""
    coeffs = [number(c, "Recurrence coefficient") for c in series(coefficients, "Coefficients", 1)]
    init = [number(v, "Initial term") for v in series(initial_terms, "Initial terms", len(coeffs))]
    if len(init) != len(coeffs):
        raise ValueError("Initial terms length must match recurrence order.")
    if type(n) is not int or not 0 <= n <= 500:
        raise ValueError("Target index n must be in [0, 500].")
    seq = list(init)
    order = len(coeffs)
    for k in range(order, n + 1):
        val = math.fsum(coeffs[i] * seq[k - 1 - i] for i in range(order))
        if not math.isfinite(val):
            raise ValueError("Recurrence overflowed floating-point bounds.")
        seq.append(val)
    return {"n": n, "value": seq[n], "terms": seq[: min(len(seq), 100)]}


# ── Domain 02: Extended Linear Algebra ────────────────────────────────────────

def _rect_matrix(values, label="Matrix", max_rows=256, max_cols=64) -> np.ndarray:
    if not isinstance(values, list) or not 1 <= len(values) <= max_rows:
        raise ValueError(f"{label} requires 1–{max_rows} rows.")
    width = len(values[0]) if isinstance(values[0], list) else 0
    if not 1 <= width <= max_cols or any(not isinstance(row, list) or len(row) != width for row in values):
        raise ValueError(f"{label} must be rectangular with 1–{max_cols} columns.")
    return np.asarray([[number(v, label) for v in row] for row in values], dtype=float)


def covariance_shrinkage(returns: list[list[float]], target: str = "identity") -> dict:
    """Ledoit-Wolf (2004) analytical shrinkage of sample covariance matrix."""
    x = _rect_matrix(returns, "Returns matrix", max_rows=2000, max_cols=64)
    t, n = x.shape
    if t < 3 or n < 2:
        raise ValueError("Require at least 3 observations and 2 assets.")
    xc = x - x.mean(axis=0, keepdims=True)
    sample = (xc.T @ xc) / t
    mu = float(np.trace(sample)) / n
    if target == "identity":
        prior = mu * np.eye(n)
    elif target == "constant_correlation":
        sd = np.sqrt(np.maximum(np.diag(sample), 1e-16))
        corr = sample / np.outer(sd, sd)
        r_bar = (float(corr.sum()) - n) / (n * (n - 1))
        prior = r_bar * np.outer(sd, sd)
        np.fill_diagonal(prior, np.diag(sample))
    else:
        raise ValueError("Shrinkage target must be 'identity' or 'constant_correlation'.")

    delta2 = float(np.sum((sample - prior) ** 2)) / n
    # Estimate pi (asymptotic variance of sample covariance entries)
    phi_mat = np.zeros((n, n), dtype=float)
    for row in xc:
        outer = np.outer(row, row) - sample
        phi_mat += outer * outer
    pi_hat = float(phi_mat.sum()) / (t * t * n)
    shrinkage = 0.0 if delta2 <= 1e-18 else min(1.0, max(0.0, pi_hat / delta2))
    shrunk = shrinkage * prior + (1.0 - shrinkage) * sample
    shrunk = 0.5 * (shrunk + shrunk.T)
    return {
        "shrinkage_intensity": shrinkage,
        "target": target,
        "shrunk_covariance": shrunk.tolist(),
        "sample_covariance": sample.tolist(),
        "min_eigenvalue": float(np.min(np.linalg.eigvalsh(shrunk))),
    }


def nearest_psd(matrix: list[list[float]], unit_diagonal: bool = False, tol: float = 1e-10, max_iter: int = 100) -> dict:
    """Higham (2002) alternating projections to nearest positive semidefinite matrix."""
    a = _rect_matrix(matrix, "Matrix", max_rows=64, max_cols=64)
    if a.shape[0] != a.shape[1]:
        raise ValueError("Matrix must be square.")
    sym = 0.5 * (a + a.T)
    if not unit_diagonal:
        vals, vecs = np.linalg.eigh(sym)
        clipped = np.maximum(vals, 0.0)
        psd = vecs @ np.diag(clipped) @ vecs.T
        psd = 0.5 * (psd + psd.T)
        return {
            "nearest_psd": psd.tolist(),
            "frobenius_distance": float(np.linalg.norm(sym - psd, "fro")),
            "min_eigenvalue": float(np.min(np.linalg.eigvalsh(psd))),
            "iterations": 1,
            "converged": True,
        }
    y = sym.copy()
    ds = np.zeros_like(sym)
    converged = False
    iters = 0
    for it in range(1, max_iter + 1):
        iters = it
        r = y - ds
        vals, vecs = np.linalg.eigh(0.5 * (r + r.T))
        x = vecs @ np.diag(np.maximum(vals, 0.0)) @ vecs.T
        ds = x - r
        y_next = 0.5 * (x + x.T)
        np.fill_diagonal(y_next, 1.0)
        if np.linalg.norm(y_next - y, "fro") <= tol * max(1.0, np.linalg.norm(y_next, "fro")):
            y = y_next
            converged = True
            break
        y = y_next
    vals, vecs = np.linalg.eigh(0.5 * (y + y.T))
    y = vecs @ np.diag(np.maximum(vals, 0.0)) @ vecs.T
    y = 0.5 * (y + y.T)
    return {
        "nearest_psd": y.tolist(),
        "frobenius_distance": float(np.linalg.norm(sym - y, "fro")),
        "min_eigenvalue": float(np.min(np.linalg.eigvalsh(y))),
        "iterations": iters,
        "converged": converged,
    }


def linear_algebra_ext(operation: str, matrix: list[list[float]], other: list[list[float]] | None = None,
                       vector: list[float] | None = None, k: int | None = None, seed: int = 0) -> dict:
    """Extended linear algebra diagnostics, decompositions, PCA, and FastICA."""
    a = _rect_matrix(matrix, "Matrix", max_rows=512, max_cols=64)
    if operation == "diagnostics":
        s = np.linalg.svd(a, compute_uv=False)
        tol = max(a.shape) * np.finfo(float).eps * (s[0] if len(s) else 1.0)
        rank = int(np.sum(s > tol))
        out = {
            "shape": list(a.shape),
            "rank": rank,
            "nullity": a.shape[1] - rank,
            "frobenius_norm": float(np.linalg.norm(a, "fro")),
            "l1_norm": float(np.linalg.norm(a, 1)),
            "linf_norm": float(np.linalg.norm(a, np.inf)),
            "spectral_norm": float(s[0]) if len(s) else 0.0,
            "condition_number": float(s[0] / s[-1]) if len(s) and s[-1] > 0 else math.inf,
        }
        if a.shape[0] == a.shape[1]:
            out["determinant"] = float(np.linalg.det(a))
            out["trace"] = float(np.trace(a))
        return out
    if operation == "pseudoinverse":
        pinv = np.linalg.pinv(a)
        resid = float(np.linalg.norm(a @ pinv @ a - a, "fro"))
        return {"pseudoinverse": pinv.tolist(), "reconstruction_error": resid}
    if operation == "lu":
        if a.shape[0] != a.shape[1]:
            raise ValueError("LU decomposition requires a square matrix.")
        n = a.shape[0]
        u = a.copy()
        l = np.eye(n)
        p = np.eye(n)
        for i in range(n):
            piv = i + int(np.argmax(np.abs(u[i:, i])))
            if piv != i:
                u[[i, piv]] = u[[piv, i]]
                p[[i, piv]] = p[[piv, i]]
                if i > 0:
                    l[[i, piv], :i] = l[[piv, i], :i]
            if abs(u[i, i]) > 1e-14:
                for j in range(i + 1, n):
                    factor = u[j, i] / u[i, i]
                    l[j, i] = factor
                    u[j, i:] -= factor * u[i, i:]
        return {"P": p.tolist(), "L": l.tolist(), "U": u.tolist(),
                "reconstruction_error": float(np.linalg.norm(p @ a - l @ u, "fro"))}
    if operation == "eigen_general":
        if a.shape[0] != a.shape[1]:
            raise ValueError("General eigendecomposition requires a square matrix.")
        vals, vecs = np.linalg.eig(a)
        return {
            "eigenvalues": [{"real": float(v.real), "imag": float(v.imag)} for v in vals],
            "eigenvector_columns_real": vecs.real.tolist(),
            "eigenvector_columns_imag": vecs.imag.tolist(),
        }
    if operation == "project":
        b = np.asarray([number(v, "Target vector") for v in series(vector, "Vector", a.shape[0])], dtype=float)
        if len(b) != a.shape[0]:
            raise ValueError("Vector length must match matrix row count.")
        q, _ = np.linalg.qr(a, mode="reduced")
        proj = q @ (q.T @ b)
        return {"projection": proj.tolist(), "residual_norm": float(np.linalg.norm(b - proj))}
    if operation == "pca":
        if a.shape[0] < 2:
            raise ValueError("PCA requires at least 2 sample rows.")
        centered = a - a.mean(axis=0, keepdims=True)
        u, s, vh = np.linalg.svd(centered, full_matrices=False)
        n_comp = min(a.shape[1], int(k)) if k is not None else a.shape[1]
        if n_comp < 1:
            raise ValueError("Components k must be >= 1.")
        var = (s ** 2) / (a.shape[0] - 1)
        tot = float(var.sum()) or 1.0
        return {
            "components": vh[:n_comp].tolist(),
            "explained_variance": var[:n_comp].tolist(),
            "explained_variance_ratio": (var[:n_comp] / tot).tolist(),
            "scores": (u[:, :n_comp] * s[:n_comp]).tolist(),
        }
    if operation == "ica":
        if a.shape[0] < 4:
            raise ValueError("ICA requires at least 4 sample rows.")
        n_comp = min(a.shape[1], int(k)) if k is not None else a.shape[1]
        xc = a - a.mean(axis=0, keepdims=True)
        cov = np.cov(xc, rowvar=False)
        vals, vecs = np.linalg.eigh(cov)
        vals = np.maximum(vals, 1e-12)
        order = np.argsort(-vals)[:n_comp]
        whitening = np.diag(1.0 / np.sqrt(vals[order])) @ vecs[:, order].T
        xw = (whitening @ xc.T)  # (n_comp, T)
        rng = np.random.default_rng(int(seed))
        w = rng.standard_normal((n_comp, n_comp))
        # Symmetric decorrelation
        u_w, _, vt_w = np.linalg.svd(w)
        w = u_w @ vt_w
        converged = False
        iters = 0
        for it in range(1, 201):
            iters = it
            wx = w @ xw
            g = np.tanh(wx)
            g_prime = (1.0 - g * g).mean(axis=1)
            w_new = (g @ xw.T) / xw.shape[1] - np.diag(g_prime) @ w
            u_s, s_s, vt_s = np.linalg.svd(w_new)
            w_new = (u_s @ np.diag(1.0 / np.maximum(s_s, 1e-12)) @ u_s.T) @ w_new
            lim = float(np.max(np.abs(np.abs(np.diag(w_new @ w.T)) - 1.0)))
            w = w_new
            if lim < 1e-6:
                converged = True
                break
        sources = (w @ xw).T
        return {
            "unmixing_matrix": (w @ whitening).tolist(),
            "sources": sources.tolist(),
            "iterations": iters,
            "converged": converged,
        }
    raise ValueError("Choose diagnostics, pseudoinverse, lu, eigen_general, project, pca, or ica.")


# ── Domain 03: Calculus, Autodiff, Symbolic Derivatives, ODEs & PDEs ──────────

def autodiff(expression: str, variables: dict[str, float]) -> dict:
    """Exact forward-mode dual-number value and gradient at variables."""
    if not isinstance(variables, dict) or not variables:
        raise ValueError("Provide a non-empty dict of variable values.")
    node = _parse_expr(expression)
    clean_vars = {str(k): number(v, f"Variable {k}") for k, v in variables.items()}
    value = float(_eval_ast(node, clean_vars))
    gradient: dict[str, float] = {}
    for target_var in clean_vars:
        env = {
            k: (_Dual(v, 1.0) if k == target_var else _Dual(v, 0.0))
            for k, v in clean_vars.items()
        }
        res = _eval_ast(node, env)
        gradient[target_var] = float(res.der if isinstance(res, _Dual) else 0.0)
    return {"value": value, "gradient": gradient, "method": "forward_dual_autodiff"}


def _sym_diff(node: ast.AST, var: str) -> ast.AST:
    def num(v: float) -> ast.Constant:
        return ast.Constant(value=v)

    if isinstance(node, ast.Constant):
        return num(0.0)
    if isinstance(node, ast.Name):
        return num(1.0 if node.id == var else 0.0)
    if isinstance(node, ast.UnaryOp):
        d = _sym_diff(node.operand, var)
        return ast.UnaryOp(op=node.op, operand=d)
    if isinstance(node, ast.BinOp):
        u, v = node.left, node.right
        du, dv = _sym_diff(u, var), _sym_diff(v, var)
        if isinstance(node.op, (ast.Add, ast.Sub)):
            return ast.BinOp(left=du, op=node.op, right=dv)
        if isinstance(node.op, ast.Mult):
            return ast.BinOp(
                left=ast.BinOp(left=du, op=ast.Mult(), right=v),
                op=ast.Add(),
                right=ast.BinOp(left=u, op=ast.Mult(), right=dv),
            )
        if isinstance(node.op, ast.Div):
            num_expr = ast.BinOp(
                left=ast.BinOp(left=du, op=ast.Mult(), right=v),
                op=ast.Sub(),
                right=ast.BinOp(left=u, op=ast.Mult(), right=dv),
            )
            den_expr = ast.BinOp(left=v, op=ast.Pow(), right=num(2.0))
            return ast.BinOp(left=num_expr, op=ast.Div(), right=den_expr)
        if isinstance(node.op, ast.Pow) and isinstance(v, ast.Constant) and isinstance(v.value, (int, float)):
            p = float(v.value)
            if p == 0:
                return num(0.0)
            term = ast.BinOp(left=num(p), op=ast.Mult(),
                             right=ast.BinOp(left=u, op=ast.Pow(), right=num(p - 1.0)))
            return ast.BinOp(left=term, op=ast.Mult(), right=du)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and len(node.args) == 1:
        fn = node.func.id
        u = node.args[0]
        du = _sym_diff(u, var)
        if fn == "sin":
            outer = ast.Call(func=ast.Name(id="cos", ctx=ast.Load()), args=[u], keywords=[])
        elif fn == "cos":
            outer = ast.UnaryOp(op=ast.USub(), operand=ast.Call(func=ast.Name(id="sin", ctx=ast.Load()), args=[u], keywords=[]))
        elif fn == "exp":
            outer = ast.Call(func=ast.Name(id="exp", ctx=ast.Load()), args=[u], keywords=[])
        elif fn in {"log", "ln"}:
            outer = ast.BinOp(left=num(1.0), op=ast.Div(), right=u)
        elif fn == "sqrt":
            outer = ast.BinOp(left=num(0.5), op=ast.Div(),
                              right=ast.Call(func=ast.Name(id="sqrt", ctx=ast.Load()), args=[u], keywords=[]))
        else:
            raise ValueError(f"Symbolic derivative unsupported for '{fn}'.")
        return ast.BinOp(left=outer, op=ast.Mult(), right=du)
    raise ValueError("Expression form unsupported for symbolic differentiation.")


def _simplify_ast(node: ast.AST) -> ast.AST:
    def is_zero(n):
        return isinstance(n, ast.Constant) and n.value == 0

    def is_one(n):
        return isinstance(n, ast.Constant) and n.value == 1

    if isinstance(node, ast.UnaryOp):
        op = _simplify_ast(node.operand)
        if isinstance(node.op, ast.UAdd):
            return op
        if isinstance(node.op, ast.USub) and is_zero(op):
            return ast.Constant(value=0)
        return ast.UnaryOp(op=node.op, operand=op)
    if isinstance(node, ast.BinOp):
        l = _simplify_ast(node.left)
        r = _simplify_ast(node.right)
        if isinstance(l, ast.Constant) and isinstance(r, ast.Constant):
            try:
                val = _eval_ast(ast.BinOp(left=l, op=node.op, right=r), {})
                return ast.Constant(value=int(val) if val == int(val) else val)
            except Exception:
                pass
        if isinstance(node.op, ast.Add):
            if is_zero(l): return r
            if is_zero(r): return l
        elif isinstance(node.op, ast.Sub):
            if is_zero(r): return l
            if is_zero(l): return ast.UnaryOp(op=ast.USub(), operand=r)
        elif isinstance(node.op, ast.Mult):
            if is_zero(l) or is_zero(r): return ast.Constant(value=0)
            if is_one(l): return r
            if is_one(r): return l
        elif isinstance(node.op, ast.Div):
            if is_zero(l): return ast.Constant(value=0)
            if is_one(r): return l
        elif isinstance(node.op, ast.Pow):
            if is_zero(r): return ast.Constant(value=1)
            if is_one(r): return l
        return ast.BinOp(left=l, op=node.op, right=r)
    if isinstance(node, ast.Call):
        return ast.Call(func=node.func, args=[_simplify_ast(a) for a in node.args], keywords=[])
    return node


def symbolic_derivative(expression: str, variable: str = "x") -> dict:
    """Differentiate elementary AST expression symbolically."""
    node = _parse_expr(expression)
    deriv = _simplify_ast(_sym_diff(node, variable))
    return {"variable": variable, "derivative_expression": ast.unparse(ast.Expression(body=deriv))}


def numerical_calculus(
    operation: str,
    expressions: str | list[str],
    variables: dict[str, float],
    direction: dict[str, float] | None = None,
    step: float = 1e-5,
) -> dict:
    """Compute gradient, directional derivative, Jacobian, or Hessian."""
    h = number(step, "Finite-difference step")
    if not 1e-9 <= h <= 1e-1:
        raise ValueError("Step h must lie in [1e-9, 1e-1].")
    pts = {str(k): number(v, f"Variable {k}") for k, v in variables.items()}
    names = list(pts.keys())
    if not names:
        raise ValueError("Provide at least one variable.")

    if operation == "jacobian":
        exprs = [expressions] if isinstance(expressions, str) else list(expressions)
        jac = []
        vals = []
        for expr in exprs:
            vals.append(evaluate_expression(expr, pts))
            row = []
            for name in names:
                p_hi, p_lo = dict(pts), dict(pts)
                p_hi[name] += h
                p_lo[name] -= h
                row.append((evaluate_expression(expr, p_hi) - evaluate_expression(expr, p_lo)) / (2 * h))
            jac.append(row)
        return {"values": vals, "jacobian": jac, "variables": names}

    if not isinstance(expressions, str):
        raise ValueError("Provide a single scalar expression.")
    if operation == "gradient":
        return autodiff(expressions, pts)
    if operation == "directional_derivative":
        if not direction or set(direction.keys()) != set(names):
            raise ValueError("Direction vector must match variables.")
        dvec = np.asarray([number(direction[k], k) for k in names], dtype=float)
        norm = float(np.linalg.norm(dvec))
        if norm == 0:
            raise ValueError("Direction vector must be non-zero.")
        unit = dvec / norm
        ad = autodiff(expressions, pts)
        grad = np.asarray([ad["gradient"][k] for k in names], dtype=float)
        return {"value": ad["value"], "directional_derivative": float(grad @ unit), "unit_direction": unit.tolist()}
    if operation == "hessian":
        n = len(names)
        f0 = evaluate_expression(expressions, pts)
        hess = np.zeros((n, n), dtype=float)
        for i in range(n):
            p_hi, p_lo = dict(pts), dict(pts)
            p_hi[names[i]] += h
            p_lo[names[i]] -= h
            hess[i, i] = (evaluate_expression(expressions, p_hi) - 2.0 * f0 + evaluate_expression(expressions, p_lo)) / (h * h)
            for j in range(i + 1, n):
                pp, pm, mp, mm = dict(pts), dict(pts), dict(pts), dict(pts)
                pp[names[i]] += h; pp[names[j]] += h
                pm[names[i]] += h; pm[names[j]] -= h
                mp[names[i]] -= h; mp[names[j]] += h
                mm[names[i]] -= h; mm[names[j]] -= h
                val = (
                    evaluate_expression(expressions, pp)
                    - evaluate_expression(expressions, pm)
                    - evaluate_expression(expressions, mp)
                    + evaluate_expression(expressions, mm)
                ) / (4.0 * h * h)
                hess[i, j] = hess[j, i] = val
        return {"value": f0, "hessian": hess.tolist(), "variables": names}
    raise ValueError("Choose gradient, directional_derivative, jacobian, or hessian.")


def solve_ode(
    expression: str,
    y0: float,
    t0: float,
    t1: float,
    steps: int = 100,
    method: str = "rk4",
    tol: float = 1e-8,
) -> dict:
    """Solve y'(t) = f(t, y) via Euler, RK4, or adaptive RK45 (Dormand-Prince)."""
    y = number(y0, "Initial value y0")
    t_start, t_end = number(t0, "t0"), number(t1, "t1")
    if t_end <= t_start:
        raise ValueError("Require t1 > t0.")
    if type(steps) is not int or not 1 <= steps <= 20_000:
        raise ValueError("Steps must be an integer in [1, 20000].")
    node = _parse_expr(expression)

    def f(tv: float, yv: float) -> float:
        return float(_eval_ast(node, {"t": tv, "y": yv}))

    ts = [t_start]
    ys = [y]
    if method == "euler":
        dt = (t_end - t_start) / steps
        t = t_start
        for _ in range(steps):
            y = y + dt * f(t, y)
            t += dt
            ts.append(t); ys.append(y)
        return {"method": "euler", "t": ts, "y": ys, "final_y": y, "steps": steps, "converged": True}
    if method == "rk4":
        dt = (t_end - t_start) / steps
        t = t_start
        for _ in range(steps):
            k1 = f(t, y)
            k2 = f(t + 0.5 * dt, y + 0.5 * dt * k1)
            k3 = f(t + 0.5 * dt, y + 0.5 * dt * k2)
            k4 = f(t + dt, y + dt * k3)
            y = y + (dt / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4)
            t += dt
            ts.append(t); ys.append(y)
        return {"method": "rk4", "t": ts, "y": ys, "final_y": y, "steps": steps, "converged": True}
    if method == "rk45":
        tol = number(tol, "Tolerance")
        if not 1e-13 <= tol <= 1e-1:
            raise ValueError("Tolerance must lie in [1e-13, 1e-1].")
        t = t_start
        h = (t_end - t_start) / steps
        max_err = 0.0
        accepted = 0
        for _ in range(25_000):
            if t >= t_end - 1e-14:
                break
            h = min(h, t_end - t)
            k1 = f(t, y)
            k2 = f(t + 0.2 * h, y + 0.2 * h * k1)
            k3 = f(t + 0.3 * h, y + h * (3 / 40 * k1 + 9 / 40 * k2))
            k4 = f(t + 0.6 * h, y + h * (0.3 * k1 - 0.9 * k2 + 1.2 * k3))
            k5 = f(t + h, y + h * (-11 / 54 * k1 + 2.5 * k2 - 70 / 27 * k3 + 35 / 27 * k4))
            k6 = f(t + 0.875 * h, y + h * (1631 / 55296 * k1 + 175 / 512 * k2 + 575 / 13824 * k3 + 44275 / 110592 * k4 + 253 / 4096 * k5))
            y5 = y + h * (37 / 378 * k1 + 250 / 621 * k3 + 125 / 594 * k4 + 512 / 1771 * k6)
            y4 = y + h * (2825 / 27648 * k1 + 18575 / 48384 * k3 + 13525 / 55296 * k4 + 277 / 14336 * k5 + 0.25 * k6)
            err = abs(y5 - y4)
            scale = tol * max(1.0, abs(y5))
            if err <= scale or h <= 1e-12:
                t += h
                y = y5
                accepted += 1
                max_err = max(max_err, err)
                ts.append(t); ys.append(y)
            factor = 0.9 * (scale / max(err, 1e-30)) ** 0.2
            h = max(1e-12, min(t_end - t_start, h * min(4.0, max(0.2, factor))))
        return {
            "method": "rk45", "t": ts, "y": ys, "final_y": y,
            "accepted_steps": accepted, "max_step_error": max_err,
            "tolerance": tol, "converged": abs(t - t_end) <= 1e-10,
        }
    raise ValueError("ODE method must be 'euler', 'rk4', or 'rk45'.")


def _thomas_solve(lower: np.ndarray, diag: np.ndarray, upper: np.ndarray, rhs: np.ndarray) -> np.ndarray:
    n = len(diag)
    c = np.zeros(n - 1, dtype=float)
    d = np.zeros(n, dtype=float)
    b = diag.astype(float).copy()
    r = rhs.astype(float).copy()
    c[0] = upper[0] / b[0]
    d[0] = r[0] / b[0]
    for i in range(1, n - 1):
        denom = b[i] - lower[i - 1] * c[i - 1]
        c[i] = upper[i] / denom
        d[i] = (r[i] - lower[i - 1] * d[i - 1]) / denom
    d[n - 1] = (r[n - 1] - lower[n - 2] * d[n - 2]) / (b[n - 1] - lower[n - 2] * c[n - 2])
    x = np.zeros(n, dtype=float)
    x[n - 1] = d[n - 1]
    for i in range(n - 2, -1, -1):
        x[i] = d[i] - c[i] * x[i + 1]
    return x


def heat_equation_crank_nicolson(
    initial_u: list[float],
    alpha: float,
    length: float,
    t_final: float,
    nt: int = 50,
    left_bc: float = 0.0,
    right_bc: float = 0.0,
) -> dict:
    """Solve 1D heat/diffusion equation u_t = alpha u_xx via Crank-Nicolson."""
    u = np.asarray(series(initial_u, "Initial grid u", 5), dtype=float)
    alpha_v = number(alpha, "Diffusivity alpha")
    L = number(length, "Domain length")
    tf = number(t_final, "Final time")
    if alpha_v <= 0 or L <= 0 or tf <= 0:
        raise ValueError("Require positive alpha, length, and t_final.")
    if type(nt) is not int or not 1 <= nt <= 5000:
        raise ValueError("Time steps nt must be in [1, 5000].")
    nx = len(u)
    dx = L / (nx - 1)
    dt = tf / nt
    r = alpha_v * dt / (dx * dx)
    m = nx - 2
    a_diag = np.full(m, 1.0 + r)
    a_sub = np.full(m - 1, -0.5 * r)
    a_sup = np.full(m - 1, -0.5 * r)

    u[0], u[-1] = float(left_bc), float(right_bc)
    for _ in range(nt):
        rhs = 0.5 * r * u[:-2] + (1.0 - r) * u[1:-1] + 0.5 * r * u[2:]
        rhs[0] += 0.5 * r * left_bc
        rhs[-1] += 0.5 * r * right_bc
        u[1:-1] = _thomas_solve(a_sub, a_diag, a_sup, rhs)
    return {
        "u": u.tolist(),
        "dx": dx,
        "dt": dt,
        "mesh_ratio_r": r,
        "method": "crank_nicolson",
        "unconditionally_stable": True,
    }


# ── Domain 04: Numerical Analysis ─────────────────────────────────────────────

def root_find(
    expression: str,
    method: str = "brent",
    a: float | None = None,
    b: float | None = None,
    x0: float | None = None,
    x1: float | None = None,
    tol: float = 1e-10,
    max_iter: int = 100,
) -> dict:
    """Find scalar root of expression = 0 with full convergence diagnostics."""
    node = _parse_expr(expression)
    tol = number(tol, "Tolerance")
    if not 1e-15 <= tol <= 1e-1 or type(max_iter) is not int or not 1 <= max_iter <= 1000:
        raise ValueError("Tolerance must be in [1e-15, 1e-1] and max_iter in [1, 1000].")

    def f(x: float) -> float:
        return float(_eval_ast(node, {"x": x}))

    def df(x: float) -> float:
        res = _eval_ast(node, {"x": _Dual(x, 1.0)})
        return float(res.der if isinstance(res, _Dual) else 0.0)

    if method == "bisection":
        if a is None or b is None:
            raise ValueError("Bisection requires bracket [a, b].")
        lo, hi = number(a, "a"), number(b, "b")
        flo, fhi = f(lo), f(hi)
        if flo * fhi > 0:
            raise ValueError("Bisection requires f(a) and f(b) with opposite signs.")
        mid = lo
        for it in range(1, max_iter + 1):
            mid = 0.5 * (lo + hi)
            fmid = f(mid)
            if abs(fmid) <= tol or 0.5 * (hi - lo) <= tol:
                return {"root": mid, "residual": fmid, "iterations": it, "tolerance": tol, "method": method, "converged": True}
            if flo * fmid <= 0:
                hi, fhi = mid, fmid
            else:
                lo, flo = mid, fmid
        return {"root": mid, "residual": f(mid), "iterations": max_iter, "tolerance": tol, "method": method, "converged": False}

    if method == "newton":
        if x0 is None:
            raise ValueError("Newton-Raphson requires initial guess x0.")
        x = number(x0, "x0")
        for it in range(1, max_iter + 1):
            fx = f(x)
            if abs(fx) <= tol:
                return {"root": x, "residual": fx, "iterations": it - 1, "tolerance": tol, "method": method, "converged": True}
            dfx = df(x)
            if abs(dfx) < 1e-15:
                return {"root": x, "residual": fx, "iterations": it, "tolerance": tol, "method": method, "converged": False, "error": "Zero derivative."}
            x_next = x - fx / dfx
            if abs(x_next - x) <= tol and abs(f(x_next)) <= tol * 10:
                return {"root": x_next, "residual": f(x_next), "iterations": it, "tolerance": tol, "method": method, "converged": True}
            x = x_next
        return {"root": x, "residual": f(x), "iterations": max_iter, "tolerance": tol, "method": method, "converged": False}

    if method == "secant":
        if x0 is None or x1 is None:
            raise ValueError("Secant method requires x0 and x1.")
        p0, p1 = number(x0, "x0"), number(x1, "x1")
        f0, f1 = f(p0), f(p1)
        for it in range(1, max_iter + 1):
            if abs(f1) <= tol:
                return {"root": p1, "residual": f1, "iterations": it - 1, "tolerance": tol, "method": method, "converged": True}
            denom = f1 - f0
            if abs(denom) < 1e-15:
                return {"root": p1, "residual": f1, "iterations": it, "tolerance": tol, "method": method, "converged": False, "error": "Stagnant secant denominator."}
            p2 = p1 - f1 * (p1 - p0) / denom
            p0, f0 = p1, f1
            p1, f1 = p2, f(p2)
            if abs(p1 - p0) <= tol and abs(f1) <= tol * 10:
                return {"root": p1, "residual": f1, "iterations": it, "tolerance": tol, "method": method, "converged": True}
        return {"root": p1, "residual": f1, "iterations": max_iter, "tolerance": tol, "method": method, "converged": False}

    if method == "fixed_point":
        if x0 is None:
            raise ValueError("Fixed-point iteration x_{n+1}=g(x_n) requires x0.")
        x = number(x0, "x0")
        for it in range(1, max_iter + 1):
            x_next = f(x)
            diff = abs(x_next - x)
            if diff <= tol:
                return {"root": x_next, "residual": diff, "iterations": it, "tolerance": tol, "method": method, "converged": True}
            x = x_next
        return {"root": x, "residual": abs(f(x) - x), "iterations": max_iter, "tolerance": tol, "method": method, "converged": False}

    if method == "brent":
        if a is None or b is None:
            raise ValueError("Brent's method requires bracket [a, b].")
        lo, hi = number(a, "a"), number(b, "b")
        fa, fb = f(lo), f(hi)
        if fa * fb > 0:
            raise ValueError("Brent's method requires f(a) and f(b) with opposite signs.")
        if abs(fa) < abs(fb):
            lo, hi, fa, fb = hi, lo, fb, fa
        c, fc = lo, fa
        mflag = True
        d = 0.0
        for it in range(1, max_iter + 1):
            if abs(fb) <= tol or abs(hi - lo) <= tol:
                return {"root": hi, "residual": fb, "iterations": it - 1, "tolerance": tol, "method": method, "converged": True}
            if fa != fc and fb != fc:
                s = (lo * fb * fc / ((fa - fb) * (fa - fc))
                     + hi * fa * fc / ((fb - fa) * (fb - fc))
                     + c * fa * fb / ((fc - fa) * (fc - fb)))
            else:
                s = hi - fb * (hi - lo) / (fb - fa)
            cond1 = not ((3 * lo + hi) / 4 <= s <= hi or hi <= s <= (3 * lo + hi) / 4)
            cond2 = mflag and abs(s - hi) >= abs(hi - c) / 2
            cond3 = (not mflag) and abs(s - hi) >= abs(c - d) / 2
            cond4 = mflag and abs(hi - c) < tol
            cond5 = (not mflag) and abs(c - d) < tol
            if cond1 or cond2 or cond3 or cond4 or cond5:
                s = 0.5 * (lo + hi)
                mflag = True
            else:
                mflag = False
            fs = f(s)
            d = c
            c, fc = hi, fb
            if fa * fs < 0:
                hi, fb = s, fs
            else:
                lo, fa = s, fs
            if abs(fa) < abs(fb):
                lo, hi, fa, fb = hi, lo, fb, fa
        return {"root": hi, "residual": fb, "iterations": max_iter, "tolerance": tol, "method": method, "converged": False}

    raise ValueError("Method must be brent, bisection, newton, secant, or fixed_point.")


def interpolate(x_points: list[float], y_points: list[float], query_x: list[float], method: str = "cubic_spline") -> dict:
    """Natural cubic spline or Lagrange polynomial interpolation."""
    x = np.asarray(series(x_points, "x_points", 2), dtype=float)
    y = np.asarray(series(y_points, "y_points", 2), dtype=float)
    qx = series(query_x, "query_x", 1)
    if len(x) != len(y) or np.any(np.diff(x) <= 0):
        raise ValueError("x_points and y_points must match and x_points must be strictly increasing.")
    if method == "lagrange":
        out = []
        for xv in qx:
            total = 0.0
            for i in range(len(x)):
                term = y[i]
                for j in range(len(x)):
                    if i != j:
                        term *= (xv - x[j]) / (x[i] - x[j])
                total += term
            out.append(float(total))
        return {"method": "lagrange", "query_x": qx, "interpolated_y": out}
    if method == "cubic_spline":
        n = len(x)
        if n == 2:
            slope = (y[1] - y[0]) / (x[1] - x[0])
            return {"method": "cubic_spline", "query_x": qx, "interpolated_y": [float(y[0] + slope * (xv - x[0])) for xv in qx]}
        h = np.diff(x)
        rhs = np.zeros(n - 2, dtype=float)
        for i in range(1, n - 1):
            rhs[i - 1] = 6.0 * ((y[i + 1] - y[i]) / h[i] - (y[i] - y[i - 1]) / h[i - 1])
        diag = 2.0 * (h[:-1] + h[1:])
        m_inner = _thomas_solve(h[1:-1], diag, h[1:-1], rhs) if n > 3 else rhs / diag
        m = np.concatenate(([0.0], m_inner, [0.0]))
        out = []
        for xv in qx:
            idx = int(np.clip(np.searchsorted(x, xv, side="right") - 1, 0, n - 2))
            hi = h[idx]
            a_t = (x[idx + 1] - xv) / hi
            b_t = (xv - x[idx]) / hi
            val = (
                m[idx] * (a_t ** 3) * hi * hi / 6.0
                + m[idx + 1] * (b_t ** 3) * hi * hi / 6.0
                + (y[idx] - m[idx] * hi * hi / 6.0) * a_t
                + (y[idx + 1] - m[idx + 1] * hi * hi / 6.0) * b_t
            )
            out.append(float(val))
        return {"method": "natural_cubic_spline", "query_x": qx, "interpolated_y": out}
    raise ValueError("Interpolation method must be 'cubic_spline' or 'lagrange'.")


def integrate_expression(
    expression: str,
    a: float,
    b: float,
    method: str = "adaptive_simpson",
    n: int = 32,
    tol: float = 1e-10,
) -> dict:
    """Numerical integration with convergence and error diagnostics."""
    lo, hi = number(a, "Lower bound"), number(b, "Upper bound")
    if lo == hi:
        return {"integral": 0.0, "method": method, "error_estimate": 0.0, "subdivisions": 0, "converged": True}
    sign = 1.0
    if lo > hi:
        lo, hi, sign = hi, lo, -1.0
    node = _parse_expr(expression)

    def f(x: float) -> float:
        return float(_eval_ast(node, {"x": x}))

    if type(n) is not int or not 2 <= n <= 10_000:
        raise ValueError("Subdivisions n must be in [2, 10000].")

    if method == "trapezoid":
        xs = np.linspace(lo, hi, n + 1)
        ys = np.array([f(float(xv)) for xv in xs])
        val = sign * float(np.trapezoid(ys, xs) if hasattr(np, "trapezoid") else np.trapz(ys, xs))
        return {"integral": val, "method": "composite_trapezoid", "subdivisions": n, "converged": True}

    if method == "simpson":
        m = n + (n % 2)
        xs = np.linspace(lo, hi, m + 1)
        ys = np.array([f(float(xv)) for xv in xs])
        h = (hi - lo) / m
        val = sign * (h / 3.0) * float(ys[0] + ys[-1] + 4.0 * np.sum(ys[1:-1:2]) + 2.0 * np.sum(ys[2:-1:2]))
        return {"integral": val, "method": "composite_simpson", "subdivisions": m, "converged": True}

    if method == "gauss_legendre":
        order = min(64, max(2, n))
        nodes, weights = np.polynomial.legendre.leggauss(order)
        mid = 0.5 * (lo + hi)
        half = 0.5 * (hi - lo)
        val = sign * half * float(sum(w * f(float(mid + half * x_i)) for x_i, w in zip(nodes, weights)))
        return {"integral": val, "method": "gauss_legendre", "subdivisions": order, "converged": True}

    if method == "adaptive_simpson":
        tol = number(tol, "Tolerance")
        evals = [0]

        def simpson_seg(x0: float, x2: float, f0: float, f1: float, f2: float) -> float:
            return (x2 - x0) / 6.0 * (f0 + 4.0 * f1 + f2)

        def rec(x0: float, x2: float, f0: float, f1: float, f2: float, whole: float, eps: float, depth: int):
            xm = 0.5 * (x0 + x2)
            fl = f(0.5 * (x0 + xm))
            fr = f(0.5 * (xm + x2))
            evals[0] += 2
            left = simpson_seg(x0, xm, f0, fl, f1)
            right = simpson_seg(xm, x2, f1, fr, f2)
            delta = left + right - whole
            if depth <= 0 or abs(delta) <= 15.0 * eps:
                return left + right + delta / 15.0, abs(delta) / 15.0, abs(delta) <= 15.0
            lv, le, lc = rec(x0, xm, f0, fl, f1, left, eps / 2.0, depth - 1)
            rv, re, rc = rec(xm, x2, f1, fr, f2, right, eps / 2.0, depth - 1)
            return lv + rv, le + re, lc and rc

        f0, fm, f2 = f(lo), f(0.5 * (lo + hi)), f(hi)
        evals[0] += 3
        whole = simpson_seg(lo, hi, f0, fm, f2)
        val, err, conv = rec(lo, hi, f0, fm, f2, whole, tol, 16)
        return {
            "integral": sign * val,
            "method": "adaptive_simpson",
            "error_estimate": err,
            "subdivisions": evals[0],
            "tolerance": tol,
            "converged": conv,
        }

    raise ValueError("Method must be adaptive_simpson, gauss_legendre, simpson, or trapezoid.")


def set_operations(op: str, set_a: list, set_b: list | None = None) -> dict:
    """Finite set theory operations: union, intersection, difference, symmetric_diff, subset, cartesian_size."""
    if not isinstance(set_a, list) or len(set_a) > 2000:
        raise ValueError("set_a must be a list of at most 2000 elements.")
    a = set(set_a)
    if set_b is None:
        return {"op": op, "cardinality": len(a), "elements": sorted(a, key=str)}
    if not isinstance(set_b, list) or len(set_b) > 2000:
        raise ValueError("set_b must be a list of at most 2000 elements.")
    b = set(set_b)
    if op == "union":
        res = a | b
    elif op == "intersection":
        res = a & b
    elif op == "difference":
        res = a - b
    elif op == "symmetric_difference":
        res = a ^ b
    elif op == "is_subset":
        return {"op": op, "is_subset": a <= b, "is_superset": a >= b}
    elif op == "cartesian_size":
        return {"op": op, "cartesian_cardinality": len(a) * len(b)}
    else:
        raise ValueError("Supported set ops: union, intersection, difference, symmetric_difference, is_subset, cartesian_size.")
    return {"op": op, "cardinality": len(res), "elements": sorted(res, key=str)}


def asymptotic_growth(n_values: list[int]) -> dict:
    """Compare asymptotic complexity classes across input sizes n."""
    ns = [int(v) for v in series(n_values, "Input sizes n", 1)]
    if any(n < 1 or n > 1_000_000 for n in ns):
        raise ValueError("Input sizes must be in [1, 1000000].")
    rows = []
    for n in ns:
        rows.append({
            "n": n,
            "O_1": 1.0,
            "O_log_n": math.log2(max(n, 1)),
            "O_n": float(n),
            "O_n_log_n": n * math.log2(max(n, 1)),
            "O_n2": float(n * n),
            "O_2n": float(2.0 ** n) if n <= 60 else None,
        })
    return {"comparisons": rows}


def sparse_csr_solve(size: int, entries: list[list[float]], rhs: list[float],
                     tol: float = 1e-10, max_iter: int = 500) -> dict:
    """Solve symmetric positive definite sparse system A x = b via CSR matvec and Conjugate Gradient."""
    if type(size) is not int or not 2 <= size <= 512:
        raise ValueError("Matrix size must be an integer in [2, 512].")
    b = np.asarray(series(rhs, "RHS vector", size), dtype=float)
    if len(b) != size:
        raise ValueError("RHS length must match matrix size.")
    rows_dict: dict[int, list[tuple[int, float]]] = {i: [] for i in range(size)}
    for item in entries:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            raise ValueError("Each sparse entry must be [row, col, value].")
        r, c, v = int(item[0]), int(item[1]), number(item[2], "Entry value")
        if not (0 <= r < size and 0 <= c < size):
            raise ValueError("Sparse index out of bounds.")
        rows_dict[r].append((c, v))

    def matvec(x: np.ndarray) -> np.ndarray:
        y = np.zeros(size, dtype=float)
        for i in range(size):
            acc = 0.0
            for j, val in rows_dict[i]:
                acc += val * x[j]
            y[i] = acc
        return y

    x = np.zeros(size, dtype=float)
    r_vec = b - matvec(x)
    p_vec = r_vec.copy()
    rs_old = float(r_vec @ r_vec)
    converged = rs_old <= tol * tol
    iters = 0
    for it in range(1, max_iter + 1):
        if converged:
            break
        iters = it
        ap = matvec(p_vec)
        denom = float(p_vec @ ap)
        if denom <= 1e-18:
            break
        alpha = rs_old / denom
        x = x + alpha * p_vec
        r_vec = r_vec - alpha * ap
        rs_new = float(r_vec @ r_vec)
        if math.sqrt(rs_new) <= tol:
            converged = True
            break
        p_vec = r_vec + (rs_new / rs_old) * p_vec
        rs_old = rs_new
    resid = float(np.linalg.norm(b - matvec(x)))
    return {"solution": x.tolist(), "residual_norm": resid, "iterations": iters, "converged": converged, "nnz": len(entries)}


def taylor_expansion(expression: str, center: float = 0.0, degree: int = 4, eval_x: float | None = None) -> dict:
    """Compute Taylor polynomial coefficients c_k = f^(k)(a)/k! around center using central stencils."""
    node = _parse_expr(expression)
    a = number(center, "Expansion center")
    if type(degree) is not int or not 1 <= degree <= 6:
        raise ValueError("Degree must be an integer in [1, 6].")

    def f(xv: float) -> float:
        return float(_eval_ast(node, {"x": xv}))

    h = 1e-3
    # Compute k-th finite difference on [-k..k] via binomial weights
    coeffs = [f(a)]
    for k in range(1, degree + 1):
        hk = h if k <= 3 else 1e-2
        total = 0.0
        for j in range(k + 1):
            sign = (-1.0) ** j
            pt = a + (0.5 * k - j) * hk
            total += sign * math.comb(k, j) * f(pt)
        deriv_k = total / (hk ** k)
        coeffs.append(deriv_k / math.factorial(k))
    out: dict = {"center": a, "degree": degree, "taylor_coefficients": coeffs}
    if eval_x is not None:
        xv = number(eval_x, "Evaluation point")
        dx = xv - a
        approx = sum(c * (dx ** k) for k, c in enumerate(coeffs))
        out["eval_x"] = xv
        out["taylor_approx"] = approx
        out["exact_value"] = f(xv)
        out["abs_error"] = abs(f(xv) - approx)
    return out


def multiple_integral_2d(expression: str, x_bounds: list[float], y_bounds: list[float],
                         nx: int = 16, ny: int = 16) -> dict:
    """2D Gauss-Legendre quadrature of f(x, y) over [ax, bx] x [ay, by]."""
    ax, bx = number(x_bounds[0], "ax"), number(x_bounds[1], "bx")
    ay, by = number(y_bounds[0], "ay"), number(y_bounds[1], "by")
    if not (2 <= int(nx) <= 40 and 2 <= int(ny) <= 40):
        raise ValueError("Quadrature orders nx, ny must lie in [2, 40].")
    node = _parse_expr(expression)
    ux, wx = np.polynomial.legendre.leggauss(int(nx))
    uy, wy = np.polynomial.legendre.leggauss(int(ny))
    mx, hx = 0.5 * (ax + bx), 0.5 * (bx - ax)
    my, hy = 0.5 * (ay + by), 0.5 * (by - ay)
    total = 0.0
    for xi, wxi in zip(ux, wx):
        xv = float(mx + hx * xi)
        for yj, wyj in zip(uy, wy):
            yv = float(my + hy * yj)
            total += float(wxi * wyj) * float(_eval_ast(node, {"x": xv, "y": yv}))
    return {"integral": hx * hy * total, "method": "2d_gauss_legendre", "nx": int(nx), "ny": int(ny)}


def improper_integral(expression: str, a: float = 0.0, upper_infinite: bool = True, n: int = 32) -> dict:
    """Integrate f(x) over [a, +inf) or (-inf, +inf) via rational map x = a + t/(1-t) or t/(1-t^2)."""
    lo = number(a, "Lower bound a")
    order = min(64, max(8, int(n)))
    node = _parse_expr(expression)
    nodes, weights = np.polynomial.legendre.leggauss(order)
    if upper_infinite:
        # Map u in [-1, 1] -> t = 0.5*(u+1) in (0, 1) -> x = a + t/(1-t), dx = 0.5 / (1-t)^2 du
        total = 0.0
        for u, w in zip(nodes, weights):
            t = 0.5 * (float(u) + 1.0)
            if t >= 1.0 - 1e-12:
                continue
            x = lo + t / (1.0 - t)
            jac = 0.5 / ((1.0 - t) ** 2)
            total += float(w) * jac * float(_eval_ast(node, {"x": x}))
        return {"integral": total, "domain": f"[{lo}, +inf)", "method": "rational_gauss_legendre", "order": order}
    # (-inf, +inf): x = u / (1 - u^2), dx = (1 + u^2)/(1 - u^2)^2 du
    total = 0.0
    for u, w in zip(nodes, weights):
        uv = float(u)
        denom = 1.0 - uv * uv
        if denom <= 1e-12:
            continue
        x = uv / denom
        jac = (1.0 + uv * uv) / (denom * denom)
        total += float(w) * jac * float(_eval_ast(node, {"x": x}))
    return {"integral": total, "domain": "(-inf, +inf)", "method": "rational_gauss_legendre", "order": order}


def fem_1d_poisson(source_expr: str, length: float = 1.0, n_elements: int = 20,
                   left_bc: float = 0.0, right_bc: float = 0.0) -> dict:
    """Solve 1D Poisson BVP -u''(x) = f(x) on [0, L] using linear P1 Finite Elements."""
    L = number(length, "Length")
    if L <= 0 or type(n_elements) is not int or not 2 <= n_elements <= 400:
        raise ValueError("Require positive length and n_elements in [2, 400].")
    node = _parse_expr(source_expr)
    h = L / n_elements
    xs = np.linspace(0.0, L, n_elements + 1)
    m = n_elements - 1
    diag = np.full(m, 2.0 / h)
    off = np.full(m - 1, -1.0 / h)
    # Assemble element load vectors with 2-point Gauss quadrature on each element
    rhs = np.zeros(n_elements + 1, dtype=float)
    gp = (-1.0 / math.sqrt(3.0), 1.0 / math.sqrt(3.0))
    for e in range(n_elements):
        x0, x1 = xs[e], xs[e + 1]
        xm, hx = 0.5 * (x0 + x1), 0.5 * h
        for xi in gp:
            xq = xm + hx * xi
            fq = float(_eval_ast(node, {"x": float(xq)}))
            n0 = (x1 - xq) / h
            n1 = (xq - x0) / h
            rhs[e] += hx * fq * n0
            rhs[e + 1] += hx * fq * n1
    f_inner = rhs[1:-1].copy()
    f_inner[0] += float(left_bc) / h
    f_inner[-1] += float(right_bc) / h
    u_inner = _thomas_solve(off, diag, off, f_inner) if m > 1 else np.array([f_inner[0] / diag[0]])
    u = np.concatenate(([float(left_bc)], u_inner, [float(right_bc)]))
    return {"x": xs.tolist(), "u": u.tolist(), "elements": n_elements, "method": "p1_fem"}


def richardson_extrapolation(expression: str, a: float, b: float, n: int = 16) -> dict:
    """Romberg / Richardson O(h^4) extrapolation from composite trapezoid T(h) and T(h/2)."""
    t1 = integrate_expression(expression, a, b, method="trapezoid", n=n)["integral"]
    t2 = integrate_expression(expression, a, b, method="trapezoid", n=2 * n)["integral"]
    extrap = (4.0 * t2 - t1) / 3.0
    return {"integral": extrap, "t_n": t1, "t_2n": t2, "error_estimate": abs(t2 - t1) / 3.0, "method": "richardson_extrapolation"}


def floating_point_diagnostics() -> dict:
    """IEEE-754 float64 precision, machine epsilon, and range diagnostics."""
    info = np.finfo(float)
    return {
        "dtype": "float64",
        "machine_epsilon": float(info.eps),
        "tiny_normal": float(info.tiny),
        "max_finite": float(info.max),
        "decimal_precision_digits": int(info.precision),
    }
