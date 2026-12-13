"""Deterministic text and voice shortcuts for Sierra's local development tools."""

import json
import re

_PREFIX = re.compile(r"^(?:(?:hey|ok)\s+)?sierra[,\s]+", re.I)
_DEVELOPMENT = re.compile(
    r"\b(?:vs\s*code|visual studio code|development|programming|project|repository|"
    r"workspace|diagnostics|code|git diff|git status|build|tests?|server|localhost)\b", re.I,
)
_COMMANDS = {
    "open_vscode": ("open vs code", "vs code open karo"),
    "open_workspace": ("open my project", "mera project open karo"),
    "workspace_tree": ("show current project structure", "current project ka structure batao"),
    "diagnostics": ("check project errors", "project ke errors check karo"),
    "references": ("show this function's references", "is function ke references batao"),
    "server_start": ("start development server", "development server start karo"),
    "server_status": ("show localhost url", "localhost url batao"),
    "terminal_cancel": ("stop development task", "development task stop karo"),
    "git_diff": ("show current code changes", "current code changes dikhao"),
    "status": ("vs code integration status", "vs code integration ka status batao"),
    "resource_status": ("check development resources", "development resources check karo"),
}
_SHORTCUTS = {phrase: operation for operation, phrases in _COMMANDS.items() for phrase in phrases}
_SHORTCUTS.update({"run tests in the background": "terminal_run", "background mein tests run karo": "terminal_run",
                   "terminal mein build run karo": "build", "run the build in the terminal": "build",
                   "run project": "run_project", "run my project": "run_project",
                   "mera project run karo": "run_project", "project run karo": "run_project",
                   "run this project": "run_project", "is project ko run karo": "run_project",
                   "run it": "run_project", "ise run karo": "run_project", "isko run karo": "run_project",
                   "project preview status": "project_status", "stop project preview": "stop_project"})

_NAMED_RUN = (
    re.compile(r"(?:run|start|preview)\s+(?:mera\s+|the\s+)?project\s+(.+)", re.I),
    re.compile(r"(?:run|start|preview)\s+(?:the\s+)?(.+?)\s+(?:project|web app)(?:\s+please)?", re.I),
    re.compile(r"(?:mera\s+)?(.+?)(?:\s+(?:project|ko))?\s+(?:run karo|start karo|chalao)", re.I),
)


def parse(text):
    command = _PREFIX.sub("", text.strip()).strip()
    normal = " ".join(command.casefold().rstrip(".?!।").split())
    if "skill" in normal or "स्किल" in normal:
        from core.skill_intent import parse as parse_skills

        if skill_command := parse_skills(command):
            return skill_command
    if (normal.startswith(("/develop", "/asde", "build ", "create ", "develop ", "scaffold "))
            or any(word in normal for word in ("banao", "development", "progress", "rollback", "review", "resume",
                                                "preview", "saare tests", "codebase", "website", "web app", "project check",
                                                "dependenc", "प्रोजेक्ट", "prepare karo", "browser errors", "project skills", "project code map", "डेवलपमेंट", "security audit", "profile karo"))):
        from core.asde_intent import parse as parse_asde

        if development := parse_asde(command):
            return development
    operation = _SHORTCUTS.get(normal)
    if operation == "build":
        return "terminal_run", {"recipe": "build"}
    if operation == "references":
        return "references", {"active": True}
    if operation:
        return operation, {}
    if re.fullmatch(r"(?:open this file|is file ko open karo)", normal):
        return "open_current_file", {}
    file_match = re.fullmatch(r"(?:open (?:project )?file|file open karo) (.+)", command, re.I)
    if file_match:
        return "open_file", {"path": file_match.group(1).strip("\"'")}
    slash = re.fullmatch(r"/vscode(?:\s+([\w-]+)(?:\s+(.*))?)?", command, re.S | re.I)
    if slash:
        try:
            return (slash.group(1) or "status").lower(), json.loads(slash.group(2) or "{}")
        except ValueError:
            return "invalid", {}
    for pattern in _NAMED_RUN:
        if match := pattern.fullmatch(command.rstrip(".?!।")):
            name = match.group(1).strip("\"' ").removesuffix(" ko").removesuffix(" project")
            if name.lower().startswith(("try ", "install ", "can you ", "could you ", "please ")):
                continue
            return "run_project", {"name": name}
    return None


def development_request(text):
    return bool(text and (_DEVELOPMENT.search(text) or parse(text)))


def run(command, *, background, source):
    operation, args = command
    if operation.startswith("asde_"):
        from core.asde_actions import dispatch

        if operation == "asde_invalid":
            return {"status": "error", "message": "Use /develop operation followed by JSON arguments."}
        return dispatch(operation.removeprefix("asde_"), args, background=background, source=source)
    if operation.startswith("skills_"):
        from core.skill_actions import dispatch

        if operation == "skills_invalid":
            return {"status": "error", "message": "Use /skills operation followed by JSON arguments."}
        return dispatch(operation, args, background=background, source=source)
    from core.vscode_actions import dispatch

    if operation == "invalid":
        return {"status": "error", "message": "Use /vscode operation followed by a JSON argument object."}
    if operation == "open_current_file":
        result = dispatch("active_editor", background=background, source=source)
        if result["status"] != "ok" or not result["data"].get("path"):
            return {"status": "error", "message": "No active project file. Provide the project-relative filename."}
        operation, args = "open_file", {"path": result["data"]["path"]}
    return dispatch(operation, args, background=background, source=source)


def display(result, *, skills=False):
    data = result.get("data", {})
    if result["status"] != "ok":
        message = result["message"]
    elif isinstance(data, dict) and "message" in data:
        message = data["message"]
    elif isinstance(data, dict) and "task" in data:
        message = data["task"]
    elif skills and "registered_skills" in data:
        message = f"{data['registered_skills']} skill references are available in skillrepo."
    elif skills and "selected" in data:
        message = f"Selected {len(data['selected'])} relevant skill references."
    elif skills and "items" in data:
        message = f"Found {len(data['items'])} skill results in Sierra's content panel."
    elif skills:
        message = "The skill result is in Sierra's content panel."
    elif isinstance(data, dict) and "connected" in data:
        message = "VS Code bridge connected." if data["connected"] else "VS Code bridge disconnected."
    elif isinstance(data, list) and any("url" in item for item in data):
        message = " ".join(item["url"] for item in data if "url" in item)
    elif isinstance(data, dict) and data.get("url"):
        message = data["url"]
    elif isinstance(data, dict) and "diagnostics" in data:
        message = f"Found {len(data['diagnostics'])} diagnostics."
    else:
        message = "The VS Code result is in Sierra's content panel."
    return message, json.dumps(result, ensure_ascii=False, indent=2)
