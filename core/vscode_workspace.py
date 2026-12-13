"""Bounded project inspection with VS Code's bundled ripgrep or an installed copy."""

import json
import os
import platform
import selectors
import shutil
import stat
import subprocess
import time
from pathlib import Path

from core.financial_policy import child_execution_environment
from core.vscode_bridge import BridgeError, project_path, redact, safe_name

_LIMIT = 64_000


def capture(argv, cwd, *, env=None, maximum=_LIMIT, timeout=5):
    with subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
        output = bytearray()
        deadline = time.monotonic() + timeout
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout, selectors.EVENT_READ)
                while len(output) < maximum:
                    if not selector.select(max(0, deadline - time.monotonic())):
                        raise TimeoutError("Project inspection timed out.")
                    block = os.read(child.stdout.fileno(), min(8192, maximum - len(output)))
                    if not block:
                        return bytes(output), child.wait(timeout=max(0, deadline - time.monotonic()))
                    output.extend(block)
            return bytes(output), 0
        finally:
            if child.returncode is None:
                child.kill()
                child.wait(timeout=2)


def _rg():
    architecture = {"arm64": "arm64", "x86_64": "x64"}.get(platform.machine())
    code = Path("/Applications/Visual Studio Code.app/Contents/Resources/app")
    bundled = code / f"node_modules.asar.unpacked/@vscode/ripgrep-universal/bin/darwin-{architecture}/rg"
    executable = str(bundled) if bundled.is_file() else shutil.which("rg")
    if not executable or not Path(executable).is_absolute():
        raise BridgeError("unavailable", "Project search requires VS Code's bundled ripgrep or an installed rg.")
    return executable


def _rg_base():
    return [_rg(), "--no-config", "--hidden", "--no-follow", "--no-ignore-global", "--no-ignore-parent",
            *[argument for pattern in (
                ".git", ".venv", "__pycache__", ".codex", ".agents", "node_modules", ".sierra*",
                ".[eE][nN][vV]*", ".[aA][wW][sS]", ".[sS][sS][hH]", ".[gG][nN][uU][pP][gG]",
                ".[nN][pP][mM][rR][cC]", ".[nN][eE][tT][rR][cC]", ".[pP][yY][pP][iI][rR][cC]",
                "[cC][rR][eE][dD][eE][nN][tT][iI][aA][lL]*", "[sS][eE][cC][rR][eE][tT]*",
                "[aA][pP][iI][-_][kK][eE][yY]*", "[tT][oO][kK][eE][nN]*",
                "id_rsa*", "id_ed25519*", "*.[pP][eE][mM]", "*.[kK][eE][yY]", "*.p12", "*.pfx", "*.kdbx",
                "*.jks", "*.keystore", "*.sqlite*", "*.db",
            ) for argument in ("--glob", f"!{pattern}")]]


def _environment():
    return child_execution_environment({"HOME": "/var/empty", "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"})


def _visible(root, relative):
    try:
        return project_path(root, relative).is_file()
    except (BridgeError, OSError):
        return False


def _files(root):
    # --no-require-git also honors .gitignore in standalone projects.
    output, code = capture([*_rg_base(), "--files", "--null", "--no-require-git", "."], root, env=_environment())
    if code not in (0, 1):
        raise BridgeError("search", "Project discovery failed.")
    return [name for raw in output.split(b"\0")[:-1]
            if (name := raw.decode("utf-8", "replace").removeprefix("./")) and _visible(root, name)], len(output) >= _LIMIT


def tree(root):
    files, truncated = _files(root)
    markers = {
        "package.json": ("Node.js", "npm"), "pnpm-lock.yaml": ("Node.js", "pnpm"),
        "yarn.lock": ("Node.js", "yarn"), "package-lock.json": ("Node.js", "npm"),
        "pyproject.toml": ("Python", "pip"), "requirements.txt": ("Python", "pip"), "uv.lock": ("Python", "uv"),
        "Cargo.toml": ("Rust", "Cargo"), "go.mod": ("Go", "Go modules"),
        "pom.xml": ("Java", "Maven"), "build.gradle": ("JVM", "Gradle"),
        "build.gradle.kts": ("JVM", "Gradle"), "composer.json": ("PHP", "Composer"),
        "pubspec.yaml": ("Dart/Flutter", "pub"), "Package.swift": ("Swift", "SwiftPM"),
        "CMakeLists.txt": ("C/C++", "CMake"),
    }
    configs = sorted(name for name in files if name in markers or ("/" not in name and
                     (name.endswith(".config.js") or name.endswith(".config.ts") or name == "tsconfig.json")))
    projects = {markers[name][0] for name in configs if name in markers}
    managers = {markers[name][1] for name in configs if name in markers}
    from core.prog_env import detect_language
    extensions = {Path(name).suffix.lower() for name in files if Path(name).suffix}
    languages = {detect_language(filename=f"source{suffix}")["language"] for suffix in sorted(extensions)[:64]}
    marker = root / ".git"
    return {"root": str(root), "files": sorted(files)[:240], "truncated": truncated or len(files) > 240,
            "languages": sorted(languages - {"unknown", ""}), "project_types": sorted(projects),
            "package_managers": sorted(managers), "configuration_files": configs,
            "git_repository": not marker.is_symlink() and marker.is_dir()}


