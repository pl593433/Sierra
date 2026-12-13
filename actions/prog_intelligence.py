"""Unified auto-discovered Programming & Software Engineering Intelligence tool."""

from __future__ import annotations

import json
from typing import Any

from core.background_tasks import BackgroundTasks, checkpoint
from core.prog_dsa_reasoning import (
    analyze_recurrence,
    bellman_ford,
    compare_benchmarks,
    decompose_problem,
    dijkstra,
    dry_run_trace,
    kmp_search,
    knapsack_01,
    kruskal_mst,
    tarjan_scc,
    topological_sort,
)
from core.prog_env import (
    classify_prog_task,
    detect_language,
    inspect_environment,
    inspect_installed_packages,
    register_custom_language,
)
from core.prog_execution import (
    diagnose_error,
    execute_code_isolated,
    run_tests_isolated,
    security_and_static_audit,
    sql_lab_validate,
)
from core.prog_knowledge import (
    get_language_knowledge,
    lookup_library,
    query_cs_domain,
    teach_concept,
)
from core.prog_learning import delete_lesson, query_lessons, record_lesson
from core.prog_rag import (
    git_repo_status,
    index_directory,
    python_ast_map,
    scan_repository,
    search_programming_rag,
)

TOOL_NAME = "prog_intelligence"

_OPERATIONS = (
    "env",
    "language_info",
    "library_docs",
    "dsa_reason",
    "repo_analyze",
    "run_code",
    "debug_error",
    "run_tests",
    "sql_lab",
    "security_audit",
    "perf_benchmark",
    "prog_learn",
    "bg_prog_task",
    "vscode",
    "skills",
)

_BG_RUNNER: BackgroundTasks | None = None
_STANDALONE_BG: BackgroundTasks | None = None


def bind_background_runner(runner: BackgroundTasks) -> None:
    """Bind SierraLive's shared BackgroundTasks queue for async programming jobs."""
    global _BG_RUNNER
    _BG_RUNNER = runner


def _get_bg_runner() -> BackgroundTasks:
    global _STANDALONE_BG
    if _BG_RUNNER is not None:
        return _BG_RUNNER
    if _STANDALONE_BG is None:
        _STANDALONE_BG = BackgroundTasks(lambda _job: None)
    return _STANDALONE_BG


