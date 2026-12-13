"""Sierra's structured VS Code dispatcher and local CLI."""

from __future__ import annotations

import json
import re
import sys
import threading

from core.financial_policy import denial
from core.vscode_bridge import BridgeError, EDITOR_OPERATIONS, redact, request, settings

_EDITOR_FIELDS = {
    "debug": ("action", "thread", "path", "line"), "extensions": (), "workspace_symbols": ("query",),
    "rename": ("path", "position", "version", "revision", "name"),
    "status": (), "disconnect": (), "active_editor": ("selection",),
    "open_file": ("path", "position"), "read_file": ("path", "start_line", "end_line"),
    "create_file": ("path", "text"), "create_directory": ("path",), "move_file": ("path", "destination"),
    "apply_edit": ("changes",), "preview_diff": ("changes",),
    "save_file": ("path", "version", "revision"), "rollback": ("checkpoint",),
    "diagnostics": ("path", "severity", "delta"), "definition": ("path", "position"),
    "references": ("path", "position", "active"), "hover": ("path", "position"), "symbols": ("path",),
    "code_actions": ("path", "position"), "quick_fix": ("path", "position", "version", "revision", "title"),
    "format": ("path", "version", "revision"), "organize_imports": ("path", "version", "revision"),
}
_FIELDS = {
    **_EDITOR_FIELDS, "connect": (), "open_vscode": (), "open_workspace": (),
    "create_workspace": ("name",),
    "run_project": ("name",), "project_status": ("name", "process_id"), "stop_project": ("name", "process_id"),
    "workspace_tree": (), "search": ("query", "names"),
    "terminal_run": ("recipe", "optional"), "terminal_output": ("process_id", "after", "wait_ms"),
    "terminal_cancel": ("process_id",), "server_start": ("recipe",),
    "server_status": ("process_id",), "server_stop": ("process_id",),
    "server_restart": ("process_id",), "git_status": (), "git_diff": ("path", "staged"),
    "resource_status": (),
}
_BACKGROUND = None
_BACKGROUND_LOCK = threading.Lock()


def _background():
    global _BACKGROUND
    with _BACKGROUND_LOCK:
        if _BACKGROUND is None:
            from core.background_tasks import BackgroundTasks
            _BACKGROUND = BackgroundTasks(lambda _job: None)
        return _BACKGROUND


def _operation(name):
    if not isinstance(name, str):
        raise BridgeError("operation", "Choose a VS Code operation.")
    return name.removeprefix("vscode_").replace("-", "_")


def _args(operation, args):
    if operation not in _FIELDS or not isinstance(args, dict) or set(args) - set(_FIELDS[operation]):
        raise BridgeError("request", "Unsupported VS Code operation or fields.")
    for key in {"active", "names", "optional", "staged"} & args.keys():
        if type(args[key]) is not bool:
            raise BridgeError("request", f"{key} must be a boolean.")
    for key, maximum in (("after", 2**53 - 1), ("wait_ms", 2000)):
        if key in args and (type(args[key]) is not int or not 0 <= args[key] <= maximum):
            raise BridgeError("request", f"{key} must be a nonnegative integer in range.")
    return args


def _known_process_limit(config):
    value = config.get("max_processes", 2)
    if type(value) is not int or not 1 <= value <= 4:
        raise BridgeError("configuration", "max_processes must be between one and four.")
    return value


def _process(root, config, operation, args, background):
    from core.vscode_process import manager, recipe

    processes = manager()
    process_id = args.get("process_id")
    server = operation.startswith("server_")
    if operation in {"terminal_run", "server_start", "server_restart"}:
        request(root, "status")
        name = args.get("recipe") or ("dev" if server else "test")
        if operation == "server_restart":
            previous = processes.status(root, process_id, logs=True, server=True)
            if previous["state"] in {"queued", "starting", "running", "ready"}:
                raise BridgeError("process", "Stop the server and wait for it to exit before restarting.")
            name = previous["recipe"]
        spec = recipe(root, config, name, server=server)
        return processes.start(root, name, spec, background or _background(),
                               concurrency=_known_process_limit(config), optional=args.get("optional", False))
    return processes.status(root, process_id, logs=operation == "terminal_output", server=server,
                            stop=operation in {"terminal_cancel", "server_stop"}, after=args.get("after"),
                            wait_ms=args.get("wait_ms", 0))


