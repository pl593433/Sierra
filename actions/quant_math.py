"""Read-only Sierra action for core, linear algebra, calculus, numerical, optimization, game & signal math."""

from __future__ import annotations

import json

import numpy as np

from core import quant_core_math as qcm
from core import quant_optimization as qo
from core import quant_signal as qsig

_OPERATIONS = {
    "progression": qcm.progression_analysis,
    "polynomial": qcm.polynomial_eval_roots,
    "complex": qcm.complex_operation,
    "logic_truth_table": qcm.logic_truth_table,
    "graph": qcm.graph_analysis,
    "recurrence": qcm.linear_recurrence,
    "linear_algebra_ext": qcm.linear_algebra_ext,
    "covariance_shrinkage": qcm.covariance_shrinkage,
    "nearest_psd": qcm.nearest_psd,
    "autodiff": qcm.autodiff,
    "symbolic_derivative": qcm.symbolic_derivative,
    "numerical_calculus": qcm.numerical_calculus,
    "solve_ode": qcm.solve_ode,
    "heat_pde": qcm.heat_equation_crank_nicolson,
    "root_find": qcm.root_find,
    "interpolate": qcm.interpolate,
    "integrate": qcm.integrate_expression,
    "solve_lp": qo.solve_lp,
    "solve_qp": qo.solve_qp,
    "optimize_nonlinear": qo.optimize_nonlinear,
    "zero_sum_game": qo.zero_sum_game,
    "mdp_solve": qo.mdp_solve,
    "bandit_simulate": qo.bandit_simulate,
    "prospect_theory": qo.prospect_theory_value,
    "causal_filter": qsig.causal_filter,
    "psd": qsig.power_spectral_density,
    "haar_wavelet": qsig.haar_wavelet_transform,
    "cross_correlation": qsig.cross_correlation,
    "information_metrics": qsig.information_metrics,
    "set_operations": qcm.set_operations,
    "asymptotic_growth": qcm.asymptotic_growth,
    "sparse_csr_solve": qcm.sparse_csr_solve,
    "taylor_expansion": qcm.taylor_expansion,
    "multiple_integral_2d": qcm.multiple_integral_2d,
    "improper_integral": qcm.improper_integral,
    "fem_1d_poisson": qcm.fem_1d_poisson,
    "richardson_extrapolation": qcm.richardson_extrapolation,
    "floating_point_diagnostics": qcm.floating_point_diagnostics,
    "solve_milp": qo.solve_milp_branch_bound,
    "sqp_penalty_nlp": qo.sqp_penalty_nlp,
    "bayesian_optimize": qo.bayesian_optimize,
    "genetic_algorithm": qo.genetic_algorithm,
    "bimatrix_nash": qo.bimatrix_nash,
    "optimal_stopping_tree": qo.optimal_stopping_tree,
    "value_of_information": qo.value_of_information,
    "laplace_z_transform": qsig.laplace_z_transform,
}


def run(parameters):
    if not isinstance(parameters, dict):
        return "Supply an object of mathematical parameters."
    operation = parameters.get("operation")
    if not isinstance(operation, str) or operation not in _OPERATIONS:
        return "Unsupported quant_math operation."

    kwargs = {}
    if "params_json" in parameters and parameters["params_json"] is not None:
        raw = parameters["params_json"]
        if isinstance(raw, dict):
            kwargs.update(raw)
        elif isinstance(raw, str) and raw.strip():
            try:
                decoded = json.loads(raw)
            except json.JSONDecodeError as exc:
                return f"Invalid params_json: {exc}"
            if not isinstance(decoded, dict):
                return "params_json must decode to a JSON object."
            kwargs.update(decoded)

    for k, v in parameters.items():
        if k not in {"operation", "params_json"} and v is not None:
            kwargs[k] = v

    fn = _OPERATIONS[operation]
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            result = fn(**kwargs)
        return json.dumps({"operation": operation, "result": result}, allow_nan=False)
    except (TypeError, ValueError, ArithmeticError, np.linalg.LinAlgError) as error:
        return f"Calculation unavailable: {error}"


_NUMBER = {"type": "NUMBER"}
_VECTOR = {"type": "ARRAY", "items": _NUMBER}
_MATRIX = {"type": "ARRAY", "items": _VECTOR}

TOOL = {
    "name": "quant_math",
    "description": (
        "Read-only deterministic mathematics engine covering fundamental math (progressions, polynomials, "
        "complex, logic, graphs, recurrences), extended linear algebra (PCA, FastICA, Ledoit-Wolf shrinkage, "
        "Higham nearest PSD, LU, pinv), calculus (dual-number autodiff, symbolic derivative, Hessian, Jacobian, "
        "RK45 ODE, Crank-Nicolson PDE), numerical analysis (Brent/Newton/Bisection/Secant root finding, cubic "
        "splines, Gauss-Legendre/adaptive Simpson integration), optimization (Simplex LP, QP, BFGS/L-BFGS/DE/PSO), "
        "game/decision theory (minimax, MDP Bellman, bandits, prospect theory), and signal/information theory "
        "(causal filters, PSD, Haar wavelets, KL/JS/permutation/sample/transfer entropy). Pass parameters directly "
        "or via params_json for nested dicts/arrays."
    ),
    "parameters": {
        "type": "OBJECT",
        "required": ["operation"],
        "properties": {
            "operation": {"type": "STRING", "enum": list(_OPERATIONS)},
            "params_json": {"type": "STRING", "description": "JSON object string of arguments for the chosen operation."},
            "expression": {"type": "STRING"},
            "method": {"type": "STRING"},
            "kind": {"type": "STRING"},
            "values": _VECTOR,
            "matrix": _MATRIX,
            "a": _NUMBER,
            "b": _NUMBER,
            "tol": _NUMBER,
            "seed": {"type": "INTEGER"},
        },
    },
    "handler": run,
}
