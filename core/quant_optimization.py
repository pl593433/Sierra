"""Mathematical optimization (LP, QP, BFGS, L-BFGS, DE, PSO, SA) and game/decision math."""

from __future__ import annotations

import math

import numpy as np

from core.financial_analysis import number, series
from core.financial_distributions import integer, positive
from core.quant_core_math import _Dual, _eval_ast, _parse_expr, _rect_matrix


# ── Domain 10: Mathematical Optimization ──────────────────────────────────────

def _pivot_tableau(tab: np.ndarray, basis: list[int], max_pivots: int = 2000) -> tuple[str, int]:
    m = tab.shape[0] - 1
    n_vars = tab.shape[1] - 1
    tol = 1e-10
    for it in range(max_pivots):
        obj_row = tab[-1, :-1]
        entering_candidates = np.where(obj_row < -tol)[0]
        if len(entering_candidates) == 0:
            return "optimal", it
        # Bland's rule prevents cycling
        col = int(entering_candidates[0])
        col_vals = tab[:m, col]
        pos = np.where(col_vals > tol)[0]
        if len(pos) == 0:
            return "unbounded", it
        ratios = tab[pos, -1] / col_vals[pos]
        min_ratio = float(np.min(ratios))
        tied = pos[np.isclose(ratios, min_ratio, atol=1e-12)]
        row = int(tied[np.argmin([basis[r] for r in tied])])
        tab[row] /= tab[row, col]
        for r in range(m + 1):
            if r != row and abs(tab[r, col]) > 1e-14:
                tab[r] -= tab[r, col] * tab[row]
        basis[row] = col
    return "max_iterations", max_pivots


def solve_lp(
    c: list[float],
    a_ub: list[list[float]] | None = None,
    b_ub: list[float] | None = None,
    a_eq: list[list[float]] | None = None,
    b_eq: list[float] | None = None,
    maximize: bool = False,
) -> dict:
    """Two-phase Simplex solver for non-negative variables x >= 0."""
    c_vec = np.asarray(series(c, "Objective coefficients c", 1), dtype=float)
    n = len(c_vec)
    if n > 64:
        raise ValueError("LP variable count bounded to 64.")
    c_min = -c_vec if maximize else c_vec

    rows_a = []
    rows_b = []
    row_types = []  # "ub" or "eq"
    if a_ub is not None:
        aub = _rect_matrix(a_ub, "A_ub", max_rows=128, max_cols=n)
        bub = np.asarray(series(b_ub, "b_ub", aub.shape[0]), dtype=float)
        if aub.shape[1] != n or len(bub) != aub.shape[0]:
            raise ValueError("A_ub and b_ub dimensions must match c.")
        for r, rhs in zip(aub, bub):
            if rhs < 0:
                rows_a.append(-r); rows_b.append(-rhs); row_types.append("ge")
            else:
                rows_a.append(r); rows_b.append(rhs); row_types.append("le")
    if a_eq is not None:
        aeq = _rect_matrix(a_eq, "A_eq", max_rows=128, max_cols=n)
        beq = np.asarray(series(b_eq, "b_eq", aeq.shape[0]), dtype=float)
        if aeq.shape[1] != n or len(beq) != aeq.shape[0]:
            raise ValueError("A_eq and b_eq dimensions must match c.")
        for r, rhs in zip(aeq, beq):
            if rhs < 0:
                rows_a.append(-r); rows_b.append(-rhs); row_types.append("eq")
            else:
                rows_a.append(r); rows_b.append(rhs); row_types.append("eq")

    m = len(rows_a)
    if m == 0:
        if np.any(c_min < 0):
            return {"status": "unbounded", "converged": False}
        return {"status": "optimal", "converged": True, "x": [0.0] * n, "objective_value": 0.0, "constraint_violation": 0.0, "iterations": 0}

    # Build slack/surplus & artificial columns
    n_slack = sum(1 for t in row_types if t in {"le", "ge"})
    n_art = sum(1 for t in row_types if t in {"ge", "eq"})
    total_cols = n + n_slack + n_art
    tab = np.zeros((m + 1, total_cols + 1), dtype=float)
    basis = [-1] * m
    s_idx = n
    a_idx = n + n_slack
    art_cols = []
    for i, (r, rhs, rtype) in enumerate(zip(rows_a, rows_b, row_types)):
        tab[i, :n] = r
        tab[i, -1] = rhs
        if rtype == "le":
            tab[i, s_idx] = 1.0
            basis[i] = s_idx
            s_idx += 1
        elif rtype == "ge":
            tab[i, s_idx] = -1.0
            s_idx += 1
            tab[i, a_idx] = 1.0
            basis[i] = a_idx
            art_cols.append(a_idx)
            a_idx += 1
        else:
            tab[i, a_idx] = 1.0
            basis[i] = a_idx
            art_cols.append(a_idx)
            a_idx += 1

    iters = 0
    if art_cols:
        for col in art_cols:
            tab[-1, col] = 1.0
        for i, bcol in enumerate(basis):
            if bcol in art_cols:
                tab[-1] -= tab[i]
        st1, it1 = _pivot_tableau(tab, basis)
        iters += it1
        if st1 != "optimal" or tab[-1, -1] < -1e-7:
            return {"status": "infeasible", "converged": False, "iterations": iters}
        # Pivot artificial variables out of basis if degenerate at 0
        for i, bcol in enumerate(basis):
            if bcol in art_cols:
                cand = [j for j in range(n + n_slack) if abs(tab[i, j]) > 1e-10]
                if cand:
                    col = cand[0]
                    tab[i] /= tab[i, col]
                    for r in range(m + 1):
                        if r != i:
                            tab[r] -= tab[r, col] * tab[i]
                    basis[i] = col

    # Phase 2: drop artificial columns and set objective
    keep_cols = list(range(n + n_slack)) + [total_cols]
    tab2 = tab[:, keep_cols].copy()
    tab2[-1, :] = 0.0
    tab2[-1, :n] = c_min
    for i, bcol in enumerate(basis):
        if bcol < n + n_slack and abs(tab2[-1, bcol]) > 1e-14:
            tab2[-1] -= tab2[-1, bcol] * tab2[i]

    st2, it2 = _pivot_tableau(tab2, basis)
    iters += it2
    if st2 != "optimal":
        return {"status": st2, "converged": False, "iterations": iters}

    x = np.zeros(n, dtype=float)
    for i, bcol in enumerate(basis):
        if bcol < n:
            x[bcol] = tab2[i, -1]
    obj = float(c_vec @ x)
    # Compute constraint violations
    viol = float(np.max(np.maximum(0.0, -x)))
    if a_ub is not None:
        viol = max(viol, float(np.max(np.maximum(0.0, aub @ x - bub))))
    if a_eq is not None:
        viol = max(viol, float(np.max(np.abs(aeq @ x - beq))))
    return {
        "status": "optimal",
        "converged": True,
        "x": x.tolist(),
        "objective_value": obj,
        "constraint_violation": viol,
        "iterations": iters,
    }


