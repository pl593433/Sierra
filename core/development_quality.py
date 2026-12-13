"""On-demand, bounded static review of permitted project source files."""

import json
from pathlib import Path

from core.asde_workspace import allowed, read
from core.vscode_bridge import BridgeError

_TEST_PROFILE = """import cProfile
import pstats
import resource
import unittest

profiler = cProfile.Profile()
suite = unittest.defaultTestLoader.discover('tests')
result = profiler.runcall(unittest.TextTestRunner().run, suite)
usage = resource.getrusage(resource.RUSAGE_SELF)
print("Process peak RSS (macOS bytes)", usage.ru_maxrss, "user CPU seconds", usage.ru_utime)
pstats.Stats(profiler).strip_dirs().sort_stats('cumulative').print_stats(25)
raise SystemExit(0 if result.wasSuccessful() and result.testsRun else 1)
"""


def profile(root, background):
    from core.vscode_bridge import project_path
    from core.vscode_process import _executable, manager

    if background is None or not project_path(root, "tests", missing=True).is_dir():
        raise BridgeError("profile", "Profiling needs Sierra Command Input and a project tests directory.")
    spec = ([_executable("python"), "-c", _TEST_PROFILE], root, 45, None, "/", False)
    return manager().start(root, "Python test profile", spec, background, concurrency=3, optional=True)


def configuration_review(name, source):
    import re
    rules = [
        ("cors", r"""(?i)(access-control-allow-origin|allow_origins|cors_allowed_origins).{0,30}['"]\*['"]""",
         "Review wildcard origins against the intended clients."),
        ("session", r"(?i)(session_cookie_secure|session_cookie_httponly)\s*=\s*false",
         "Enable secure session cookie attributes before release."),
        ("request_integrity", r"@csrf_exempt\b|csrf\.disable\(",
         "Review request forgery protection on state-changing endpoints."),
        ("container", r'''(?i)privileged["']?\s*:\s*true|/var/run/docker\.sock''',
         "Remove privileged execution and container runtime socket access."),
        ("pipeline", r"uses:\s*[^@\s]+@(main|master|latest)\b",
         "Pin third-party workflow steps to a reviewed revision."),
    ]
    for index, line in enumerate(source.splitlines(), 1):
        for category, pattern, message in rules:
            if re.search(pattern, line):
                yield {"path": name, "line": index, "category": category,
                       "severity": "high" if category == "container" else "medium", "message": message}


def audit(root, background):
    if background is None:
        raise BridgeError("queue", "Use Sierra Command Input to queue a project audit.")

    def work():
        from core.background_tasks import checkpoint
        from core.prog_env import detect_language
        from core.prog_execution import security_and_static_audit
        from core.vscode_workspace import tree

        inventory = tree(root)
        files = [name for name in inventory["files"] if allowed(name) and Path(name).suffix in
                 {".py", ".js", ".mjs", ".cjs", ".ts", ".jsx", ".tsx", ".c", ".cpp", ".html", ".yaml", ".yml"}]
        findings = []
        checked = 0
        skipped = []
        for name in files[:80]:
            checkpoint("Reviewing project source")
            try:
                source = read(root, name)
            except (OSError, ValueError) as exc:
                if "credential material" in str(exc):
                    findings.append({"path": name, "severity": "critical", "category": "credential_material",
                                     "message": "Potential credential material detected.", "line": None})
                skipped.append(name)
                continue
            if source is None:
                skipped.append(name)
                continue
            language = detect_language(filename=name)["language"]
            result = security_and_static_audit(source, language=language)
            checked += 1
            findings.extend(configuration_review(name, source))
            findings.extend({"path": name, **finding} for finding in result["findings"][:8])
        severity = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        findings.sort(key=lambda item: severity.get(item["severity"], 4))
        return json.dumps({"project": root.name, "scanned": checked, "findings": findings[:50],
                           "omitted_findings": max(len(findings) - 50, 0), "skipped_paths": skipped,
                           "inventory_truncated": inventory["truncated"] or len(files) > 80})

    task = background.submit("asde", f"Audit {root.name}", work, lane="asde-audit",
                             intent=f"{root}:audit", priority=-1, timeout=35)
    return {"project": root.name, "task": task}


def _analyze_source(name, source):
    import ast
    from core.asde_workspace import checksum
    from core.prog_rag import python_source_map

    facts = python_source_map(source, name)
    if facts["status"] != "ok":
        return {"status": facts["status"], "line": facts["line"]}
    summaries = []
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            calls = sorted({getattr(n.func, "id", getattr(n.func, "attr", "")) for n in ast.walk(node)
                            if isinstance(n, ast.Call)} - {""})
            summaries.append({"name": node.name, "calls": calls[:30], "line": node.lineno,
                              "typed_return": bool(node.returns),
                              "body": checksum(ast.dump(ast.Module(body=node.body, type_ignores=[])))
                              if len(node.body) > 1 else None})
    return {"imports": facts["imports"][:40], "symbols": summaries[:50],
            "classes": [c["name"] for c in facts["classes"][:40]],
            "unused_candidates": facts["potentially_unused_internal_symbols"][:30]}


