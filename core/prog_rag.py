"""Version-aware local Programming RAG (FTS5) and AST/Repository Intelligence.

Reuses core.knowledge and core.dsa_library as secondary fallback sources without
duplicating data/knowledge.sqlite3. Respects secret/ignore boundaries.
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
import sqlite3
import subprocess
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from core import dsa_library, knowledge
from core.financial_policy import child_execution_environment
from core.prog_env import detect_language
from core.prog_knowledge import lookup_library

_ROOT = Path(__file__).resolve().parent.parent
PROG_RAG_DB = _ROOT / "data" / "prog_rag.sqlite3"

_IGNORE_DIRS = frozenset({
    ".git", ".venv", "venv", "env", "node_modules", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "dist", "build", ".next", ".turbo", "target",
})

_SECRET_FILENAME_PATTERNS = re.compile(
    r"(^\.env($|\.)|\.pem$|\.key$|\.p12$|\.pfx$|credentials|secret|id_rsa|id_ed25519)",
    re.I,
)

_SECRET_VALUE_REGEX = re.compile(
    r"(?i)(api[_-]?key|secret|password|passwd|token|private[_-]?key|bearer)\s*[:=]\s*['\"][^'\"]{6,}['\"]"
)

_CODE_EXTS = frozenset({
    ".py", ".pyi", ".c", ".cpp", ".cc", ".h", ".hpp", ".js", ".jsx", ".ts", ".tsx",
    ".java", ".go", ".rs", ".swift", ".rb", ".php", ".sql", ".sh", ".zsh",
    ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".html", ".css",
})


def _open_rag_db(db_path: Path | None = None) -> sqlite3.Connection:
    resolved = PROG_RAG_DB if db_path is None else Path(db_path)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(resolved))
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS prog_docs (
            path TEXT PRIMARY KEY,
            content_hash TEXT NOT NULL,
            language TEXT,
            library TEXT,
            version TEXT,
            source TEXT,
            license TEXT,
            verification_status TEXT,
            mtime REAL,
            indexed_at INTEGER
        );
        CREATE TABLE IF NOT EXISTS prog_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL,
            symbol TEXT,
            chunk_index INTEGER NOT NULL,
            language TEXT,
            library TEXT,
            version TEXT,
            content TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS prog_chunks_fts USING fts5(
            content, symbol, path, language, library, content=prog_chunks, content_rowid=id
        );
        """
    )
    return conn


def _redact_secrets(text: str) -> str:
    return _SECRET_VALUE_REGEX.sub(r"\1=[REDACTED]", text)


def _is_safe_repo_file(path: Path) -> bool:
    if any(part in _IGNORE_DIRS for part in path.parts):
        return False
    if _SECRET_FILENAME_PATTERNS.search(path.name):
        return False
    return True


def _chunk_text_code_aware(text: str, *, max_chars: int = 1200) -> list[tuple[str, str]]:
    """Split source/doc text cleanly into symbol-labeled chunks."""
    lines = text.splitlines()
    chunks: list[tuple[str, str]] = []
    buf: list[str] = []
    current_sym = "module"
    char_count = 0

    sym_pat = re.compile(r"^\s*(?:async\s+)?(?:def|class|function|func|fn|struct|interface|CREATE\s+TABLE)\s+([A-Za-z_][A-Za-z0-9_]*)")
    for line in lines:
        m = sym_pat.match(line)
        if m and char_count >= 300 and buf:
            chunks.append((current_sym, "\n".join(buf)))
            buf = []
            char_count = 0
        if m:
            current_sym = m.group(1)
        buf.append(line)
        char_count += len(line) + 1
        if char_count >= max_chars:
            chunks.append((current_sym, "\n".join(buf)))
            buf = []
            char_count = 0
    if buf:
        chunks.append((current_sym, "\n".join(buf)))
    return chunks


