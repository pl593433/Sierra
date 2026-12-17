"""Deterministic, read-only commands and safe local calculations from Command Input."""

from __future__ import annotations

import ast
from dataclasses import dataclass
import operator
import os
import re
import threading

_CLOCK = frozenset({
    "time", "date", "current time", "current local time", "current local time only",
    "local time", "local time only", "current date", "time now", "time only", "today's date",
    "what time is it", "what is the current time", "what is the current local time",
    "what's the time", "tell me the time", "tell me the current time",
    "tell me the current local time", "tell me the current local time only",
    "what is today's date", "what's today's date", "what day is it",
    "time batao", "date batao", "abhi kitne baje hain", "kitne baje hain",
    "aaj ki date", "aaj ki tarikh", "aaj kya date hai",
    "अभी कितने बजे हैं", "समय बताओ", "आज की तारीख", "आज तारीख क्या है",
})
_SYSTEM = frozenset({
    "system status", "system information", "system info", "system ka status",
    "system ka status batao", "सिस्टम की जानकारी", "सिस्टम का स्टेटस",
})
_DISK = frozenset({
    "disk space", "disk status", "storage status", "storage space",
    "disk space batao", "storage kitna hai", "kitni storage bachi hai",
})
_BATTERY = frozenset({
    "battery", "battery status", "battery level", "charging status",
    "battery kitni hai", "battery batao", "charge kitna hai",
})
_TASK_LIST = frozenset({
    "list background tasks", "show background tasks", "background tasks",
    "background tasks dikhao", "बैकग्राउंड टास्क दिखाओ",
})
_TASK_STATUS = re.compile(r"(?:background )?task status(?: #?([1-9][0-9]{0,8}))?")
_CONTEXT_TASK = re.compile(
    r"(?:check (?:that|the same|last) task(?: again)?|same task status|uska kya hua|us ka kya hua|उसका क्या हुआ|wahi wala kaam|us task ka status(?: batao)?|phir se task check karo)"
)
_WAKE_PREFIX = re.compile(r"^(?:(?:hey|ok|hello) )?sierra(?=[:,! ]|$)[:,! ]*")

_KNOWLEDGE_QUERY = re.compile(
    r"^(?:search\s+(?:the\s+)?local\s+(?:programming\s+)?knowledge(?:\s+base)?(?:\s+for)?|"
    r"local\s+(?:programming\s+)?knowledge(?:\s+search)?|check\s+local\s+files(?:\s+for)?|"
    r"notes\s+mein\s+search\s+karo|local\s+notes\s+mein\s+dhundo)\s+(.+)$"
)
_MEMORY_QUERY = re.compile(
    r"^(?:recall memory(?: for| about)?|search memory(?: for)?|memory mein check karo|yaad hai kya)\s+(.+)$"
)
_CALC_PREFIX = re.compile(r"^(?:calculate|calc|compute|evaluate|kitna hoga|hisab karo|what is)\s+(.+)$")
_PCT_OF = re.compile(r"^(\d+(?:\.\d+)?)\s*%\s*(?:of|ka)\s*(\d+(?:\.\d+)?)$")
_KA_PCT = re.compile(r"^(\d+(?:\.\d+)?)\s+ka\s+(\d+(?:\.\d+)?)\s*%$")
_PURE_EXPR = re.compile(r"^[\d\s.+\-*/()%^]+$")

_COMPOUND_OR_UNSAFE = re.compile(
    r'["\'\n\r]|'
    r"\b(?:and|then|after that|aur|phir|also|plus run|execute|delete|remove|cancel|send|open|"
    r"buy|sell|order|trade|fyers|zerodha|transfer|password|token|api[_ ]?key)\b",
    re.I,
)
_AMBIGUOUS = frozenset({
    "search local knowledge", "search local knowledge for", "local knowledge",
    "recall memory", "search memory", "calculate", "calc", "compute",
    "check it again", "check again", "status", "usko check karo",
})

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}

_ctx_lock = threading.Lock()
_recent_context: dict[str, object] = {"last_task_id": None, "last_topic": ""}


