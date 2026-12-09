"""Local programming environment, runtime toolchain, language detection,
dependency inspection, and programming-task mode routing for Sierra.

Read-only inspection only; never mutates system packages or invokes paid APIs.
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from core.financial_policy import child_execution_environment

try:
    import psutil  # type: ignore
except Exception:
    psutil = None  # pragma: no cover

_ROOT = Path(__file__).resolve().parent.parent
_CUSTOM_LANG_FILE = _ROOT / "data" / "custom_languages.json"

# ── Extensible Language Registry ──────────────────────────────────────────────

LANGUAGE_CATEGORIES: dict[str, list[str]] = {
    "core": ["c", "cpp", "java", "python", "csharp", "rust", "go", "zig"],
    "web": ["html", "css", "javascript", "typescript", "jsx", "tsx", "php", "webassembly"],
    "mobile_desktop": ["dart", "kotlin", "swift", "objective_c", "java", "csharp", "qml"],
    "scripting_automation": ["bash", "zsh", "shell", "powershell", "lua", "perl", "ruby", "applescript"],
    "database_query": ["sql", "postgresql", "mysql", "sqlite", "plsql", "tsql", "graphql", "cypher", "sparql"],
    "scientific_math": ["r", "julia", "matlab", "octave", "wolfram"],
    "functional": ["haskell", "scala", "elixir", "erlang", "clojure", "fsharp", "ocaml", "lisp"],
    "systems_hardware": ["assembly", "arm64_assembly", "x86_64_assembly", "cuda", "opencl", "metal", "verilog", "systemverilog", "vhdl"],
    "legacy": ["cobol", "fortran", "pascal", "basic"],
    "config_infra": ["json", "yaml", "toml", "xml", "ini", "markdown", "dockerfile", "hcl", "makefile", "cmake", "protobuf", "openapi"],
}

EXTENSION_LANG_MAP: dict[str, str] = {
    ".c": "c", ".h": "c",
    ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".c++": "cpp", ".hpp": "cpp", ".hxx": "cpp", ".hh": "cpp",
    ".java": "java",
    ".py": "python", ".pyw": "python", ".pyi": "python",
    ".cs": "csharp",
    ".rs": "rust",
    ".go": "go",
    ".zig": "zig",
    ".html": "html", ".htm": "html",
    ".css": "css", ".scss": "css", ".sass": "css", ".less": "css",
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript",
    ".jsx": "jsx",
    ".tsx": "tsx",
    ".php": "php",
    ".wat": "webassembly", ".wasm": "webassembly",
    ".dart": "dart",
    ".kt": "kotlin", ".kts": "kotlin",
    ".swift": "swift",
    ".m": "objective_c", ".mm": "objective_c",
    ".qml": "qml",
    ".sh": "bash", ".bash": "bash",
    ".zsh": "zsh",
    ".ps1": "powershell", ".psm1": "powershell",
    ".lua": "lua",
    ".pl": "perl", ".pm": "perl",
    ".rb": "ruby",
    ".scpt": "applescript", ".applescript": "applescript",
    ".sql": "sql",
    ".graphql": "graphql", ".gql": "graphql",
    ".cypher": "cypher", ".cql": "cypher",
    ".rq": "sparql", ".sparql": "sparql",
    ".r": "r", ".R": "r",
    ".jl": "julia",
    ".oct": "octave",
    ".wl": "wolfram", ".nb": "wolfram",
    ".hs": "haskell",
    ".scala": "scala", ".sc": "scala",
    ".ex": "elixir", ".exs": "elixir",
    ".erl": "erlang", ".hrl": "erlang",
    ".clj": "clojure", ".cljs": "clojure", ".cljc": "clojure",
    ".fs": "fsharp", ".fsx": "fsharp",
    ".ml": "ocaml", ".mli": "ocaml",
    ".lisp": "lisp", ".el": "lisp", ".scm": "lisp",
    ".s": "assembly", ".asm": "assembly",
    ".cu": "cuda", ".cuh": "cuda",
    ".cl": "opencl",
    ".metal": "metal",
    ".v": "verilog",
    ".sv": "systemverilog",
    ".vhd": "vhdl", ".vhdl": "vhdl",
    ".cob": "cobol", ".cbl": "cobol",
    ".f": "fortran", ".f90": "fortran", ".f95": "fortran",
    ".pas": "pascal",
    ".bas": "basic",
    ".json": "json", ".jsonl": "json",
    ".yaml": "yaml", ".yml": "yaml",
    ".toml": "toml",
    ".xml": "xml",
    ".ini": "ini", ".cfg": "ini", ".conf": "ini",
    ".md": "markdown", ".markdown": "markdown",
    ".tf": "hcl", ".tfvars": "hcl",
    ".mk": "makefile",
    ".cmake": "cmake",
    ".proto": "protobuf",
}

LANGUAGE_ALIASES: dict[str, str] = {
    "py": "python", "python3": "python", "python2": "python",
    "c++": "cpp", "cxx": "cpp", "g++": "cpp", "clang++": "cpp",
    "c#": "csharp", "dotnet": "csharp",
    "js": "javascript", "node": "javascript", "nodejs": "javascript", "ecmascript": "javascript",
    "ts": "typescript",
    "wasm": "webassembly", "wat": "webassembly",
    "objc": "objective_c", "objective-c": "objective_c",
    "sh": "bash", "shell": "bash", "shellscript": "bash",
    "ps1": "powershell", "pwsh": "powershell",
    "postgres": "postgresql", "psql": "postgresql", "pg": "postgresql",
    "sqlite3": "sqlite",
    "pl/sql": "plsql", "t-sql": "tsql",
    "mathematica": "wolfram",
    "f#": "fsharp",
    "asm": "assembly", "arm64": "arm64_assembly", "x86-64": "x86_64_assembly", "x86_64": "x86_64_assembly",
    "msl": "metal",
    "yml": "yaml",
    "md": "markdown",
    "docker": "dockerfile",
    "terraform": "hcl",
    "proto": "protobuf",
    "swagger": "openapi",
}

_FILENAME_EXACT_MAP: dict[str, str] = {
    "dockerfile": "dockerfile",
    "makefile": "makefile",
    "gnumakefile": "makefile",
    "cmakelists.txt": "cmake",
}

# Pre-seeded task routing modes aligned with Sierra's 18 programming intelligence modes.
PROGRAMMING_MODES: tuple[str, ...] = (
    "concept_explanation",
    "dsa_algorithm_design",
    "complexity_optimization",
    "debugging_root_cause",
    "feature_implementation",
    "code_review_refactoring",
    "testing_qa",
    "repository_analysis",
    "dependency_environment",
    "library_api_lookup",
    "architecture_system_design",
    "database_sql",
    "frontend_ui",
    "backend_api",
    "mobile_desktop",
    "devops_cicd",
    "security_audit",
    "learning_tutor",
)

_MODE_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("debugging_root_cause", ("traceback", "stack trace", "exception", "segfault", "bug", "crash", "fix error", "failing test", "why does this fail", "undefined reference", "sanitizer")),
    ("security_audit", ("vulnerability", "owasp", "sql injection", "xss", "csrf", "ssrf", "secret scan", "hardcoded password", "security audit", "cve", "insecure")),
    ("testing_qa", ("pytest", "unittest", "unit test", "integration test", "test suite", "coverage", "mock", "fixture", "regression test")),
    ("dsa_algorithm_design", ("dynamic programming", "dijkstra", "segment tree", "fenwick", "binary search", "backtracking", "trie", "kruskal", "topological", "recurrence", "master theorem", "dsa", "leetcode", "bellman", "knapsack")),
    ("complexity_optimization", ("big o", "big-o", "time complexity", "space complexity", "benchmark", "latency", "profile", "optimize", "o(n", "simd", "lock-free", "cache locality")),
    ("database_sql", ("sql", "sqlite", "postgres", "postgresql", "mysql", "schema", "foreign key", "migration", "b-tree", "acid", "isolation level", "query plan", "explain query", "normalization", "nosql", "redis", "mongodb")),
    ("repository_analysis", ("repo", "repository", "ast", "call graph", "dependency graph", "dead code", "impact analysis", "codebase", "symbol", "git diff", "git status")),
    ("dependency_environment", ("pip", "venv", "installed version", "dependency", "conflict", "compiler", "clang", "gcc", "toolchain", "runtime", "environment", "requirements.txt", "package.json")),
    ("library_api_lookup", ("signature", "docstring", "module", "framework", "library", "api lookup", "react", "fastapi", "numpy", "pandas", "pydantic", "pytorch", "quantlib", "deprecated")),
    ("architecture_system_design", ("system design", "distributed", "cap theorem", "raft", "consistent hashing", "circuit breaker", "idempotency", "rate limit", "microservice", "architecture", "scalability")),
    ("frontend_ui", ("html", "css", "flexbox", "grid", "tailwind", "react", "next.js", "vue", "svelte", "dom", "accessibility", "frontend")),
    ("backend_api", ("rest api", "graphql", "grpc", "endpoint", "auth", "jwt", "oauth", "fastapi", "express", "spring", "webhook", "backend")),
    ("mobile_desktop", ("swiftui", "uikit", "flutter", "dart", "kotlin", "jetpack compose", "android", "electron", "tauri", "pyqt", "appkit")),
    ("devops_cicd", ("docker", "kubernetes", "ci/cd", "github actions", "terraform", "hcl", "nginx", "deployment", "makefile", "cmake")),
    ("code_review_refactoring", ("code review", "refactor", "clean code", "solid", "design pattern", "anti-pattern", "code smell", "duplication")),
    ("learning_tutor", ("teach me", "quiz", "practice problem", "step by step", "beginner", "dry run", "hint", "interview prep")),
    ("feature_implementation", ("write", "implement", "build", "create function", "create script", "generate code")),
    ("concept_explanation", ("explain", "what is", "how does", "difference between", "overview")),
]

_ENV_CACHE: dict[str, Any] = {"timestamp": 0.0, "data": None}
_CUSTOM_LANGS_CACHE: dict[str, dict[str, Any]] | None = None


def _load_custom_languages() -> dict[str, dict[str, Any]]:
    global _CUSTOM_LANGS_CACHE
    if _CUSTOM_LANGS_CACHE is not None:
        return _CUSTOM_LANGS_CACHE
    if _CUSTOM_LANG_FILE.exists():
        try:
            raw = json.loads(_CUSTOM_LANG_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                _CUSTOM_LANGS_CACHE = raw
                return _CUSTOM_LANGS_CACHE
        except Exception:
            pass
    _CUSTOM_LANGS_CACHE = {}
    return _CUSTOM_LANGS_CACHE


def register_custom_language(
    name: str,
    *,
    category: str = "custom",
    extensions: list[str] | None = None,
    aliases: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Register an additional programming language dynamically without modifying code."""
    canonical = normalize_language(name) or name.strip().lower().replace(" ", "_")
    exts = [e if e.startswith(".") else f".{e}" for e in (extensions or [])]
    for ext in exts:
        EXTENSION_LANG_MAP[ext.lower()] = canonical
    for alias in (aliases or []):
        LANGUAGE_ALIASES[alias.strip().lower()] = canonical
    cat_list = LANGUAGE_CATEGORIES.setdefault(category, [])
    if canonical not in cat_list:
        cat_list.append(canonical)
    custom = _load_custom_languages()
    entry = {
        "language": canonical,
        "category": category,
        "extensions": exts,
        "aliases": aliases or [],
        "metadata": metadata or {},
    }
    custom[canonical] = entry
    if persist:
        _CUSTOM_LANG_FILE.parent.mkdir(parents=True, exist_ok=True)
        _CUSTOM_LANG_FILE.write_text(json.dumps(custom, indent=2), encoding="utf-8")
    return {"status": "ok", "registered": entry}


