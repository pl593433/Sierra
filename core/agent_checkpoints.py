"""Account-private, versioned checkpoints for explicitly submitted agent plans."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import uuid

_ID = re.compile(r"[0-9a-f]{24}")
_LIMIT = 192 * 1024


class AgentJournal:
    def __init__(self, root):
        self.root = Path(root)

    def _directory(self):
        if self.root.parent.is_symlink():
            raise ValueError("Use Sierra's local data directory for agent checkpoints.")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.root.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError("Agent checkpoints require an account-private directory.")
        return self.root

    def _path(self, identifier, suffix):
        if not _ID.fullmatch(identifier):
            raise ValueError("Use the exact agent run ID.")
        return self._directory() / (identifier + suffix)

    @staticmethod
    def _open(path, flags):
        fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_nlink != 1 or info.st_mode & 0o077 or info.st_size > _LIMIT):
                raise ValueError("Unsafe agent checkpoint file.")
            return fd
        except BaseException:
            os.close(fd)
            raise

    def create(self, plan, public, *, goal=""):
        identifier = uuid.uuid4().hex[:24]
        payload = {"version": 1, "plan": plan, "public": public, "state": "queued", "steps": {}}
        if goal:
            payload["goal"] = str(goal)[:1200]
        self.save(identifier, payload)
        return identifier

    def load(self, identifier):
        with os.fdopen(self._open(self._path(identifier, ".json"), os.O_RDONLY), "rb") as source:
            value = json.loads(source.read(_LIMIT + 1))
        if (not isinstance(value, dict) or value.get("version") != 1 or type(value.get("public")) is not bool
                or value.get("state") not in ("queued", "running", "paused", "incomplete", "failed", "cancelled", "done")
                or not isinstance(value.get("steps"), dict) or len(value["steps"]) > 8):
            raise ValueError("Invalid agent checkpoint.")
        return value

    def save(self, identifier, data):
        target = self._path(identifier, ".json")
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        if len(payload) > _LIMIT:
            raise ValueError("The agent checkpoint exceeded its size budget.")
        descriptor, name = tempfile.mkstemp(prefix=".agent-", dir=target.parent)
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            parent = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
        finally:
            temporary.unlink(missing_ok=True)

    @contextmanager
    def lease(self, identifier):
        import fcntl

        path = self._path(identifier, ".lock")
        with os.fdopen(self._open(path, os.O_RDWR | os.O_CREAT), "rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("An agent worker already owns this run.") from exc
            yield
