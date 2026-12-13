"""Private, durable development state inside Sierra-managed projects."""

from contextlib import contextmanager
import fcntl
import json
import os
import re
import stat
import tempfile
import time
import uuid

from core.local_data import create_project_directory, projects_directory
from core.vscode_bridge import redact

STATE_DIR = ".sierra-asde"
MAX_STATE = 2 * 1024 * 1024
_active_workspace = None


class DevelopmentError(ValueError):
    pass


class Paused(DevelopmentError):
    pass


class Cancelled(DevelopmentError):
    pass


def _base():
    base = projects_directory()
    if base.is_symlink() or base.parent.is_symlink():
        raise DevelopmentError("Use the local Sierra Data Projects directory.")
    return base.resolve()


def resolve(name=None, *, managed=False):
    base = _base()
    if name is None:
        name = _active_workspace
    if not base.is_dir():
        raise DevelopmentError("No Sierra projects are available.")
    if name is not None and (not isinstance(name, str) or not name.strip()
                             or len(name) > 200 or any(char in name for char in "/\\:\0")):
        raise DevelopmentError("Use a project name from Sierra Data/Projects.")
    projects = [path for path in base.iterdir() if not path.name.startswith(".") and not path.is_symlink()
                and path.is_dir() and (not managed or (path / STATE_DIR / "state.json").is_file())]
    if name:
        exact = [path for path in projects if path.name.casefold() == name.casefold().strip()]
        normalize = lambda value: re.sub(r"[^\w]", "", value.casefold()).replace("_", "")
        matches = exact or [path for path in projects if normalize(path.name) == normalize(name)]
        if len(matches) == 1:
            return matches[0]
        raise DevelopmentError("Use the exact project name from Sierra Data/Projects.")
    if not projects:
        raise DevelopmentError("No matching development projects were found.")
    return max(projects, key=lambda path: ((path / STATE_DIR / "state.json").stat().st_mtime
                                           if managed else path.stat().st_mtime, path.name))


def use_workspace(name):
    global _active_workspace
    if not isinstance(name, str) or not name.strip():
        raise DevelopmentError("Choose a named project to use as the active development workspace.")
    root = resolve(name)
    _active_workspace = root.name
    return root


def active_workspace():
    return _active_workspace


def _private(root, *, create=False):
    base = _base()
    if root.parent != base or root.resolve(strict=True) != root or not root.is_dir():
        raise DevelopmentError("Development is restricted to a direct child of Sierra Data/Projects.")
    location = root / STATE_DIR
    if create:
        location.mkdir(mode=0o700, exist_ok=True)
    mode = location.lstat()
    if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.getuid() or mode.st_mode & 0o077:
        raise DevelopmentError("The project development state directory must be account-private.")
    return location


def _read(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > MAX_STATE):
            raise DevelopmentError("The development state file is unsafe.")
        return json.loads(stream.read(MAX_STATE + 1))


def _atomic(path, value):
    payload = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    if len(payload) > MAX_STATE:
        raise DevelopmentError("The project exceeded the development journal size limit.")
    descriptor, temporary = tempfile.mkstemp(prefix=".write-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextmanager
def hold(root, *, create=False):
    directory = _private(root, create=create)
    with os.fdopen(os.open(directory / "lease", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise DevelopmentError("The project's development lease is unsafe.")
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise DevelopmentError("A development worker already owns this project.") from exc
        yield


def load(root):
    try:
        value = _read(_private(root) / "state.json")
    except FileNotFoundError as exc:
        raise DevelopmentError("This project has no saved development session.") from exc
    if not isinstance(value, dict) or value.get("schema") != 1 or value.get("project") != root.name:
        raise DevelopmentError("The saved development session has an unsupported format.")
    return value


def save(root, state):
    state["updated"] = int(time.time())
    _atomic(_private(root) / "state.json", state)


def start(request, *, name=None, existing=False, paths=(), template="auto", preview=True, retries=2):
    if existing and not name:
        raise DevelopmentError("Specify the existing project by name.")
    root = resolve(name) if existing else create_project_directory(name or "Sierra Project")
    with hold(root, create=True):
        prior = _private(root) / "state.json"
        if prior.exists():
            previous = load(root)
            if previous["stage"] not in {"completed", "cancelled", "archived"}:
                raise DevelopmentError("Resume or cancel the saved session before starting another.")
            _atomic(_private(root) / "previous.json", previous)
        state = {"schema": 1, "id": uuid.uuid4().hex, "project": root.name, "stage": "created",
                 "request": redact(request), "existing": existing, "targets": list(paths), "template": template,
                 "preview_requested": preview, "retry_limit": retries, "retries": 0, "model_calls": 0,
                 "requirements": {}, "plan": [], "completed": [], "owned": {}, "checkpoints": [], "pending": [],
                 "evidence": {}, "skills": [], "events": [], "error": "", "job": None}
        transition(root, state, "created")
        _atomic(_private(root) / "control.json", {"session": state["id"], "action": "continue"})
    return root


def transition(root, state, stage, detail=""):
    state["stage"] = stage
    state["events"] = [*state["events"][-31:], {"stage": stage, "at": int(time.time()), "detail": redact(detail)[:250]}]
    save(root, state)


def command(root, action, identifier=None):
    state = load(root)
    if identifier is not None and state["id"] != identifier:
        raise DevelopmentError("The development session changed.")
    _atomic(_private(root) / "control.json", {"session": state["id"], "action": action})
    return state


def check_control(root, state):
    directive = _read(_private(root) / "control.json")
    if directive.get("session") != state["id"]:
        raise DevelopmentError("The development session changed.")
    match directive["action"]:
        case "pause":
            raise Paused("Paused at a development checkpoint.")
        case "cancel":
            raise Cancelled("Cancelled at a development checkpoint.")


def summary(root, state):
    stage = state["stage"]
    message = f"{root.name} · {stage} · {len(state['completed'])}/{len(state['plan'])} implementation tasks finished."
    if stage in {"blocked", "failed"} and state["error"]:
        message += " " + state["error"]
    return {"project": root.name, "path": str(root), "session": state["id"], "stage": stage,
            "job": state["job"], "tasks": [{"id": item["id"], "objective": item["objective"],
                                            "files": item["files"], "done": item["id"] in state["completed"]}
                                           for item in state["plan"]],
            "changed_files": sorted(state["owned"]), "requirements": state["requirements"],
            "architecture": state.get("architecture"), "technology": state.get("technology"),
            "roles": state.get("roles", {}), "model_calls": state["model_calls"],
            "prompt_characters": state.get("prompt_characters", 0),
            "skills": state["skills"], "verification": state["evidence"], "error": state["error"],
            "message": message}