def index_directory(
    root_dir: str | Path,
    *,
    db_path: Path | None = None,
    library: str = "",
    version: str = "",
    source: str = "local_workspace",
    license_name: str = "",
    max_files: int = 800,
) -> dict[str, Any]:
    """Incrementally index code and technical documentation into data/prog_rag.sqlite3."""
    root = Path(root_dir)
    if not root.exists():
        return {"status": "error", "message": f"Directory not found: {root}"}

    conn = _open_rag_db(db_path)
    indexed = skipped_unchanged = skipped_binary_or_secret = 0
    now = int(time.time())

    try:
        files_checked = 0
        for p in sorted(root.rglob("*")):
            if files_checked >= max_files:
                break
            if not p.is_file() or not _is_safe_repo_file(p):
                continue
            if p.suffix.lower() not in _CODE_EXTS and p.name.lower() not in {"dockerfile", "makefile"}:
                continue
            if p.stat().st_size > 512_000:
                skipped_binary_or_secret += 1
                continue

            files_checked += 1
            raw = p.read_bytes()
            if b"\x00" in raw[:1024]:
                skipped_binary_or_secret += 1
                continue
            text = _redact_secrets(raw.decode("utf-8", errors="replace"))
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            rel_key = str(p.resolve())

            existing = conn.execute("SELECT content_hash FROM prog_docs WHERE path = ?", (rel_key,)).fetchone()
            if existing and existing["content_hash"] == digest:
                skipped_unchanged += 1
                continue

            lang = detect_language(filename=p.name, code=text[:400])["language"]
            old_ids = [r["id"] for r in conn.execute("SELECT id FROM prog_chunks WHERE path = ?", (rel_key,)).fetchall()]
            for oid in old_ids:
                conn.execute("DELETE FROM prog_chunks_fts WHERE rowid = ?", (oid,))
            conn.execute("DELETE FROM prog_chunks WHERE path = ?", (rel_key,))

            for idx, (sym, chunk) in enumerate(_chunk_text_code_aware(text)):
                cur = conn.execute(
                    "INSERT INTO prog_chunks(path, symbol, chunk_index, language, library, version, content) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (rel_key, sym, idx, lang, library, version, chunk),
                )
                rowid = cur.lastrowid
                conn.execute(
                    "INSERT INTO prog_chunks_fts(rowid, content, symbol, path, language, library) VALUES (?, ?, ?, ?, ?, ?)",
                    (rowid, chunk, sym, rel_key, lang, library),
                )

            conn.execute(
                """
                INSERT OR REPLACE INTO prog_docs(path, content_hash, language, library, version, source, license, verification_status, mtime, indexed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (rel_key, digest, lang, library, version, source, license_name, "indexed_verified", p.stat().st_mtime, now),
            )
            indexed += 1
        conn.commit()
    finally:
        conn.close()

    return {
        "status": "ok",
        "root": str(root),
        "indexed_files": indexed,
        "skipped_unchanged": skipped_unchanged,
        "skipped_other": skipped_binary_or_secret,
    }


def search_programming_rag(
    query: str,
    *,
    language: str | None = None,
    library: str | None = None,
    limit: int = 6,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Hybrid local retrieval: live package metadata -> prog_rag FTS5 -> Sierra knowledge & DSA."""
    resolved_db = PROG_RAG_DB if db_path is None else Path(db_path)
    q = (query or "").strip()
    if not q:
        return {"status": "error", "message": "Empty search query."}

    results: list[dict[str, Any]] = []

    # Priority 1: Live installed package inspection if library specified
    if library:
        lib_info = lookup_library(library)
        if lib_info.get("installed"):
            results.append({"tier": "live_installed_package", "data": lib_info})

    # Priority 2: Local prog_rag FTS5 search
    if resolved_db.exists():
        tokens = re.findall(r"[A-Za-z0-9_]+", q)
        if tokens:
            fts_query = " OR ".join(f'"{t}"' for t in tokens[:8])
            conn = _open_rag_db(resolved_db)
            try:
                sql = (
                    "SELECT c.path, c.symbol, c.language, c.library, c.version, c.content "
                    "FROM prog_chunks_fts f JOIN prog_chunks c ON c.id = f.rowid "
                    "WHERE prog_chunks_fts MATCH ?"
                )
                params: list[Any] = [fts_query]
                if language:
                    sql += " AND c.language = ?"
                    params.append(language)
                if library:
                    sql += " AND c.library = ?"
                    params.append(library)
                sql += " ORDER BY bm25(prog_chunks_fts) LIMIT ?"
                params.append(limit)
                for row in conn.execute(sql, params).fetchall():
                    results.append({
                        "tier": "prog_rag_fts",
                        "path": row["path"],
                        "symbol": row["symbol"],
                        "language": row["language"],
                        "library": row["library"],
                        "version": row["version"],
                        "excerpt": row["content"][:700],
                    })
            except Exception:
                pass
            finally:
                conn.close()

    # Priority 3: Sierra existing knowledge.sqlite3 + DSA library fallback
    if len(results) < limit:
        try:
            k_res = knowledge.search(q, limit=max(1, limit - len(results)), rerank=False)
            k_hits = k_res.get("matches", []) if isinstance(k_res, dict) else k_res
            for item in (k_hits or []):
                if isinstance(item, dict):
                    results.append({"tier": "sierra_knowledge_index", **item})
        except Exception:
            pass
    if len(results) < limit:
        try:
            d_res = dsa_library.search(q, limit=2)
            d_hits = d_res.get("matches", []) if isinstance(d_res, dict) else d_res
            for item in (d_hits or []):
                if isinstance(item, dict):
                    results.append({"tier": "sierra_dsa_library", **item})
        except Exception:
            pass

    return {"status": "ok", "query": q, "count": len(results), "results": results}


# ── AST & Repository Intelligence ─────────────────────────────────────────────

def python_ast_map(file_path: str | Path) -> dict[str, Any]:
    """Parse a Python source file using ast for symbols, imports, calls, and complexity."""
    p = Path(file_path)
    if not p.exists():
        return {"status": "error", "message": f"File not found: {p}"}
    text = p.read_text(encoding="utf-8", errors="replace")
    return python_source_map(text, str(p))


def python_source_map(text: str, p: str) -> dict[str, Any]:
    """Analyze an already scoped snapshot without reopening the project path."""
    try:
        tree = ast.parse(text, filename=str(p))
    except SyntaxError as exc:
        return {"status": "syntax_error", "file": str(p), "line": exc.lineno, "offset": exc.offset, "message": exc.msg}

    imports: list[str] = []
    classes: list[dict[str, Any]] = []
    functions: list[dict[str, Any]] = []
    calls: set[str] = set()
    assigned_names: set[str] = set()
    used_names: set[str] = set()
    sql_strings: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            imports.append(mod)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                calls.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                calls.add(node.func.attr)
        elif isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Store):
                assigned_names.add(node.id)
            elif isinstance(node.ctx, ast.Load):
                used_names.add(node.id)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            s = node.value.strip()
            if re.match(r"^(SELECT|INSERT|UPDATE|DELETE|CREATE\s+TABLE)\b", s, re.I):
                sql_strings.append(s[:160])

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [m.name for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
            classes.append({"name": node.name, "line": node.lineno, "methods": methods})
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            branch_count = sum(
                1 for sub in ast.walk(node)
                if isinstance(sub, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.BoolOp))
            )
            functions.append({
                "name": node.name,
                "line": node.lineno,
                "async": isinstance(node, ast.AsyncFunctionDef),
                "args": [a.arg for a in node.args.args],
                "cyclomatic_approx": 1 + branch_count,
            })

    unused_top_defs = [
        f["name"] for f in functions
        if not f["name"].startswith("_") and f["name"] != "main" and f["name"] not in calls and f["name"] not in used_names
    ]

    return {
        "status": "ok",
        "file": str(p),
        "lines": len(text.splitlines()),
        "imports": sorted(set(i for i in imports if i)),
        "classes": classes,
        "functions": functions,
        "calls": sorted(calls),
        "potentially_unused_internal_symbols": unused_top_defs,
        "sql_statements_detected": sql_strings[:10],
    }