def search(root, query, *, names=False):
    if not isinstance(query, str) or not query or len(query) > 160 or any(ord(c) < 32 for c in query):
        raise BridgeError("query", "Provide a short, single-line search query.")
    if names:
        files, truncated = _files(root)
        matches = sorted(path for path in files if query.casefold() in path.casefold())
        return {"files": matches[:80], "truncated": truncated or len(matches) > 80}
    output, code = capture([*_rg_base(), "--json", "--fixed-strings", "--smart-case", "--no-require-git",
                            "--max-filesize", "128K", "--max-count", "15", "--", query, "."],
                           root, env=_environment())
    if code not in (0, 1):
        raise BridgeError("search", "Project search failed.")
    results = []
    for line in output.split(b"\n")[:-1]:
        row = json.loads(line)
        if row["type"] != "match":
            continue
        value = row["data"]
        relative = value["path"].get("text", "").removeprefix("./")
        if not _visible(root, relative):
            continue
        match = value["lines"].get("text")
        if match is None:
            continue
        results.append({"path": relative, "line": value["line_number"] - 1, "text": match.rstrip()[:500]})
        if len(results) == 80:
            break
    return {"matches": redact(results), "truncated": len(results) == 80 or len(output) >= _LIMIT}


def read_disk(root, args):
    path = project_path(root, args.get("path"))
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise BridgeError("path", "Choose a regular project file.")
        data = stream.read(128 * 1024 + 1)
    if len(data) > 128 * 1024 or b"\0" in data:
        raise BridgeError("encoding", "Only UTF-8 text files up to 128 KiB are supported.")
    try:
        lines = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    except UnicodeDecodeError as exc:
        raise BridgeError("encoding", "Only UTF-8 text files are supported.") from exc
    first = args.get("start_line", 0)
    last = args.get("end_line", min(first + 199, len(lines) - 1) if type(first) is int else 0)
    if type(first) is not int or type(last) is not int or not 0 <= first <= last < min(first + 500, len(lines)):
        raise BridgeError("range", "Choose a valid zero-based line range of up to 500 lines.")
    if any("PRIVATE KEY-----" in line for line in lines):
        raise BridgeError("private_file", "This document may contain private-key material.")
    content = "\n".join(lines[first:last + 1])
    return {"path": args["path"], "source": "disk", "text": redact(content)[:24_000],
            "start_line": first, "end_line": last, "line_count": len(lines),
            "truncated": len(content) > 24_000 or last < len(lines) - 1}


def filtered_diff(output):
    sections = []
    keep = False
    for line in output.decode("utf-8", "replace").splitlines(keepends=True):
        if line.startswith("diff --git "):
            # Disable diff output for ambiguous quoted headers and denied paths.
            names = line.removeprefix("diff --git ").rstrip("\r\n").split(" b/")
            keep = len(names) == 2 and names[0].startswith("a/") and all(
                safe_name(name) for name in (names[0][2:], names[1])) and '"' not in line
        if keep:
            sections.append(line)
    return redact("".join(sections))[:30_000]


def initialize(root, *, create):
    from core.vscode_bridge import SETTINGS, runtime, check_private

    if create:
        from core.local_data import create_project_directory, projects_directory

        if not isinstance(root, str) or not root.strip():
            raise BridgeError("request", "Supply a project name.")
        location = Path(root).expanduser()
        name = root
        if location.is_absolute() and location.parent == projects_directory():
            name = location.name
        try:
            project = create_project_directory(name)
        except ValueError as exc:
            raise BridgeError("request", str(exc)) from exc
        result = {"created": str(project), "message": f"Created {project}."}
        try:
            result.update(initialize(project, create=False))
        except (BridgeError, OSError) as exc:
            if not isinstance(exc, BridgeError) or exc.code != "already_authorized":
                result["authorization_error"] = str(exc)
        return result

    directory = runtime()
    root = Path(root).expanduser()
    if not root.is_absolute():
        root = Path.cwd() / root
    root = root.resolve(strict=True)
    home = Path.home().resolve()
    if root in {Path("/"), home} or root in directory.parents or root == directory or directory in root.parents:
        raise BridgeError("configuration", "Choose a distinct project folder, not a home or system root.")
    if root in {home / name for name in ("Desktop", "Documents", "Downloads", "Library")} or any(
            root == protected or protected in root.parents for protected in (
                Path("/System"), Path("/Library"), Path("/Applications"), Path("/private/etc"), Path("/private/var"),
                home / ".ssh", home / ".aws", home / "Library")):
        raise BridgeError("configuration", "Choose a specific project directory.")
    directory.mkdir(mode=0o700, exist_ok=True)
    check_private(directory, stat.S_ISDIR)
    target = directory / SETTINGS
    if not root.is_dir():
        raise BridgeError("configuration", "The authorized location must be a directory.")
    try:
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError as exc:
        raise BridgeError("already_authorized", "An authorized project already exists. Review workspace.json to change it.") from exc
    with os.fdopen(descriptor, "w") as stream:
        json.dump({"root": str(root), "max_processes": 2, "recipes": {}}, stream, indent=2)
        stream.write("\n")
    return {"authorized_root": str(root), "configuration": str(target)}
