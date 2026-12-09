"""Read-only lookup tool for Sierra's 25-domain mathematical capability and formula registries."""

from __future__ import annotations

import json

from core.quant_registry import coverage_summary, search_capabilities, search_formulas


def run(parameters):
    if not isinstance(parameters, dict):
        return "Supply an action for quant_registry."
    action = str(parameters.get("action") or "coverage").strip().casefold()
    query = str(parameters.get("query") or "").strip()
    domain_id = parameters.get("domain_id")
    status = str(parameters.get("status") or "").strip()
    try:
        limit = int(parameters.get("limit", 10) or 10)
    except (TypeError, ValueError):
        limit = 10

    if action == "coverage":
        result = coverage_summary()
    elif action == "search_capabilities":
        result = search_capabilities(query, domain_id=domain_id, status=status, limit=limit)
    elif action == "search_formulas":
        result = search_formulas(query, domain_id=domain_id, limit=limit)
    else:
        return "Use action coverage, search_capabilities, or search_formulas."
    return json.dumps(result, ensure_ascii=False)


TOOL = {
    "name": "quant_registry",
    "description": (
        "Inspect Sierra's 25-domain mathematical capability coverage audit and centralized formula registry "
        "(expressions, symbols, units, valid ranges, assumptions, derivation origins, edge cases, and validation status)."
    ),
    "parameters": {
        "type": "OBJECT",
        "required": ["action"],
        "properties": {
            "action": {"type": "STRING", "enum": ["coverage", "search_capabilities", "search_formulas"]},
            "query": {"type": "STRING", "description": "Mathematical topic, formula name, or capability keyword."},
            "domain_id": {"type": "INTEGER", "description": "Optional domain ID from 1 to 25."},
            "status": {"type": "STRING", "description": "Optional status filter: COMPLETE, PARTIAL, MISSING, DATA_REQUIRED, KNOWLEDGE_ONLY."},
            "limit": {"type": "INTEGER", "description": "Maximum results to return (default 10)."},
        },
    },
    "handler": run,
}