def scan_repository(
    repo_path: str | Path,
    *,
    max_files: int = 500,
    target_symbol: str | None = None,
) -> dict[str, Any]:
    """Comprehensive repository architecture, language mix, dependency & impact scan."""
    root = Path(repo_path)
    if not root.exists():
        return {"status": "error", "message": f"Repository path not found: {root}"}

    lang_counts: Counter[str] = Counter()
    total_lines = 0
    files_scanned = 0
    entrypoints: list[str] = []
    tests_found: list[str] = []
    configs_found: list[str] = []
    import_graph: dict[str, list[str]] = {}
    symbol_definitions: dict[str, list[str]] = defaultdict(list)
    symbol_references: dict[str, list[str]] = defaultdict(list)
    duplicate_line_hashes: dict[str, list[str]] = defaultdict(list)

    for p in sorted(root.rglob("*")):
        if files_scanned >= max_files:
            break
        if not p.is_file() or not _is_safe_repo_file(p):
            continue
        if p.suffix.lower() not in _CODE_EXTS and p.name.lower() not in {"dockerfile", "makefile"}:
            continue

        files_scanned += 1
        rel = str(p.relative_to(root))
        lang = detect_language(filename=p.name)["language"]
        lang_counts[lang] += 1

        text = p.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        total_lines += len(lines)

        low_name = p.name.lower()
        if low_name in {"main.py", "app.py", "server.py", "index.js", "index.ts", "main.c", "main.cpp", "package.json", "pyproject.toml", "cargo.toml"}:
            if low_name in {"package.json", "pyproject.toml", "cargo.toml"}:
                configs_found.append(rel)
            else:
                entrypoints.append(rel)
        if "test" in rel.lower() and p.suffix in {".py", ".js", ".ts", ".cpp", ".c"}:
            tests_found.append(rel)

        # Duplicate non-trivial 5-line window check
        if len(lines) >= 6:
            norm_lines = [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]
            for i in range(0, max(0, len(norm_lines) - 4), 5):
                block = "\n".join(norm_lines[i:i + 5])
                if len(block) > 60:
                    h = hashlib.md5(block.encode("utf-8")).hexdigest()[:12]
                    duplicate_line_hashes[h].append(f"{rel}")

        if p.suffix == ".py":
            ast_info = python_ast_map(p)
            if ast_info.get("status") == "ok":
                import_graph[rel] = ast_info["imports"]
                for fn in ast_info["functions"]:
                    symbol_definitions[fn["name"]].append(rel)
                for cls in ast_info["classes"]:
                    symbol_definitions[cls["name"]].append(rel)
        else:
            for m in re.finditer(r"\b(?:function|class|struct|func|fn|def)\s+([A-Za-z_][A-Za-z0-9_]*)", text):
                symbol_definitions[m.group(1)].append(rel)

        if target_symbol and re.search(rf"\b{re.escape(target_symbol)}\b", text):
            symbol_references[target_symbol].append(rel)

    duplicated_blocks = [
        {"hash": h, "occurrences": len(locs), "files": sorted(set(locs))}
        for h, locs in duplicate_line_hashes.items()
        if len(set(locs)) > 1
    ][:10]

    impact = None
    if target_symbol:
        impact = {
            "symbol": target_symbol,
            "defined_in": symbol_definitions.get(target_symbol, []),
            "referenced_in": symbol_references.get(target_symbol, []),
            "risk_level": "high" if len(symbol_references.get(target_symbol, [])) > 3 else "moderate" if symbol_references.get(target_symbol) else "low",
        }

    return {
        "status": "ok",
        "root": str(root),
        "files_scanned": files_scanned,
        "total_lines": total_lines,
        "languages": dict(lang_counts.most_common()),
        "entrypoints": entrypoints,
        "configs": configs_found,
        "tests_discovered": tests_found,
        "module_import_edges": len(import_graph),
        "sample_import_graph": dict(list(import_graph.items())[:25]),
        "duplicated_code_blocks": duplicated_blocks,
        "impact_analysis": impact,
    }


def git_repo_status(repo_path: str | Path) -> dict[str, Any]:
    """Read-only git status, branch, and diff summary."""
    root = Path(repo_path)
    if not (root / ".git").exists():
        return {"status": "not_a_git_repo", "path": str(root)}
    try:
        st = subprocess.run(
            ["git", "status", "--short", "--branch"],
            cwd=str(root), capture_output=True, text=True, timeout=5, env=child_execution_environment(),
        )
        log = subprocess.run(
            ["git", "log", "-n", "5", "--oneline"],
            cwd=str(root), capture_output=True, text=True, timeout=5, env=child_execution_environment(),
        )
        return {
            "status": "ok",
            "branch_and_changes": st.stdout.strip().splitlines()[:40],
            "recent_commits": log.stdout.strip().splitlines(),
        }
    except Exception as exc:
        return {"status": "error", "message": str(exc)}