def normalize_language(lang: str | None) -> str:
    """Normalize language names and common aliases to canonical keys."""
    if not lang:
        return ""
    cleaned = lang.strip().lower()
    if cleaned in LANGUAGE_ALIASES:
        return LANGUAGE_ALIASES[cleaned]
    for cat_langs in LANGUAGE_CATEGORIES.values():
        if cleaned in cat_langs:
            return cleaned
    return cleaned


def detect_language(
    *,
    filename: str | None = None,
    code: str | None = None,
    hint: str | None = None,
) -> dict[str, Any]:
    """Detect programming language from hint, filename, or code heuristics."""
    _load_custom_languages()
    if hint:
        norm = normalize_language(hint)
        return {"language": norm, "confidence": 0.98, "source": "hint"}

    if filename:
        base = Path(filename).name.lower()
        if base in _FILENAME_EXACT_MAP:
            return {"language": _FILENAME_EXACT_MAP[base], "confidence": 0.99, "source": "filename"}
        ext = Path(filename).suffix.lower()
        if ext in EXTENSION_LANG_MAP:
            return {"language": EXTENSION_LANG_MAP[ext], "confidence": 0.97, "source": "extension"}
        # Preserve mixed-case .R vs .r
        ext_orig = Path(filename).suffix
        if ext_orig in EXTENSION_LANG_MAP:
            return {"language": EXTENSION_LANG_MAP[ext_orig], "confidence": 0.97, "source": "extension"}

    text = (code or "").strip()
    if not text:
        return {"language": "unknown", "confidence": 0.0, "source": "empty"}

    first_line = text.splitlines()[0].lower()
    if first_line.startswith("#!"):
        if "python" in first_line:
            return {"language": "python", "confidence": 0.96, "source": "shebang"}
        if "node" in first_line:
            return {"language": "javascript", "confidence": 0.95, "source": "shebang"}
        if "zsh" in first_line:
            return {"language": "zsh", "confidence": 0.96, "source": "shebang"}
        if "bash" in first_line or "/sh" in first_line:
            return {"language": "bash", "confidence": 0.95, "source": "shebang"}
        if "ruby" in first_line:
            return {"language": "ruby", "confidence": 0.95, "source": "shebang"}

    if re.search(r"^\s*#include\s*<", text, re.M):
        if any(tok in text for tok in ("std::", "iostream", "vector<", "namespace ", "template<")):
            return {"language": "cpp", "confidence": 0.9, "source": "heuristic"}
        return {"language": "c", "confidence": 0.85, "source": "heuristic"}
    if re.search(r"\b(def\s+\w+\s*\(|import\s+\w+|from\s+\w+\s+import)\b", text):
        return {"language": "python", "confidence": 0.88, "source": "heuristic"}
    if re.search(r"\b(fn\s+main\s*\(|let\s+mut\s+|println!\s*\()", text):
        return {"language": "rust", "confidence": 0.92, "source": "heuristic"}
    if re.search(r"\bpackage\s+main\b|\bfunc\s+\w+\s*\(", text):
        return {"language": "go", "confidence": 0.88, "source": "heuristic"}
    if re.search(r"\bpublic\s+class\s+\w+|\bSystem\.out\.println\b", text):
        return {"language": "java", "confidence": 0.9, "source": "heuristic"}
    if re.search(r"\bSELECT\b.+\bFROM\b|\bCREATE\s+TABLE\b", text, re.I | re.S):
        return {"language": "sql", "confidence": 0.9, "source": "heuristic"}
    if re.search(r"\b(interface\s+\w+|type\s+\w+\s*=|:\s*(string|number|boolean)\b)", text):
        return {"language": "typescript", "confidence": 0.82, "source": "heuristic"}
    if re.search(r"\b(console\.log|module\.exports|export\s+(default\s+)?function|const\s+\w+\s*=\s*\()", text):
        return {"language": "javascript", "confidence": 0.84, "source": "heuristic"}
    if re.search(r"\bimport\s+SwiftUI\b|\bstruct\s+\w+\s*:\s*View\b|\bguard\s+let\b", text):
        return {"language": "swift", "confidence": 0.88, "source": "heuristic"}
    if text.startswith("<?php"):
        return {"language": "php", "confidence": 0.98, "source": "heuristic"}
    return {"language": "unknown", "confidence": 0.2, "source": "fallback"}


