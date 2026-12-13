"""Install locked packages with explicit consent, staging and offline sandbox execution."""

import base64
from contextlib import nullcontext
import ctypes
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import stat
import tempfile
from urllib.parse import urlsplit

from core import asde_state
from core.background_tasks import TaskCancelled, checkpoint
from core.vscode_bridge import BridgeError, project_path


def _inputs(root):
    files = {}
    for name in ("package.json", "package-lock.json"):
        path = project_path(root, name, missing=True)
        if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            raise BridgeError("dependency", f"Offline installation needs a small, regular {name}.")
        files[name] = path.read_bytes()
    return files


class LockedNpmInstall:
    target = "node_modules"

    def __init__(self, root, *, network=False):
        self.network = network
        self.downloads = {}
        self.root = root
        self.inputs = _inputs(root)
        lock = json.loads(self.inputs["package-lock.json"])
        entries = lock.get("packages") if isinstance(lock, dict) and lock.get("lockfileVersion") in (2, 3) else None
        if not isinstance(entries, dict) or not 1 <= len(entries) <= 2000 or "" not in entries:
            raise BridgeError("dependency", "Provide an npm v2 or v3 lockfile with up to 2,000 package entries.")
        self.artifacts = set()
        for name, entry in entries.items():
            if not name:
                continue
            if not name.startswith("node_modules/") or not isinstance(entry, dict) or entry.get("link"):
                raise BridgeError("dependency", "Offline installation supports registry packages from a single npm project.")
            if entry.get("inBundle"):
                continue
            url = entry.get("resolved")
            integrity = entry.get("integrity")
            if not isinstance(url, str) or not isinstance(integrity, str):
                raise BridgeError("dependency", "A package is missing registry or integrity metadata.")
            resolved = urlsplit(url)
            if (resolved.scheme, resolved.netloc) != ("https", "registry.npmjs.org") or resolved.query or resolved.fragment:
                raise BridgeError("dependency", "Offline installation supports npm registry tarballs with integrity metadata.")
            algorithm, separator, value = integrity.partition("-")
            try:
                digest = base64.b64decode(value, validate=True)
            except ValueError as exc:
                raise BridgeError("dependency", "A package integrity digest is invalid.") from exc
            if algorithm != "sha512" or not separator or len(digest) != 64:
                raise BridgeError("dependency", "A package is missing a SHA-512 integrity digest.")
            self.artifacts.add(digest.hex())
            if network:
                path = resolved.path
                if (not re.fullmatch(r"/(?:@[a-z0-9_.-]+/)?[a-z0-9_-][a-z0-9_.-]*/-/[A-Za-z0-9_.+-]+\.tgz", path)
                        or len(path) > 256 or url != "https://registry.npmjs.org" + path):
                    raise BridgeError("dependency", "Only canonical public npm tarball URLs support downloads.")
                self.downloads[digest.hex()] = path

    def check_destination(self):
        if self.root.resolve(strict=True) != self.root:
            raise BridgeError("dependency", "The project moved since approval.")
        destination = self.root / "node_modules"
        if destination.exists() or destination.is_symlink():
            raise BridgeError("dependency", "This install requires a project without an existing node_modules directory.")
        if _inputs(self.root) != self.inputs:
            raise BridgeError("dependency", "The package manifest or lockfile changed. Review the dependency plan again.")

    def prepare(self, scratch):
        self.check_destination()
        local_cache = Path.home() / ".npm/_cacache/content-v2/sha512"
        stage_cache = scratch / ".npm/_cacache/content-v2/sha512"
        total = 0
        import time
        deadline = time.monotonic() + 60
        for digest in sorted(self.artifacts):
            checkpoint("Staging approved package artifacts from the local cache")
            rel = Path(digest[:2], digest[2:4], digest[4:])
            source = local_cache / rel
            if not source.is_file() or source.resolve() != source:
                if not self.network:
                    continue  # npm decides whether missing packages are optional.
                import http.client
                if time.monotonic() > deadline:
                    raise BridgeError("dependency", "The registry download budget expired.")
                client = http.client.HTTPSConnection("registry.npmjs.org", timeout=6)
                try:
                    client.request("GET", self.downloads[digest])
                    response = client.getresponse()
                    if response.status != 200:
                        raise BridgeError("dependency", "The registry refused a locked tarball. Redirects are disabled.")
                    data = bytearray()
                    while chunk := response.read1(65536):
                        checkpoint("Downloading approved npm artifact")
                        data.extend(chunk)
                        if len(data) > 64 * 1024 * 1024 or time.monotonic() > deadline:
                            raise BridgeError("dependency", "The registry download exceeded its size or time budget.")
                finally:
                    client.close()
            else:
                with source.open("rb") as stream:
                    data = stream.read(64 * 1024 * 1024 + 1)
            total += len(data)
            if len(data) > 64 * 1024 * 1024 or total > 240 * 1024 * 1024:
                raise BridgeError("dependency", "The locked npm artifacts exceed Sierra's staging budget.")
            if hashlib.sha512(data).hexdigest() != digest:
                raise BridgeError("dependency", "A cached package failed its lockfile integrity check.")
            destination = stage_cache / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        directory = scratch / "project"
        directory.mkdir()
        for name, data in self.inputs.items():
            (directory / name).write_bytes(data)
        return directory

    def publish(self, directory, cancelled):
        if directory.is_symlink() or directory.resolve(strict=True) != directory:
            raise BridgeError("dependency", "Unexpected installation directory.")
        modules = directory / self.target
        if not modules.is_dir() or modules.is_symlink():
            raise BridgeError("dependency", "The installer did not create a usable dependency directory.")
        resolved = modules.resolve()
        for parent, directories, files in os.walk(modules):
            checkpoint("Checking staged dependency files")
            for name in directories + files:
                path = Path(parent, name)
                mode = path.lstat().st_mode
                if stat.S_ISLNK(mode):
                    if path.readlink().is_absolute() or not path.resolve(strict=True).is_relative_to(resolved):
                        raise BridgeError("dependency", "A dependency link points outside the staged installation.")
                elif stat.S_ISREG(mode) and path.stat().st_nlink != 1:
                    raise BridgeError("dependency", "Staged files cannot be hard linked.")
                elif not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                    raise BridgeError("dependency", "A staged dependency contains an unsupported file type.")
        lease = asde_state.hold(self.root) if (self.root / asde_state.STATE_DIR).is_dir() else nullcontext()
        with lease:
            self.check_destination()
            with tempfile.TemporaryDirectory(prefix=".sierra-deps-", dir=self.root) as folder:
                staged = Path(folder) / self.target
                shutil.move(modules, staged)
                checkpoint("Publishing isolated project dependencies")
                if cancelled():
                    raise TaskCancelled()
                self.check_destination()
                # Darwin RENAME_EXCL atomically refuses an existing destination.
                rename = ctypes.CDLL(None, use_errno=True).renamex_np
                rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
                rename.restype = ctypes.c_int
                if rename(os.fsencode(staged), os.fsencode(self.root / self.target), 4) != 0:
                    error = ctypes.get_errno()
                    raise OSError(error, os.strerror(error))


