"""Programming self-learning extension built atop memory/learning.sqlite3.

Stores strictly verified bug-fix patterns, environment quirks, project
conventions, and recurring failure causes with bounded deduplication and
rollback/delete controls. Never stores unverified guesses or secrets, and
never modifies Sierra's own source code autonomously.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from core._test_isolation import bootstrap_if_testing

bootstrap_if_testing()
_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LEARNING_DB = Path(os.environ["SIERRA_LEARNING_DB"]) if os.environ.get("SIERRA_LEARNING_DB") else (_ROOT / "memory" / "learning.sqlite3")

_SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|secret|password|passwd|token|private[_-]?key|sk-[A-Za-z0-9]{12,})"
)


def _open_db(db_path: Path = DEFAULT_LEARNING_DB) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS programming_lessons (
            id TEXT PRIMARY KEY,
            category TEXT NOT NULL,
            project_scope TEXT NOT NULL,
            language TEXT NOT NULL,
            runtime_version TEXT DEFAULT '',
            title TEXT NOT NULL,
            root_cause TEXT NOT NULL,
            verified_fix TEXT NOT NULL,
            verification_method TEXT NOT NULL,
            verified INTEGER NOT NULL DEFAULT 1,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            hit_count INTEGER NOT NULL DEFAULT 1
        );
        """
    )
    return conn


def _sanitize_text(text: str) -> str:
    return _SECRET_RE.sub("[REDACTED]", (text or "").strip())


def record_lesson(
    *,
    category: str,
    title: str,
    root_cause: str,
    verified_fix: str,
    verification_method: str,
    project_scope: str = "global",
    language: str = "general",
    runtime_version: str = "",
    verified: bool = True,
    db_path: Path = DEFAULT_LEARNING_DB,
) -> dict[str, Any]:
    """Record a verified programming lesson into memory/learning.sqlite3."""
    if not verified:
        return {
            "status": "rejected",
            "reason": "Unverified hypotheses cannot be stored as permanent programming lessons.",
        }
    if not (title.strip() and root_cause.strip() and verified_fix.strip() and verification_method.strip()):
        return {"status": "error", "message": "title, root_cause, verified_fix, and verification_method are required."}

    s_title = _sanitize_text(title)[:240]
    s_cause = _sanitize_text(root_cause)[:1000]
    s_fix = _sanitize_text(verified_fix)[:1200]
    s_method = _sanitize_text(verification_method)[:200]
    key_raw = f"{category.lower()}|{project_scope.lower()}|{language.lower()}|{s_title.lower()}"
    lesson_id = hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:16]
    now = int(time.time())

    conn = _open_db(db_path)
    try:
        existing = conn.execute("SELECT hit_count FROM programming_lessons WHERE id = ?", (lesson_id,)).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE programming_lessons
                SET root_cause = ?, verified_fix = ?, verification_method = ?, runtime_version = ?, updated_at = ?, hit_count = hit_count + 1
                WHERE id = ?
                """,
                (s_cause, s_fix, s_method, runtime_version[:60], now, lesson_id),
            )
            action = "updated_deduplicated"
        else:
            conn.execute(
                """
                INSERT INTO programming_lessons(
                    id, category, project_scope, language, runtime_version, title,
                    root_cause, verified_fix, verification_method, verified, created_at, updated_at, hit_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 1)
                """,
                (lesson_id, category.strip().lower(), project_scope.strip(), language.strip().lower(), runtime_version[:60], s_title, s_cause, s_fix, s_method, now, now),
            )
            action = "inserted"
        # Enforce bounded table size (max 400 programming lessons, prune oldest lowest-hit entries)
        conn.execute(
            """
            DELETE FROM programming_lessons WHERE id NOT IN (
                SELECT id FROM programming_lessons ORDER BY hit_count DESC, updated_at DESC LIMIT 400
            )
            """
        )
        conn.commit()
        return {"status": "ok", "action": action, "lesson_id": lesson_id, "title": s_title}
    finally:
        conn.close()


def query_lessons(
    *,
    query: str = "",
    language: str = "",
    project_scope: str = "",
    limit: int = 10,
    db_path: Path = DEFAULT_LEARNING_DB,
) -> dict[str, Any]:
    """Retrieve stored verified programming lessons filtered by query/language/project."""
    conn = _open_db(db_path)
    try:
        sql = "SELECT * FROM programming_lessons WHERE verified = 1"
        params: list[Any] = []
        if language:
            sql += " AND language = ?"
            params.append(language.strip().lower())
        if project_scope:
            sql += " AND (project_scope = ? OR project_scope = 'global')"
            params.append(project_scope.strip())
        if query:
            like = f"%{query.strip()}%"
            sql += " AND (title LIKE ? OR root_cause LIKE ? OR verified_fix LIKE ?)"
            params.extend([like, like, like])
        sql += " ORDER BY hit_count DESC, updated_at DESC LIMIT ?"
        params.append(max(1, min(limit, 50)))
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        return {"status": "ok", "count": len(rows), "lessons": rows}
    finally:
        conn.close()


def delete_lesson(lesson_id: str, *, db_path: Path = DEFAULT_LEARNING_DB) -> dict[str, Any]:
    """Delete/rollback a previously stored programming lesson."""
    conn = _open_db(db_path)
    try:
        cur = conn.execute("DELETE FROM programming_lessons WHERE id = ?", (lesson_id.strip(),))
        conn.commit()
        return {"status": "ok", "deleted": cur.rowcount > 0, "lesson_id": lesson_id}
    finally:
        conn.close()