def _project_box_eq(v: np.ndarray, lb: np.ndarray, ub: np.ndarray,
                    a_eq: np.ndarray | None, b_eq: np.ndarray | None) -> np.ndarray:
    """Alternating Dykstra/ADMM projection onto box [lb, ub] and A_eq x = b_eq."""
    x = np.clip(v, lb, ub)
    if a_eq is None:
        return x
    # Precompute pinv projection onto affine subspace
    a_pinv = np.linalg.pinv(a_eq)
    for _ in range(40):
        x_eq = x - a_pinv @ (a_eq @ x - b_eq)
        x_next = np.clip(x_eq, lb, ub)
        if np.linalg.norm(x_next - x) <= 1e-11:
            x = x_next
            break
        x = x_next
    return x


def solve_qp(
    q_mat: list[list[float]],
    c_vec: list[float] | None = None,
    a_eq: list[list[float]] | None = None,
    b_eq: list[float] | None = None,
    lb: list[float] | None = None,
    ub: list[float] | None = None,
    max_iter: int = 800,
) -> dict:
    """Minimize 0.5 x^T Q x + c^T x subject to A_eq x = b_eq and lb <= x <= ub."""
    q = _rect_matrix(q_mat, "Quadratic matrix Q", max_rows=64, max_cols=64)
    if q.shape[0] != q.shape[1]:
        raise ValueError("Q must be square.")
    n = q.shape[0]
    q = 0.5 * (q + q.T)
    c = np.zeros(n, dtype=float) if c_vec is None else np.asarray(series(c_vec, "Linear term c", n), dtype=float)
    if len(c) != n:
        raise ValueError("c_vec length must match Q.")
    aeq = _rect_matrix(a_eq, "A_eq", max_rows=32, max_cols=n) if a_eq is not None else None
    beq = np.asarray(series(b_eq, "b_eq", aeq.shape[0]), dtype=float) if (aeq is not None and b_eq is not None) else None
    l_vec = np.full(n, -1e8, dtype=float) if lb is None else np.asarray(series(lb, "Lower bounds", n), dtype=float)
    u_vec = np.full(n, 1e8, dtype=float) if ub is None else np.asarray(series(ub, "Upper bounds", n), dtype=float)

    # Pure equality-constrained KKT solve when bounds are absent
    if lb is None and ub is None and aeq is not None:
        m = aeq.shape[0]
        kkt = np.block([[q + 1e-12 * np.eye(n), aeq.T], [aeq, np.zeros((m, m))]])
        rhs = np.concatenate((-c, beq))
        sol = np.linalg.solve(kkt, rhs)
        x = sol[:n]
        obj = float(0.5 * (x @ q @ x) + c @ x)
        viol = float(np.max(np.abs(aeq @ x - beq)))
        return {"status": "optimal", "converged": True, "x": x.tolist(), "objective_value": obj,
                "constraint_violation": viol, "iterations": 1}

    L = max(float(np.linalg.norm(q, 2)), 1e-6)
    x = _project_box_eq(np.zeros(n, dtype=float), l_vec, u_vec, aeq, beq)
    y = x.copy()
    t = 1.0
    converged = False
    iters = 0
    for it in range(1, max_iter + 1):
        iters = it
        grad = q @ y + c
        x_next = _project_box_eq(y - grad / L, l_vec, u_vec, aeq, beq)
        if np.linalg.norm(x_next - x) <= 1e-9 * max(1.0, np.linalg.norm(x_next)):
            x = x_next
            converged = True
            break
        t_next = 0.5 * (1.0 + math.sqrt(1.0 + 4.0 * t * t))
        y = x_next + ((t - 1.0) / t_next) * (x_next - x)
        x = x_next
        t = t_next

    viol = float(max(np.max(np.maximum(0.0, l_vec - x)), np.max(np.maximum(0.0, x - u_vec))))
    if aeq is not None and beq is not None:
        viol = max(viol, float(np.max(np.abs(aeq @ x - beq))))
    obj = float(0.5 * (x @ q @ x) + c @ x)
    return {
        "status": "optimal" if converged and viol < 1e-6 else "iteration_limit",
        "converged": converged and viol < 1e-6,
        "x": x.tolist(),
        "objective_value": obj,
        "constraint_violation": viol,
        "iterations": iters,
    }


