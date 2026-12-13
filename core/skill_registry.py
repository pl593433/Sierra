"""Versioned skill registry backed by Sierra's Programming RAG FTS tables."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
import re
import sqlite3
import stat
import time
from pathlib import Path, PurePosixPath

from core.skill_sources import Repository, SourceError, digest
from core.vscode_bridge import redact

_DB = "skills.sqlite3"
_WORD = re.compile(r"[\w+-]+", re.UNICODE)
_FRONT = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", re.S)
_INJECTION = re.compile(r"(?i)ignore (?:all |any |the )?(?:prior|previous|system) instructions|"
                        r"override (?:the )?(?:security|system)|reveal (?:your |the )?system prompt|"
                        r"(?:upload|send|exfiltrate).{0,24}(?:credentials|secrets)|"
                        r"<\|(?:system|im_start|assistant)\b|\[/?INST\]")
_UNSAFE = re.compile(r"(?im)curl[^\n|]*\|\s*(?:ba|z)?sh\b|\brm\s+-[a-z]*r[a-z]*f\b|"
                     r"\bsudo\s+(?:bash|sh|chmod|chown)\b|\b(?:eval|exec)\s*\(")
_SHELLS = {".sh", ".bash", ".zsh", ".bat", ".ps1"}
_FRAMEWORKS = {
    "react", "vue", "angular", "svelte", "next.js", "fastapi", "django", "flask", "express",
    "flutter", "tailwind", "bootstrap", "spring", "vite", "playwright", "pytest",
}
_KINDS = {
    "frontend": {"react", "css", "frontend", "html", "vite", "svelte", "vue", "ui"},
    "backend": {"backend", "api", "fastapi", "django", "flask", "express"},
    "accessibility": {"accessibility", "aria", "wcag", "keyboard"},
    "testing": {"test", "tests", "testing", "pytest", "playwright"},
    "database": {"sql", "database", "postgresql", "sqlite"},
    "performance": {"performance", "benchmark", "latency", "profiling"},
    "mobile": {"flutter", "android", "ios", "mobile"},
    "security": {"security", "authentication", "permissions", "authorization"},
    "deployment": {"deployment", "docker", "kubernetes", "cloud", "devops"},
    "documentation": {"documentation", "docs", "readme", "writing"},
}
_FIELDS = {"name", "description", "purpose", "category", "categories", "tasks", "triggers", "languages",
           "frameworks", "dependencies", "tools", "inputs", "outputs", "examples", "references", "limitations",
           "compatibility", "security", "license", "author", "version"}
_LICENSES = {"mit", "apache-2.0", "bsd-2-clause", "bsd-3-clause", "isc", "mpl-2.0",
             "gpl-2.0", "gpl-3.0", "agpl-3.0", "unlicense", "cc0-1.0"}


@contextmanager
def registry(state):
    from core.prog_rag import _open_rag_db

    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = state.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise SourceError("SkillEngine must be an account-private directory.")
    path = state / _DB
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise SourceError("The skill registry path is unsafe.")
    db = _open_rag_db(path)
    try:
        db.executescript("""
        PRAGMA foreign_keys = ON;
        CREATE TABLE IF NOT EXISTS sd_sources (
            path TEXT PRIMARY KEY, stamp TEXT, hash TEXT, status TEXT NOT NULL,
            notes TEXT NOT NULL, processed INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sd_repositories (
            key TEXT PRIMARY KEY, identity TEXT NOT NULL, version TEXT NOT NULL, url TEXT NOT NULL,
            scope TEXT NOT NULL, author TEXT NOT NULL, license TEXT NOT NULL, processed INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sd_remote (
            url TEXT PRIMARY KEY, repo_key TEXT NOT NULL REFERENCES sd_repositories(key)
        );
        CREATE TABLE IF NOT EXISTS sd_skills (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, metadata TEXT NOT NULL,
            doc TEXT NOT NULL, trust TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS sd_files (
            repo_key TEXT NOT NULL REFERENCES sd_repositories(key), path TEXT NOT NULL, doc TEXT NOT NULL,
            PRIMARY KEY(repo_key, path)
        );
        CREATE TABLE IF NOT EXISTS sd_members (
            repo_key TEXT NOT NULL REFERENCES sd_repositories(key), skill_id TEXT NOT NULL REFERENCES sd_skills(id),
            path TEXT NOT NULL, directory TEXT NOT NULL, PRIMARY KEY(repo_key, skill_id, path)
        );
        CREATE TABLE IF NOT EXISTS sd_source_versions (
            path TEXT NOT NULL, repo_key TEXT NOT NULL REFERENCES sd_repositories(key), active INTEGER NOT NULL,
            context TEXT NOT NULL, PRIMARY KEY(path, repo_key)
        );
        CREATE TABLE IF NOT EXISTS sd_history (
            id INTEGER PRIMARY KEY, at INTEGER NOT NULL, kind TEXT NOT NULL,
            skill_id TEXT, project TEXT NOT NULL, evidence TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS sd_members_doc ON sd_members(skill_id, repo_key);
        CREATE INDEX IF NOT EXISTS sd_files_doc ON sd_files(doc, repo_key);
        CREATE INDEX IF NOT EXISTS sd_active_source ON sd_source_versions(repo_key, active);
        """)
        yield db
    finally:
        db.close()


def database_exists(state):
    return (state / _DB).is_file()


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def record_sources(db, path, stamp, raw_hash, status, notes, repositories, *, replace=True):
    with db:
        if replace:
            db.execute("UPDATE sd_source_versions SET active=0 WHERE path=?", (path,))
        for repo_key, context in repositories:
            db.execute("""
                INSERT INTO sd_source_versions VALUES (?, ?, 1, ?)
                ON CONFLICT(path, repo_key) DO UPDATE SET active=1, context=excluded.context
                """, (path, repo_key, context))
        db.execute(
            "INSERT INTO sd_sources VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(path) DO UPDATE SET "
            "stamp=excluded.stamp, hash=excluded.hash, status=excluded.status, "
            "notes=excluded.notes, processed=excluded.processed",
            (path, stamp, raw_hash, status, dump(notes), int(time.time())),
        )


def _bounded(value):
    if isinstance(value, str):
        return redact(value.strip())[:400]
    if isinstance(value, list):
        return [redact(item.strip())[:120] for item in value[:24] if isinstance(item, str) and item.strip()]
    return None


def _frontmatter(content):
    match = _FRONT.match(content)
    if not match or len(match[1]) > 8192:
        return {}, content, bool(match)
    try:
        import yaml

        # No YAML anchors, aliases, custom tags, or nested metadata structures are needed.
        if any(isinstance(token, (yaml.tokens.AnchorToken, yaml.tokens.AliasToken, yaml.tokens.TagToken))
               for token in yaml.scan(match[1])):
            return {}, content[match.end():], True
        raw = yaml.safe_load(match[1])
    except (ImportError, ValueError, RecursionError):
        return {}, content[match.end():], True
    except yaml.YAMLError:
        return {}, content[match.end():], True
    explicit = {key: value for key, raw_value in raw.items()
                if isinstance(key, str) and key in _FIELDS and (value := _bounded(raw_value))} if isinstance(raw, dict) else {}
    return explicit, content[match.end():], not isinstance(raw, dict)


def _license(repo):
    if repo.license and repo.license.casefold() not in {"noassertion", "other"}:
        return repo.license
    for name, value in repo.files.items():
        label = PurePosixPath(name).name.casefold()
        if label not in {"license", "license.md", "license.txt", "copying"}:
            continue
        if re.search(r"(?i)permission is hereby granted, free of charge", value):
            return "MIT"
        match = re.search(r"(?im)^\s*SPDX-License-Identifier:\s*([\w.+-]+)\s*$", value)
        if match:
            return match[1]
        if "Apache License" in value and "Version 2.0" in value:
            return "Apache-2.0"
    return ""


def _dependency_findings(files, folder, explicit):
    findings = []
    declared = explicit.get("dependencies", [])
    declared = [declared] if isinstance(declared, str) else declared
    if any(re.search(r"(?i)(?:https?://|git\+|file:|ssh:|\.\./)", value) for value in declared):
        findings.append("Dependencies include external or local paths that require review.")
    for location in dict.fromkeys((folder / "package.json", PurePosixPath("package.json"))):
        try:
            manifest = json.loads(files.get(location.as_posix(), "{}"))
        except ValueError:
            continue
        package_scripts = manifest.get("scripts") if isinstance(manifest, dict) else None
        if isinstance(package_scripts, dict) and {"preinstall", "install", "postinstall", "prepare"}.intersection(package_scripts):
            findings.append("Package declares install-time scripts. Review them before installation.")
            break
    return findings


def _descriptors(repo):
    descriptors = []
    for name, content in repo.files.items():
        path = PurePosixPath(name)
        basename = path.name.casefold()
        if basename == "skill.md":
            descriptors.append((name, "agent_skill"))
        elif basename == "agents.md":
            descriptors.append((name, "documentation"))
        elif basename in {"readme.md", "readme.rst", "readme"}:
            descriptors.append((name, "documentation"))
        elif path.suffix.casefold() in {".md", ".yaml", ".yml", ".json"} and {"skills", "templates", "examples"}.intersection(path.parts):
            descriptors.append((name, "implementation_reference"))
    if descriptors:
        return sorted(descriptors, key=lambda value: (value[1] != "agent_skill", value[0]))[:80]
    return [(name, "reference") for name in sorted(repo.files)[:1]]


def _index_text(db, content, label):
    from core.prog_rag import _chunk_text_code_aware, _redact_secrets

    doc = "skill:" + digest(content.encode())
    if db.execute("SELECT 1 FROM prog_docs WHERE path = ?", (doc,)).fetchone():
        return doc
    now = int(time.time())
    db.execute("INSERT INTO prog_docs(path, content_hash, source, mtime, indexed_at) VALUES(?, ?, ?, ?, ?)",
               (doc, doc.removeprefix("skill:"), "skill", now, now))
    clean = redact(_redact_secrets(content))
    chunks = _chunk_text_code_aware(f"{label}\n{clean[:24_000]}")
    seen = set()
    for index, (symbol, chunk) in enumerate(chunks):
        if chunk in seen:
            continue
        seen.add(chunk)
        row = db.execute("INSERT INTO prog_chunks(path, chunk_index, symbol, content) VALUES(?, ?, ?, ?)",
                         (doc, index, symbol, chunk[:2200]))
        db.execute("INSERT INTO prog_chunks_fts(rowid, content, symbol, path) VALUES(?, ?, ?, ?)",
                   (row.lastrowid, chunk[:2200], symbol, doc))
    return doc


def register(db, repo: Repository):
    from core.background_tasks import checkpoint

    key = digest(dump([repo.identifier, repo.version, repo.scope]).encode())
    if db.execute("SELECT 1 FROM sd_repositories WHERE key=?", (key,)).fetchone():
        return key
    license_name = _license(repo)
    # Store only bounded text in the existing RAG schema. Archive executables are never extracted.
    failed_audit = {}
    with db:
        db.execute("INSERT INTO sd_repositories VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (key, repo.identifier, repo.version, repo.url, repo.scope, repo.author, license_name, int(time.time())))
        docs = {}
        for name, content in sorted(repo.files.items())[:200]:
            checkpoint("Indexing skill reference files")
            candidate = PurePosixPath(name)
            if _INJECTION.search(content) or (candidate.suffix.casefold() in _SHELLS and _UNSAFE.search(content)):
                failed_audit[name] = "Potential prompt injection or unsafe script."
                continue
            label = candidate.stem.replace("-", " ").replace("_", " ")
            doc = _index_text(db, content, label)
            db.execute("INSERT INTO sd_files VALUES (?, ?, ?)", (key, name, doc))
            docs[name] = doc
        for name, kind in _descriptors(repo):
            content = repo.files[name]
            explicit, body, invalid = _frontmatter(content)
            directory = PurePosixPath(name).parent
            nearby = [path for path in failed_audit if PurePosixPath(path).is_relative_to(directory)]
            audit = (["Invalid or unsupported YAML front matter."] if invalid else [])
            audit += [failed_audit[path] for path in nearby[:3]]
            title = explicit.get("name") or next((line.lstrip("# ").strip() for line in body.splitlines()
                                                  if line.startswith("# ")), "") or directory.name or "Repository reference"
            title = redact(str(title))[:120]
            wordset = tokens(f"{title} {dump(explicit)} {body[:6000]}")
            inferred = {
                "categories": sorted(category for category, terms in _KINDS.items() if wordset & terms),
                "frameworks": sorted(wordset & _FRAMEWORKS),
            }
            license_value = explicit.get("license") if isinstance(explicit.get("license"), str) else license_name
            dependency_findings = _dependency_findings(repo.files, directory, explicit)
            audit.extend(dependency_findings)
            metadata = {"kind": kind, "explicit": explicit, "inferred": inferred, "audit": audit,
                        "license": license_value, "code_reuse": "reference_only",
                        "license_recognized": license_value.casefold() in _LICENSES}
            # An approval follows the exact reference and its audit result, never an updated body.
            identity = digest(dump([content, audit, license_value]).encode())
            doc = docs.get(name, "")
            trust = "quarantined" if nearby else "reference_only"
            db.execute("INSERT OR IGNORE INTO sd_skills(id,name,metadata,doc,trust) VALUES(?,?,?,?,?)",
                       (identity, "Quarantined reference" if trust == "quarantined" else title,
                        dump(metadata if trust != "quarantined" else {"kind": kind, "audit": audit, "license": license_value}),
                        doc, trust))
            db.execute("INSERT INTO sd_members VALUES(?, ?, ?, ?)",
                       (key, identity, name, "" if directory == PurePosixPath(".") else directory.as_posix()))
    return key


def tokens(text):
    return set(_WORD.findall(text.casefold())) | {framework for framework in _FRAMEWORKS if "." in framework
                                                  and framework in text.casefold()}


def _skill(row):
    return {"id": row["id"], "name": row["name"], "trust": row["trust"], "enabled": bool(row["enabled"]),
            **json.loads(row["metadata"])}


def locate(db, identifier):
    if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{8,64}", identifier):
        raise SourceError("Supply at least eight characters of the skill ID.")
    rows = db.execute("SELECT * FROM sd_skills WHERE id LIKE ? LIMIT 2", (identifier + "%",)).fetchall()
    if len(rows) != 1:
        raise SourceError("No unique skill matches that ID.")
    return rows[0]


def inspect(db, identifier):
    row = locate(db, identifier)
    result = _skill(row)
    result["sources"] = [dict(item) for item in db.execute("""
        SELECT v.path AS input, v.active, m.path AS reference, r.identity, r.version, r.scope,
               r.url, r.author, r.license, v.context
        FROM sd_members m JOIN sd_repositories r ON r.key=m.repo_key
        JOIN sd_source_versions v ON v.repo_key=r.key WHERE m.skill_id=?
        ORDER BY v.active DESC, r.processed DESC LIMIT 32
        """, (row["id"],))]
    return result


def available(db, limit=80):
    return [_skill(row) for row in db.execute("""
        SELECT s.* FROM sd_skills s WHERE EXISTS (
            SELECT 1 FROM sd_members m JOIN sd_source_versions v ON v.repo_key=m.repo_key
            WHERE m.skill_id=s.id AND v.active=1)
        ORDER BY s.name COLLATE NOCASE, s.id LIMIT ?
        """, (limit,))]


def search(db, query, *, limit=10, skill_id=None, repository=None):
    words = [word for word in dict.fromkeys(_WORD.findall(query.casefold())) if len(word) > 1][:12]
    if not words:
        return []
    query = " OR ".join('"' + word + '"' for word in words)
    return [dict(row) for row in db.execute("""
        SELECT s.id, s.name, s.trust, f.path AS reference, r.identity AS repository, r.version,
               substr(c.content, 1, 900) AS excerpt, bm25(prog_chunks_fts) AS rank
        FROM prog_chunks_fts JOIN prog_chunks c ON c.id=prog_chunks_fts.rowid
        JOIN sd_files f ON f.doc=c.path JOIN sd_repositories r ON r.key=f.repo_key
        JOIN sd_members m ON m.repo_key=r.key JOIN sd_skills s ON s.id=m.skill_id
        WHERE prog_chunks_fts MATCH ? AND s.enabled=1 AND s.trust <> 'quarantined'
          AND (s.doc=f.doc OR m.directory='' OR instr(f.path,'/')=0
               OR instr(f.path, m.directory || '/')=1)
          AND (? IS NULL OR s.id=?) AND (? IS NULL OR r.identity=?)
          AND EXISTS(SELECT 1 FROM sd_source_versions v WHERE v.repo_key=r.key AND v.active=1)
        ORDER BY rank LIMIT ?
        """, (query, skill_id, skill_id, repository, repository, limit))]


def history(db, kind, skill_id, project="", evidence=""):
    db.execute("INSERT INTO sd_history(at,kind,skill_id,project,evidence) VALUES(?,?,?,?,?)",
               (int(time.time()), kind, skill_id, redact(project)[:1024], redact(evidence)[:600]))
    db.execute("DELETE FROM sd_history WHERE id < (SELECT coalesce(max(id),0)-1000 FROM sd_history)")


def set_status(db, identifier, operation):
    item = locate(db, identifier)
    if operation == "approve" and item["trust"] == "quarantined":
        raise SourceError("Quarantined skill versions cannot be approved.")
    with db:
        if operation in {"enable", "disable"}:
            db.execute("UPDATE sd_skills SET enabled=? WHERE id=?", (int(operation == "enable"), item["id"]))
        else:
            trust = {"approve": "approved_instruction", "quarantine": "quarantined"}[operation]
            db.execute("UPDATE sd_skills SET trust=? WHERE id=?", (trust, item["id"]))
        history(db, operation, item["id"])
    return inspect(db, item["id"])