def request_install(root, background, *, network=False):
    from core.confirm import request
    from core.vscode_process import _executable, manager

    install = LockedNpmInstall(root, network=network)
    install.check_destination()
    npm = _executable("npm")

    def approved():
        install.check_destination()
        argv = [npm, "ci", "--offline", "--ignore-scripts", "--no-audit", "--no-fund",
                "--globalconfig=/dev/null"]
        spec = (argv, root, 90, None, "/", False)
        result = manager().start(root, "offline npm install", spec, background, staging=install, concurrency=3)
        return f"{result['task']} · {result['process_id']}"

    detail = (f"Allow HTTPS downloads of missing tarballs from registry.npmjs.org for {len(install.artifacts)} "
              "locked artifacts. Package names and versions will be visible to the registry." if network else
              "Use cached tarballs only.")
    return {"message": request("network-npm" if network else "offline-npm",
                               f"Install locked npm dependencies for {root.name}",
                               detail + " Hooks disabled. Create this project's node_modules.",
                               approved, intent=str(root))}


class LockedWheels(LockedNpmInstall):
    """Stage only approved wheels. pip resolves their complete, pinned dependency set offline."""

    target = "vendor"

    def __init__(self, root):
        self.root = root
        lock = project_path(root, "requirements.lock")
        if not lock.is_file() or lock.stat().st_size > 32768:
            raise BridgeError("dependency", "Expected a small requirements.lock file.")
        self.lock = lock.read_bytes()
        lines = self.lock.decode().splitlines()
        pattern = r"[A-Za-z0-9][A-Za-z0-9_.-]*==[A-Za-z0-9][A-Za-z0-9.+!_-]* --hash=sha256:([a-f0-9]{64})"
        self.hashes = set()
        for line in lines:
            match = re.fullmatch(pattern, line)
            if not match:
                raise BridgeError("dependency", "Pin each wheel as name==version --hash=sha256:hex.")
            self.hashes.add(match[1])
        if not 1 <= len(lines) <= 100 or len(self.hashes) != len(lines):
            raise BridgeError("dependency", "Provide 1–100 unique hashed requirements.")
        self.check_destination()

    def check_destination(self):
        if self.root.resolve(strict=True) != self.root:
            raise BridgeError("dependency", "The project moved since approval.")
        path = self.root / self.target
        lock = project_path(self.root, "requirements.lock")
        if path.exists() or path.is_symlink() or lock.stat().st_size != len(self.lock) or lock.read_bytes() != self.lock:
            raise BridgeError("dependency", "The lockfile changed or vendor already exists.")

    def prepare(self, scratch):
        self.check_destination()
        cache = project_path(self.root, "wheels")
        directory = scratch / "project"
        directory.mkdir()
        (directory / "requirements.lock").write_bytes(self.lock)
        total = 0
        seen = set()
        for index, wheel in enumerate(cache.glob("*.whl")):
            checkpoint("Verifying local wheel hashes")
            path = project_path(self.root, "wheels/" + wheel.name)
            total += path.stat().st_size
            if index >= 100 or total > 128 * 1024 * 1024:
                raise BridgeError("dependency", "Wheel staging budget exceeded.")
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if digest in self.hashes:
                (directory / wheel.name).write_bytes(data)
                seen.add(digest)
        if seen != self.hashes:
            raise BridgeError("dependency", "Missing or mismatched locked wheel in wheels/.")
        return directory


def request_wheels(root, background):
    from core.confirm import request
    from core.vscode_process import _executable, manager

    install = LockedWheels(root)

    def approved():
        install.check_destination()
        # Stay with built-in MIME mappings. Do not request access to host Apache configuration.
        bootstrap = "import mimetypes,runpy; mimetypes.knownfiles=[]; runpy.run_module('pip',run_name='__main__')"
        argv = [_executable("python"), "-I", "-c", bootstrap, "--isolated", "install", "--no-index",
                "--use-deprecated=legacy-certs", "--no-cache-dir", "--only-binary=:all:", "--require-hashes", "--find-links=.",
                "--target=vendor", "--no-compile", "-r", "requirements.lock"]
        result = manager().start(root, "offline pip install", (argv, root, 90, None, "/", False),
                                 background, staging=install, concurrency=3)
        return f"{result['task']} · {result['process_id']}"

    return {"message": request("offline-pip", f"Install {len(install.hashes)} local wheels in {root.name}",
                               "Create vendor from hashed binary packages. Packages can run code when imported.",
                               approved, intent=str(root))}