def optimize_nonlinear(
    expression: str,
    x0: list[float],
    method: str = "bfgs",
    bounds: list[list[float]] | None = None,
    max_iter: int = 300,
    tol: float = 1e-7,
    seed: int = 0,
) -> dict:
    """Nonlinear optimization via BFGS, L-BFGS, GD, Newton, Coordinate Descent, SA, DE, or PSO."""
    x_init = np.asarray(series(x0, "Initial point x0", 1), dtype=float)
    d = len(x_init)
    if d > 16:
        raise ValueError("Nonlinear optimization dimension bounded to 16.")
    node = _parse_expr(expression)
    tol = number(tol, "Tolerance")
    max_iter = integer(max_iter, 1, 2000, "max_iter")

    if bounds is not None:
        b_mat = _rect_matrix(bounds, "Bounds", max_rows=d, max_cols=2)
        if b_mat.shape != (d, 2) or np.any(b_mat[:, 0] >= b_mat[:, 1]):
            raise ValueError("Bounds must be [low, high] pairs with low < high.")
        lo, hi = b_mat[:, 0], b_mat[:, 1]
    else:
        lo = np.full(d, -1e6)
        hi = np.full(d, 1e6)

    def val_grad(vec: np.ndarray) -> tuple[float, np.ndarray]:
        env_base = {f"x{j + 1}": float(vec[j]) for j in range(d)}
        if d == 1:
            env_base["x"] = float(vec[0])
        v = float(_eval_ast(node, env_base))
        grad = np.zeros(d, dtype=float)
        for j in range(d):
            env = {k: _Dual(val, 0.0) for k, val in env_base.items()}
            env[f"x{j + 1}"] = _Dual(float(vec[j]), 1.0)
            if d == 1:
                env["x"] = _Dual(float(vec[0]), 1.0)
            res = _eval_ast(node, env)
            grad[j] = float(res.der if isinstance(res, _Dual) else 0.0)
        return v, grad

    def clip_box(vec: np.ndarray) -> np.ndarray:
        return np.clip(vec, lo, hi)

    x = clip_box(x_init.copy())
    converged = False
    iters = 0

    if method in {"bfgs", "lbfgs", "gradient_descent"}:
        h_inv = np.eye(d)
        s_hist, y_hist = [], []
        f_val, g = val_grad(x)
        for it in range(1, max_iter + 1):
            iters = it
            if float(np.linalg.norm(g)) <= tol:
                converged = True
                break
            if method == "gradient_descent":
                direction = -g
            elif method == "bfgs":
                direction = -h_inv @ g
            else:
                q = g.copy()
                alphas = []
                for s_k, y_k in reversed(list(zip(s_hist, y_hist))):
                    rho = 1.0 / max(float(y_k @ s_k), 1e-16)
                    a = rho * float(s_k @ q)
                    alphas.append(a)
                    q = q - a * y_k
                if y_hist:
                    gamma = float(s_hist[-1] @ y_hist[-1]) / max(float(y_hist[-1] @ y_hist[-1]), 1e-16)
                    r = gamma * q
                else:
                    r = q
                for (s_k, y_k), a in zip(zip(s_hist, y_hist), reversed(alphas)):
                    rho = 1.0 / max(float(y_k @ s_k), 1e-16)
                    b = rho * float(y_k @ r)
                    r = r + s_k * (a - b)
                direction = -r

            step = 1.0
            accepted = False
            for _ in range(30):
                x_new = clip_box(x + step * direction)
                try:
                    f_new, g_new = val_grad(x_new)
                except ValueError:
                    step *= 0.5
                    continue
                if f_new <= f_val + 1e-4 * step * float(g @ (x_new - x)):
                    accepted = True
                    break
                step *= 0.5
            if not accepted:
                x_new = clip_box(x - 1e-4 * g)
                f_new, g_new = val_grad(x_new)
            s_vec = x_new - x
            y_vec = g_new - g
            sy = float(s_vec @ y_vec)
            if sy > 1e-12:
                if method == "bfgs":
                    rho = 1.0 / sy
                    i_mat = np.eye(d)
                    h_inv = (i_mat - rho * np.outer(s_vec, y_vec)) @ h_inv @ (i_mat - rho * np.outer(y_vec, s_vec)) + rho * np.outer(s_vec, s_vec)
                elif method == "lbfgs":
                    s_hist.append(s_vec); y_hist.append(y_vec)
                    if len(s_hist) > 10:
                        s_hist.pop(0); y_hist.pop(0)
            x, f_val, g = x_new, f_new, g_new
            if float(np.linalg.norm(s_vec)) <= tol and float(np.linalg.norm(g)) <= tol * 100:
                converged = True
                break
        return {
            "method": method, "converged": converged, "x": x.tolist(),
            "objective_value": f_val, "grad_norm": float(np.linalg.norm(g)),
            "constraint_violation": 0.0, "iterations": iters,
        }

    if method == "coordinate_descent":
        f_val, g = val_grad(x)
        for it in range(1, max_iter + 1):
            iters = it
            x_old = x.copy()
            for j in range(d):
                step = 0.5
                for _ in range(20):
                    _, g_j = val_grad(x)
                    cand = clip_box(x - step * np.eye(d)[j] * g_j[j])
                    fc, _ = val_grad(cand)
                    if fc < f_val:
                        x, f_val = cand, fc
                        break
                    step *= 0.5
            if float(np.linalg.norm(x - x_old)) <= tol:
                converged = True
                break
        f_val, g = val_grad(x)
        return {"method": method, "converged": converged, "x": x.tolist(), "objective_value": f_val,
                "grad_norm": float(np.linalg.norm(g)), "constraint_violation": 0.0, "iterations": iters}

    if method in {"simulated_annealing", "differential_evolution", "pso"}:
        if bounds is None:
            lo, hi = x_init - 5.0, x_init + 5.0
        rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
        def f_only(v):
            return val_grad(v)[0]
        if method == "simulated_annealing":
            best_x = x.copy()
            best_f = f_val = f_only(x)
            temp = 1.0
            for it in range(1, max_iter + 1):
                iters = it
                cand = clip_box(x + 0.1 * (hi - lo) * temp * rng.standard_normal(d))
                fc = f_only(cand)
                if fc < f_val or rng.uniform() < math.exp((f_val - fc) / max(temp, 1e-8)):
                    x, f_val = cand, fc
                    if fc < best_f:
                        best_x, best_f = cand.copy(), fc
                temp *= 0.985
            return {"method": method, "converged": True, "x": best_x.tolist(), "objective_value": best_f,
                    "constraint_violation": 0.0, "iterations": iters, "seed": seed}
        pop_size = max(12, 6 * d)
        pop = rng.uniform(lo, hi, size=(pop_size, d))
        scores = np.array([f_only(ind) for ind in pop])
        if method == "differential_evolution":
            for it in range(1, min(max_iter, 200) + 1):
                iters = it
                for idx in range(pop_size):
                    choices = [c for c in range(pop_size) if c != idx]
                    a_i, b_i, c_i = rng.choice(choices, size=3, replace=False)
                    mutant = clip_box(pop[a_i] + 0.8 * (pop[b_i] - pop[c_i]))
                    cross = rng.uniform(size=d) < 0.7
                    cross[rng.integers(0, d)] = True
                    trial = np.where(cross, mutant, pop[idx])
                    ft = f_only(trial)
                    if ft < scores[idx]:
                        pop[idx], scores[idx] = trial, ft
                if float(np.std(scores)) < tol:
                    converged = True
                    break
            best_i = int(np.argmin(scores))
            return {"method": method, "converged": converged, "x": pop[best_i].tolist(),
                    "objective_value": float(scores[best_i]), "constraint_violation": 0.0, "iterations": iters, "seed": seed}
        # PSO
        vel = np.zeros_like(pop)
        pbest = pop.copy()
        pbest_f = scores.copy()
        gbest = pop[int(np.argmin(scores))].copy()
        gbest_f = float(np.min(scores))
        for it in range(1, min(max_iter, 200) + 1):
            iters = it
            r1, r2 = rng.uniform(size=(pop_size, d)), rng.uniform(size=(pop_size, d))
            vel = 0.6 * vel + 1.4 * r1 * (pbest - pop) + 1.4 * r2 * (gbest - pop)
            pop = clip_box(pop + vel)
            for idx in range(pop_size):
                fv = f_only(pop[idx])
                if fv < pbest_f[idx]:
                    pbest[idx], pbest_f[idx] = pop[idx].copy(), fv
                    if fv < gbest_f:
                        gbest, gbest_f = pop[idx].copy(), fv
            if float(np.std(pbest_f)) < tol:
                converged = True
                break
        return {"method": method, "converged": converged, "x": gbest.tolist(),
                "objective_value": gbest_f, "constraint_violation": 0.0, "iterations": iters, "seed": seed}

    raise ValueError("Method must be bfgs, lbfgs, gradient_descent, coordinate_descent, simulated_annealing, differential_evolution, or pso.")


