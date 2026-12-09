"""Unified numerical research tool for Sierra's action registry."""

import json

import numpy as np

from core import financial_distributions as distribution
from core import financial_statistics as stats

_OPERATIONS = {
    "matrix": (stats.matrix_operation, ("method", "matrix"), ("other", "vector")),
    "integrate": (stats.numerical_integral, ("values", "coordinates"), ()),
    "spectrum": (stats.spectrum, ("values",), ("sample_spacing",)),
    "combinatorics": (stats.combinatorics, ("n", "k"), ()),
    "probability_table": (stats.probability_table, ("counts",), ()),
    "bayes_hypotheses": (stats.bayes_hypotheses, ("priors", "likelihoods"), ()),
    "distribution_catalog": (distribution.catalog, (), ()),
    "distribution_evaluate": (distribution.evaluate, ("name", "params"), ("points", "probabilities")),
    "distribution_sample": (distribution.sample, ("name", "params"), ("size", "seed")),
    "distribution_fit": (distribution.fit, ("name", "observations"), ()),
    "describe": (stats.describe, ("values",), ("probabilities",)),
    "outliers": (stats.outliers, ("values",), ("method", "cutoff")),
    "association": (stats.association, ("values", "paired_values"), ("method", "controls")),
    "regression": (stats.regression, ("target", "features"), ()),
    "resample": (stats.resample, ("values", "method"), ("seed", "repetitions", "confidence", "paired_values")),
    "adjust_p": (stats.adjusted_p, ("values",), ("method",)),
    "z_test_mean": (stats.z_test_mean, ("values", "population_sd"), ("null_mean", "confidence")),
}


def run(parameters):
    if not isinstance(parameters, dict):
        return "Supply an object of statistical research inputs."
    operation = parameters.get("operation")
    if not isinstance(operation, str) or operation not in _OPERATIONS:
        return "Unsupported statistical operation."
    function, required, optional = _OPERATIONS[operation]
    if set(parameters) - {"operation", *required, *optional}:
        return "Unexpected parameters for this statistical operation."
    missing = [name for name in required if name not in parameters]
    if missing:
        return "Missing inputs: " + ", ".join(missing)
    if "method" in parameters and not isinstance(parameters["method"], str):
        return "Method must be a string."
    arguments = {name: parameters[name] for name in (*required, *optional) if name in parameters}
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            result = function(**arguments)
        return json.dumps({"operation": operation, "result": result}, allow_nan=False)
    except (ValueError, ArithmeticError, np.linalg.LinAlgError) as error:
        return f"Calculation unavailable: {error}"


_NUMBER = {"type": "NUMBER"}
_VECTOR = {"type": "ARRAY", "items": _NUMBER}
_MATRIX = {"type": "ARRAY", "items": _VECTOR}
_METHODS = [
    "multiply", "transpose", "svd", "qr", "solve", "symmetric_eigen", "cholesky",
    "pearson", "spearman", "kendall", "partial", "iqr", "z_score", "bootstrap_mean", "permutation_mean_difference",
    "bonferroni", "holm", "benjamini_hochberg",
]

TOOL = {
    "name": "financial_statistics",
    "description": (
        "Read-only mathematical, probability and statistical research. Matrix operations solve Ax=b "
        "or decompose supplied matrices. Integrate and spectrum operate on supplied sampled values. "
        "Probability table takes a joint count matrix; Bayes takes prior and likelihood vectors. "
        "Use distribution_catalog for ordered parameters and supported methods. "
        "Distribution samples and resampling use explicit/default seeds and are synthetic. "
        "Describe gives sample statistics, outliers flags IQR or Z-score extremes, association gives correlation, "
        "regression fits OLS with an intercept, resample tests mean differences or bootstraps a mean, "
        "adjust_p handles multiplicity, and z_test_mean needs known population SD. "
        "Never invent inputs or treat these results as operational forecasts."
    ),
    "parameters": {"type": "OBJECT", "required": ["operation"], "properties": {
        "operation": {"type": "STRING", "enum": list(_OPERATIONS)},
        "method": {"type": "STRING", "enum": _METHODS},
        "name": {"type": "STRING", "description": "Distribution name from distribution_catalog."},
        "params": {**_VECTOR, "description": "Ordered distribution parameters from distribution_catalog. Use integer values for discrete counts."},
        **{key: _VECTOR for key in ("vector", "values", "coordinates", "priors", "likelihoods", "points",
                                    "probabilities", "observations", "paired_values", "target")},
        **{key: _MATRIX for key in ("matrix", "other", "counts", "controls", "features")},
        **{key: _NUMBER for key in ("sample_spacing", "confidence", "null_mean", "population_sd", "cutoff")},
        **{key: {"type": "INTEGER"} for key in ("n", "k", "size", "seed", "repetitions")},
    }},
    "handler": run,
}
