"""Workspace, version and checkpoint adapter for autonomous development."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path, PurePosixPath
import stat

from core.asde_state import DevelopmentError, save
from core.vscode_bridge import BridgeError, project_path, redact, request, safe_name, settings

MAX_FILE = 20_000
MAX_CONTEXT = 18_000
_ALLOWED = {".html", ".css", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".py", ".md", ".txt",
            ".json", ".toml", ".yml", ".yaml", ".sql", ".go", ".rs", ".java", ".c", ".cpp", ".h",
            ".hpp", ".swift", ".kt", ".dart", ".vue", ".svelte", ".php", ".xml", ".svg"}
_PROTECTED = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "cargo.lock", "uv.lock", "poetry.lock",
              ".gitignore", ".gitmodules", "agents.md", "skill.md", "makefile", "dockerfile"}


def allowed(relative):
    if not safe_name(relative) or len(relative) > 200 or any(part.startswith(".") for part in relative.split("/")):
        return False
    path = PurePosixPath(relative)
    return path.suffix.casefold() in _ALLOWED and path.name.casefold() not in _PROTECTED


def planner_path_rules():
    return {"source_extensions": sorted(_ALLOWED), "protected_names": sorted(_PROTECTED),
            "relative_paths_only": True, "hidden_paths_allowed": False}


def need_bridge(root):
    authorized, _ = settings()
    if authorized != root:
        raise DevelopmentError("Authorize and connect this project's exact folder in VS Code.")
    status = request(root, "status")
    if not status.get("connected") or not status.get("trusted"):
        raise DevelopmentError("Connect the trusted project in VS Code before editing it.")


def checksum(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if text is not None else None


def _clean(text):
    if not isinstance(text, str) or "\0" in text or len(text.encode("utf-8")) > MAX_FILE:
        raise DevelopmentError("Autonomous files must be bounded UTF-8 text.")
    if redact(text) != text:
        raise DevelopmentError("A development file may contain credential material. Review it manually.")
    return text


@contextmanager
def _parent(root, relative, *, create=False):
    if not allowed(relative) or root.resolve(strict=True) != root:
        raise DevelopmentError("Use a permitted project-relative development filename.")
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in relative.split("/")[:-1]:
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=directory)
                except FileExistsError:
                    pass
            next_dir = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = next_dir
        yield directory, relative.split("/")[-1]
    finally:
        os.close(directory)


def _read_at(directory, name):
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE:
            raise DevelopmentError("Only small, unlinked source files can be edited.")
        return _clean(stream.read(MAX_FILE + 1).decode("utf-8"))


def read(root, relative):
    try:
        with _parent(root, relative) as (directory, name):
            return _read_at(directory, name)
    except FileNotFoundError:
        return None


def _write(root, relative, text, expected):
    with _parent(root, relative, create=text is not None) as (directory, name):
        if checksum(_read_at(directory, name)) != expected:
            raise DevelopmentError(f"{relative} changed outside this development session.")
        if text is None:
            os.unlink(name, dir_fd=directory)
            return
        import uuid

        transient = ".sierra-write-" + uuid.uuid4().hex
        try:
            with os.fdopen(os.open(transient, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                   0o600, dir_fd=directory), "wb") as stream:
                if expected is not None:
                    mode = os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
                    os.fchmod(stream.fileno(), stat.S_IMODE(mode))
                stream.write(text.encode())
                stream.flush()
                os.fsync(stream.fileno())
            if checksum(_read_at(directory, name)) != expected:
                raise DevelopmentError(f"{relative} changed during the edit.")
            if expected is None:
                os.link(transient, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            else:
                os.replace(transient, name, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            try:
                os.unlink(transient, dir_fd=directory)
            except FileNotFoundError:
                pass


def editor_read(root, path):
    if not allowed(path):
        raise DevelopmentError("A protected file is outside the editor task scope.")
    data = request(root, "read_file", {"path": path})
    if data.get("truncated"):
        raise DevelopmentError(f"{path} exceeds the authorized editor context window.")
    _clean(data["text"])
    return data


def context(root, state):
    from core.vscode_workspace import tree

    if not state["existing"]:
        return {"files": [], "project_types": [], "languages": [], "excerpts": {}}
    need_bridge(root)
    inventory = tree(root)
    limit = MAX_CONTEXT
    excerpts = {}
    hashes = {}
    for relative in state["targets"]:
        data = editor_read(root, relative)
        if data["dirty"]:
            raise DevelopmentError(f"Save your changes to {relative} in VS Code first.")
        if len(data["text"]) > limit:
            raise DevelopmentError("Select fewer or smaller target files for this project change.")
        excerpts[relative] = data["text"]
        hashes[relative] = checksum(data["text"])
        limit -= len(data["text"])
    state["initial"] = hashes
    from core.vscode_process import git
    try:
        branch = git(root, "git_status", {})
    except (OSError, BridgeError):
        branch = {"status": "unavailable"}
    return {**inventory, "git": branch, "excerpts": excerpts}


def _point(text, offset):
    prefix = text[:offset]
    line = prefix.count("\n")
    column = len(prefix.rsplit("\n", 1)[-1].encode("utf-16-le")) // 2
    return [line, column]


def prepare(root, state, changes):
    if not isinstance(changes, list) or not 1 <= len(changes) <= 7:
        raise DevelopmentError("The generator must return one to seven scoped changes.")
    records = []
    paths = set()
    for change in changes:
        if not isinstance(change, dict):
            raise DevelopmentError("An edit does not match the development schema.")
        relative = change.get("path")
        if not allowed(relative) or relative in paths:
            raise DevelopmentError("Duplicate or protected development filename.")
        paths.add(relative)
        if state["existing"]:
            if relative not in state["targets"] or set(change) != {"path", "find", "replace"}:
                raise DevelopmentError("Existing projects require targeted edits to the chosen files.")
            old = editor_read(root, relative)
            match = _clean(change["find"])
            replacement = _clean(change["replace"])
            if "\r\n" in old["text"]:
                match = match.replace("\r\n", "\n").replace("\n", "\r\n")
                replacement = replacement.replace("\r\n", "\n").replace("\n", "\r\n")
            expected = state["owned"].get(relative, state["initial"].get(relative))
            if old["dirty"] or checksum(old["text"]) != expected:
                raise DevelopmentError(f"{relative} changed after it was inspected.")
            if not match or old["text"].count(match) != 1:
                raise DevelopmentError(f"The target text in {relative} no longer matches uniquely.")
            start = old["text"].index(match)
            updated = old["text"][:start] + replacement + old["text"][start + len(match):]
            if updated == old["text"]:
                raise DevelopmentError(f"The proposed edit to {relative} made no change.")
            _clean(updated)
            records.append({"path": relative, "before": expected, "after": checksum(updated),
                            "edit": {"start": _point(old["text"], start),
                                     "end": _point(old["text"], start + len(match)), "text": replacement}})
        else:
            if set(change) != {"path", "text"}:
                raise DevelopmentError("New-project files require explicit text.")
            text = _clean(change["text"])
            old = read(root, relative)
            if checksum(old) != state["owned"].get(relative) or old == text:
                raise DevelopmentError(f"{relative} is unchanged or belongs to another editor.")
            records.append({"path": relative, "before": checksum(old), "previous": old,
                            "after": checksum(text), "text": text})
    return records


def apply_pending(root, state):
    if state["existing"] or state.get("editor_create"):
        need_bridge(root)
    for item in state["pending"]:
        path = item["path"]
        updating_created = state.get("editor_create") and item["before"] is not None
        if state["existing"] or updating_created:
            old = editor_read(root, path)
            digest = checksum(old["text"])
            if old["dirty"] and (digest != item["after"] or not item.get("token")):
                raise DevelopmentError(f"Review the unsaved editor state for {path} before resuming.")
            if digest == item["before"]:
                if item.get("token"):
                    raise DevelopmentError(f"The editor reverted {path} after ASDE applied it.")
                if updating_created and not state["existing"]:
                    edit = {"start": [0, 0], "end": _point(old["text"], len(old["text"])), "text": item["text"]}
                else:
                    edit = item["edit"]
                result = request(root, "apply_edit", {"changes": [{"path": path, "version": old["version"],
                    "revision": old["revision"], "edits": [edit]}]})
                item["token"] = result["checkpoint"]
                save(root, state)
                old = editor_read(root, path)
            if checksum(old["text"]) != item["after"]:
                raise DevelopmentError(f"The editor changed {path} during the operation.")
            if old["dirty"]:
                request(root, "save_file", {"path": path, "version": old["version"], "revision": old["revision"]})
            saved = editor_read(root, path)
            if saved["dirty"] or checksum(saved["text"]) != item["after"]:
                raise DevelopmentError(f"The save operation changed {path}. Review its editor state.")
        else:
            actual = checksum(read(root, path))
            if actual == item["before"]:
                if state.get("editor_create") and actual is None:
                    # Create exclusively through the authorized editor. Keep the same
                    # no-follow parent and post-write checksum checks as local writes.
                    with _parent(root, path, create=True):
                        request(root, "create_file", {"path": path, "text": item["text"]})
                else:
                    _write(root, path, item["text"], item["before"])
            if checksum(read(root, path)) != item["after"]:
                raise DevelopmentError(f"Cannot recover a concurrent file change to {path}.")
        state["owned"][path] = item["after"]
        save(root, state)


def rollback_last(root, state):
    if state["pending"]:
        raise DevelopmentError("Resolve the incomplete write before rolling back.")
    if not state["checkpoints"]:
        raise DevelopmentError("No completed development checkpoint is available.")
    changes = state["checkpoints"][-1]["changes"]
    for item in changes:
        actual = editor_read(root, item["path"]) if state["existing"] else {"text": read(root, item["path"])}
        if actual.get("dirty") or checksum(actual["text"]) != item["after"]:
            raise DevelopmentError("A file changed since the checkpoint. Rollback would overwrite a user change.")
    if state["existing"]:
        raise DevelopmentError("Use the VS Code rollback command with the recorded editor checkpoint token.")
    for item in reversed(changes):
        _write(root, item["path"], item["previous"], item["after"])
        if item["before"] is None:
            state["owned"].pop(item["path"], None)
        else:
            state["owned"][item["path"]] = item["before"]
    reverted = state["checkpoints"].pop()["task"]
    if reverted in state["completed"]:
        state["completed"].remove(reverted)
    state["evidence"] = {}