def _resource_status(root=None, config=None):
    from core.awareness import resource_snapshot

    import sys
    process_module = sys.modules.get("core.vscode_process")
    process_manager = process_module._MANAGER if process_module else None
    import psutil
    return {"system": resource_snapshot(), "cpu_percent": psutil.cpu_percent(),
            "process_limit": _known_process_limit(config) if config else None,
            "processes": process_manager.status(root) if process_manager and root else []}


def _dispatch(operation, args, background):
    if operation in {"run_project", "project_status", "stop_project"}:
        from core.project_runtime import find_web_project, start_preview
        from core.vscode_process import manager

        name = args.get("name")
        project = find_web_project(name) if name is not None or operation == "run_project" else None
        if operation == "run_project":
            return start_preview(project, background or _background())
        identifier = args.get("process_id")
        return manager().status(project.root if project else None, identifier, server=True,
                                logs=operation == "project_status" and identifier is not None,
                                stop=operation == "stop_project", name="project preview")
    if operation == "server_status" and args.get("process_id") is None:
        process_module = sys.modules.get("core.vscode_process")
        processes = process_module._MANAGER if process_module else None
        if processes:
            previews = [*processes.status(None, server=True, name="project preview"),
                        *processes.status(None, server=True, name="ASDE preview")]
            active = [preview for preview in previews if preview["state"] in {"queued", "starting", "ready"}]
            if active:
                return active
    if operation == "create_workspace":
        from core.vscode_workspace import initialize
        return initialize(args.get("name"), create=True)
    if operation == "open_vscode":
        from actions.open_app import open_app
        return {"message": open_app({"app_name": "Visual Studio Code"})}
    try:
        root, config = settings()
    except BridgeError as exc:
        if operation == "status" and exc.code == "unauthorized":
            return {"connected": False, "message": str(exc)}
        if operation == "resource_status" and exc.code == "unauthorized":
            return _resource_status()
        raise
    if operation == "resource_status":
        return _resource_status(root, config)
    if operation in {"status", "connect"}:
        try:
            return request(root, "status")
        except BridgeError as exc:
            if operation == "status" and exc.code == "disconnected":
                return {"connected": False, "root": str(root), "message": str(exc)}
            raise
    if operation == "open_workspace":
        if sys.platform != "darwin":
            raise BridgeError("unavailable", "Background workspace opening is supported on macOS.")
        from actions.dev_agent import _open_vscode
        if not _open_vscode(root):
            raise BridgeError("unavailable", "Sierra could not open the authorized VS Code project.")
        return {"message": f"Opened {root.name} in Visual Studio Code."}
    if operation in {"workspace_tree", "search"}:
        from core import vscode_workspace
        if operation == "workspace_tree":
            result = vscode_workspace.tree(root)
            recipes = config.get("recipes", {})
            if not isinstance(recipes, dict):
                raise BridgeError("configuration", "Configured recipes must be a JSON object.")
            result["server_ports"] = sorted({entry["port"] for entry in recipes.values()
                                            if isinstance(entry, dict) and type(entry.get("port")) is int})
            try:
                result["trusted"] = request(root, "status", timeout=2)["trusted"]
            except (BridgeError, OSError):
                result["trusted"] = None
            return result
        return vscode_workspace.search(root, args.get("query"), names=args.get("names", False))
    if operation.startswith(("terminal_", "server_")):
        return _process(root, config, operation, args, background)
    if operation in {"git_status", "git_diff"}:
        from core.vscode_process import git
        return git(root, operation, args)
    if operation in EDITOR_OPERATIONS:
        if operation == "references" and args.get("active"):
            if len(args) != 1:
                raise BridgeError("request", "Choose an active position or an explicit file position.")
            active = request(root, "active_editor", {"selection": True})
            if "selection" not in active:
                raise BridgeError("editor", "Open a project file and place the cursor on the symbol.")
            args = {"path": active["path"], "position": active["selection"]["start"]}
        try:
            return request(root, operation, args, timeout=47 if operation in {"rollback", "move_file", "debug"} else 8)
        except BridgeError as exc:
            if operation == "read_file" and exc.code == "disconnected":
                from core.vscode_workspace import read_disk
                return read_disk(root, args)
            raise
    raise BridgeError("operation", "Unsupported VS Code operation.")


