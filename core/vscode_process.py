"""Owned development subprocesses, using the shared queue and a fail-closed macOS sandbox."""

from __future__ import annotations

import atexit
from contextlib import closing
import http.client
import json
import os
import re
import select
import shutil
import socket
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from core.background_tasks import TaskCancelled, checkpoint
from core.financial_policy import child_execution_environment, denial
from core.vscode_bridge import BridgeError, project_path, redact

_SANDBOX = "/usr/bin/sandbox-exec"
_RUNNER = Path(__file__).with_name("vscode_runner.py").resolve()
# System toolchains and conventional package prefixes, without access to the user profile.
_TOOL_ROOTS = ("/System", "/usr", "/bin", "/sbin", "/Library/Developer/CommandLineTools",
               "/Applications/Xcode.app", "/opt/homebrew", "/opt/local")
_TOOL_PATH = "/opt/homebrew/bin:/usr/local/bin:/opt/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
_DENY_PRIVATE = (r'(^|/)(\.env([.-][^/]*)?|\.aws|\.ssh|\.gnupg|\.npmrc|\.netrc|\.pypirc|'
                 r'\.sierra[^/]*|credentials?([._-][^/]*)?|secrets?([._-][^/]*)?|'
                 r'api[-_]?keys?([._-][^/]*)?|tokens?([._-][^/]*)?|'
                 r'id_(rsa|ed25519)([._-][^/]*)?|[^/]*\.(pem|key|p12|pfx|jks|sqlite3?|db))(/|$)')
_OUTPUT_BYTES = 24_000
_MANAGER = None
_MANAGER_LOCK = threading.Lock()


def _quoted(value):
    return json.dumps(str(value), ensure_ascii=False)


def _profile(root, scratch, *, git=False, listener_port=None, npm=False):
    readable = " ".join(f"(subpath {_quoted(directory)})" for directory in (*_TOOL_ROOTS, root, scratch))
    profile = [
        "(version 1)", "(deny default)", "(allow process-exec process-fork)",
        '(allow sysctl-read (sysctl-name-prefix "hw.") (sysctl-name-prefix "kern.os")'
        ' (sysctl-name-prefix "kern.max") (sysctl-name-prefix "machdep.cpu.") (sysctl-name "kern.version")'
        ' (sysctl-name "kern.ngroups") (sysctl-name "kern.hostname") (sysctl-name "kern.secure_kernel")'
        ' (sysctl-name "kern.tcsm_enable")'
        ' (sysctl-name "kern.tcsm_available") (sysctl-name "kern.usrstack64")'
        ' (sysctl-name "sysctl.proc_cputype") (sysctl-name "security.mac.lockdown_mode_state")'
        ' (sysctl-name "machdep.ptrauth_enabled") (sysctl-name "vm.loadavg"))',
        "(allow file-read-metadata)",
        "(allow process-info* (target same-sandbox))", "(allow signal (target same-sandbox))",
        f"(allow file-read* {readable} (literal \"/\") (literal \"/dev/null\") (literal \"/dev/urandom\")"
        ' (literal "/dev/random") (literal "/private/etc/localtime") (literal "/Library/Preferences/.GlobalPreferences.plist"))',
        # /usr/local is a user-managed tool prefix. Restrict it to tools/libraries.
        '(deny file-read* (subpath "/usr/local"))',
        '(allow file-read* (subpath "/usr/local/bin") (subpath "/usr/local/lib")'
        ' (subpath "/usr/local/Cellar") (subpath "/usr/local/opt"))',
        f"(allow file-read* (literal {_quoted(_RUNNER)}))",
        f'(allow file-write* (subpath {_quoted(scratch)}) (literal "/dev/null"))',
        '(deny file-read-data (regex #"' + re.sub(r"[A-Za-z]",
          lambda match: f"[{match[0].lower()}{match[0].upper()}]", _DENY_PRIVATE) + '"))',
    ]
    if not git:
        profile.append('(deny file-read* (regex #"(^|/)\\.git(/|$)"))')
    # These installed standard-library modules are required by unittest and
    # share names with files the project credential filter rejects.
    if not git:
        stdlib = Path(sysconfig.get_path("stdlib")).resolve()
        modules = ("token.py", "tokenize.py", "secrets.py")
        # pip vendors a syntax highlighter whose module name overlaps the credential filter.
        if sys.base_prefix.startswith("/opt/homebrew/"):
            version = f"python{sys.version_info.major}.{sys.version_info.minor}"
            vendor = Path("/opt/homebrew/lib") / version / "site-packages/pip/_vendor/pygments/token.py"
            resolved = vendor.resolve()
            if resolved.is_relative_to("/opt/homebrew/Cellar") and resolved.parts[-4:] == ("pip", "_vendor", "pygments", "token.py"):
                profile.append(f"(allow file-read-data (literal {_quoted(resolved)}))")
        literals = " ".join(f"(literal {_quoted(stdlib / name)})" for name in modules)
        profile.append(f"(allow file-read-data {literals})")
    if npm:
        # npm ships JavaScript files named for tokenizers and token data. Keep the
        # exception in the installed tool bundle, outside the project and user home.
        profile.append('(allow file-read-data (regex #"^/usr/local/lib/node_modules/npm/[^.].*\\.js$"))')
    if listener_port is not None:
        profile.append(f'(allow network-inbound (local ip "localhost:{listener_port}"))')
    return "\n".join(profile)


