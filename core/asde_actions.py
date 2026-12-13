"""Sierra Command Input and CLI entry points for managed development sessions."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading

from core import asde_state
from core.asde_state import DevelopmentError
from core.vscode_bridge import BridgeError, redact

_OPERATIONS = {"start", "status", "resume", "pause", "cancel", "archive", "review", "rollback", "learn",
               "preview", "stop_preview", "verify", "analyze"}
_START = {"request", "project", "existing", "files", "template", "preview", "retries"}
_ENGINEERING = {
    "git": {"project", "action", "files", "name"},
    "debug": {"project", "action", "thread", "line", "path"},
    "migration_check": {"project", "path", "query"},
    "api_review": {"project", "path", "previous"}, "binary_metadata": {"project", "path"},
    "release_check": {"project", "kind"},
    "code_map": {"project"}, "capabilities": set(), "skills": {"project"},
    "prepare": {"project", "kind"}, "build": {"project", "target"},
    "build_status": {"project", "process_id"}, "process_cancel": {"project", "process_id"},
    "dev_start": {"project", "framework"}, "dev_stop": {"project", "process_id"},
    "dev_restart": {"project", "process_id", "framework"},
    "dev_status": {"project", "process_id"}, "browser_check": {"project", "process_id", "engine", "steps"},
    "dependencies": {"project"}, "deps_install": {"project", "manager", "network"}, "deps_status": {"project", "process_id", "manager"},
    "workspaces": set(), "workspace_use": {"project"}, "toolchains": set(),
    "git_status": {"project"}, "git_diff": {"project", "path", "staged"},
    "audit": {"project"}, "profile": {"project"}, "resource_status": {"project"},
}
_background = None
_guard = threading.Lock()


def _runner():
    from core.background_tasks import BackgroundTasks

    global _background
    with _guard:
        if _background is None:
            _background = BackgroundTasks(lambda _job: None)
    return _background


def _queue(root, background, identifier):
    from core.asde_engine import run

    ready = threading.Event()
    ticket = []
    slots = 2 if os.getenv("SIERRA_ASDE_CONCURRENCY") == "2" else 1
    if slots > 1:
        import psutil
        if psutil.virtual_memory().percent >= 85 or psutil.cpu_percent() >= 85:
            slots = 1
    slot = int(hashlib.sha256(str(root).encode()).hexdigest()[:6], 16) % slots

    def work():
        from core.background_tasks import TaskCancelled, TaskIncomplete

        if not ready.wait(2) or not ticket:
            raise DevelopmentError("The development task could not claim its queue slot.")
        result = run(root, background, job_id=ticket[0], identifier=identifier)
        if result["stage"] == "cancelled":
            raise TaskCancelled()
        if result["stage"] == "paused":
            raise TaskIncomplete("The development project is paused. Resume it to continue.")
        if result["stage"] in {"blocked", "failed"}:
            raise DevelopmentError(result["error"])
        return json.dumps(result, ensure_ascii=False)

    try:
        reply = background.submit("asde", f"Develop {root.name}", work, lane=f"asde-{slot}",
                                  intent=str(root), timeout=420)
        if not reply.startswith("Task "):
            raise DevelopmentError(reply)
        ticket.append(int(reply.split()[1]))
        return {"project": root.name, "path": str(root), "task": reply, "task_id": ticket[0]}
    finally:
        ready.set()


def _start(args, background, source):
    from core.asde_engine import guard
    from core.asde_templates import STARTERS
    from core.asde_workspace import allowed, need_bridge

    intent = args.get("request")
    name = args.get("project")
    existing = args.get("existing", False)
    files = args.get("files", [])
    template = args.get("template", "auto")
    preview = args.get("preview", True)
    retries = args.get("retries", 2)
    if not isinstance(intent, str) or not intent.strip() or len(intent) > 3600:
        raise DevelopmentError("Describe the requested software change in 3,600 characters or fewer.")
    if refusal := guard(intent) or guard(source):
        raise DevelopmentError(refusal)
    if (type(existing) is not bool or type(preview) is not bool or type(retries) is not int or not 0 <= retries <= 2
            or not isinstance(template, str) or template not in {"auto", "static", "portfolio", "python-api", *STARTERS}
            or (name is not None and (not isinstance(name, str) or not name.strip() or len(name) > 160))
            or not isinstance(files, list) or len(files) > 6 or any(not allowed(path) for path in files)
            or len(set(files)) != len(files)):
        raise DevelopmentError("The project name, files, template or retry options are invalid.")
    if existing:
        if not name or not files:
            raise DevelopmentError("Specify the existing project and the relative files to edit.")
        if template != "auto":
            raise DevelopmentError("Use the existing architecture when editing an established project.")
        need_bridge(asde_state.resolve(name))
    elif files:
        raise DevelopmentError("The planner selects file names for a new project.")
    if template in {"static", "portfolio", "python-api"}:
        if re.search(r"\b(?:authentication|OAuth|deploy|publish|database|payments|e-commerce)\b", intent, re.I):
            raise DevelopmentError("Use automatic planning for a project that needs deployment, accounts, payments, or persistent data.")
    if not name:
        candidate = re.search(r"""\b(?:named|called|naam)\s+["']([^"']{1,70})["']""", intent, re.I)
        if not candidate:
            candidate = re.search(r"(?i)\b(?:folder|projects?)\s+(?:mein|me|में)\s+([\w-]+(?:[ ]+[\w-]+){0,5}?)"
                                  r"\s+naam\s+(?:ka|ki|se)\b", intent)
        if candidate:
            name = candidate.group(1).strip()
        else:
            ignored = {"build", "create", "make", "generate", "develop", "scaffold", "please",
                       "me", "a", "an", "the", "ek", "banao", "mein", "aur"}
            words = [word for word in re.findall(r"[\w-]+", intent) if word.casefold() not in ignored]
            name = " ".join(words[:5]).strip()[:70] or None
    root = asde_state.start(intent.strip(), name=name, existing=existing, paths=files,
                            template=template, preview=preview, retries=retries)
    saved = asde_state.load(root)
    if background:
        return _queue(root, background, saved["id"])
    from core.asde_engine import run
    return run(root, _runner(), identifier=saved["id"])


def _review(root, saved):
    data = asde_state.summary(root, saved)
    data["findings"] = saved.get("review", [])
    data["diagnostics"] = saved.get("diagnostics", {})
    data["checkpoints"] = [
        {"task": item["task"], "files": [change["path"] for change in item["changes"]],
         "editor_tokens": [change["token"] for change in item["changes"] if change.get("token")]}
        for item in saved["checkpoints"]
    ]
    return data


def _analyze(name):
    from core.asde_workspace import context
    from core.vscode_bridge import settings

    if name:
        root = asde_state.resolve(name)
    else:
        authorized, _ = settings()
        root = asde_state.resolve(authorized.name)
        if root != authorized:
            raise DevelopmentError("Connect a project from Sierra Data/Projects before analyzing it.")
    return {"project": root.name, "path": str(root), "workspace": context(root, {"existing": True, "targets": []})}


def _preview(root, saved, background, *, stop=False):
    from core.vscode_process import manager

    identifier = saved.get("active_preview")
    if identifier:
        try:
            if stop:
                from core.asde_engine import stop_preview
                return stop_preview(root, identifier)
            current = manager().status(root, identifier, server=True, name="ASDE preview")
        except BridgeError:
            current = None
        if current and (stop or current["state"] in {"queued", "starting", "ready"}):
            return current
    if stop:
        return {"message": f"No ASDE preview is running for {root.name}."}
    if saved["stage"] != "completed":
        raise DevelopmentError("Complete project verification before launching a new preview.")
    if not background:
        raise DevelopmentError("Launch a persistent preview from Sierra Command Input.")
    if saved["existing"]:
        from core.asde_workspace import need_bridge
        need_bridge(root)
    from core.project_runtime import find_web_project, start_preview

    with asde_state.hold(root):
        current = asde_state.load(root)
        if current["id"] != saved["id"] or current["stage"] != "completed":
            raise DevelopmentError("The saved development session changed.")
        if current.get("resolved_template") in ("python-api", "sqlite-app"):
            from core.development_runtime import start

            result = start(root, "wsgi", background, label="ASDE preview")
        else:
            target = find_web_project(root.name)
            if target.root != root:
                raise DevelopmentError("The preview resolved to a different project.")
            result = start_preview(target, background, label="ASDE preview", concurrency=3)
        current["active_preview"] = result["process_id"]
        asde_state.save(root, current)
        return result


def _rollback(root, saved):
    if saved["existing"]:
        reviewed = _review(root, saved)
        if not reviewed["checkpoints"] or not reviewed["checkpoints"][-1]["editor_tokens"]:
            raise DevelopmentError("No current editor checkpoint is available.")
        from core.asde_workspace import need_bridge
        from core.vscode_bridge import request

        with asde_state.hold(root):
            need_bridge(root)
            current = _review(root, asde_state.load(root))
            if reviewed["checkpoints"] != current["checkpoints"]:
                raise DevelopmentError("Review the newer development checkpoint first.")
            token = current["checkpoints"][-1]["editor_tokens"][-1]
            result = request(root, "rollback", {"checkpoint": token}, timeout=47)
            return {"message": "VS Code restored the latest file checkpoint. Review and save its buffer.",
                    "editor": result}
    from core.confirm import request

    def approved():
        from core.asde_workspace import rollback_last
        with asde_state.hold(root):
            current = asde_state.load(root)
            if current["id"] != saved["id"] or current["checkpoints"] != saved["checkpoints"]:
                return "The checkpoint changed. Review the new state before rolling back."
            rollback_last(root, current)
            asde_state.transition(root, current, "paused", "Rolled back the last verified file batch")
        return f"Restored the latest development checkpoint for {root.name}."

    return {"message": request("asde-rollback", f"Rollback {root.name}",
                               "Restore Sierra-owned files from the last checkpoint.", approved)}


def _learn(root, saved, lesson):
    from core.asde_workspace import checksum, editor_read, read
    from core.prog_learning import record_lesson

    tests = saved.get("evidence", {}).get("tests", {})
    if saved["stage"] != "completed" or tests.get("status") != "passed":
        raise DevelopmentError("Complete a verified test run before saving a programming lesson.")
    for file, expected in saved["owned"].items():
        if saved["existing"]:
            snapshot = editor_read(root, file)
            value = snapshot["text"]
            if snapshot["dirty"]:
                raise DevelopmentError("Review unsaved edits before using the verified result.")
        else:
            value = read(root, file)
        if checksum(value) != expected:
            raise DevelopmentError("Run verification again before learning from a modified project.")
    if not isinstance(lesson, str) or not lesson.strip() or len(lesson) > 1000 or redact(lesson) != lesson:
        raise DevelopmentError("Provide a bounded programming lesson without credential material.")
    return record_lesson(category="development", project_scope=str(root), title=f"Verified outcome for {root.name}",
                         root_cause="User-confirmed lesson from an authorized development session.",
                         verified_fix=lesson, verification_method="Sierra sandboxed project tests", verified=True)


def dispatch(operation, args=None, *, background=None, source=""):
    args = {} if args is None else args
    try:
        if (not isinstance(operation, str) or operation not in _OPERATIONS | _ENGINEERING.keys()
                or not isinstance(args, dict) or set(args) - _ENGINEERING.get(operation,
                    _START if operation == "start" else {"project", "lesson"} if operation == "learn" else {"project"})):
            raise DevelopmentError("Choose a supported development command and its arguments.")
        if operation in _ENGINEERING:
            from core.development_commands import dispatch_engineering

            if operation in {"migration_check", "process_cancel", "git", "debug", "prepare", "build", "dev_start", "dev_restart", "deps_install", "profile", "browser_check"}:
                from core.asde_engine import guard

                if refusal := guard(source) or guard(json.dumps(args, ensure_ascii=False)):
                    raise DevelopmentError(refusal)
            data = dispatch_engineering(operation, args, background)
        elif operation == "start":
            data = _start(args, background, source)
        elif operation == "analyze":
            data = _analyze(args.get("project"))
        else:
            root = asde_state.resolve(args.get("project"), managed=True)
            saved = asde_state.load(root)
            if operation in {"pause", "cancel"}:
                if saved["stage"] in {"archived", "completed", "cancelled"}:
                    raise DevelopmentError("This development session has ended.")
                asde_state.command(root, operation, saved["id"])
                try:
                    with asde_state.hold(root):
                        current = asde_state.load(root)
                        if current["id"] == saved["id"] and current["stage"] not in {"archived", "completed", "cancelled"}:
                            asde_state.transition(root, current, "paused" if operation == "pause" else "cancelled")
                except DevelopmentError as exc:
                    if "already owns" not in str(exc):
                        raise
                data = {"message": f"{operation.capitalize()} requested for {root.name}."}
            elif operation == "resume":
                if saved["stage"] in {"archived", "cancelled", "completed"}:
                    raise DevelopmentError("This development session has ended.")
                asde_state.command(root, "continue", saved["id"])
                if background:
                    data = _queue(root, background, saved["id"])
                else:
                    from core.asde_engine import run
                    data = run(root, _runner(), identifier=saved["id"])
            elif operation == "archive":
                with asde_state.hold(root):
                    current = asde_state.load(root)
                    _preview(root, current, background, stop=True)
                    asde_state.transition(root, current, "archived")
                data = asde_state.summary(root, current)
            elif operation in {"preview", "stop_preview"}:
                data = _preview(root, saved, background, stop=operation == "stop_preview")
            elif operation == "verify":
                with asde_state.hold(root):
                    current = asde_state.load(root)
                    if current["stage"] != "completed":
                        raise DevelopmentError("Resume the current saved development session before rerunning verification.")
                    _preview(root, current, background, stop=True)
                    current.pop("active_preview", None)
                    asde_state.transition(root, current, "reviewing", "Verification requested")
                asde_state.command(root, "continue", saved["id"])
                if background:
                    data = _queue(root, background, saved["id"])
                else:
                    from core.asde_engine import run
                    data = run(root, _runner(), identifier=saved["id"])
            elif operation == "rollback":
                data = _rollback(root, saved)
            elif operation == "learn":
                data = _learn(root, saved, args.get("lesson", ""))
            else:
                data = _review(root, saved) if operation == "review" else asde_state.summary(root, saved)
        return {"status": "ok", "data": redact(data)}
    except (DevelopmentError, BridgeError, OSError, ValueError, TypeError) as exc:
        if isinstance(exc, OSError):
            message = "Local development storage or an authorized runtime is unavailable."
        else:
            message = str(exc)
        return {"status": "error", "message": redact(message)[:500]}


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=sorted(_OPERATIONS | _ENGINEERING.keys()))
    parser.add_argument("arguments", nargs="?", default="{}")
    options = parser.parse_args()
    try:
        args = json.loads(options.arguments)
    except ValueError:
        parser.error("Arguments must be JSON.")
    if options.operation == "start" and isinstance(args, dict):
        args.setdefault("preview", False)
    result = dispatch(options.operation, args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result["status"] != "ok" or result.get("data", {}).get("stage") in {"blocked", "failed"})


if __name__ == "__main__":
    raise SystemExit(main())
