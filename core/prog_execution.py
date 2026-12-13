"""Isolated code/compiler execution, static & security audit, structured error
diagnosis, automated test execution, and SQLite lab validation for Sierra.

Enforces child_execution_environment(), strict timeouts, destructive pattern
blocks, temporary workspaces, and honest unavailable-runtime reporting.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from core.financial_policy import child_execution_environment, denial, executable_financial_reason
from core.prog_env import check_runtime_for_language, detect_language, normalize_language

# Destructive host command patterns rejected from execution
_DANGEROUS_CODE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f?\s+(/|~|\$HOME|\.\.)", re.I), "destructive recursive delete"),
    (re.compile(r":\(\)\s*\{\s*:\|\s*:&\s*\};\s*:"), "fork bomb"),
    (re.compile(r"\bmkfs\.|\bdd\s+if=/dev/", re.I), "raw disk write"),
    (re.compile(r"\bshutdown\b|\breboot\b|\bhalt\b", re.I), "system power state modification"),
    (re.compile(r"curl\s+[^|]*\|\s*(ba)?sh", re.I), "remote pipe-to-shell execution"),
)

_DESTRUCTIVE_SQL_ON_EXISTING = re.compile(
    r"\b(DROP\s+TABLE|DROP\s+DATABASE|TRUNCATE\s+TABLE|DELETE\s+FROM|ALTER\s+TABLE|UPDATE\s+\w+\s+SET|ATTACH\s+DATABASE)\b",
    re.I,
)


def _check_safety_block(code: str) -> str | None:
    for pat, label in _DANGEROUS_CODE_PATTERNS:
        if pat.search(code or ""):
            return f"Blocked unsafe operation ({label})."
    return None


def _minimal_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = child_execution_environment()
    if extra:
        env.update(child_execution_environment(extra))
    return env


def security_and_static_audit(code: str, *, language: str | None = None) -> dict[str, Any]:
    """Run deterministic security, deprecation, memory-safety, and anti-pattern checks."""
    text = code or ""
    lang = normalize_language(language) if language else detect_language(code=text)["language"]
    findings: list[dict[str, Any]] = []

    def add(severity: str, category: str, message: str, line: int | None = None) -> None:
        findings.append({"severity": severity, "category": category, "line": line, "message": message})

    # Universal hardcoded secret detection
    for idx, ln in enumerate(text.splitlines(), 1):
        if re.search(r"(?i)(api[_-]?key|secret|password|passwd|private[_-]?key|aws_access_key_id)\s*[:=]\s*['\"][A-Za-z0-9_/\-+]{8,}['\"]", ln):
            add("critical", "hardcoded_secret", "Potential hardcoded secret/credential literal detected.", idx)

    if lang == "python":
        try:
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    fn_name = ""
                    if isinstance(node.func, ast.Name):
                        fn_name = node.func.id
                    elif isinstance(node.func, ast.Attribute):
                        fn_name = node.func.attr
                    if fn_name in {"eval", "exec"}:
                        add("high", "code_injection", f"Avoid dynamic `{fn_name}()` on untrusted input.", getattr(node, "lineno", None))
                    elif fn_name == "loads" and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id == "pickle":
                        add("high", "insecure_deserialization", "`pickle.loads()` executes arbitrary code on untrusted payloads; use JSON.", getattr(node, "lineno", None))
                    elif isinstance(node.func, ast.Attribute) and node.func.attr in {"system", "popen"}:
                        add("medium", "command_execution", "Prefer `subprocess.run([...], shell=False)` over `os.system/popen`.", getattr(node, "lineno", None))
                    elif isinstance(node.func, ast.Attribute) and node.func.attr in {"run", "Popen", "call"}:
                        for kw in node.keywords:
                            if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                                add("high", "command_injection", "`subprocess(..., shell=True)` risks shell injection; pass arg list.", getattr(node, "lineno", None))
                    elif isinstance(node.func, ast.Attribute) and node.func.attr == "execute":
                        if node.args and isinstance(node.args[0], ast.JoinedStr):
                            add("high", "sql_injection", "SQL `execute()` uses f-string interpolation; use parameterized placeholders `?`.", getattr(node, "lineno", None))
                elif isinstance(node, ast.FunctionDef):
                    for default in node.args.defaults:
                        if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                            add("medium", "anti_pattern", f"Mutable default argument in `{node.name}()`; default to `None`.", node.lineno)
                elif isinstance(node, ast.ExceptHandler) and node.type is None:
                    add("low", "error_handling", "Bare `except:` swallows KeyboardInterrupt/SystemExit; catch explicit exception classes.", node.lineno)
                elif isinstance(node, ast.Import) and any(a.name in {"imp", "pkg_resources"} for a in node.names):
                    add("low", "deprecated_api", "Deprecated stdlib/packaging import (`imp` or `pkg_resources`); prefer `importlib`.", node.lineno)
        except SyntaxError as exc:
            add("critical", "syntax_error", f"Python SyntaxError: {exc.msg}", exc.lineno)

        if ".dict(" in text or ".parse_obj(" in text:
            add("low", "deprecation_hint", "Pydantic v1 `.dict()/.parse_obj()` detected; Pydantic v2 uses `.model_dump()/.model_validate()`.", None)

    elif lang in {"c", "cpp"}:
        for idx, ln in enumerate(text.splitlines(), 1):
            if re.search(r"\b(gets|strcpy|strcat|sprintf|vsprintf)\s*\(", ln):
                add("high", "buffer_overflow_risk", "Unbounded C string function detected; use `fgets`/`snprintf`/`strlcpy` or `std::string`.", idx)
            if "auto_ptr" in ln:
                add("medium", "deprecated_api", "`std::auto_ptr` is deprecated/removed in C++17; use `std::unique_ptr`.", idx)
            if re.search(r"\bprintf\s*\(\s*[A-Za-z_]\w*\s*\)", ln):
                add("high", "format_string", "Non-literal format string in `printf(var)` risks format-string exploit; use `printf(\"%s\", var)`.", idx)

    elif lang in {"javascript", "typescript", "jsx", "tsx"}:
        for idx, ln in enumerate(text.splitlines(), 1):
            if ".innerHTML" in ln or "dangerouslySetInnerHTML" in ln:
                add("high", "xss", "DOM HTML sink (`innerHTML`/`dangerouslySetInnerHTML`) risks XSS; use `textContent` or sanitize.", idx)
            if re.search(r"\beval\s*\(|new\s+Function\s*\(", ln):
                add("high", "code_injection", "Avoid `eval()` / `new Function()`.", idx)
            if re.search(r"\bvar\s+\w+", ln):
                add("low", "modern_js", "Prefer `const`/`let` over function-scoped `var`.", idx)
            if "key={index}" in ln or "key={i}" in ln:
                add("low", "react_anti_pattern", "Using array index as React `key` breaks reconciliation on reorder/delete.", idx)

    elif lang == "sql":
        if re.search(r"SELECT\s+\*", text, re.I):
            add("low", "sql_best_practice", "Avoid `SELECT *` in production queries; select explicit columns.", None)

    return {
        "status": "ok",
        "language": lang,
        "issue_count": len(findings),
        "critical_or_high": sum(1 for f in findings if f["severity"] in {"critical", "high"}),
        "findings": findings,
    }


def diagnose_error(error_text: str, *, code: str = "", language: str | None = None) -> dict[str, Any]:
    """Structured error & traceback parser extracting root cause and targeted fix strategy."""
    err = (error_text or "").strip()
    lang = normalize_language(language) if language else ("python" if "Traceback" in err else detect_language(code=code)["language"])

    parsed_file = None
    parsed_line = None
    error_type = "unknown_error"
    root_cause = "Inspect stderr/diagnostics carefully."
    fix_guidance: list[str] = []

    py_trace = re.findall(r'File "([^"]+)", line (\d+)', err)
    if py_trace:
        parsed_file, line_str = py_trace[-1]
        parsed_line = int(line_str)
    clang_diag = re.search(r"([^\s:]+):(\d+):(\d+):\s*(fatal error|error|warning):\s*(.+)", err)
    if clang_diag:
        parsed_file = clang_diag.group(1)
        parsed_line = int(clang_diag.group(2))
        error_type = clang_diag.group(4)
        root_cause = clang_diag.group(5)

    low = err.lower()
    if "addresssanitizer" in low or "heap-buffer-overflow" in low or "use-after-free" in low or "stack-buffer-overflow" in low:
        error_type = "memory_safety_sanitizer_error"
        root_cause = "AddressSanitizer / UBSan trapped invalid memory access or undefined behavior."
        fix_guidance = ["Check buffer bounds, null-termination, pointer lifetimes, and allocation sizes."]
    elif "modulenotfounderror" in low or "importerror" in low:
        error_type = "import_error"
        root_cause = "Missing module or wrong Python virtualenv / import path."
        fix_guidance = ["Verify `.venv` package installation and `sys.path` / package relative imports."]
    elif "syntaxerror" in low or "indentationerror" in low:
        error_type = "syntax_error"
        root_cause = "Malformed syntax, unmatched bracket/quote, or invalid indentation."
        fix_guidance = ["Check the exact reported line and preceding line for unclosed delimiters."]
    elif "keyerror" in low or "indexerror" in low or "attributeerror" in low or "typeerror" in low:
        error_type = err.splitlines()[-1].split(":")[0] if err else "runtime_type_error"
        root_cause = err.splitlines()[-1] if err else "Runtime type/attribute/index mismatch."
        fix_guidance = ["Validate object types, dict keys (`.get()`), and sequence bounds before indexing."]
    elif "operationalerror" in low or "sqlite3" in low:
        error_type = "sql_error"
        root_cause = err.splitlines()[-1]
        fix_guidance = ["Verify table/column names, SQL syntax, and read/write permissions."]

    static_hints = security_and_static_audit(code, language=lang)["findings"] if code else []
    return {
        "status": "ok",
        "language": lang,
        "error_type": error_type,
        "file": parsed_file,
        "line": parsed_line,
        "root_cause": root_cause,
        "fix_guidance": fix_guidance or ["Reproduce with minimal failing test case, isolate state mutation, and verify fix with pytest/compiler."],
        "static_findings": static_hints[:5],
    }


def execute_code_isolated(
    code: str,
    *,
    language: str = "python",
    args: list[str] | None = None,
    stdin_text: str = "",
    timeout: int = 10,
    enable_sanitizers: bool = True,
) -> dict[str, Any]:
    """Compile/execute code inside an isolated temporary workspace with sanitized env."""
    safety_err = executable_financial_reason(code, args=args, stdin=stdin_text) or _check_safety_block(code)
    if safety_err:
        return {"status": "blocked", "execution_state": "blocked", "message": safety_err}

    lang = normalize_language(language) or detect_language(code=code)["language"]
    rt = check_runtime_for_language(lang)
    static_audit = security_and_static_audit(code, language=lang)

    if not rt.get("executable"):
        return {
            "status": "environment_unavailable",
            "execution_state": "not_executed",
            "language": lang,
            "runtime_check": rt,
            "static_audit": static_audit,
            "message": f"Code was statically inspected only; local runtime/compiler for {lang} is unavailable.",
        }

    ext_map = {
        "python": ".py", "c": ".c", "cpp": ".cpp", "javascript": ".mjs",
        "swift": ".swift", "ruby": ".rb", "bash": ".sh", "zsh": ".zsh", "sql": ".sql", "sqlite": ".sql",
    }
    if lang in {"sql", "sqlite"}:
        return sql_lab_validate(code)

    ext = ext_map.get(lang)
    if not ext:
        return {
            "status": "environment_unavailable",
            "execution_state": "not_executed",
            "language": lang,
            "static_audit": static_audit,
            "message": f"Isolated runner does not execute '{lang}' directly.",
        }

    t_limit = max(1, min(int(timeout), 30))
    env = _minimal_env()

    with tempfile.TemporaryDirectory(prefix="sierra_prog_") as tmpdir:
        tmp = Path(tmpdir)
        src = tmp / f"main{ext}"
        src.write_text(code, encoding="utf-8")

        compiled = False
        compile_stderr = ""
        cmd: list[str] = []

        if lang in {"c", "cpp"}:
            compiler = "clang" if lang == "c" else "clang++"
            if not shutil.which(compiler):
                compiler = "gcc" if lang == "c" else "g++"
            out_bin = tmp / "a.out"
            std_flag = "-std=c17" if lang == "c" else "-std=c++20"
            compile_cmd = [compiler, std_flag, "-Wall", "-Wextra", "-O1", str(src), "-o", str(out_bin)]
            if enable_sanitizers:
                san_cmd = [compiler, std_flag, "-Wall", "-Wextra", "-O1", "-g", "-fsanitize=address,undefined", str(src), "-o", str(out_bin)]
                c_proc = subprocess.run(san_cmd, cwd=tmpdir, capture_output=True, text=True, timeout=t_limit, env=env)
                if c_proc.returncode != 0 and ("fsanitize" in c_proc.stderr.lower() or "sanitizer" in c_proc.stderr.lower()):
                    c_proc = subprocess.run(compile_cmd, cwd=tmpdir, capture_output=True, text=True, timeout=t_limit, env=env)
            else:
                c_proc = subprocess.run(compile_cmd, cwd=tmpdir, capture_output=True, text=True, timeout=t_limit, env=env)

            compile_stderr = c_proc.stderr.strip()
            if c_proc.returncode != 0:
                return {
                    "status": "compile_error",
                    "execution_state": "compile_failed",
                    "language": lang,
                    "compiler": compiler,
                    "returncode": c_proc.returncode,
                    "stderr": compile_stderr[:3000],
                    "diagnosis": diagnose_error(compile_stderr, code=code, language=lang),
                    "static_audit": static_audit,
                }
            compiled = True
            cmd = [str(out_bin), *(args or [])]
        elif lang == "python":
            cmd = [sys.executable, str(src), *(args or [])]
        elif lang == "javascript":
            cmd = ["node", str(src), *(args or [])]
        elif lang == "swift":
            swift_cache = Path(tempfile.gettempdir()) / "sierra_swift_mod_cache"
            swift_cache.mkdir(parents=True, exist_ok=True)
            cmd = ["swift", "-module-cache-path", str(swift_cache), str(src), *(args or [])]
        elif lang == "ruby":
            cmd = ["ruby", str(src), *(args or [])]
        elif lang in {"bash", "zsh"}:
            cmd = [lang, str(src), *(args or [])]

        t0 = time.perf_counter_ns()
        try:
            proc = subprocess.run(
                cmd,
                cwd=tmpdir,
                input=stdin_text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=t_limit,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return {
                "status": "timeout",
                "execution_state": "timed_out",
                "language": lang,
                "compiled": compiled,
                "timeout_seconds": t_limit,
                "static_audit": static_audit,
            }
        elapsed_ms = round((time.perf_counter_ns() - t0) / 1_000_000, 3)

        stderr = proc.stderr.strip()
        return {
            "status": "ok" if proc.returncode == 0 else "runtime_error",
            "execution_state": "executed",
            "language": lang,
            "compiled": compiled,
            "compiler_warnings": compile_stderr[:1500] if compiled and compile_stderr else "",
            "returncode": proc.returncode,
            "stdout": proc.stdout[:5000],
            "stderr": stderr[:3000],
            "elapsed_ms": elapsed_ms,
            "diagnosis": diagnose_error(stderr, code=code, language=lang) if proc.returncode != 0 and stderr else None,
            "static_audit": static_audit,
        }


def run_tests_isolated(
    target_path: str | Path,
    *,
    framework: str = "auto",
    timeout: int = 30,
) -> dict[str, Any]:
    """Run pytest or unittest safely on a target file or directory with clean environment."""
    target = Path(target_path)
    if reason := denial("program_execution", {"path": str(target.resolve())}):
        return {"status": "blocked", "execution_state": "blocked", "message": reason}
    if not target.exists():
        return {"status": "error", "message": f"Test target not found: {target}"}

    use_pytest = framework == "pytest"
    if framework == "auto":
        try:
            import pytest  # noqa: F401
            use_pytest = True
        except Exception:
            use_pytest = False

    if use_pytest:
        cmd = [sys.executable, "-m", "pytest", "-q", str(target)]
    elif target.is_file():
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", str(target.parent), "-p", target.name]
    else:
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", str(target)]
    cwd = str(target.parent if target.is_file() else target)
    t_limit = max(2, min(int(timeout), 120))
    t0 = time.perf_counter_ns()
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=t_limit,
            env=_minimal_env({"PYTHONDONTWRITEBYTECODE": "1"}),
        )
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "execution_state": "timed_out", "target": str(target), "timeout_seconds": t_limit}

    elapsed_ms = round((time.perf_counter_ns() - t0) / 1_000_000, 3)
    out = (proc.stdout + "\n" + proc.stderr).strip()
    return {
        "status": "ok" if proc.returncode == 0 else "failed",
        "execution_state": "tests_passed" if proc.returncode == 0 else "tests_failed",
        "framework": "pytest" if use_pytest else "unittest",
        "returncode": proc.returncode,
        "elapsed_ms": elapsed_ms,
        "output": out[-4000:],
    }


def sql_lab_validate(
    sql_text: str = "",
    *,
    schema_sql: str = "",
    query_sql: str = "",
    db_path: str | None = None,
    explain: bool = True,
    project_preview: bool = False,
) -> dict[str, Any]:
    """Execute & validate SQL queries safely in an isolated temporary SQLite DB,
    or read-only (`?mode=ro`) against an existing SQLite database file.
    """
    if project_preview and db_path:
        return {"status": "blocked", "message": "Project previews only use an in-memory database."}
    if db_path:
        p = Path(db_path)
        if not p.exists():
            return {"status": "error", "message": f"SQLite DB not found: {p}"}
        q_target = query_sql or sql_text
        if _DESTRUCTIVE_SQL_ON_EXISTING.search(q_target):
            return {
                "status": "blocked",
                "message": "Read-only safety block: destructive or mutating SQL blocked on existing database.",
            }
        try:
            conn = sqlite3.connect(f"file:{p.resolve()}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            cur = conn.execute(q_target)
            rows = [dict(r) for r in cur.fetchmany(50)]
            plan = []
            if explain and q_target.strip().lower().startswith("select"):
                plan = [dict(r) for r in conn.execute(f"EXPLAIN QUERY PLAN {q_target}").fetchall()]
            conn.close()
            return {"status": "ok", "mode": "read_only_existing_db", "row_count_sampled": len(rows), "rows": rows, "query_plan": plan}
        except Exception as exc:
            return {"status": "sql_error", "message": str(exc), "diagnosis": diagnose_error(str(exc), language="sql")}

    # Isolated temporary in-memory/temp-file SQLite database
    script = "\n".join(part for part in (schema_sql, sql_text) if part).strip()
    if not script and not query_sql:
        return {"status": "error", "message": "Provide SQL schema/script or query_sql."}

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        if project_preview:
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("PRAGMA max_page_count=512")
            conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65536)
            conn.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 64)
            conn.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
            deadline = time.monotonic() + 0.5
            conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            permitted = {sqlite3.SQLITE_CREATE_TABLE, sqlite3.SQLITE_CREATE_INDEX, sqlite3.SQLITE_INSERT,
                         sqlite3.SQLITE_READ, sqlite3.SQLITE_SELECT, sqlite3.SQLITE_TRANSACTION,
                         sqlite3.SQLITE_REINDEX}

            def authorize(action, arg, detail, database, trigger):
                if action in permitted or (action == sqlite3.SQLITE_UPDATE and arg == "sqlite_master"):
                    return sqlite3.SQLITE_OK
                if action == sqlite3.SQLITE_FUNCTION and detail in {"length", "count", "min", "max", "sum", "avg"}:
                    return sqlite3.SQLITE_OK
                return sqlite3.SQLITE_DENY

            conn.set_authorizer(authorize)
        if script:
            conn.executescript(script)
        if project_preview:
            conn.set_authorizer(None)
            integrity = conn.execute("PRAGMA integrity_check(1)").fetchone()[0]
            if integrity != "ok":
                return {"status": "error", "message": "SQLite integrity check failed."}
            conn.execute("PRAGMA query_only=ON")
            conn.set_authorizer(lambda op, arg, detail, db, trigger:
                                sqlite3.SQLITE_OK if op == sqlite3.SQLITE_PRAGMA and arg == "foreign_key_check"
                                else authorize(op, arg, detail, db, trigger))
        fk_issues = [dict(r) for r in conn.execute("PRAGMA foreign_key_check;").fetchall()]
        tables = [r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name;").fetchall()]
        query_rows: list[dict[str, Any]] = []
        plan: list[dict[str, Any]] = []
        if query_sql:
            cur = None if project_preview else conn.execute(query_sql)
            if cur is not None and cur.description:
                query_rows = [dict(r) for r in cur.fetchmany(50)]
            if explain and query_sql.strip().lower().startswith("select"):
                plan = [dict(r) for r in conn.execute(f"EXPLAIN QUERY PLAN {query_sql}").fetchall()]
        return {
            "status": "ok",
            "mode": "isolated_temp_sqlite",
            "sqlite_version": sqlite3.sqlite_version,
            "tables": tables,
            "foreign_key_violations": fk_issues,
            "rows": query_rows,
            "query_plan": plan,
        }
    except Exception as exc:
        return {"status": "sql_error", "message": str(exc), "diagnosis": diagnose_error(str(exc), language="sql")}
    finally:
        conn.close()