def _sandboxed(root, scratch, argv, *, git=False, listener_port=None, npm=False):
    if sys.platform != "darwin" or not Path(_SANDBOX).is_file():
        raise BridgeError("sandbox", "Controlled development execution requires the macOS sandbox.")
    env = child_execution_environment({
        "PATH": _TOOL_PATH, "HOME": str(scratch), "TMPDIR": str(scratch),
        "LANG": "en_US.UTF-8", "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
        "XDG_CACHE_HOME": str(scratch), "XDG_CONFIG_HOME": str(scratch),
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_OPTIONAL_LOCKS": "0",
    })
    profile = _profile(root, scratch, git=git, listener_port=listener_port, npm=npm)
    return [_SANDBOX, "-p", profile, *argv], env


def _executable(name):
    if not re.fullmatch(r"[A-Za-z0-9_.+-]{1,80}", name):
        raise BridgeError("command", "A recipe must use an installed executable name.")
    if name in {"python", "python3"}:
        return str(Path(sys.executable).resolve())
    found = shutil.which(name, path=_TOOL_PATH)
    if not found or name in {"open", "osascript", "ssh", "sudo", "sandbox-exec"}:
        raise BridgeError("command", "The configured executable is unavailable or unsupported.")
    return found


def recipe(root, config, name, *, server):
    recipes = config.get("recipes", {})
    if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name)
            or not isinstance(recipes, dict) or name not in recipes):
        raise BridgeError("command", "Choose a command recipe explicitly authorized in workspace.json.")
    value = recipes[name]
    if not isinstance(value, dict) or set(value) - {"argv", "cwd", "timeout", "port", "health_path", "keep"}:
        raise BridgeError("configuration", "The recipe contains unsupported fields.")
    port = value.get("port")
    if server != (port is not None) or (server and (type(port) is not int or not 1024 <= port <= 65535)):
        raise BridgeError("command", "Choose a matching terminal or server recipe with a valid port.")
    argv = value.get("argv")
    if server:
        if argv is not None:
            raise BridgeError("sandbox", "Use a static server recipe without argv. Networked project scripts require an isolated runtime.")
    else:
        if (not isinstance(argv, list) or not 1 <= len(argv) <= 32 or
                any(not isinstance(item, str) or not item or len(item) > 1024 or "\0" in item for item in argv)):
            raise BridgeError("configuration", "The recipe requires a bounded argv array.")
        if reason := denial("vscode_terminal", {"argv": argv}):
            raise BridgeError("denied", reason)
        argv = [_executable(argv[0]), *argv[1:]]
    health = value.get("health_path", "/")
    if not isinstance(health, str) or not re.fullmatch(r"/[A-Za-z0-9_./?=&%+-]{0,200}", health):
        raise BridgeError("configuration", "The recipe must use a local HTTP health path.")
    timeout = value.get("timeout", 600 if server else 60)
    keep = value.get("keep", False)
    if (type(timeout) is not int or not 1 <= timeout <= 86_400 or type(keep) is not bool or
            (keep and not server)):
        raise BridgeError("configuration", "The recipe has an invalid timeout or keep flag.")
    cwd = project_path(root, value["cwd"]) if "cwd" in value else root
    if not cwd.is_dir():
        raise BridgeError("configuration", "The recipe working directory must be a project directory.")
    return argv, cwd, timeout, port, health, keep


