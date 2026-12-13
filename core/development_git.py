"""Confirmation-gated local Git operations. No checkout of working tree files."""

import hashlib
import json
from pathlib import Path
import re
import tempfile

from core import asde_state, asde_workspace
from core.vscode_bridge import BridgeError, redact
from core.vscode_process import _sandboxed
from core.vscode_workspace import capture


def _invoke(root, *command, write=False):
    marker = root / ".git"
    with tempfile.TemporaryDirectory(prefix="sierra-local-git-") as folder:
        scratch = Path(folder).resolve()
        argv = ["/usr/bin/git", "--no-pager", "--literal-pathspecs", "-c", "core.fsmonitor=false",
                "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false", "-c", "gc.auto=0",
                "-c", "user.name=Sierra Local", "-c", "user.email=sierra@localhost.invalid", *command]
        invocation, env = _sandboxed(root, scratch, argv, git=True)
        if write:
            # Only Git metadata. Project source and the user's profile stay read-only.
            invocation[2] += f'\n(allow file-write* (subpath {json.dumps(str(marker), ensure_ascii=False)}))'
        data, code = capture(invocation, root, env=env)
        if code or len(data) >= 64000:
            raise BridgeError("git", "Git rejected the local operation or exceeded the output budget.")
        return data.decode("utf-8", "replace").strip()


def _snapshot(root, action, files):
    marker = root / ".git"
    if action == "init":
        if marker.exists() or marker.is_symlink():
            raise BridgeError("git", "This project already contains Git metadata.")
        return root.stat().st_ino
    if marker.is_symlink() or not marker.is_dir() or marker.resolve() != marker:
        raise BridgeError("git", "Use a local repository.")
    for name in ("commondir", "objects/info/alternates", "index.lock", "MERGE_HEAD", "rebase-merge",
                 "rebase-apply", "CHERRY_PICK_HEAD", "REVERT_HEAD"):
        if (marker / name).exists():
            raise BridgeError("git", "Finish pending Git work or choose a standalone repository.")
    for entry, maximum in (("HEAD", 1024), ("config", 8192), ("index", 4000000)):
        path = marker / entry
        if entry == "index" and not path.exists() and not path.is_symlink():
            continue
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > maximum:
            raise BridgeError("git", "Unsupported Git metadata.")
    config = marker / "config"
    if not re.fullmatch(
            r"\s*\[core\](?:\s+(?:repositoryformatversion|filemode|bare|logallrefupdates|ignorecase|"
            r"precomposeunicode)\s*=\s*(?:true|false|0))+\s*", config.read_text(), re.I):
        raise BridgeError("git", "Mutations require a simple local repository without custom Git configuration.")
    index = marker / "index"
    contents = {}
    for name in files:
        source = asde_workspace.read(root, name)
        if source is None:
            raise BridgeError("git", "Select existing, permitted source files.")
        contents[name] = asde_workspace.checksum(source)
    return (marker.stat().st_ino, config.read_bytes(), (marker / "HEAD").read_bytes(),
            hashlib.sha256(index.read_bytes()).digest() if index.exists() else None,
            _invoke(root, "for-each-ref", "--format=%(refname) %(objectname)"), contents)


def local_git(root, args):
    from core.confirm import request

    action = args.get("action")
    if action in ("history", "stash", "branches", "conflicts"):
        from core.vscode_process import git
        if not git(root, "git_status", {}).get("repository"):
            raise BridgeError("git", "No local repository.")
        command = {"history": ["log", "-25", "--format=%h %s"], "stash": ["stash", "list", "--format=%gd"],
                   "branches": ["branch", "--list"], "conflicts": ["diff", "--name-only", "--diff-filter=U"]}
        return {"output": redact(_invoke(root, *command[action]))}
    if action == "merge_plan":
        branch = args.get("name")
        if not isinstance(branch, str) or not re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,63}", branch):
            raise BridgeError("git", "Specify a simple local branch.")
        _snapshot(root, action, [])
        other = "refs/heads/" + branch
        base = _invoke(root, "merge-base", "HEAD", other)
        ours = set(_invoke(root, "diff", "--name-only", base, "HEAD").splitlines())
        theirs = set(_invoke(root, "diff", "--name-only", base, other).splitlines())
        return {"base": base, "incoming_files": len(theirs),
                "overlap_for_review": sorted(p for p in ours & theirs if asde_workspace.allowed(p))[:100]}
    files = args.get("files", [])
    name = args.get("name", "")
    if action in ("branch", "tag"):
        if not isinstance(name, str) or not re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,63}", name):
            raise BridgeError("git", "Use a short branch or tag name.")
    elif action in ("stage", "commit"):
        if not isinstance(files, list) or not 1 <= len(files) <= 12 or not all(
                asde_workspace.allowed(path) and len(path) <= 100 for path in files):
            raise BridgeError("git", "Select up to twelve source paths.")
        if action == "commit" and (not isinstance(name, str) or not re.fullmatch(
                r"[\w][\w .,()-]{0,100}", name) or redact(name) != name):
            raise BridgeError("git", "Provide a short commit subject as name.")
    elif action != "init":
        raise BridgeError("git", "Unsupported local Git action.")
    if action not in ("stage", "commit") and files != []:
        raise BridgeError("git", "Unexpected files.")
    if action in ("stage", "init"):
        name = ""
    before = _snapshot(root, action, files)

    def approved():
        with asde_state.hold(root, create=True):
            if _snapshot(root, action, files) != before:
                raise BridgeError("git", "Repository changed since review.")
            if action == "init":
                _invoke(root, "init", "--template=", "-b", "main", write=True)
            elif action == "stage":
                if _invoke(root, "diff", "--cached", "--name-only", "--", *files):
                    raise BridgeError("git", "Preserve existing staged edits. Select unstaged files.")
                _invoke(root, "add", "--", *files, write=True)
            elif action == "commit":
                staged = _invoke(root, "diff", "--cached", "--name-only", "-z").rstrip("\0").split("\0")
                if set(staged) != set(files) or _invoke(root, "diff", "--name-only", "--", *files):
                    raise BridgeError("git", "Stage exactly the reviewed files and resolve unstaged edits first.")
                _invoke(root, "commit", "--no-verify", "-m", name, write=True)
            elif action == "branch":
                _invoke(root, "switch", "-c", name, write=True)
            else:
                _invoke(root, "tag", name, write=True)
            return f"Local Git {action} finished in {root.name}."

    return {"message": request("asde-git", f"Git {action} in {root.name}",
                               f"Local only. {name} {', '.join(files)}", approved, intent=f"{root}:git")}