def classify_prog_task(query: str) -> dict[str, Any]:
    """Classify a user query into Sierra's 18 programming intelligence modes."""
    q = (query or "").strip().lower()
    if not q:
        return {"primary_mode": "concept_explanation", "secondary_modes": [], "confidence": 0.3}
    scores: list[tuple[int, str]] = []
    for mode, keywords in _MODE_PATTERNS:
        hits = sum(1 for kw in keywords if kw in q)
        if hits:
            scores.append((hits, mode))
    scores.sort(key=lambda item: item[0], reverse=True)
    if not scores:
        return {"primary_mode": "feature_implementation" if "code" in q else "concept_explanation", "secondary_modes": [], "confidence": 0.4}
    primary = scores[0][1]
    secondary = [m for _, m in scores[1:4]]
    confidence = min(0.98, 0.55 + 0.12 * scores[0][0])
    return {"primary_mode": primary, "secondary_modes": secondary, "confidence": round(confidence, 2)}


def _probe_binary(
    cmd: str,
    version_args: tuple[str, ...] = ("--version",),
    *,
    timeout: float = 3.0,
) -> dict[str, Any]:
    """Probe whether a CLI binary exists AND genuinely works (catching macOS java stubs)."""
    path = shutil.which(cmd)
    if not path:
        return {"name": cmd, "available": False, "path": None, "version": None, "status": "not_installed"}
    try:
        proc = subprocess.run(
            [path, *version_args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=child_execution_environment(),
        )
        combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        if "unable to locate a java runtime" in combined.lower():
            return {
                "name": cmd,
                "available": False,
                "path": path,
                "version": None,
                "status": "stub_missing_runtime",
                "detail": combined.splitlines()[0] if combined else "Missing Java Runtime",
            }
        first_line = combined.splitlines()[0].strip() if combined else ""
        if proc.returncode == 0 or first_line:
            return {
                "name": cmd,
                "available": proc.returncode == 0,
                "path": path,
                "version": first_line[:160],
                "status": "available" if proc.returncode == 0 else "error",
            }
        return {"name": cmd, "available": False, "path": path, "version": None, "status": "error"}
    except subprocess.TimeoutExpired:
        return {"name": cmd, "available": False, "path": path, "version": None, "status": "timeout"}
    except Exception as exc:
        return {"name": cmd, "available": False, "path": path, "version": None, "status": f"error: {exc}"}


def inspect_environment(*, force_refresh: bool = False, include_packages: bool = False) -> dict[str, Any]:
    """Inspect host OS, hardware, compilers, interpreters, and installed runtimes."""
    now = time.time()
    if not force_refresh and _ENV_CACHE["data"] is not None and (now - _ENV_CACHE["timestamp"]) < 60.0:
        cached = dict(_ENV_CACHE["data"])
        if include_packages and "python_packages" not in cached:
            cached["python_packages"] = inspect_installed_packages()
        return cached

    tool_specs: list[tuple[str, tuple[str, ...]]] = [
        ("python", ("--version",)),
        ("clang", ("--version",)),
        ("gcc", ("--version",)),
        ("g++", ("--version",)),
        ("node", ("--version",)),
        ("npm", ("--version",)),
        ("npx", ("--version",)),
        ("swift", ("--version",)),
        ("swiftc", ("--version",)),
        ("ruby", ("--version",)),
        ("sqlite3", ("--version",)),
        ("git", ("--version",)),
        ("brew", ("--version",)),
        ("make", ("--version",)),
        ("lldb", ("--version",)),
        ("zsh", ("--version",)),
        ("bash", ("--version",)),
        ("javac", ("-version",)),
        ("java", ("-version",)),
        ("go", ("version",)),
        ("rustc", ("--version",)),
        ("cargo", ("--version",)),
        ("php", ("--version",)),
        ("tsc", ("--version",)),
        ("dart", ("--version",)),
        ("flutter", ("--version",)),
        ("cmake", ("--version",)),
        ("docker", ("--version",)),
    ]

    toolchains: dict[str, dict[str, Any]] = {}
    toolchains["python_active"] = {
        "name": "python_active",
        "available": True,
        "path": sys.executable,
        "version": platform.python_version(),
        "status": "available",
    }
    for cmd, args in tool_specs:
        if cmd == "python":
            continue
        toolchains[cmd] = _probe_binary(cmd, args)

    disk = shutil.disk_usage(str(_ROOT))
    mem_gb = round(psutil.virtual_memory().total / (1024 ** 3), 2) if psutil else None

    available_tools = [k for k, v in toolchains.items() if v.get("available")]
    unavailable_tools = [k for k, v in toolchains.items() if not v.get("available")]

    result: dict[str, Any] = {
        "status": "ok",
        "os": {
            "system": platform.system(),
            "release": platform.release(),
            "mac_ver": platform.mac_ver()[0] if platform.system() == "Darwin" else None,
            "machine": platform.machine(),
            "cpu_cores": os.cpu_count(),
            "ram_gb": mem_gb,
            "disk_free_gb": round(disk.free / (1024 ** 3), 2),
        },
        "python_env": {
            "executable": sys.executable,
            "version": platform.python_version(),
            "in_venv": sys.prefix != sys.base_prefix,
            "prefix": sys.prefix,
        },
        "toolchains": toolchains,
        "available_toolchains": available_tools,
        "unavailable_toolchains": unavailable_tools,
        "verified_at": int(now),
    }
    _ENV_CACHE["timestamp"] = now
    _ENV_CACHE["data"] = result
    if include_packages:
        result = dict(result)
        result["python_packages"] = inspect_installed_packages()
    return result


def inspect_installed_packages(
    package_names: list[str] | None = None,
    *,
    project_dir: str | None = None,
) -> dict[str, Any]:
    """Inspect live installed Python packages, requirement conflicts, and Node package.json."""
    installed: dict[str, dict[str, Any]] = {}
    for dist in importlib.metadata.distributions():
        name = (dist.metadata.get("Name") or dist.name or "").strip()
        if not name:
            continue
        key = name.lower().replace("_", "-")
        installed[key] = {
            "name": name,
            "version": dist.version,
            "requires": list(dist.requires or []),
        }

    # Check requested packages or key packages
    selected: dict[str, dict[str, Any]] = {}
    missing_requested: list[str] = []
    if package_names:
        for req in package_names:
            norm = req.strip().lower().replace("_", "-")
            if norm in installed:
                selected[req] = {"installed": True, "version": installed[norm]["version"], "name": installed[norm]["name"]}
            else:
                missing_requested.append(req)
                selected[req] = {"installed": False, "version": None, "name": req}

    # Dependency conflict scan using packaging.requirements if available
    conflicts: list[dict[str, str]] = []
    try:
        from packaging.requirements import Requirement
        from packaging.version import Version

        for key, info in installed.items():
            for raw_req in info["requires"]:
                try:
                    req = Requirement(raw_req)
                    if req.marker and not req.marker.evaluate():
                        continue
                    dep_key = req.name.lower().replace("_", "-")
                    dep_info = installed.get(dep_key)
                    if dep_info is None:
                        continue
                    if req.specifier and not req.specifier.contains(Version(dep_info["version"]), prereleases=True):
                        conflicts.append({
                            "package": info["name"],
                            "package_version": info["version"],
                            "requires": f"{req.name}{req.specifier}",
                            "installed_dep_version": dep_info["version"],
                        })
                except Exception:
                    continue
    except Exception:
        pass

    node_info: dict[str, Any] | None = None
    manifest_findings: list[dict[str, str]] = []
    if project_dir:
        pdir = Path(project_dir)
        pkg_json = pdir / "package.json"
        if pkg_json.exists():
            try:
                parsed = json.loads(pkg_json.read_text(encoding="utf-8"))
                node_info = {
                    "name": parsed.get("name"),
                    "version": parsed.get("version"),
                    "dependencies": parsed.get("dependencies", {}),
                    "devDependencies": parsed.get("devDependencies", {}),
                }
            except Exception as exc:
                node_info = {"error": str(exc)}

        req_txt = pdir / "requirements.txt"
        if req_txt.exists():
            for line in req_txt.read_text(encoding="utf-8", errors="replace").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                pkg_token = re.split(r"[=<>!~;\[]", stripped, maxsplit=1)[0].strip().lower().replace("_", "-")
                if pkg_token and pkg_token not in installed:
                    manifest_findings.append({"file": "requirements.txt", "package": stripped, "issue": "not_installed_in_venv"})

    return {
        "status": "ok",
        "total_python_packages": len(installed),
        "requested": selected if package_names else None,
        "missing_requested": missing_requested,
        "dependency_conflicts": conflicts[:25],
        "conflict_count": len(conflicts),
        "manifest_findings": manifest_findings,
        "node_package_json": node_info,
    }


def check_runtime_for_language(language: str) -> dict[str, Any]:
    """Return whether a runnable/compilable toolchain exists locally for `language`."""
    lang = normalize_language(language)
    env = inspect_environment()
    tc = env["toolchains"]
    mapping: dict[str, tuple[str, ...]] = {
        "python": ("python_active",),
        "c": ("clang", "gcc"),
        "cpp": ("clang", "g++", "gcc"),
        "javascript": ("node",),
        "swift": ("swift", "swiftc"),
        "ruby": ("ruby",),
        "bash": ("bash",),
        "zsh": ("zsh",),
        "sql": ("sqlite3",),
        "sqlite": ("sqlite3",),
        "java": ("javac", "java"),
        "typescript": ("tsc",),
        "go": ("go",),
        "rust": ("rustc", "cargo"),
        "php": ("php",),
        "dart": ("dart",),
    }
    candidates = mapping.get(lang, ())
    for cand in candidates:
        info = tc.get(cand, {})
        if info.get("available"):
            return {"language": lang, "executable": True, "toolchain": info}
    return {
        "language": lang,
        "executable": False,
        "status": "environment_unavailable",
        "checked_toolchains": [tc.get(c, {"name": c, "status": "not_installed"}) for c in candidates],
        "note": f"No working local compiler/runtime found for {lang}. Static inspection/generation only.",
    }
