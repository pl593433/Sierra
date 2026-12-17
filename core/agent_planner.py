"""General deterministic + model-assisted task decomposition, validation, replanning, and verification."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from typing import Any

from core import agent_tools
from core.financial_policy import (
    _BROKER_MUTATION, _BROKER_RUNTIME, _BROKER_SECRET, _DIRECT, _FINANCE, _MUTATION,
)
from core.security_policy import scan_prompt_injection

_MAX_SUBTASKS = 8
_ALTERNATIVE_ROLES: dict[str, tuple[str, ...]] = {
    "wikipedia": ("books", "arxiv"),
    "books": ("wikipedia", "arxiv"),
    "arxiv": ("wikipedia", "books"),
    "data_analyst": ("knowledge",),
}

_EXCLUDE_MEMORY_RE = re.compile(
    r"\b(?:without|exclude|excluding|except|skip|avoid|no|not|"
    r"do\s+not\s+(?:use|check|search|include|access|recall)|"
    r"don'?t\s+(?:use|check|search|include|access|recall))\s+"
    r"(?:any\s+|my\s+)?(?:personal\s+|user\s+|private\s+)?memor(?:y|ies)\b",
    re.I,
)
_CLOCK_RE = re.compile(
    r"\b(?:current\s+(?:local\s+)?time|local\s+time|time\s+now|what\s+time(?:\s+is\s+it)?|"
    r"what'?s\s+the\s+time|current\s+date|today'?s\s+date|clock|abhi\s+kitne\s+baje|kitne\s+baje)\b",
    re.I,
)
_TIME_BARE_RE = re.compile(r"\btime\b", re.I)
_TIME_NON_CLOCK_RE = re.compile(
    r"\b(?:time\s+complexity|compile[- ]time|run[- ]?time|real[- ]time|idle\s+time|first[- ]time)\b",
    re.I,
)
_SYSTEM_STATUS_RE = re.compile(
    r"\b(?:system\s+status|system\s+info(?:rmation)?|cpu|ram|memory\s+usage|disk|battery|uptime|processes|hardware)\b",
    re.I,
)
_PROG_KNOWLEDGE_RE = re.compile(
    r"\b(?:java|python|cpp|c\+\+|rust|golang|typescript|javascript|hashmap|hash\s*map|hash\s*table|"
    r"arraylist|linked\s*list|binary\s+tree|dsa|algorithm|data\s+structure|"
    r"programming\s+knowledge(?:\s+base)?|stdlib|syntax)\b",
    re.I,
)
_REPO_INSPECT_RE = re.compile(
    r"\b(?:repo(?:sitory)?|codebase|project|analyze\s+code|inspect\s+code|bug|test\s+suite)\b",
    re.I,
)
_LOCAL_KNOWLEDGE_RE = re.compile(
    r"\b(?:knowledge(?:\s+base)?|local\s+files|documentation|given\s+data)\b",
    re.I,
)
_PERSONAL_MEMORY_RE = re.compile(
    r"\b(?:personal\s+memor(?:y|ies)|remember(?:ed)?|recall|my\s+notes|saved\s+notes|past\s+conversation)\b",
    re.I,
)
_MEMORY_WORD_RE = re.compile(r"\bmemor(?:y|ies)\b", re.I)
_MEMORY_USAGE_RE = re.compile(r"\bmemory\s+(?:usage|leak|management|model|footprint|limit)\b", re.I)


def _extract_constraints(text: str) -> dict[str, bool]:
    lower = " ".join(str(text or "").split()).casefold()
    stripped_exclusions = _EXCLUDE_MEMORY_RE.sub(" ", lower)
    exclude_memory = bool(_EXCLUDE_MEMORY_RE.search(lower))
    clock_req = bool(
        _CLOCK_RE.search(lower)
        or (_TIME_BARE_RE.search(lower) and not _TIME_NON_CLOCK_RE.search(lower))
    )
    sys_req = bool(_SYSTEM_STATUS_RE.search(lower))
    prog_req = bool(_PROG_KNOWLEDGE_RE.search(lower))
    repo_req = bool(_REPO_INSPECT_RE.search(lower))
    know_req = bool(_LOCAL_KNOWLEDGE_RE.search(lower))
    mem_req = bool(
        not exclude_memory
        and (
            _PERSONAL_MEMORY_RE.search(stripped_exclusions)
            or (_MEMORY_WORD_RE.search(stripped_exclusions) and not _MEMORY_USAGE_RE.search(stripped_exclusions))
        )
    )
    return {
        "exclude_memory": exclude_memory,
        "clock": clock_req,
        "system": sys_req,
        "programming": prog_req,
        "repo": repo_req,
        "knowledge": know_req,
        "memory": mem_req,
    }


def _extract_knowledge_topic(goal: str) -> str:
    cleaned = _EXCLUDE_MEMORY_RE.sub(" ", " ".join(str(goal or "").split()))
    cleaned = re.sub(
        r"^(?:please\s+)?(?:(?:tell\s+me|get|check|show|give)\s+(?:the\s+)?(?:current\s+(?:local\s+)?time|local\s+time|time|date)\s*(?:only\s*)?(?:and|then|,)?\s*)+",
        "", cleaned, flags=re.I,
    )
    cleaned = re.sub(
        r"^(?:and\s+|then\s+)?(?:search|check|query|lookup|find|explain|summarize|describe|tell\s+me\s+about)\s+"
        r"(?:(?:in|on|from)\s+)?(?:the\s+)?(?:available\s+)?(?:local\s+)?(?:programming\s+)?(?:knowledge(?:\s+base)?\s*)?(?:for|about|on)?\s*",
        "", cleaned, flags=re.I,
    )
    cleaned = re.sub(
        r"\b(?:using|from|in)\s+(?:the\s+)?(?:available\s+)?(?:local\s+)?(?:programming\s+)?knowledge(?:\s+base)?\b.*$",
        "", cleaned, flags=re.I,
    )
    cleaned = re.sub(r"\b(?:local\s+only|only)\b\s*$", "", cleaned, flags=re.I)
    cleaned = " ".join(cleaned.strip(" .,;:").split())
    return (cleaned or _extract_topic(goal))[:240]

_PLAN_JSON_SCHEMA = {
    "type": "OBJECT",
    "required": ["goal", "subtasks"],
    "properties": {
        "goal": {"type": "STRING"},
        "subtasks": {
            "type": "ARRAY",
            "minItems": 1,
            "maxItems": _MAX_SUBTASKS,
            "items": {
                "type": "OBJECT",
                "required": [
                    "id", "role", "argument", "depends_on",
                    "data_sensitivity", "expected_outcome", "verification_criteria",
                ],
                "properties": {
                    "id": {"type": "STRING"},
                    "role": {"type": "STRING"},
                    "argument": {"type": "STRING"},
                    "depends_on": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "data_sensitivity": {"type": "STRING", "enum": ["public", "local_private"]},
                    "expected_outcome": {"type": "STRING"},
                    "verification_criteria": {"type": "STRING"},
                },
            },
        },
    },
}


@dataclass(frozen=True, slots=True)
class PlannedSubtask:
    id: str
    role: str
    tool: str
    input_params: dict[str, Any]
    dependencies: tuple[str, ...]
    permissions: tuple[str, ...]
    data_sensitivity: str  # public | local_private
    execution_limit: dict[str, int]
    expected_outcome: str
    verification_criteria: str
    argument: str = ""

    def to_step_dict(self) -> dict[str, Any]:
        item: dict[str, Any] = {"id": self.id, "role": self.role, "depends_on": list(self.dependencies)}
        if self.argument:
            item["argument"] = self.argument
        return item


@dataclass(frozen=True, slots=True)
class AgentPlan:
    goal: str
    public: bool
    planner_mode: str  # deterministic | model_assisted
    subtasks: tuple[PlannedSubtask, ...]
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_step_dicts(self) -> list[dict[str, Any]]:
        return [sub.to_step_dict() for sub in self.subtasks]


def _extract_topic(goal: str) -> str:
    cleaned = " ".join(goal.strip().split())
    cleaned = re.sub(
        r"^(?:research|investigate|analyze|explain|compare|summarize|plan|check|review)\s+(?:about|on|for)?\s*",
        "", cleaned, flags=re.I,
    )
    return (cleaned or goal.strip())[:240]


def _build_subtask(
    sid: str,
    role: str,
    argument: str = "",
    deps: tuple[str, ...] = (),
    *,
    expected_outcome: str = "",
    verification_criteria: str = "non_empty",
) -> PlannedSubtask:
    spec = agent_tools.ROLES[role]
    sensitivity = "public" if spec.public else "local_private"
    return PlannedSubtask(
        id=sid,
        role=role,
        tool=spec.tool,
        input_params=agent_tools._args(role, argument),
        dependencies=deps,
        permissions=(spec.capability.value,),
        data_sensitivity=sensitivity,
        execution_limit={"timeout_s": 30, "max_retries": 1 if spec.public else 0},
        expected_outcome=expected_outcome or f"Verified output from {role}",
        verification_criteria=verification_criteria,
        argument=argument,
    )


def _guard_goal(text: str) -> None:
    scan = scan_prompt_injection(text)
    if not scan.is_clean and scan.threat_level.value in {"high", "critical"}:
        raise agent_tools.AgentDenied("The planning request triggered the prompt-injection policy.")
    if (_DIRECT.search(text) or _BROKER_MUTATION.search(text) or _BROKER_RUNTIME.search(text)
            or _BROKER_SECRET.search(text) or (_FINANCE.search(text) and _MUTATION.search(text))):
        raise agent_tools.AgentDenied("The financial execution policy denied the planning request.")


def decompose_deterministic(goal: str, *, public: bool = False) -> AgentPlan:
    """Deterministically decompose a natural-language goal into a validated DAG."""
    text = " ".join(str(goal or "").split()).strip()
    if not text or len(text) > 1200:
        raise ValueError("Provide a clear goal of up to 1,200 characters.")
    _guard_goal(text)
    topic = _extract_topic(text)
    lower = text.casefold()

    subtasks: list[PlannedSubtask] = []
    if public:
        subtasks.append(_build_subtask("wiki", "wikipedia", topic, expected_outcome="Wikipedia background summary"))
        if any(k in lower for k in ("paper", "arxiv", "study", "algorithm", "ml", "ai", "research", "scientific")):
            subtasks.append(_build_subtask("papers", "arxiv", topic, expected_outcome="ArXiv academic preprints"))
            src_ids = ("wiki", "papers")
        else:
            subtasks.append(_build_subtask("books", "books", topic, expected_outcome="Open Library bibliographic references"))
            src_ids = ("wiki", "books")
        subtasks.append(_build_subtask(
            "brief", "synthesize", deps=src_ids,
            expected_outcome="Cited synthesis report", verification_criteria="has_citations",
        ))
        subtasks.append(_build_subtask(
            "citations", "verify_sources", deps=(*src_ids, "brief"),
            expected_outcome="Verified citation provenance", verification_criteria="non_empty",
        ))
    else:
        constraints = _extract_constraints(text)
        if any(k in lower for k in ("security", "audit", "injection", "policy", "vulnerability")):
            sec_arg = re.sub(r"\b(?:trading|market|nifty|fyers|portfolio|stock|shares?)\b", "local", topic, flags=re.I).strip() or "prompt safety"
            subtasks.append(_build_subtask("sec", "security_reviewer", sec_arg, expected_outcome="Security scan report"))
        if any(k in lower for k in ("trade", "trading", "market", "nifty", "portfolio", "risk")):
            subtasks.append(_build_subtask("mkt", "trading", expected_outcome="Read-only trading intelligence assessment"))
        if any(k in lower for k in ("quant", "calculate", "math", "sharpe", "variance", "formula")) and re.search(r"[\d+\-*/%]", text):
            expr_match = re.search(r"[\d\s.+\-*/()%^]{3,}", text)
            if expr_match:
                subtasks.append(_build_subtask("calc", "quant", expr_match.group(0).strip(), expected_outcome="Computed result"))
        if constraints["clock"]:
            subtasks.append(_build_subtask(
                "clock", "clock", expected_outcome="Current local timestamp",
                verification_criteria="non_empty",
            ))
        if constraints["system"]:
            subtasks.append(_build_subtask("sys", "mac_automation", expected_outcome="Local system snapshot"))
        if constraints["programming"]:
            prog_arg = _extract_knowledge_topic(text)
            subtasks.append(_build_subtask(
                "prog", "programmer", prog_arg,
                expected_outcome=f"Verified local programming knowledge for {prog_arg}",
            ))
        elif constraints["repo"]:
            proj_match = re.search(r"(?:project|repo)\s+([A-Za-z0-9 _-]{2,40})", text, re.I)
            proj = proj_match.group(1).strip() if proj_match else "Sierra"
            subtasks.append(_build_subtask("dev", "programmer", f"repo:{proj}", expected_outcome="Codebase inspection summary"))
        elif constraints["knowledge"]:
            know_arg = _extract_knowledge_topic(text)
            subtasks.append(_build_subtask(
                "know", "knowledge", know_arg,
                expected_outcome=f"Verified local knowledge for {know_arg}",
            ))
        if constraints["memory"]:
            subtasks.append(_build_subtask("mem", "memory", topic, expected_outcome="Local personal memory hits"))
        if not subtasks:
            subtasks.append(_build_subtask("know", "knowledge", topic, expected_outcome="Relevant local knowledge hits"))
            subtasks.append(_build_subtask("clock", "clock", expected_outcome="Current local timestamp"))

        if len(subtasks) > 1:
            subtasks.append(_build_subtask(
                "summary", "collect", deps=tuple(s.id for s in subtasks),
                expected_outcome="Consolidated local answer", verification_criteria="non_empty",
            ))

    if len(subtasks) > _MAX_SUBTASKS:
        subtasks = subtasks[:_MAX_SUBTASKS]

    plan = AgentPlan(
        goal=text,
        public=public,
        planner_mode="deterministic",
        subtasks=tuple(subtasks),
    )
    validate_structured_plan(plan)
    return plan


def decompose_with_model(goal: str, *, public: bool = False, model_caller=None) -> AgentPlan:
    """Use Gemini as an untrusted proposal generator, then validate deterministically (falling back if needed)."""
    text = " ".join(str(goal or "").split()).strip()
    if not text or len(text) > 1200:
        raise ValueError("Provide a clear goal of up to 1,200 characters.")
    _guard_goal(text)

    allowed_roles = [
        name for name, role in agent_tools.ROLES.items()
        if (public or not role.public) and name not in {"planner"}
    ]
    prompt = (
        "Propose a read-only multi-step execution DAG in JSON for the user goal.\n"
        f"Allowed roles: {', '.join(sorted(allowed_roles))}.\n"
        "Constraints: max 6 subtasks, lowercase step IDs, no cycles, private steps must never feed public steps, "
        "no financial execution or system mutations; use 'clock' (not 'mac_automation') for time/date, "
        "use 'programmer'/'knowledge' (not 'memory') for programming/technical knowledge, and honor explicit exclusions.\n"
        f"Goal: {text}"
    )

    if model_caller is None:
        from core import gemini
        model_caller = lambda p: gemini.as_json(
            p, tier=gemini.SMART, config={"response_mime_type": "application/json", "response_schema": _PLAN_JSON_SCHEMA},
            timeout_ms=12_000,
        )

    proposal = None
    try:
        proposal = model_caller(prompt)
    except Exception:
        proposal = None

    if isinstance(proposal, dict) and isinstance(proposal.get("subtasks"), list) and proposal["subtasks"]:
        try:
            subtasks: list[PlannedSubtask] = []
            for raw in proposal["subtasks"][:_MAX_SUBTASKS]:
                if not isinstance(raw, dict):
                    raise ValueError("Invalid subtask item")
                sid = str(raw.get("id") or "").strip().lower()
                role = str(raw.get("role") or "").strip()
                if role not in agent_tools.ROLES:
                    raise ValueError(f"Unsupported role {role}")
                spec = agent_tools.ROLES[role]
                arg = str(raw.get("argument") or "").strip() if spec.argument else ""
                if spec.argument and not arg:
                    arg = _extract_topic(text)
                deps = tuple(str(d).strip().lower() for d in (raw.get("depends_on") or []) if isinstance(d, str))
                subtasks.append(_build_subtask(
                    sid,
                    role,
                    arg,
                    deps,
                    expected_outcome=str(raw.get("expected_outcome") or "")[:160],
                    verification_criteria=str(raw.get("verification_criteria") or "non_empty")[:80],
                ))
            plan = AgentPlan(
                goal=text,
                public=public,
                planner_mode="model_assisted",
                subtasks=tuple(subtasks),
            )
            validate_structured_plan(plan)
            return plan
        except (ValueError, KeyError, TypeError):
            # Model proposal was untrusted/invalid; fall back safely to deterministic planner.
            pass

    return decompose_deterministic(text, public=public)


def validate_structured_plan(plan: AgentPlan) -> None:
    """Deterministically validate a structured AgentPlan against orchestration & security rules."""
    from core import agent_orchestration

    agent_orchestration.validate_plan(plan.to_step_dicts(), public=plan.public)
    constraints = _extract_constraints(plan.goal)
    roles = [sub.role for sub in plan.subtasks]
    if constraints["exclude_memory"] and "memory" in roles:
        raise agent_tools.AgentDenied("Personal memory retrieval was explicitly excluded by the request.")
    if (constraints["programming"] or constraints["knowledge"]) and not constraints["memory"] and "memory" in roles:
        raise ValueError("Knowledge/programming requests must use programmer/knowledge roles rather than personal memory.")
    if constraints["clock"] and not constraints["system"]:
        if "mac_automation" in roles or "clock" not in roles:
            raise ValueError("Current local time requests must use the clock role instead of mac_automation.")
    for sub in plan.subtasks:
        spec = agent_tools.ROLES[sub.role]
        expected_sens = "public" if spec.public else "local_private"
        if sub.data_sensitivity != expected_sens:
            raise agent_tools.AgentDenied("Subtask sensitivity classification mismatch.")


def alternative_step(step, *, public: bool, already_tried: set[str]):
    """Select a deterministic, permitted alternative role when a step fails."""
    from core.agent_orchestration import Step

    candidates = _ALTERNATIVE_ROLES.get(step.role, ())
    for alt_role in candidates:
        if alt_role in already_tried or alt_role not in agent_tools.ROLES:
            continue
        spec = agent_tools.ROLES[alt_role]
        if spec.public and not public:
            continue
        arg = step.argument if spec.argument else ""
        if spec.argument and not arg:
            continue
        candidate = Step(step.identifier, alt_role, arg, step.dependencies)
        try:
            agent_tools.authorize(candidate, public=public)
        except agent_tools.AgentDenied:
            continue
        return candidate
    return None


def verify_step_outcome(result: str, criteria: str = "non_empty") -> tuple[bool, str]:
    """Verify a step's output against deterministic verification criteria."""
    text = (result or "").strip()
    if not text:
        return False, "Empty step output."
    crit = (criteria or "non_empty").strip().lower()
    if crit == "has_citations":
        if "http://" not in text and "https://" not in text:
            return False, "Expected cited URLs in synthesis output."
    elif crit == "json_valid":
        try:
            json.loads(text)
        except ValueError:
            return False, "Expected valid JSON output."
    elif crit.startswith("min_length:"):
        try:
            minimum = int(crit.split(":", 1)[1])
            if len(text) < minimum:
                return False, f"Output shorter than {minimum} characters."
        except ValueError:
            pass
    return True, "verified"


__all__ = [
    "AgentPlan",
    "PlannedSubtask",
    "alternative_step",
    "decompose_deterministic",
    "decompose_with_model",
    "validate_structured_plan",
    "verify_step_outcome",
]