def _loopback_url(port):
    return f"http://127.0.0.1:{port}"


@dataclass
class Process:
    id: str
    root: Path
    name: str
    port: int | None
    keep: bool
    state: str = "queued"
    exit_code: int | None = None
    stdout: bytearray = field(default_factory=bytearray)
    stderr: bytearray = field(default_factory=bytearray)
    stop: threading.Event = field(default_factory=threading.Event)
    ready: threading.Event = field(default_factory=threading.Event)
    finished: threading.Event = field(default_factory=threading.Event)
    background: object | None = None
    task_id: int | None = None
    generation: int = 0
    url_path: str = "/"
    cwd: Path | None = None
    verification: str = ""
    elapsed_ms: int | None = None
    startup_ms: int | None = None

    def snapshot(self, *, logs=False):
        result = {"process_id": self.id, "recipe": self.name, "state": self.state, "exit_code": self.exit_code}
        if self.elapsed_ms is not None:
            result["elapsed_ms"] = self.elapsed_ms
        if self.startup_ms is not None:
            result["startup_ms"] = self.startup_ms
        if self.name in {"project preview", "ASDE preview"}:
            result["project"] = self.root.name
        if self.state == "ready" and self.port:
            result["url"] = _loopback_url(self.port) + (self.url_path if self.url_path != "/" else "")
        if logs:
            result["generation"] = self.generation
            result.update({name: getattr(self, name).decode("utf-8", "replace")[-8000:]
                           for name in ("stdout", "stderr")})
        return redact(result)


def _stop_child(child):
    # Closing the private pipe also stops the supervisor if Sierra exits unexpectedly.
    child.stdin.close()
    return child.wait(timeout=3)


def _verification_command(argv):
    if not argv:
        return ""
    executable = Path(argv[0]).name
    if executable in {"pytest", "py.test"}:
        return "pytest"
    if executable.startswith("python") and argv[1:3] in (["-m", "unittest"], ["-m", "pytest"]):
        return argv[2]
    if executable == "npm" and argv[1:] == ["test"]:
        return "npm test"
    return ""


def _http_ready(port, health):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=0.5)
    try:
        connection.request("GET", health, headers={"Connection": "close"})
        return 200 <= connection.getresponse().status < 400
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