# ── Domain 22: Game Theory & Decision Mathematics ─────────────────────────────

def zero_sum_game(payoff_matrix: list[list[float]]) -> dict:
    """Solve 2-player zero-sum game minimax mixed strategies via Simplex LP."""
    a = _rect_matrix(payoff_matrix, "Payoff matrix", max_rows=20, max_cols=20)
    m, n = a.shape
    shift = abs(float(np.min(a))) + 1.0
    a_pos = a + shift
    # Row player: max v s.t. A^T p >= v, sum p = 1, p >= 0 -> min sum y_i s.t. A_pos^T y >= 1
    lp_row = solve_lp([1.0] * m, a_ub=(-a_pos.T).tolist(), b_ub=[-1.0] * n, maximize=False)
    if lp_row.get("status") != "optimal":
        raise ValueError("Could not solve zero-sum game.")
    y = np.asarray(lp_row["x"], dtype=float)
    v_shifted = 1.0 / float(np.sum(y))
    p = y * v_shifted
    game_value = v_shifted - shift

    # Column player: min u s.t. A_pos q <= u, sum q = 1 -> max sum z_j s.t. A_pos z <= 1
    lp_col = solve_lp([1.0] * n, a_ub=a_pos.tolist(), b_ub=[1.0] * m, maximize=True)
    z = np.asarray(lp_col["x"], dtype=float)
    q = z / float(np.sum(z))
    return {
        "game_value": game_value,
        "row_strategy": p.tolist(),
        "column_strategy": q.tolist(),
        "assumptions": "Payoff matrix represents row player's gain and column player's loss.",
    }