def dispatch(name, args=None, *, background=None, source=""):
    try:
        operation = _operation(name)
        args = _args(operation, {} if args is None else args)
        if operation in {"run_project", "project_status", "stop_project"}:
            # In a React project name, "portfolio" refers to the site, not an account.
            source = re.sub(r"\breact[- ]+portfolio\b", "React website", source, flags=re.I)
        if reason := denial(f"vscode_{operation}", args, source):
            raise BridgeError("denied", reason)
        return {"status": "ok", "data": redact(_dispatch(operation, args, background))}
    except BridgeError as exc:
        return {"status": "error", "code": exc.code, "message": redact(str(exc))}
    except FileNotFoundError:
        return {"status": "error", "code": "missing", "message": "A required local file is unavailable."}
    except TimeoutError:
        return {"status": "error", "code": "timeout",
                "message": "The request timed out. Check editor state before retrying a change."}
    except (KeyError, ValueError, TypeError):
        return {"status": "error", "code": "configuration", "message": "Invalid local bridge state or request."}
    except OSError:
        return {"status": "error", "code": "local_io", "message": "Local I/O failed for the VS Code operation."}


def from_programming(parameters, *, background=None, source=""):
    raw = parameters.get("params_json") or {}
    try:
        options = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(options, dict):
            raise ValueError()
    except ValueError:
        return {"status": "error", "code": "request", "message": "Pass a JSON object in params_json."}
    options = dict(options)
    operation = options.pop("subaction", "status")
    if parameters.get("path"):
        options.setdefault("path", parameters["path"])
    if parameters.get("query"):
        options.setdefault("query", parameters["query"])
    return dispatch(operation, options, background=background, source=source)


def main():
    import argparse
    import time

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", help="authorize, create-workspace, or a bridge operation")
    parser.add_argument("argument", nargs="?", help="Path to authorize, new project name, or a JSON argument object")
    parsed = parser.parse_args()
    if _operation(parsed.operation) == "create_workspace":
        result = dispatch("create_workspace", {"name": parsed.argument})
    elif parsed.operation == "authorize":
        from core.vscode_workspace import initialize
        try:
            if not parsed.argument:
                raise BridgeError("configuration", "Supply an explicit project directory.")
            result = {"status": "ok", "data": initialize(parsed.argument, create=False)}
        except (OSError, BridgeError) as exc:
            result = {"status": "error", "message": str(exc)}
    else:
        try:
            args = json.loads(parsed.argument or "{}")
        except ValueError:
            parser.error("The operation argument must be a JSON object.")
        if _operation(parsed.operation) in {"server_start", "server_restart", "run_project"}:
            parser.error("Start long-running recipes from Sierra Command Input so their owner remains running.")
        result = dispatch(parsed.operation, args)
        if _operation(parsed.operation) == "terminal_run" and result["status"] == "ok":
            identifier = result["data"]["process_id"]
            while True:
                snapshot = dispatch("terminal_output", {"process_id": identifier})
                if snapshot["status"] != "ok" or snapshot["data"]["state"] not in {"queued", "starting", "running"}:
                    result = snapshot
                    if result["status"] == "ok" and result["data"]["state"] != "done":
                        result["status"] = "error"
                    break
                time.sleep(0.1)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