def code_map(root):
    from core import asde_state
    from core.asde_workspace import checksum
    from core.background_tasks import checkpoint
    from core.vscode_workspace import tree

    inventory = tree(root)
    names = [p for p in inventory["files"] if p.endswith(".py") and allowed(p) and not p.startswith("vendor/")]
    result, skipped, bodies = {}, [], {}
    with asde_state.hold(root, create=True):
        path = root / asde_state.STATE_DIR / "symbols.json"
        try:
            previous = asde_state._read(path)
        except (OSError, ValueError):
            previous = {}
        entries = {}
        reused = 0
        for name in names[:60]:
            checkpoint("Mapping project symbols")
            try:
                source = read(root, name)
                if source is None:
                    continue
                digest = checksum(source)
                old = previous.get(name) if isinstance(previous, dict) else None
                if isinstance(old, dict) and old.get("hash") == digest and isinstance(old.get("facts"), dict):
                    facts = old["facts"]
                    reused += 1
                else:
                    facts = _analyze_source(name, source)
            except (OSError, ValueError, RecursionError):
                skipped.append(name)
                continue
            entries[name] = {"hash": digest, "facts": facts}
            result[name] = facts
            for symbol in facts.get("symbols", []):
                if symbol["body"]:
                    bodies.setdefault(symbol["body"], []).append(f"{name}:{symbol['line']}")
        if len(json.dumps(entries)) < 500000:
            asde_state._atomic(path, entries)
    modules = {name[:-3].replace("/", "."): name for name in result}
    edges = [(name, modules[m]) for name, facts in result.items() for m in facts.get("imports", []) if m in modules]
    return {"files": result, "imports": edges, "reused": reused, "skipped": skipped,
            "duplicates": [paths for paths in bodies.values() if len(paths) > 1],
            "truncated": inventory["truncated"] or len(names) > 60}


def api_review(root, current, previous=None):
    """Compare local OpenAPI 3 JSON operations without resolving external references."""
    def operations(name):
        if not isinstance(name, str) or not name.endswith(".json"):
            raise BridgeError("api", "Choose a project-relative OpenAPI JSON file.")
        spec = json.loads(read(root, name) or "null")
        if (not isinstance(spec, dict) or not str(spec.get("openapi", "")).startswith("3.")
                or not isinstance(spec.get("paths"), dict)):
            raise BridgeError("api", "Expected an OpenAPI 3 document with paths.")
        rows = {}
        for path, methods in spec["paths"].items():
            if not path.startswith("/") or not isinstance(methods, dict):
                raise BridgeError("api", "Malformed OpenAPI path.")
            for method, value in methods.items():
                if method not in ("get", "put", "post", "patch", "delete", "head", "options", "trace"):
                    continue
                if not isinstance(value, dict) or not isinstance(value.get("responses"), dict) or not value["responses"]:
                    raise BridgeError("api", "Each operation must define responses.")
                rows[f"{method.upper()} {path}"] = value["responses"]
        if not rows:
            raise BridgeError("api", "No inline operations found.")
        return rows

    new = operations(current)
    old = operations(previous) if previous else {}
    removed = sorted(old.keys() - new.keys())
    changes = []
    for key in sorted(old.keys() & new.keys()):
        for code, schema in old[key].items():
            if new[key].get(code) != schema:
                changes.append({"operation": key, "response": code, "removed": code not in new[key]})
    return {"operations": {key: sorted(values) for key, values in new.items()}, "removed": removed,
            "changed_responses": changes, "scope": "Inline operations and responses only. References are not expanded."}


def binary_metadata(root, name):
    """Describe the file header only. No external parser, loading or execution."""
    from core.vscode_bridge import project_path
    import os
    import stat

    if not isinstance(name, str) or any(p.startswith(".") for p in name.split("/")):
        raise BridgeError("binary", "Choose an explicit visible project artifact.")
    path = project_path(root, name)
    if not path.is_file():
        raise BridgeError("binary", "Select a regular file.")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if info.st_nlink != 1 or not stat.S_ISREG(info.st_mode):
            raise BridgeError("binary", "Only unlinked regular files are supported.")
        header = stream.read(64)
    known = {b"\x7fELF": "ELF", b"\xcf\xfa\xed\xfe": "Mach-O 64 little endian",
             b"\xce\xfa\xed\xfe": "Mach-O 32 little endian", b"\x00asm": "WebAssembly",
             b"PK\x03\x04": "ZIP family", b"\xca\xfe\xba\xbe": "Java class or universal Mach-O"}
    return {"path": name, "bytes": info.st_size, "header_hint": known.get(header[:4], "unknown"),
            "executed": False}