def mdp_solve(
    rewards: list[list[float]],
    transitions: list[list[list[float]]],
    gamma: float = 0.95,
    tol: float = 1e-9,
    max_iter: int = 1000,
) -> dict:
    """Finite MDP Bellman Value Iteration: R[s][a], P[a][s][s']."""
    r_mat = _rect_matrix(rewards, "Rewards R[s][a]", max_rows=32, max_cols=16)
    n_s, n_a = r_mat.shape
    if not isinstance(transitions, list) or len(transitions) != n_a:
        raise ValueError("Transitions must be P[a][s][s'] matching actions x states x states.")
    p_list = [_rect_matrix(mat, f"Transition P[{idx}]", max_rows=n_s, max_cols=n_s) for idx, mat in enumerate(transitions)]
    for mat in p_list:
        if mat.shape != (n_s, n_s) or np.any(mat < 0) or not np.allclose(mat.sum(axis=1), 1.0, atol=1e-8):
            raise ValueError("Each action transition matrix must be stochastic.")
    disc = number(gamma, "Discount factor gamma")
    if not 0.0 <= disc < 1.0:
        raise ValueError("Discount factor gamma must lie in [0, 1).")

    v = np.zeros(n_s, dtype=float)
    converged = False
    iters = 0
    for it in range(1, max_iter + 1):
        iters = it
        q_vals = np.column_stack([r_mat[:, a] + disc * (p_list[a] @ v) for a in range(n_a)])
        v_next = np.max(q_vals, axis=1)
        if float(np.max(np.abs(v_next - v))) <= tol:
            v = v_next
            converged = True
            break
        v = v_next
    q_final = np.column_stack([r_mat[:, a] + disc * (p_list[a] @ v) for a in range(n_a)])
    policy = np.argmax(q_final, axis=1).tolist()
    return {"values": v.tolist(), "optimal_policy": policy, "iterations": iters, "converged": converged}


def bandit_simulate(arm_means: list[float], horizon: int = 300, algorithm: str = "ucb1", seed: int = 0) -> dict:
    """Bernoulli multi-armed bandit simulation (UCB1, Thompson Sampling, Epsilon-Greedy)."""
    means = series(arm_means, "True Bernoulli arm means", 2)
    if any(not 0.0 <= m <= 1.0 for m in means):
        raise ValueError("Arm means must lie in [0, 1].")
    t_len = integer(horizon, 10, 10_000, "Horizon")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    k = len(means)
    counts = np.zeros(k, dtype=int)
    wins = np.zeros(k, dtype=float)
    total_reward = 0.0
    best_mean = max(means)

    for step in range(1, t_len + 1):
        if algorithm == "ucb1":
            if step <= k:
                arm = step - 1
            else:
                est = wins / counts
                ucb = est + np.sqrt(2.0 * math.log(step) / counts)
                arm = int(np.argmax(ucb))
        elif algorithm == "thompson":
            draws = [rng.beta(1.0 + wins[i], 1.0 + counts[i] - wins[i]) for i in range(k)]
            arm = int(np.argmax(draws))
        elif algorithm == "epsilon_greedy":
            if rng.uniform() < 0.1 or np.any(counts == 0):
                arm = int(rng.integers(0, k))
            else:
                arm = int(np.argmax(wins / counts))
        else:
            raise ValueError("Algorithm must be ucb1, thompson, or epsilon_greedy.")
        reward = 1.0 if rng.uniform() < means[arm] else 0.0
        counts[arm] += 1
        wins[arm] += reward
        total_reward += reward

    return {
        "algorithm": algorithm,
        "status": "synthetic",
        "total_reward": total_reward,
        "cumulative_regret": best_mean * t_len - total_reward,
        "arm_pulls": counts.tolist(),
        "seed": seed,
    }


