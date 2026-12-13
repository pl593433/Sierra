"""On-demand platform probes, constrained build recipes and review-only release files."""

import json
from pathlib import Path
import shutil

from core.vscode_bridge import BridgeError, project_path


def capabilities():
    from core.vscode_process import _TOOL_PATH
    tools = "node npm pnpm yarn pip3 uv mvn gradle cargo go dart flutter swiftc composer dotnet cmake docker podman adb kotlinc clang clang++ rustc php actionlint trivy pip-audit".split()
    return {"executables": {name: shutil.which(name, path=_TOOL_PATH) for name in tools},
            "xcode_default": Path("/Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild").is_file(),
            "android_default": (Path.home() / "Library/Android/sdk/platform-tools/adb").is_file(),
            "servers": ["vite", "wsgi", "node", "express", "fastify", "flask", "django", "fastapi"],
            "installers": ["offline npm", "hashed pip wheels"], "build_targets": list(RECIPES),
            "external_deployment": False}


# The process supervisor supplies a disposable TMPDIR and denies network and project writes.
_SWIFT = """import os, subprocess
tmp = os.environ['TMPDIR']
subprocess.run(['/Library/Developer/CommandLineTools/usr/bin/swiftc', '-parse-as-library', '-sdk', '/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk',
                '-module-cache-path', tmp + '/cache', 'Workspace.swift', '-o', tmp + '/Workspace'], check=True)
print('SwiftUI executable linked in temporary storage')
"""
_FLUTTER = """import os, shutil, subprocess
tmp = os.environ['TMPDIR']
for name in ('lib', 'test'):
    shutil.copytree(name, tmp + '/' + name, symlinks=True)
shutil.copyfile('pubspec.yaml', tmp + '/pubspec.yaml')
subprocess.run(['flutter', 'pub', 'get', '--offline'], cwd=tmp, check=True)
subprocess.run(['flutter', 'test', '--no-pub'], cwd=tmp, check=True)
"""
RECIPES = {
    "swiftui": ("Workspace.swift", ["python", "-I", "-c", _SWIFT]),
    "flutter": ("pubspec.yaml", ["python", "-I", "-c", _FLUTTER]),
    "c": ("main.c", ["clang", "-fsyntax-only", "main.c"]),
    "cpp": ("main.cpp", ["clang++", "-fsyntax-only", "main.cpp"]),
    "node": ("app.mjs", ["node", "--check", "app.mjs"]),
    "php": ("index.php", ["php", "-l", "index.php"]),
}


def build_command(root, target):
    if not isinstance(target, str) or target not in RECIPES:
        raise BridgeError("build", "Choose an available build target from capabilities.")
    source, command = RECIPES[target]
    project_path(root, source)
    if target == "flutter":
        from core.vscode_process import _executable
        _executable("flutter")
    if target == "swiftui" and not Path("/Library/Developer/CommandLineTools/usr/bin/swiftc").is_file():
        raise BridgeError("build", "SwiftUI compilation requires macOS Command Line Tools.")
    return command


def release_files(kind):
    if kind == "docker":
        return {"Containerfile.txt": """FROM python:3.12-slim
WORKDIR /app
COPY app.py schema.sql client.js index.html ./
USER 65534:65534
EXPOSE 8080
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)"
CMD ["python","-B","-c","from app import application; from wsgiref.simple_server import make_server; make_server('0.0.0.0',8080,application).serve_forever()"]
""", "compose.yaml": json.dumps({"services": {"demo": {
            "build": {"context": ".", "dockerfile": "Containerfile.txt"},
            "ports": ["127.0.0.1:8080:8080"], "read_only": True, "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"], "pids_limit": 64, "mem_limit": "128m", "cpus": 0.5}}},
            indent=2), "dockerignore.txt": "*\n!app.py\n!schema.sql\n!index.html\n!client.js\n",
                "CONTAINER.md": "For the SQLite demo only. Stage these files with the four COPY inputs in an empty directory. Rename dockerignore.txt to .dockerignore before building. Review and pin the base image. Local development only.\n"}
    if kind == "ci":
        workflow = {"name": "Local checks", "on": {"workflow_dispatch": {}}, "permissions": {"contents": "read"},
                    "jobs": {"test": {"runs-on": "ubuntu-latest", "timeout-minutes": 5, "steps": [
                        {"uses": "actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683",
                         "with": {"persist-credentials": False}},
                        {"run": "python3 -m compileall -q ."},
                        {"run": "python3 -m unittest discover -s tests"}]}}}
        return {"checks.yaml": json.dumps(workflow, indent=2)}
    if kind == "deploy":
        return {"netlify.toml": '[build]\n  publish = "dist"\n',
                "RELEASE.md": """# Static release review

Build and test locally. Stage only public assets in dist. Check for credentials, source maps and private files.
Inspect the destination and record its current release identifier. Obtain explicit publishing approval.
Verify the root and nested routes after release. Restore the recorded release if the smoke test fails.
No destination is configured and nothing has been published.
"""}
    raise BridgeError("prepare", "Choose docker, ci or deploy.")


def platform_command(root, operation, args, background):
    from core.vscode_process import manager, _executable
    from core import asde_state, asde_workspace

    if operation == "build_status":
        return manager().status(root, args.get("process_id"), name="platform build", logs=True)
    if operation == "build":
        command = build_command(root, args.get("target"))
        if background is None:
            raise BridgeError("queue", "Queue platform checks in Sierra Command Input.")
        spec = ([_executable(command[0]), *command[1:]], root, 90, None, "/", False)
        return manager().start(root, "platform build", spec, background, concurrency=3, optional=True)

    from core.asde_engine import _pending
    kind = args.get("kind")
    files = release_files(kind)
    with asde_state.hold(root):
        session = asde_state.load(root)
        if session["existing"] or session["stage"] != "completed" or session["pending"]:
            raise BridgeError("prepare", "Select a completed Sierra-created project.")
        if kind == "docker" and session.get("resolved_template") != "sqlite-app":
            raise BridgeError("prepare", "This local container recipe requires the SQLite starter.")
        if kind == "deploy" and session["technology"] not in ("static", "vite"):
            raise BridgeError("prepare", "Static hosting requires a web project.")
        changes = [{"path": "release/" + name, "text": text} for name, text in files.items()]
        for change in changes:
            if asde_workspace.read(root, change["path"]) is not None:
                raise BridgeError("prepare", "Review existing release drafts before creating new ones.")
        # A journaled draft can be replayed by resume if interrupted mid-write.
        session["stage"] = "reviewing"
        _pending(root, session, changes, "delivery")
        asde_state.transition(root, session, "completed", "Prepared local release drafts")
        return {"drafts": [c["path"] for c in changes], "published": False}


def check_release(root, kind):
    """Validate inactive drafts against the generated least-privilege presets."""
    from core.asde_workspace import read
    import tomllib

    expected = release_files(kind)
    changed = []
    for name, reference in expected.items():
        source = read(root, "release/" + name)
        if source is None:
            raise BridgeError("release", "Prepare the local release draft first.")
        if name.endswith(".yaml"):
            # The generated YAML subset is strict JSON. Never load arbitrary YAML tags.
            json.loads(source)
        if name.endswith(".toml"):
            tomllib.loads(source)
        if source != reference:
            changed.append(name)
    return {"matches_preset": not changed, "review_required": changed, "published": False,
            "scope": "Local syntax and preset comparison only. No pipeline or container ran."}
