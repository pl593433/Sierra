"""On-demand Sierra client for one explicitly authorized local VS Code workspace."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import socket
import stat
import time
import uuid
from pathlib import Path

MAX_FRAME = 512 * 1024
SETTINGS = "workspace.json"
LEASE = "session.json"
EDITOR_OPERATIONS = frozenset({
    "status", "disconnect", "active_editor", "open_file", "read_file", "create_file",
    "create_directory", "move_file", "apply_edit", "preview_diff", "save_file", "rollback",
    "diagnostics", "definition", "references", "hover", "symbols", "debug", "rename", "extensions", "workspace_symbols", "code_actions",
    "quick_fix", "format", "organize_imports",
})
PRIVATE_NAME = re.compile(
    r"^(?:\.(?:env(?:[.-].*)?|git|aws|ssh|gnupg|npmrc|netrc|pypirc|sierra.*)|"
    r"(?:id_rsa|id_ed25519|credentials?|secrets?|api[-_]?keys?|tokens?)(?:[._-].*)?|"
    r".*\.(?:pem|key|p12|pfx|kdbx|jks|keystore|sqlite3?|db))$", re.I,
)
IGNORED_DIRS = {".git", ".venv", "node_modules", "__pycache__", ".sierra", ".codex", ".agents"}
PRIVATE_TEXT = re.compile(
    r"(?is)-----BEGIN [^-\r\n]*PRIVATE KEY-----.*?(?:-----END [^-\r\n]*PRIVATE KEY-----|\Z)"
    r"|(?-s:(?:\b(?:authorization|api[_-]?key|secret|password|passwd|access[_-]?token|token)\b"
    r"""['"]?\s*[:=]\s*).+|\b(?:gh[pousr]_[A-Za-z0-9_]{15,}|github_pat_[A-Za-z0-9_]{15,}"""
    r"|AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{16,}|AIza[A-Za-z0-9_-]{25,}))"
)


class BridgeError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def redact(value):
    if isinstance(value, str):
        return PRIVATE_TEXT.sub("[REDACTED]", value)
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()}
    return value


def runtime():
    path = Path(os.getenv("SIERRA_VSCODE_HOME") or (Path.home() / ".sierra-vscode")).expanduser()
    if not path.is_absolute() or path.parent.resolve() != path.parent:
        raise BridgeError("configuration", "Use a canonical absolute bridge directory.")
    return path