def prospect_theory_value(
    outcomes: list[float],
    probabilities: list[float],
    alpha: float = 0.88,
    beta: float = 0.88,
    loss_aversion: float = 2.25,
    gamma_pos: float = 0.61,
    gamma_neg: float = 0.69,
) -> dict:
    """Kahneman-Tversky Cumulative Prospect Theory evaluation."""
    xs = series(outcomes, "Outcomes", 1)
    ps = series(probabilities, "Probabilities", 1)
    if len(xs) != len(ps) or any(p < 0 or p > 1 for p in ps) or not math.isclose(sum(ps), 1.0, abs_tol=1e-8):
        raise ValueError("Matched probabilities must be non-negative and sum to 1.")
    a = positive(alpha, "Gain curvature alpha")
    b = positive(beta, "Loss curvature beta")
    lam = positive(loss_aversion, "Loss aversion lambda")
    gp = positive(gamma_pos, "Gain weighting gamma+")
    gn = positive(gamma_neg, "Loss weighting gamma-")

    def v_fn(x: float) -> float:
        return (x ** a) if x >= 0 else -lam * ((-x) ** b)

    def w_fn(p: float, g: float) -> float:
        if p <= 0:
            return 0.0
        if p >= 1:
            return 1.0
        pg = p ** g
        return pg / ((pg + ((1.0 - p) ** g)) ** (1.0 / g))

    pairs = sorted(zip(xs, ps), key=lambda pair: pair[0])
    gains = [(x, p) for x, p in pairs if x >= 0]
    losses = [(x, p) for x, p in pairs if x < 0]

    total = 0.0
    cum_p = 0.0
    for x, p in reversed(gains):
        w_cur = w_fn(cum_p + p, gp) - w_fn(cum_p, gp)
        total += w_cur * v_fn(x)
        cum_p += p
    cum_p = 0.0
    for x, p in losses:
        w_cur = w_fn(cum_p + p, gn) - w_fn(cum_p, gn)
        total += w_cur * v_fn(x)
        cum_p += p
    return {"prospect_value": total, "expected_value": math.fsum(x * p for x, p in pairs)}


# ── Batch 1 Extensions: MILP, SQP/NLP, Bayesian Opt, GA, Bimatrix Nash, Stopping/VoI ──

def solve_milp_branch_bound(
    c: list[float],
    a_ub: list[list[float]],
    b_ub: list[float],
    int_indices: list[int],
    maximize: bool = False,
    max_nodes: int = 400,
) -> dict:
    """Mixed-Integer Linear Programming via Branch-and-Bound over Simplex LP."""
    c_vec = series(c, "Objective c", 1)
    n = len(c_vec)
    idx_set = sorted({int(i) for i in int_indices})
    if any(not 0 <= i < n for i in idx_set):
        raise ValueError("int_indices out of bounds.")
    best_obj = -math.inf if maximize else math.inf
    best_x = None
    nodes_explored = 0

    def _better(val: float, cur: float) -> bool:
        return val > cur + 1e-9 if maximize else val < cur - 1e-9

    stack = [(list(a_ub), list(b_ub))]
    while stack and nodes_explored < max_nodes:
        nodes_explored += 1
        cur_a, cur_b = stack.pop()
        res = solve_lp(c_vec, a_ub=cur_a, b_ub=cur_b, maximize=maximize)
        if not res.get("converged"):
            continue
        obj = float(res["objective_value"])
        if best_x is not None and not _better(obj, best_obj):
            continue
        x = res["x"]
        frac_idx = next((i for i in idx_set if abs(x[i] - round(x[i])) > 1e-6), None)
        if frac_idx is None:
            best_obj = obj
            best_x = x
            continue
        fl = math.floor(x[frac_idx])
        ce = math.ceil(x[frac_idx])
        row_le = [0.0] * n
        row_le[frac_idx] = 1.0
        row_ge = [0.0] * n
        row_ge[frac_idx] = -1.0
        stack.append((cur_a + [row_le], cur_b + [float(fl)]))
        stack.append((cur_a + [row_ge], cur_b + [-float(ce)]))

    if best_x is None:
        return {"status": "infeasible_or_node_limit", "converged": False, "nodes_explored": nodes_explored}
    return {
        "status": "optimal" if nodes_explored < max_nodes else "node_limit",
        "converged": True,
        "x": best_x,
        "objective_value": best_obj,
        "nodes_explored": nodes_explored,
    }


def sqp_penalty_nlp(
    expression: str,
    x0: list[float],
    eq_exprs: list[str] | None = None,
    ineq_exprs: list[str] | None = None,
    max_outer: int = 8,
) -> dict:
    """Constrained nonlinear programming via Augmented Lagrangian / Penalty-BFGS."""
    eqs = list(eq_exprs or [])
    ineqs = list(ineq_exprs or [])
    d = len(series(x0, "Initial x0", 1))
    cur = list(x0)
    rho = 5.0
    last_res = None
    for _ in range(max_outer):
        terms = [f"({expression})"]
        for eq in eqs:
            terms.append(f"{rho}*({eq})^2")
        for iq in ineqs:
            terms.append(f"{rho}*(0.5*(({iq})+abs({iq})))^2")
        pen_expr = " + ".join(terms)
        last_res = optimize_nonlinear(pen_expr, cur, method="bfgs", max_iter=150)
        cur = last_res["x"]
        rho *= 4.0

    env = {f"x{j + 1}": float(cur[j]) for j in range(d)}
    if d == 1:
        env["x"] = float(cur[0])
    from core.quant_core_math import evaluate_expression
    f_val = evaluate_expression(expression, env)
    viol = 0.0
    for eq in eqs:
        viol = max(viol, abs(evaluate_expression(eq, env)))
    for iq in ineqs:
        viol = max(viol, max(0.0, evaluate_expression(iq, env)))
    return {
        "method": "augmented_penalty_sqp",
        "x": cur,
        "objective_value": f_val,
        "constraint_violation": viol,
        "converged": viol < 1e-4,
    }