class Processes:
    def __init__(self):
        self.lock = threading.Condition()
        self.jobs: dict[str, Process] = {}
        atexit.register(self.close)

    def close(self):
        with self.lock:
            records = list(self.jobs.values())
        for record in records:
            record.stop.set()
        deadline = time.monotonic() + 3
        for record in records:
            if record.state in {"starting", "running", "ready"}:
                record.finished.wait(max(0, deadline - time.monotonic()))

    def _reconcile(self):
        # The shared queue can cancel pending jobs before their callbacks are entered.
        for record in self.jobs.values():
            if record.state == "queued" and record.task_id is not None:
                queue_status = record.background.task_state(record.task_id)
                if queue_status == "cancelled" or queue_status is None:
                    record.state = "cancelled"
                    record.ready.set()
                    record.finished.set()

    def status(self, root, identifier=None, *, logs=False, stop=False, server=False, after=None, wait_ms=0, name=None):
        with self.lock:
            self._reconcile()
            available = [item for item in self.jobs.values() if (root is None or item.root == root)
                         and (not server or item.port is not None) and (name is None or item.name == name)]
            if identifier is None and not logs and not stop:
                return [item.snapshot() for item in available]
            item = next((item for item in available if item.id == identifier), None)
            if item is None and identifier is None and stop:
                active = [item for item in available if not item.ready.is_set()
                          or item.state in {"starting", "running", "ready"}]
                if len(active) == 1:
                    item = active[0]
            if item is None:
                raise BridgeError("process", "Choose a Sierra-owned process ID from the current project.")
            if stop:
                item.stop.set()
            if logs and after == item.generation and wait_ms:
                self.lock.wait_for(lambda: item.generation != after or item.finished.is_set(), wait_ms / 1000)
            return item.snapshot(logs=logs)

    def start(self, root, name, spec, background, *, concurrency, optional=False, live=False, staging=None):
        argv, cwd, timeout, port, health, keep = spec
        with self.lock:
            self._reconcile()
            active = [item for item in self.jobs.values()
                      if item.state in {"queued", "starting", "running", "ready"}]
            existing = next((item for item in active if item.root == root and item.name == name), None)
            if existing:
                if name == "project preview":
                    return existing.snapshot()
                raise BridgeError("duplicate", "This recipe is already active.")
            if len(active) >= concurrency:
                raise BridgeError("busy", "The configured development process limit is full.")
            slots = set(range(concurrency)) - {int(item.id.split("-", 1)[0]) for item in active}
            if not slots:
                raise BridgeError("busy", "The configured development lanes are full.")
            lane = min(slots)
            process = Process(f"{lane}-{uuid.uuid4().hex[:12]}", root, name, port, keep, cwd=cwd,
                              verification=_verification_command(argv) if port is None else "")
            while len(self.jobs) >= 12:
                oldest = next(identifier for identifier, item in self.jobs.items() if item not in active)
                del self.jobs[oldest]
            self.jobs[process.id] = process

        def run():
            try:
                checkpoint("Checking development resources")
                if optional:
                    import psutil
                    if psutil.virtual_memory().percent >= 90 or psutil.cpu_percent() >= 90:
                        raise BridgeError("resources", "System resources are constrained. Retry the optional task later.")
                if port is None:
                    self._run(process, argv, cwd, timeout, staging)
                else:
                    # Return the queue worker once readiness is established, while the server owns its logs.
                    serve = self._serve_live if live else self._serve
                    monitor = threading.Thread(target=serve, args=(process, argv, cwd, timeout, health),
                                               name=f"SierraServer-{process.id}", daemon=True)
                    monitor.start()
                    while not process.ready.wait(0.1):
                        checkpoint("Waiting for a verified local HTTP response")
                if process.state in {"failed", "timed_out", "exited"}:
                    raise BridgeError("process", f"Development process {process.id} {process.state}. Check its output.")
                return json.dumps(process.snapshot())
            except BaseException:
                process.stop.set()
                if process.state == "queued":
                    process.state = "failed"
                    process.ready.set()
                    process.finished.set()
                raise

        reply = background.submit("vscode_development", f"VS Code {name}", run,
                                  lane=f"vscode-{lane}", intent=f"{root}:{name}", priority=-1 if optional else 0)
        if not reply.startswith("Task "):
            with self.lock:
                self.jobs.pop(process.id, None)
            raise BridgeError("queue", reply)
        with self.lock:
            process.background = background
            process.task_id = int(reply.split()[1])
        return {"process_id": process.id, "task_id": process.task_id, "task": reply}

    def _run(self, record, argv, cwd, timeout, staging=None):
        record.state = "starting"
        outcome = "failed"
        try:
            if record.stop.is_set():
                outcome = "cancelled"
                return
            with tempfile.TemporaryDirectory(prefix="sierra-dev-") as folder:
                scratch = Path(folder).resolve()
                if staging is not None:
                    cwd = staging.prepare(scratch)
                record.state = "running"
                outcome = self._run_child(record, argv, cwd, timeout, scratch)
                if outcome == "done" and staging is not None:
                    checkpoint("Publishing verified project dependencies")
                    if record.stop.is_set():
                        outcome = "cancelled"
                    else:
                        outcome = "failed"
                        staging.publish(cwd, record.stop.is_set)
                        outcome = "done"
        except TaskCancelled:
            outcome = "cancelled"
            raise
        except (OSError, BridgeError, subprocess.SubprocessError) as exc:
            self._log_server(record, f"Sandboxed process failed: {exc}")
        finally:
            self._finish(record, outcome)

    def _run_child(self, record, argv, cwd, timeout, scratch, *, listener=None, health=None):
        started = time.monotonic()
        descriptors = ()
        supervisor = [_executable("python"), "-I", "-B", str(_RUNNER)]
        if listener is not None:
            descriptors = (listener.fileno(),)
            supervisor += ["--listener-fd", str(descriptors[0])]
            argv = [*argv, str(descriptors[0])]
        command, env = _sandboxed(record.root, scratch,
                                  [*supervisor, *argv], listener_port=record.port if descriptors else None,
                                  npm=Path(argv[0]).name == "npm")
        child = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                                 pass_fds=descriptors)
        next_probe = started
        try:
            with closing(select.kqueue()) as events:
                streams = {child.stdout.fileno(): record.stdout, child.stderr.fileno(): record.stderr}
                for fd in streams:
                    os.set_blocking(fd, False)
                events.control([select.kevent(fd, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_ADD)
                                for fd in streams], 0, 0)
                while True:
                    checkpoint("Running sandboxed development command")
                    if record.stop.is_set():
                        return "cancelled"
                    if time.monotonic() - started >= timeout:
                        return "timed_out"
                    if listener is not None and not record.ready.is_set():
                        now = time.monotonic()
                        if now - started >= 15:
                            self._log_server(record, "The framework server did not return a successful HTTP response.")
                            return "failed"
                        if now >= next_probe and child.poll() is None:
                            next_probe = now + 0.4
                            if _http_ready(record.port, health):
                                record.startup_ms = round((time.monotonic() - started) * 1000)
                                record.state = "ready"
                                record.ready.set()
                                listener.close()
                    if not streams:
                        try:
                            status = child.wait(timeout=0.1)
                            return ("exited" if listener is not None and record.ready.is_set() else
                                    "done" if listener is None and status == 0 else "failed")
                        except subprocess.TimeoutExpired:
                            continue
                    for event in events.control(None, 2, 0.1):
                        self._drain(record, events, streams, event.ident)
        finally:
            try:
                _stop_child(child)
            finally:
                child.stdout.close()
                child.stderr.close()
                record.elapsed_ms = round((time.monotonic() - started) * 1000)
                record.exit_code = child.returncode

    def _finish(self, record, outcome):
        with self.lock:
            record.state = "cancelled" if record.stop.is_set() else outcome
            record.ready.set()
            record.finished.set()
            self.lock.notify_all()

    def _serve_live(self, record, argv, cwd, timeout, health):
        outcome = "failed"
        record.state = "starting"
        try:
            with tempfile.TemporaryDirectory(prefix="sierra-live-") as folder, socket.socket() as listener:
                listener.bind(("127.0.0.1", record.port))
                listener.listen(64)
                record.port = listener.getsockname()[1]
                record.url_path = health
                outcome = self._run_child(record, argv, cwd, timeout, Path(folder).resolve(),
                                          listener=listener, health=health)
        except (OSError, BridgeError, subprocess.SubprocessError) as exc:
            self._log_server(record, str(exc))
        finally:
            self._finish(record, outcome)

    def _serve(self, record, argv, cwd, timeout, health):
        import contextlib

        outcome = "failed"
        record.state = "starting"
        try:
            if record.stop.is_set():
                outcome = "cancelled"
                return
            with contextlib.ExitStack() as stack:
                document_root = cwd
                if argv:
                    folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="sierra-preview-"))
                    scratch = Path(folder).resolve()
                    document_root = scratch / "dist"
                    build = [*argv, "--outDir", str(document_root)]
                    outcome = self._run_child(record, build, cwd, 90, scratch)
                    if outcome != "done":
                        return
                    outcome = "failed"
                if record.stop.is_set():
                    outcome = "cancelled"
                    return
                if record.name in {"project preview", "ASDE preview"}:
                    record.url_path = health
                outcome = self._serve_assets(record, document_root, timeout, health)
        except (OSError, BridgeError, subprocess.SubprocessError) as exc:
            self._log_server(record, str(exc))
        finally:
            self._finish(record, outcome)

    def _serve_assets(self, record, document_root, timeout, health):
        from core.vscode_static import static_server

        if document_root.resolve(strict=True) != document_root:
            raise BridgeError("path", "The preview root must be a local directory.")
        with static_server(document_root, record.port, lambda message: self._log_server(record, message)) as server:
            record.port = server.server_address[1]
            serving = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.25},
                                       name=f"SierraHTTP-{record.id}", daemon=True)
            serving.start()
            try:
                if not _http_ready(record.port, health):
                    raise BridgeError("http", "The configured health path did not return a successful HTTP response.")
                record.state = "ready"
                record.ready.set()
                deadline = None if record.keep else time.monotonic() + timeout
                while serving.is_alive():
                    if record.stop.wait(0.5):
                        return "cancelled"
                    if deadline is not None and time.monotonic() >= deadline:
                        return "timed_out"
                return "exited"
            finally:
                if serving.is_alive():
                    server.shutdown()

    def _log_server(self, record, message):
        with self.lock:
            record.stderr.extend((message + "\n").encode(errors="replace")[:1000])
            del record.stderr[:-_OUTPUT_BYTES]
            record.generation += 1
            self.lock.notify_all()

    def _drain(self, record, events, streams, fd):
        try:
            chunk = os.read(fd, 4096)
        except BlockingIOError:
            return
        if chunk:
            with self.lock:
                streams[fd].extend(chunk)
                del streams[fd][:-_OUTPUT_BYTES]
                record.generation += 1
                self.lock.notify_all()
        else:
            events.control([select.kevent(fd, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_DELETE)], 0, 0)
            del streams[fd]