def check_private(path, file_type):
    info = path.lstat()
    if (not file_type(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
            or (file_type is stat.S_ISREG and info.st_nlink != 1)):
        raise BridgeError("configuration", "Bridge state must be private and owned by your account.")


def private_json(name):
    directory = runtime()
    check_private(directory, stat.S_ISDIR)
    path = directory / name
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise BridgeError("configuration", "Bridge state must be a private regular file.")
        data = json.loads(stream.read(32_769))
    if not isinstance(data, dict):
        raise BridgeError("configuration", "Invalid bridge configuration.")
    return data


def settings():
    try:
        data = private_json(SETTINGS)
    except FileNotFoundError as exc:
        raise BridgeError("unauthorized", "Authorize a project first with the Sierra VS Code CLI.") from exc
    root = Path(data["root"])
    if root != root.resolve(strict=True) or not root.is_dir() or root in {Path.home(), Path("/")}:
        raise BridgeError("unauthorized", "The authorized project directory changed.")
    return root, data


def safe_name(value):
    if not isinstance(value, str) or not value or len(value) > 1024 or any(ord(c) < 32 for c in value):
        return False
    parts = value.split("/")
    return all(part not in {"", ".", ".."} and "\\" not in part and ":" not in part
               and part.lower() not in IGNORED_DIRS and not PRIVATE_NAME.fullmatch(part) for part in parts)


def project_path(root, value, *, missing=False):
    if not safe_name(value):
        raise BridgeError("path", "Use a permitted relative project path.")
    target = root
    parts = value.split("/")
    for index, part in enumerate(parts):
        target = target / part
        try:
            info = target.lstat()
        except FileNotFoundError:
            if missing and index == len(parts) - 1:
                return target
            raise BridgeError("path", "The project path does not exist.") from None
        if stat.S_ISLNK(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1):
            raise BridgeError("path", "Linked project paths are unavailable.")
        if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
            raise BridgeError("path", "The project path must be a regular file or directory.")
    return target


def _frame(value):
    encoded = json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode()
    if len(encoded) >= MAX_FRAME:
        raise BridgeError("request_size", "Bridge message exceeds the size limit.")
    return encoded


def _read(stream):
    raw = stream.readline(MAX_FRAME + 1)
    if not raw.endswith(b"\n") or len(raw) > MAX_FRAME:
        raise BridgeError("connection", "The bridge disconnected or returned an oversized message.")
    try:
        value = json.loads(raw)
    except (UnicodeError, ValueError) as exc:
        raise BridgeError("protocol", "The bridge returned an invalid JSON frame.") from exc
    if not isinstance(value, dict):
        raise BridgeError("protocol", "The bridge returned a frame with an invalid shape.")
    return value


def _mac(key, body):
    return hmac.new(key, body, hashlib.sha256).hexdigest()


def request(root, operation, args=None, *, timeout=8):
    """Retry connection setup only. A request that reached the host is never replayed."""
    if operation not in EDITOR_OPERATIONS:
        raise BridgeError("operation", "Unsupported editor operation.")
    identifier = uuid.uuid4().hex
    payload = _frame({"id": identifier, "operation": operation, "args": args or {}})
    deadline = time.monotonic() + timeout
    for delay in (0, 0.05, 0.10, 0.20):
        if delay:
            if deadline - time.monotonic() <= delay:
                raise TimeoutError("Bridge connection timed out.")
            time.sleep(delay)
        # A replacement extension host publishes a different socket AND key.
        # Never retry a submitted request, including mutations with a lost reply.
        connection = socket.socket(socket.AF_UNIX)
        try:
            lease = private_json(LEASE)
            if lease.get("root") != str(root):
                raise BridgeError("workspace", "The connected VS Code workspace differs from the authorized project.")
            name = lease.get("socket")
            if not isinstance(name, str) or not re.fullmatch(r"bridge-[a-f0-9]{12}\.sock", name):
                raise BridgeError("configuration", "Invalid bridge endpoint.")
            secret = lease.get("key")
            if not isinstance(secret, str) or not re.fullmatch("[a-f0-9]{64}", secret):
                raise BridgeError("configuration", "Invalid bridge key.")
            key = bytes.fromhex(secret)
            endpoint = runtime() / name
            check_private(endpoint, stat.S_ISSOCK)
            connection.settimeout(max(0.01, deadline - time.monotonic()))
            connection.connect(str(endpoint))
        except (FileNotFoundError, ConnectionRefusedError):
            connection.close()
            continue
        except BaseException:
            connection.close()
            raise
        break
    else:
        raise BridgeError("disconnected", f"Bridge offline. Run Sierra: Start Development Bridge in the trusted "
                          f"VS Code window for {root}, then check status before the idle timeout.")
    with connection:
        with connection.makefile("rb") as stream:
            challenge = uuid.uuid4().hex
            connection.sendall(_frame({"challenge": challenge}) + b"\n")
            handshake = _read(stream)
            proof = handshake.get("proof", "")
            if not isinstance(proof, str) or not hmac.compare_digest(proof, _mac(key, f"server:{challenge}".encode())):
                raise BridgeError("authentication", "The VS Code bridge could not be authenticated.")
            nonce = handshake.get("nonce")
            if not isinstance(nonce, str) or not re.fullmatch(r"[a-f0-9]{32}", nonce):
                raise BridgeError("authentication", "The VS Code bridge returned an invalid challenge.")
            connection.settimeout(max(0.01, deadline - time.monotonic()))
            connection.sendall(_frame({"body": payload.decode(), "auth": _mac(key, nonce.encode() + payload)}) + b"\n")
            response = _read(stream)
    if response.get("id") != identifier:
        raise BridgeError("protocol", "The bridge returned a mismatched request identifier.")
    if "error" in response:
        error = response["error"]
        if not isinstance(error, dict) or not all(isinstance(error.get(key), str) for key in ("code", "message")):
            raise BridgeError("protocol", "The bridge returned an invalid error.")
        raise BridgeError(error["code"], error["message"])
    if "result" not in response:
        raise BridgeError("protocol", "The bridge returned no result.")
    return response["result"]