def bayesian_optimize(expression: str, bounds: list[list[float]], n_init: int = 6,
                      n_iter: int = 12, seed: int = 0) -> dict:
    """Minimization via Gaussian Process (RBF kernel) + Expected Improvement acquisition."""
    b_mat = _rect_matrix(bounds, "Bounds", max_rows=4, max_cols=2)
    d = b_mat.shape[0]
    if b_mat.shape[1] != 2 or np.any(b_mat[:, 0] >= b_mat[:, 1]):
        raise ValueError("Bounds must be [low, high] pairs.")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    node = _parse_expr(expression)

    def eval_pt(vec: np.ndarray) -> float:
        env = {f"x{j + 1}": float(vec[j]) for j in range(d)}
        if d == 1:
            env["x"] = float(vec[0])
        return float(_eval_ast(node, env))

    xs = rng.uniform(b_mat[:, 0], b_mat[:, 1], size=(integer(n_init, 3, 30, "n_init"), d))
    ys = np.array([eval_pt(pt) for pt in xs])
    from statistics import NormalDist
    norm = NormalDist()
    length_scale = 0.3 * float(np.mean(b_mat[:, 1] - b_mat[:, 0]))

    def rbf(a: np.ndarray, b: np.ndarray) -> np.ndarray:
        diff = (a[:, None, :] - b[None, :, :]) / max(length_scale, 1e-6)
        return np.exp(-0.5 * np.sum(diff * diff, axis=2))

    for _ in range(integer(n_iter, 1, 30, "n_iter")):
        k_mat = rbf(xs, xs) + 1e-6 * np.eye(len(xs))
        k_inv_y = np.linalg.solve(k_mat, ys - ys.mean())
        cand = rng.uniform(b_mat[:, 0], b_mat[:, 1], size=(120, d))
        k_star = rbf(cand, xs)
        mu = ys.mean() + k_star @ k_inv_y
        v_mat = np.linalg.solve(k_mat, k_star.T)
        sd = np.sqrt(np.maximum(1e-10, 1.0 - np.sum(k_star.T * v_mat, axis=0)))
        best_y = float(np.min(ys))
        ei = np.zeros(len(cand))
        for i in range(len(cand)):
            z = (best_y - mu[i]) / sd[i]
            ei[i] = (best_y - mu[i]) * norm.cdf(z) + sd[i] * norm.pdf(z)
        next_x = cand[int(np.argmax(ei))]
        xs = np.vstack((xs, next_x))
        ys = np.append(ys, eval_pt(next_x))

    best_idx = int(np.argmin(ys))
    return {"method": "bayesian_gp_ei", "x": xs[best_idx].tolist(), "objective_value": float(ys[best_idx]),
            "evaluations": len(ys), "seed": seed}


def genetic_algorithm(expression: str, bounds: list[list[float]], pop_size: int = 24,
                      generations: int = 35, seed: int = 0) -> dict:
    """Real-coded genetic algorithm minimization with tournament selection & blend crossover."""
    b_mat = _rect_matrix(bounds, "Bounds", max_rows=12, max_cols=2)
    d = b_mat.shape[0]
    lo, hi = b_mat[:, 0], b_mat[:, 1]
    ps = integer(pop_size, 8, 120, "pop_size")
    gens = integer(generations, 5, 150, "generations")
    rng = np.random.default_rng(integer(seed, 0, 2**32 - 1, "Seed"))
    node = _parse_expr(expression)

    def eval_pt(vec: np.ndarray) -> float:
        env = {f"x{j + 1}": float(vec[j]) for j in range(d)}
        if d == 1:
            env["x"] = float(vec[0])
        return float(_eval_ast(node, env))

    pop = rng.uniform(lo, hi, size=(ps, d))
    scores = np.array([eval_pt(ind) for ind in pop])
    for _ in range(gens):
        next_pop = [pop[int(np.argmin(scores))].copy()]
        while len(next_pop) < ps:
            i1, i2 = rng.integers(0, ps, size=2)
            p1 = pop[i1] if scores[i1] < scores[i2] else pop[i2]
            j1, j2 = rng.integers(0, ps, size=2)
            p2 = pop[j1] if scores[j1] < scores[j2] else pop[j2]
            alpha = rng.uniform(0.0, 1.0, size=d)
            child = alpha * p1 + (1.0 - alpha) * p2 + 0.08 * (hi - lo) * rng.standard_normal(d)
            next_pop.append(np.clip(child, lo, hi))
        pop = np.asarray(next_pop)
        scores = np.array([eval_pt(ind) for ind in pop])
    best_idx = int(np.argmin(scores))
    return {"method": "genetic_algorithm", "x": pop[best_idx].tolist(), "objective_value": float(scores[best_idx]), "seed": seed}