def _safe_eval_expr(expr: str) -> float | int | None:
    """Evaluate strictly bounded pure arithmetic using ast.parse (never eval)."""
    cleaned = expr.strip().replace("^", "**")
    if not cleaned or len(cleaned) > 80 or not re.fullmatch(r"[\d\s.+\-*/()%]+", cleaned):
        return None
    try:
        node = ast.parse(cleaned, mode="eval")
    except SyntaxError:
        return None

    def _walk(item, depth=0):
        if depth > 14:
            raise ValueError("Expression too deep")
        if isinstance(item, ast.Expression):
            return _walk(item.body, depth + 1)
        if isinstance(item, ast.Constant) and isinstance(item.value, (int, float)) and not isinstance(item.value, bool):
            return item.value
        if isinstance(item, ast.UnaryOp) and type(item.op) in _UNARY_OPS:
            return _UNARY_OPS[type(item.op)](_walk(item.operand, depth + 1))
        if isinstance(item, ast.BinOp) and type(item.op) in _BIN_OPS:
            left = _walk(item.left, depth + 1)
            right = _walk(item.right, depth + 1)
            if isinstance(item.op, ast.Pow) and (abs(right) > 100 or abs(left) > 1_000_000):
                raise ValueError("Exponent out of safe bounds")
            if isinstance(item.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
                raise ValueError("Division by zero")
            return _BIN_OPS[type(item.op)](left, right)
        raise ValueError("Unsupported syntax")

    try:
        value = _walk(node)
    except (ValueError, OverflowError, ZeroDivisionError):
        return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return round(value, 6) if isinstance(value, float) else value


@dataclass(frozen=True)
class InstantCommand:
    tool: str
    args: dict
    title: str


def record_context(*, task_id: int | None = None, topic: str | None = None) -> None:
    with _ctx_lock:
        if task_id is not None:
            _recent_context["last_task_id"] = task_id
        if topic is not None:
            _recent_context["last_topic"] = topic[:120]


def clear_context() -> None:
    with _ctx_lock:
        _recent_context["last_task_id"] = None
        _recent_context["last_topic"] = ""


def _current_context(override: dict | None) -> dict:
    if isinstance(override, dict):
        return override
    with _ctx_lock:
        return dict(_recent_context)


def classify(text: str, *, context: dict | None = None) -> InstantCommand | None:
    """Whole-command matching prevents execution from a quotation or compound prompt."""
    if os.environ.get("SIERRA_INSTANT_COMMANDS") == "0" or not isinstance(text, str) or len(text) > 160:
        return None
    raw = text.strip()
    if not raw:
        return None
    normalized = " ".join(raw.casefold().split()).strip().rstrip("?.!।").rstrip()
    normalized = _WAKE_PREFIX.sub("", normalized).strip()
    if not normalized:
        return None

    # Never shortcut quoted, compound, or sensitive requests.
    if _COMPOUND_OR_UNSAFE.search(raw):
        return None

    if normalized in _CLOCK:
        return InstantCommand("current_time", {}, "Local time and date")
    if normalized in _SYSTEM:
        return InstantCommand("system_status", {}, "System status")
    if normalized in _DISK:
        return InstantCommand("disk_status", {}, "Disk storage")
    if normalized in _BATTERY:
        return InstantCommand("battery_status", {}, "Battery status")
    if normalized in {"runtime status", "runtime diagnostics"}:
        return InstantCommand("runtime_status", {}, "Runtime diagnostics")
    if normalized in {"detailed runtime status", "runtime diagnostics detailed", "model health"}:
        return InstantCommand("runtime_status", {"detailed": True}, "Runtime diagnostics")
    if normalized in _TASK_LIST:
        return InstantCommand("background_task", {"action": "list"}, "Background tasks")

    if match := _TASK_STATUS.fullmatch(normalized):
        args = {"action": "status"}
        if match[1]:
            args["task_id"] = int(match[1])
            record_context(task_id=args["task_id"])
        return InstantCommand("background_task", args, "Background task status")

    if _CONTEXT_TASK.fullmatch(normalized):
        ctx = _current_context(context)
        task_id = ctx.get("last_task_id")
        if isinstance(task_id, int) and task_id > 0:
            return InstantCommand("background_task", {"action": "status", "task_id": task_id}, "Background task status")
        return InstantCommand(
            "clarify",
            {"question": "Which background task number should I check? Say 'task status #<number>' or 'list background tasks'."},
            "Clarification needed",
        )

    if normalized in _AMBIGUOUS:
        return InstantCommand(
            "clarify",
            {"question": "Please include the specific topic, task number, or expression you want checked locally."},
            "Clarification needed",
        )

    if match := _KNOWLEDGE_QUERY.fullmatch(normalized):
        query = match[1].strip()
        if 2 <= len(query) <= 100:
            record_context(topic=query)
            return InstantCommand("knowledge_search", {"query": query}, "Local knowledge")

    if match := _MEMORY_QUERY.fullmatch(normalized):
        query = match[1].strip()
        if 2 <= len(query) <= 100:
            record_context(topic=query)
            return InstantCommand("recall_memory", {"query": query}, "Memory recall")

    # Safe arithmetic calculation.
    expr = None
    if match := _CALC_PREFIX.fullmatch(normalized):
        expr = match[1].strip()
    elif _PURE_EXPR.fullmatch(normalized) and any(op in normalized for op in "+-*/%^"):
        expr = normalized

    if expr:
        if pct := (_PCT_OF.fullmatch(expr) or _KA_PCT.fullmatch(expr)):
            a, b = float(pct[1]), float(pct[2])
            if _PCT_OF.fullmatch(expr):
                val = (a / 100.0) * b
            else:
                val = (b / 100.0) * a
            formatted = str(int(val)) if val.is_integer() else str(round(val, 6))
            return InstantCommand("calculate", {"expression": expr, "value": formatted}, "Calculation")
        if _PURE_EXPR.fullmatch(expr) and any(op in expr for op in "+-*/%^"):
            val = _safe_eval_expr(expr)
            if val is not None:
                return InstantCommand("calculate", {"expression": expr, "value": str(val)}, "Calculation")
    return None


def run(command, source, *, actions, background, system_status):
    """Evaluate policy and dispatch the narrow read-only command set."""
    from core.financial_policy import denial

    if refused := denial(command.tool, command.args, source):
        return refused

    if command.tool == "clarify":
        return str(command.args.get("question") or "Please clarify your local command.")
    if command.tool == "calculate" and "value" in command.args:
        return f"{command.args['expression']} = {command.args['value']}"
    if command.tool == "runtime_status":
        from core.runtime_metrics import detailed_summary, summary

        return detailed_summary() if command.args.get("detailed") else summary()
    if command.tool == "current_time" and not command.args:
        return actions.run(command.tool, {})
    if command.tool == "system_status" and not command.args:
        metrics = system_status()
        return (f"CPU {metrics['cpu_percent']}% · Memory {metrics['ram_percent']}% "
                f"({metrics['ram_used_gb']} of {metrics['ram_total_gb']} GB)\n"
                f"Uptime {metrics['uptime']} · {metrics['process_count']} processes")
    if command.tool == "disk_status" and not command.args:
        import psutil

        disk = psutil.disk_usage("/")
        free_gb = round(disk.free / (1024 ** 3), 1)
        total_gb = round(disk.total / (1024 ** 3), 1)
        return f"Disk free: {free_gb} GB of {total_gb} GB ({disk.percent}% used)"
    if command.tool == "battery_status" and not command.args:
        import psutil

        bat = psutil.sensors_battery()
        if not bat:
            return "Battery telemetry is unavailable on this device."
        state = "charging" if bat.power_plugged else "on battery"
        return f"Battery {bat.percent:.0f}% · {state}"
    if command.tool == "knowledge_search" and isinstance(command.args.get("query"), str):
        from core.agent_tools import _detect_prog_language, _filter_relevant_hits
        from core.knowledge import search
        from core.prog_rag import search_programming_rag

        q = command.args["query"].strip()
        is_prog_query = "programming" in source.casefold() or bool(_detect_prog_language(q))
        candidates = []
        if is_prog_query:
            rag = search_programming_rag(q, language=_detect_prog_language(q) or None, limit=4)
            candidates.extend(r for r in (rag.get("results", []) if isinstance(rag, dict) else []) if isinstance(r, dict))
        res = search(q, limit=4, rerank=False)
        candidates.extend(m for m in (res.get("matches", []) if isinstance(res, dict) else []) if isinstance(m, dict))
        matches = _filter_relevant_hits(candidates, q) if is_prog_query else candidates
        if not matches:
            return f"No relevant local knowledge matches found for '{q}'."
        return "\n\n".join(
            f"{m.get('source') or m.get('path') or m.get('title') or 'local_knowledge'} ({m.get('section', m.get('tier', ''))})\n"
            f"{str(m.get('excerpt') or m.get('summary') or m.get('content') or '')[:240]}"
            for m in matches[:4]
        )
    if command.tool == "recall_memory" and isinstance(command.args.get("query"), str):
        from memory.memory_manager import search_memory

        return search_memory(command.args["query"], limit=6)
    if command.tool == "background_task" and command.args.get("action") in {"list", "status"}:
        return background.command(command.args["action"], command.args.get("task_id"))
    raise ValueError("Unsupported instant command")