def _parse_params(params_json: str | None) -> dict[str, Any]:
    if not params_json:
        return {}
    if isinstance(params_json, dict):
        return params_json
    try:
        parsed = json.loads(params_json)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def prog_intelligence(parameters: dict[str, Any]) -> dict[str, Any]:
    """Dispatch Sierra's deterministic programming & software engineering tools."""
    op = (parameters.get("operation") or "").strip()
    if op == "vscode":
        from core.vscode_actions import from_programming
        return from_programming(parameters, background=_get_bg_runner())
    if op == "skills":
        from core.skill_actions import from_programming
        return from_programming(parameters, background=_get_bg_runner())
    language = parameters.get("language") or ""
    library = parameters.get("library") or ""
    symbol = parameters.get("symbol") or ""
    query = parameters.get("query") or ""
    code = parameters.get("code") or ""
    path = parameters.get("path") or ""
    error_text = parameters.get("error_text") or ""
    extra = _parse_params(parameters.get("params_json"))

    if op not in _OPERATIONS:
        return {"status": "error", "message": f"Unsupported operation '{op}'. Choose one of {list(_OPERATIONS)}."}

    if op == "env":
        if extra.get("check_packages") or extra.get("packages"):
            return inspect_installed_packages(extra.get("packages"), project_dir=path or None)
        return inspect_environment(
            force_refresh=bool(extra.get("force_refresh", False)),
            include_packages=bool(extra.get("include_packages", False)),
        )

    if op == "language_info":
        sub = extra.get("subaction", "profile")
        if sub == "detect":
            return detect_language(filename=path or None, code=code or None, hint=language or None)
        if sub == "classify":
            return classify_prog_task(query)
        if sub == "register_custom":
            return register_custom_language(
                language or extra.get("name", ""),
                category=extra.get("category", "custom"),
                extensions=extra.get("extensions"),
                aliases=extra.get("aliases"),
                metadata=extra.get("metadata"),
                persist=bool(extra.get("persist", True)),
            )
        if sub == "teach":
            return teach_concept(query or language, level=extra.get("level", "intermediate"), language=language or "python")
        if sub == "cs_domain":
            return query_cs_domain(query)
        return get_language_knowledge(language or query)

    if op == "library_docs":
        if extra.get("rag_search") or not library:
            return search_programming_rag(
                query or library or symbol,
                language=language or None,
                library=library or None,
                limit=int(extra.get("limit", 6)),
            )
        return lookup_library(library, symbol=symbol or None)

    if op == "dsa_reason":
        alg = (extra.get("algorithm") or "").strip().lower()
        if alg == "recurrence":
            return analyze_recurrence(
                float(extra["a"]), float(extra["b"]), float(extra["k"]), float(extra.get("p", 0.0))
            )
        if alg == "dijkstra":
            return dijkstra(extra["graph"], extra["start"])
        if alg == "bellman_ford":
            return bellman_ford(int(extra["num_vertices"]), extra["edges"], int(extra["start"]))
        if alg == "topological_sort":
            return topological_sort(int(extra["num_vertices"]), extra["edges"])
        if alg == "tarjan_scc":
            return tarjan_scc(int(extra["num_vertices"]), extra["edges"])
        if alg == "kruskal":
            return kruskal_mst(int(extra["num_vertices"]), extra["edges"])
        if alg == "kmp":
            return kmp_search(str(extra.get("text", "")), str(extra.get("pattern", "")))
        if alg == "knapsack_01":
            return knapsack_01(extra["weights"], extra["values"], int(extra["capacity"]))
        return decompose_problem(query, language=language or "python")

    if op == "repo_analyze":
        target = path or "."
        sub = extra.get("subaction", "scan")
        if sub == "ast":
            return python_ast_map(target)
        if sub == "git":
            return git_repo_status(target)
        if sub == "index":
            return index_directory(target, library=library, version=str(extra.get("version", "")))
        return scan_repository(target, target_symbol=symbol or None, max_files=int(extra.get("max_files", 400)))

    if op == "run_code":
        return execute_code_isolated(
            code,
            language=language or detect_language(code=code, filename=path or None)["language"],
            args=extra.get("args"),
            stdin_text=str(extra.get("stdin", "")),
            timeout=int(extra.get("timeout", 10)),
            enable_sanitizers=bool(extra.get("enable_sanitizers", True)),
        )

    if op == "debug_error":
        return diagnose_error(error_text or query, code=code, language=language or None)

    if op == "run_tests":
        return run_tests_isolated(
            path or "tests",
            framework=str(extra.get("framework", "auto")),
            timeout=int(extra.get("timeout", 30)),
        )

    if op == "sql_lab":
        return sql_lab_validate(
            sql_text=code,
            schema_sql=str(extra.get("schema_sql", "")),
            query_sql=query or str(extra.get("query_sql", "")),
            db_path=path or None,
            explain=bool(extra.get("explain", True)),
        )

    if op == "security_audit":
        if not code and path:
            from pathlib import Path
            p = Path(path)
            if not p.exists():
                return {"status": "error", "message": f"File not found: {p}"}
            code = p.read_text(encoding="utf-8", errors="replace")
        return security_and_static_audit(code, language=language or None)

    if op == "perf_benchmark":
        if code and not query:
            return execute_code_isolated(code, language=language or "python", timeout=int(extra.get("timeout", 10)))
        if "recurrence" in extra:
            rec = extra["recurrence"]
            return analyze_recurrence(rec["a"], rec["b"], rec["k"], rec.get("p", 0.0))
        return compare_benchmarks({"identity_baseline": lambda x: x}, 1, iterations=10)

    if op == "prog_learn":
        sub = extra.get("subaction", "query")
        if sub == "record":
            return record_lesson(
                category=str(extra.get("category", "bug_fix")),
                title=str(extra.get("title", query or "Programming lesson")),
                root_cause=str(extra.get("root_cause", error_text)),
                verified_fix=str(extra.get("verified_fix", code)),
                verification_method=str(extra.get("verification_method", "test_verified")),
                project_scope=str(extra.get("project_scope", path or "global")),
                language=language or "python",
                runtime_version=str(extra.get("runtime_version", "")),
                verified=bool(extra.get("verified", True)),
            )
        if sub == "delete":
            return delete_lesson(str(extra.get("lesson_id", symbol or query)))
        return query_lessons(query=query, language=language, project_scope=path or "")

    # bg_prog_task
    runner = _get_bg_runner()
    bg_job = extra.get("job", "repo_index")
    title = f"Programming task: {bg_job} ({path or '.'})"

    def _work() -> str:
        checkpoint("starting")
        if bg_job == "run_tests":
            res = run_tests_isolated(path or "tests", timeout=int(extra.get("timeout", 30)))
        elif bg_job == "env_inspect":
            res = inspect_environment(force_refresh=bool(extra.get("force_refresh", False)), include_packages=True)
        else:
            res = index_directory(path or ".")
        checkpoint("completed", final=True)
        prefix = "Error: " if res.get("status") in {"error", "failed"} else ""
        return prefix + json.dumps(res)

    task_id = runner.submit("prog_intelligence", title, _work, lane="programming", intent=f"{op}:{bg_job}")
    return {"status": "submitted", "task_id": task_id, "title": title, "job": bg_job}


