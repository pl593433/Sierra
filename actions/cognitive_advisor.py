"""Read-only private tool for situational awareness, functional self-status, risk & judgment checks."""

from __future__ import annotations

import json

from core.cognitive_engine import get_cognitive_runtime, scan_untrusted_text
from core.speech_delivery import guidance_for_emotion
from memory.config_manager import get_cognitive_preferences, get_voice_preferences

TOOL_NAME = "decision_advisor"

# Optional lightweight runtime callback injected by main.py for live job/reminder inspection.
_RUNTIME_CONTEXT_PROVIDER = None


def set_runtime_context_provider(provider) -> None:
    global _RUNTIME_CONTEXT_PROVIDER
    _RUNTIME_CONTEXT_PROVIDER = provider


def _runtime_snapshot() -> dict:
    if callable(_RUNTIME_CONTEXT_PROVIDER):
        try:
            data = _RUNTIME_CONTEXT_PROVIDER()
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    return {}


def run(parameters: dict) -> str:
    if not isinstance(parameters, dict):
        return json.dumps({"status": "error", "message": "Supply a JSON object of parameters."})

    action = str(parameters.get("action") or "evaluate").strip().lower()
    rt = get_cognitive_runtime()
    prefs = get_cognitive_preferences()

    if action == "self_status":
        snap = _runtime_snapshot()
        return json.dumps(rt.functional_self_status(extra_context=snap, prefs=prefs), ensure_ascii=False)

    if action == "check_untrusted":
        text = str(parameters.get("context_text") or parameters.get("objective") or "")
        return json.dumps(scan_untrusted_text(text), ensure_ascii=False)

    if action == "proactive_scan":
        snap = _runtime_snapshot()
        res = rt.proactive_observations(
            active_jobs=snap.get("active_jobs"),
            system_metrics=snap.get("system_metrics"),
            reminders=snap.get("reminders"),
            prefs=prefs,
        )
        return json.dumps(res, ensure_ascii=False)

    if action == "reflect_outcome":
        if not prefs.get("learning_from_outcomes", True):
            return json.dumps({"status": "disabled", "message": "Outcome learning is disabled in preferences."})
        objective = str(parameters.get("objective") or "").strip()
        if not objective:
            return json.dumps({"status": "error", "message": "Provide the objective for outcome reflection."})
        rec = rt.record_verified_outcome(
            objective=objective,
            approach=str(parameters.get("candidate_action") or "unspecified"),
            predicted=str(parameters.get("predicted_outcome") or "unknown"),
            verified_outcome=str(parameters.get("verified_outcome") or "observed"),
            was_mistake=bool(parameters.get("was_mistake", False)),
            lesson=str(parameters.get("lesson") or ""),
            persist=True,
        )
        return json.dumps(rec, ensure_ascii=False)

    if action != "evaluate":
        return json.dumps({"status": "error", "message": f"Unsupported action '{action}'."})

    objective = str(parameters.get("objective") or "").strip()
    if not objective:
        return json.dumps({"status": "error", "message": "Provide objective to evaluate."})

    missing_raw = parameters.get("missing_information")
    missing_list = [str(m) for m in missing_raw] if isinstance(missing_raw, list) else []
    fin_meta = None
    if parameters.get("financial_meta_json"):
        try:
            decoded = json.loads(str(parameters["financial_meta_json"]))
            if isinstance(decoded, dict):
                fin_meta = decoded
        except (ValueError, TypeError):
            pass

    state = rt.evaluate_decision(
        objective,
        candidate_action=str(parameters.get("candidate_action") or ""),
        tool_name=str(parameters.get("tool_name") or ""),
        context_text=str(parameters.get("context_text") or ""),
        missing_info=missing_list,
        evidence_strength=str(parameters.get("evidence_quality") or "moderate").lower(),
        prefs=prefs,
        financial_meta=fin_meta,
        has_recent_failure=bool(parameters.get("has_recent_failure", False)),
    )
    payload = state.to_dict()
    if state.emotion_cue:
        nuance = guidance_for_emotion([state.emotion_cue], "clear", preferences=get_voice_preferences())
        if nuance:
            payload["voice_alignment_hint"] = nuance
    return json.dumps(payload, ensure_ascii=False)


TOOL = {
    "name": TOOL_NAME,
    "description": (
        "Private zero-cost local decision, situational awareness, bias-screening, risk/autonomy classification, "
        "functional self-status, untrusted-text screening, and verified-outcome reflection tool. "
        "Use only for complex, conflicting, risky, uncertain, or self-status requests — never for simple chat."
    ),
    "parameters": {
        "type": "OBJECT",
        "required": ["action"],
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["evaluate", "self_status", "check_untrusted", "proactive_scan", "reflect_outcome"],
            },
            "objective": {"type": "STRING", "description": "User's actual objective or claim being evaluated."},
            "candidate_action": {"type": "STRING", "description": "Proposed tool or step under evaluation."},
            "tool_name": {"type": "STRING", "description": "Target tool name if checking capability/autonomy."},
            "context_text": {"type": "STRING", "description": "Relevant constraints or external snippet to audit."},
            "evidence_quality": {"type": "STRING", "enum": ["strong", "moderate", "weak", "insufficient"]},
            "missing_information": {"type": "ARRAY", "items": {"type": "STRING"}},
            "financial_meta_json": {"type": "STRING", "description": "Optional JSON object e.g. stale_data, drawdown."},
            "has_recent_failure": {"type": "BOOLEAN"},
            "predicted_outcome": {"type": "STRING"},
            "verified_outcome": {"type": "STRING"},
            "was_mistake": {"type": "BOOLEAN"},
            "lesson": {"type": "STRING"},
        },
    },
    "handler": run,
}