def manager():
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = Processes()
        return _MANAGER


def git(root, action, args):
    marker = root / ".git"
    if marker.is_symlink() or not marker.is_dir() or marker.resolve() != marker:
        return {"repository": False}
    if any((marker / relative).exists() for relative in ("objects/info/alternates", "commondir")):
        raise BridgeError("git", "Git metadata outside the authorized project is unavailable.")
    base = ["/usr/bin/git", "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"]
    if action == "git_status":
        command = ["status", "--porcelain=v1", "--branch", "-z", "--untracked-files=normal"]
    else:
        command = ["diff", "--no-ext-diff", "--no-textconv", "--no-color"]
        if args.get("staged") is True:
            command += ["--cached"]
        relative = args.get("path")
        if relative is not None:
            project_path(root, relative)
            command += ["--", relative]
        else:
            command += ["--", ".", ":(exclude,glob)**/.env*", ":(exclude,glob)**/*.pem",
                        ":(exclude,glob)**/*.key", ":(exclude,glob)**/*credential*",
                        ":(exclude,glob)**/*secret*", ":(exclude,glob)**/*token*",
                        ":(exclude,glob)**/*password*", ":(exclude,glob)**/*.sqlite*"]
    with tempfile.TemporaryDirectory(prefix="sierra-git-") as folder:
        invocation, env = _sandboxed(root, Path(folder).resolve(), [*base, *command], git=True)
        from core.vscode_workspace import capture
        output, code = capture(invocation, root, env=env)
    if code != 0:
        raise BridgeError("git", "Sandboxed Git could not read this repository.")
    if action == "git_status":
        from core.vscode_bridge import safe_name
        rows = output.decode("utf-8", "replace").split("\0")
        changes = []
        cursor = 1
        while cursor < len(rows) and rows[cursor] and len(changes) < 100:
            row = rows[cursor]
            cursor += 1
            previous = None
            if len(row) < 4:
                break
            if row[0] in "RC" or row[1] in "RC":
                previous = rows[cursor] if cursor < len(rows) else ""
                cursor += 1
            if safe_name(row[3:]) and (previous is None or safe_name(previous)):
                changes.append({"index": row[0], "worktree": row[1], "path": row[3:],
                                **({"previous": previous} if previous else {})})
        return {"repository": True, "branch": rows[0].removeprefix("## "), "changes": changes,
                "truncated": cursor < len(rows) - 1 or len(output) >= 64_000}
    # Diff headers identify paths. Skip complete sections for denied names, even for deleted blobs.
    from core.vscode_workspace import filtered_diff
    return {"repository": True, "diff": filtered_diff(output), "truncated": len(output) >= 64_000}