def bimatrix_nash(payoff_a: list[list[float]], payoff_b: list[list[float]]) -> dict:
    """Find pure and small-support mixed Nash equilibria of a 2-player finite game (up to 5x5)."""
    from itertools import combinations
    a = _rect_matrix(payoff_a, "Payoff A", max_rows=5, max_cols=5)
    b = _rect_matrix(payoff_b, "Payoff B", max_rows=5, max_cols=5)
    if a.shape != b.shape:
        raise ValueError("Payoff matrices A and B must have identical dimensions.")
    m, n = a.shape
    equilibria = []

    def _is_nash(p: np.ndarray, q: np.ndarray) -> bool:
        pa = float(p @ a @ q)
        pb = float(p @ b @ q)
        return float(np.max(a @ q)) <= pa + 1e-7 and float(np.max(p @ b)) <= pb + 1e-7

    for k in range(1, min(m, n) + 1):
        for supp_p in combinations(range(m), k):
            for supp_q in combinations(range(n), k):
                if k == 1:
                    p = np.zeros(m); p[supp_p[0]] = 1.0
                    q = np.zeros(n); q[supp_q[0]] = 1.0
                else:
                    # Indifference for col player on supp_q: p^T B[:, supp_q] = v_b, sum p = 1
                    b_sub = b[np.ix_(supp_p, supp_q)]
                    mat_p = np.vstack((np.column_stack((b_sub.T, -np.ones(k))), np.append(np.ones(k), 0.0)))
                    rhs = np.append(np.zeros(k), 1.0)
                    try:
                        sol_p = np.linalg.solve(mat_p, rhs)[:k]
                    except np.linalg.LinAlgError:
                        continue
                    a_sub = a[np.ix_(supp_p, supp_q)]
                    mat_q = np.vstack((np.column_stack((a_sub, -np.ones(k))), np.append(np.ones(k), 0.0)))
                    try:
                        sol_q = np.linalg.solve(mat_q, rhs)[:k]
                    except np.linalg.LinAlgError:
                        continue
                    if np.any(sol_p < -1e-7) or np.any(sol_q < -1e-7):
                        continue
                    p = np.zeros(m); p[list(supp_p)] = np.maximum(sol_p, 0.0); p /= p.sum()
                    q = np.zeros(n); q[list(supp_q)] = np.maximum(sol_q, 0.0); q /= q.sum()
                if _is_nash(p, q):
                    equilibria.append({
                        "row_strategy": p.tolist(),
                        "column_strategy": q.tolist(),
                        "row_payoff": float(p @ a @ q),
                        "column_payoff": float(p @ b @ q),
                    })
                if len(equilibria) >= 12:
                    break
    return {"equilibria_found": len(equilibria), "equilibria": equilibria}


def optimal_stopping_tree(spot: float, strike: float, years: float, rate: float,
                          volatility: float, steps: int = 50, kind: str = "put") -> dict:
    """Backward-induction CRR optimal stopping value and earliest exercise boundary."""
    s, k, t, r, v = (number(x, l) for x, l in zip((spot, strike, years, rate, volatility),
                                                   ("Spot", "Strike", "Years", "Rate", "Vol")))
    if min(s, k, t, v) <= 0 or kind not in {"call", "put"}:
        raise ValueError("Invalid optimal stopping inputs.")
    n = integer(steps, 2, 300, "Steps")
    dt = t / n
    u = math.exp(v * math.sqrt(dt))
    d = 1.0 / u
    disc = math.exp(-r * dt)
    p = (math.exp(r * dt) - d) / (u - d)
    sign = 1.0 if kind == "call" else -1.0
    j = np.arange(n + 1)
    vals = np.maximum(0.0, sign * (s * (u ** (n - j)) * (d ** j) - k))
    early_steps = 0
    for step in range(n - 1, -1, -1):
        cont = disc * (p * vals[:-1] + (1.0 - p) * vals[1:])
        jj = np.arange(step + 1)
        intr = np.maximum(0.0, sign * (s * (u ** (step - jj)) * (d ** jj) - k))
        if np.any(intr > cont + 1e-12):
            early_steps += 1
        vals = np.maximum(cont, intr)
    return {"optimal_stopping_value": float(vals[0]), "early_exercise_steps_count": early_steps, "steps": n}


def value_of_information(payoff_matrix: list[list[float]], state_probs: list[float],
                         signal_likelihoods: list[list[float]] | None = None) -> dict:
    """Expected Value of Perfect Information (EVPI) and Sample Information (EVSI)."""
    u = _rect_matrix(payoff_matrix, "Payoffs U[state][action]", max_rows=16, max_cols=16)
    p = np.asarray(series(state_probs, "State probs", u.shape[0]), dtype=float)
    if len(p) != u.shape[0] or np.any(p < 0) or not math.isclose(float(p.sum()), 1.0, abs_tol=1e-8):
        raise ValueError("Matched state probabilities summing to 1 required.")
    prior_best = float(np.max(p @ u))
    perfect_exp = float(p @ np.max(u, axis=1))
    out: dict = {"prior_max_expected_payoff": prior_best, "perfect_info_expected_payoff": perfect_exp, "evpi": max(0.0, perfect_exp - prior_best)}
    if signal_likelihoods is not None:
        lik = _rect_matrix(signal_likelihoods, "Signal likelihoods L[state][signal]", max_rows=u.shape[0], max_cols=16)
        if lik.shape[0] != u.shape[0] or np.any(lik < 0) or not np.allclose(lik.sum(axis=1), 1.0, atol=1e-8):
            raise ValueError("Each row of signal_likelihoods must sum to 1.")
        joint = p[:, None] * lik
        sig_probs = np.sum(joint, axis=0)
        exp_with_sig = 0.0
        for s_idx, sp in enumerate(sig_probs):
            if sp > 1e-12:
                post = joint[:, s_idx] / sp
                exp_with_sig += float(sp) * float(np.max(post @ u))
        out["sample_info_expected_payoff"] = exp_with_sig
        out["evsi"] = max(0.0, exp_with_sig - prior_best)
    return out
