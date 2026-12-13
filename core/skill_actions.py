"""Structured skill operations for Sierra's local UI, CLI, and programming dispatcher."""

from __future__ import annotations

import json
import sqlite3

from core.financial_policy import denial
from core.skill_sources import SourceError, directories
from core.vscode_bridge import redact

_FIELDS = {
    "status": (), "scan": (), "sync": ("authenticated",), "update": ("authenticated",),
    "list": (), "search": ("query", "id", "repository"), "inspect": ("id",),
    "select": ("query", "language", "framework"), "compose": ("query", "language", "framework"),
    "context": ("query", "language", "framework", "workspace"), "audit": ("id",),
    "enable": ("id",), "disable": ("id",), "approve": ("id",), "quarantine": ("id",),
    "history": ("id",), "resources": (), "cancel": ("task_id",),
    "verify": ("id", "process_id", "lesson"),
}
_LOCAL_ONLY = {"scan", "sync", "update", "enable", "disable", "approve", "quarantine", "cancel", "verify"}
_LANE = "skill-ingestion"


def _parameters(operation, args):
    if operation not in _FIELDS or not isinstance(args, dict) or set(args) - set(_FIELDS[operation]):
        raise SourceError("Choose a supported skill operation and arguments.")
    for key, value in args.items():
        if key == "task_id" and (type(value) is not int or value < 1):
            raise SourceError("Provide a positive skill task ID.")
        if key in {"authenticated", "workspace"} and type(value) is not bool:
            raise SourceError(f"{key} must be a boolean.")
        if key not in {"task_id", "authenticated", "workspace"} and (not isinstance(value, str) or len(value) > 2000):
            raise SourceError("Skill argument text must be 2,000 characters or shorter.")


def _do(operation, args, background):
    from core import skill_engine as engine
    from core import skill_registry as store

    if operation == "status":
        return engine.status()
    if operation in {"scan", "sync", "update"}:
        def work():
            return engine.sync(download=operation != "scan", update=operation == "update",
                               authenticated=args.get("authenticated", False))
        if background is not None:
            def queued():
                import psutil

                if psutil.virtual_memory().percent >= 94:
                    raise SourceError("System memory is constrained. Retry skill processing later.")
                return json.dumps(work(), ensure_ascii=False)
            return {"task": background.submit("skill_ingestion", f"Skills {operation}", queued, lane=_LANE,
                                              intent="skill-sync", priority=-1, timeout=300)}
        return work()
    if operation == "cancel":
        return {"message": background.command("cancel", args.get("task_id"), lane=_LANE) if background
                else "Cancel running skill jobs from Sierra Command Input."}
    _, state = directories(create_source=False)
    if operation == "resources":
        from core.awareness import resource_snapshot
        from core.skill_sources import MAX_UPLOAD, MAX_EXPANDED, MAX_SOURCES

        return {"system": resource_snapshot(), "index_bytes": (state / "skills.sqlite3").stat().st_size
                if store.database_exists(state) else 0,
                "limits": {"source_bytes": MAX_UPLOAD, "zip_expanded_bytes": MAX_EXPANDED, "files": MAX_SOURCES},
                "tasks": background.command("list", lane=_LANE) if background else ""}
    if not store.database_exists(state):
        if operation in {"list", "search", "history", "audit"}:
            return {"items": []}
        if operation in {"select", "compose", "context"}:
            return {"selected": [], "message": "No imported skill references are available yet."}
        raise SourceError("Scan skillrepo before using the registry.")
    with store.registry(state) as db:
        if operation == "list":
            return {"items": store.available(db)}
        if operation == "search":
            skill_id = store.locate(db, args["id"])["id"] if "id" in args else None
            return {"items": store.search(db, args.get("query", ""), skill_id=skill_id, repository=args.get("repository"))}
        if operation == "inspect":
            return store.inspect(db, args.get("id"))
        if operation in {"select", "compose", "context"}:
            query = args.get("query", "")
            workspace = None
            if args.get("workspace"):
                from core.vscode_actions import dispatch as vscode

                result = vscode("workspace_tree")
                if result["status"] != "ok":
                    raise SourceError(result["message"])
                metadata = result["data"]
                workspace = {key: metadata.get(key) for key in ("root", "languages", "project_types",
                                                                 "configuration_files", "trusted")}
                if query.strip():
                    query = " ".join([query, *metadata["project_types"], *metadata["configuration_files"][:8]])
            result = engine.select(db, query, language=args.get("language", ""),
                                   framework=args.get("framework", ""), approved_only=operation == "context")
            if workspace:
                result["workspace"] = workspace
            return result
        if operation == "audit":
            if "id" in args:
                return store.inspect(db, args["id"])
            return {"items": [skill for skill in store.available(db) if skill["trust"] == "quarantined" or skill.get("audit")]}
        if operation in {"enable", "disable", "quarantine", "approve"}:
            return store.set_status(db, args.get("id"), operation)
        if operation == "verify":
            return engine.verified(db, args.get("id"), args.get("process_id"), args.get("lesson", ""))
        if operation == "history":
            identifier = store.locate(db, args["id"])["id"] if "id" in args else None
            return {"items": [dict(row) for row in db.execute(
                "SELECT * FROM sd_history WHERE ? IS NULL OR skill_id=? ORDER BY id DESC LIMIT 32",
                (identifier, identifier))]}
    raise SourceError("Unsupported skill operation.")


def dispatch(operation, args=None, *, background=None, source="", direct=True):
    if not isinstance(operation, str):
        return {"status": "error", "message": "Supply a skill operation."}
    operation = operation.removeprefix("skills_").replace("-", "_")
    args = {} if args is None else args
    try:
        _parameters(operation, args)
        if not direct and operation in _LOCAL_ONLY:
            raise SourceError("Use a direct Sierra command for this skill operation.")
        if refusal := denial(f"skills_{operation}", args, source):
            raise SourceError(refusal)
        return {"status": "ok", "data": redact(_do(operation, args, background))}
    except SourceError as exc:
        return {"status": "error", "message": redact(str(exc))}
    except (OSError, sqlite3.Error):
        return {"status": "error", "message": "The skill source folder or registry is temporarily unavailable."}


def from_programming(parameters, *, background=None, source=""):
    raw = parameters.get("params_json") or {}
    try:
        options = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(options, dict):
            raise ValueError()
    except ValueError:
        return {"status": "error", "message": "Supply a JSON parameter object for skills."}
    options = dict(options)
    operation = options.pop("subaction", "status")
    if parameters.get("query"):
        options.setdefault("query", parameters["query"])
    return dispatch(operation, options, background=background, source=source, direct=False)


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=sorted(_FIELDS))
    parser.add_argument("arguments", nargs="?", default="{}", help="JSON argument object")
    parsed = parser.parse_args()
    try:
        args = json.loads(parsed.arguments)
    except ValueError:
        parser.error("Supply JSON arguments.")
    result = dispatch(parsed.operation, args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result["status"] != "ok")


if __name__ == "__main__":
    raise SystemExit(main())