TOOL = {
    "name": TOOL_NAME,
    "description": (
        "Sierra's local-first polyglot Programming & Software Engineering intelligence engine. "
        "Operations: env (detect host compilers/runtimes/pip/npm conflicts), language_info (65+ languages, "
        "CS/DB/distributed/HFT concepts, teaching), library_docs (verified installed package signatures & local RAG), "
        "dsa_reason (problem decomposition, Master Theorem recurrences, Dijkstra/Tarjan/KMP/Knapsack solvers), "
        "repo_analyze (AST map, call/import graphs, impact analysis, git status, RAG indexing), "
        "run_code (isolated Python/C/C++/JS/Swift/Bash runner with clang sanitizers; honestly marks missing compilers), "
        "debug_error (traceback/compiler root-cause diagnostics), run_tests (pytest/unittest), "
        "sql_lab (isolated SQLite schema/query/EXPLAIN validation or ?mode=ro), security_audit, "
        "perf_benchmark, prog_learn (verified lessons), bg_prog_task (background tests/indexing). "
        "For explicit VS Code or SDIE reference requests use vscode or skills with params_json.subaction."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "operation": {"type": "STRING", "enum": list(_OPERATIONS)},
            "language": {"type": "STRING", "description": "Canonical language or alias (python, c, cpp, javascript, swift, sql, rust, go, java, etc.)"},
            "library": {"type": "STRING", "description": "Library or package name for verified metadata/signature inspection"},
            "symbol": {"type": "STRING", "description": "Symbol name for library inspection, repository impact analysis, or lesson ID"},
            "query": {"type": "STRING", "description": "Search query, DSA problem description, SQL SELECT query, or concept topic"},
            "code": {"type": "STRING", "description": "Source code or SQL script to audit or execute in isolated temp workspace"},
            "path": {"type": "STRING", "description": "Target file, repository, test path, or SQLite DB path"},
            "error_text": {"type": "STRING", "description": "Traceback or compiler stderr text for structured root-cause diagnosis"},
            "params_json": {"type": "STRING", "description": "Optional JSON object string with operation-specific options (subaction, algorithm, timeout, etc.)"},
        },
        "required": ["operation"],
    },
    "handler": prog_intelligence,
}
