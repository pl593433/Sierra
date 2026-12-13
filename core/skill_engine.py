"""On-demand synchronization and task-aware selection of Sierra skill references."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time

from core.background_tasks import checkpoint
from core import skill_registry as store
from core.skill_sources import (SourceError, digest, directories, docx_links, paths, remote_repository,
                                snapshot, stamp, zip_repository)
from core.vscode_bridge import redact

_VERIFIED = {"pytest", "unittest", "npm test"}
_CONTEXT_LIMIT = 3600


class _GitHub:
    def __init__(self, *, authenticated=False, budget=36):
        self.authenticated = authenticated
        self.remaining = budget
        self.paused = False

    def __call__(self, path, params=None):
        from core.github_integration import GitHubError, fetch

        for attempt in range(2):
            if not self.remaining or self.paused:
                raise SourceError("GitHub request budget reached. Sync again later.")
            checkpoint("Fetching repository metadata or reference")
            self.remaining -= 1
            try:
                result = fetch(path, params=params, anonymous=not self.authenticated, max_bytes=3 * 1024 * 1024)
                if not isinstance(result, dict):
                    raise SourceError("GitHub returned an invalid repository response.")
                return result
            except GitHubError as exc:
                if exc.status == 404:
                    raise SourceError("GitHub repository or revision unavailable.") from exc
                if exc.status == 429:
                    self.paused = True
                if attempt == 0 and (exc.status in {502, 503, 504} or str(exc).startswith("Could not reach")):
                    time.sleep(0.25)
                    continue
                raise SourceError(str(exc)) from exc


def _remote(db, target, client, update, seen):
    if target.url in seen:
        return seen[target.url]
    cached = db.execute("SELECT repo_key FROM sd_remote WHERE url=?", (target.url,)).fetchone()
    if cached and not update:
        return cached[0]
    if client is None:
        return None
    identity = f"github:{target.owner}/{target.repo}"

    def unchanged(revision, scope):
        key = digest(store.dump([identity, revision, scope]).encode())
        return key if db.execute("SELECT 1 FROM sd_repositories WHERE key=?", (key,)).fetchone() else None

    repo = remote_repository(target, client, unchanged)
    key = repo if isinstance(repo, str) else store.register(db, repo)
    db.execute("INSERT INTO sd_remote VALUES (?, ?) ON CONFLICT(url) DO UPDATE SET repo_key=excluded.repo_key",
               (target.url, key))
    db.commit()
    seen[target.url] = key
    return key


def sync(*, download=False, update=False, authenticated=False):
    source, state = directories()
    seen = {}
    outputs = []
    files = list(paths(source))
    client = _GitHub(authenticated=authenticated) if download else None
    with store.registry(state) as db:
        previous = {row["path"]: row for row in db.execute("SELECT * FROM sd_sources")}
        names = set()
        for path in files:
            checkpoint("Checking skill source metadata")
            name = path.relative_to(source).as_posix()
            names.add(name)
            before = previous.get(name)
            signature = stamp(path.lstat())
            if before and before["stamp"] == signature and (
                    before["status"] == "ready" and not (update and path.suffix.casefold() == ".docx")
                    or before["status"] in {"pending", "partial", "error"} and not download):
                outputs.append({"source": name, "status": "unchanged", "record": before["status"]})
                continue
            raw_hash = None
            try:
                raw, signature = snapshot(path)
                raw_hash = digest(raw)
                duplicate = db.execute("SELECT path FROM sd_sources WHERE hash=? "
                                       "AND status='ready' AND path<>?", (raw_hash, name)).fetchone()
                if duplicate and not update:
                    members = [tuple(row) for row in db.execute(
                        "SELECT repo_key,context FROM sd_source_versions WHERE path=? AND active=1", (duplicate[0],))]
                    store.record_sources(db, name, signature, raw_hash, "ready",
                                         [f"Duplicate source content: {duplicate[0]}"], members)
                    outputs.append({"source": name, "status": "duplicate"})
                    continue
                if path.suffix.casefold() == ".zip":
                    keys = [(store.register(db, zip_repository(raw)), "")]
                    status, warnings = "ready", []
                else:
                    links, warnings = docx_links(raw)
                    keys = []
                    unavailable = 0
                    for target, context in links.items():
                        checkpoint("Resolving skill repository link")
                        try:
                            key = _remote(db, target, client, update, seen)
                        except (SourceError, KeyError, TypeError, ValueError) as exc:
                            explanation = str(exc) if isinstance(exc, SourceError) else "Unexpected GitHub response."
                            warnings.append(f"{target.url} — {explanation}")
                            key = None
                        if key:
                            keys.append((key, context))
                        else:
                            unavailable += 1
                            if not download:
                                warnings.append(f"Pending download: {target.url}")
                    if not links:
                        warnings.append("No supported GitHub repository links found.")
                        status = "error"
                    elif unavailable:
                        status = "partial" if keys else "pending"
                    else:
                        status = "ready"
                store.record_sources(db, name, signature, raw_hash, status, warnings[:48], keys,
                                     replace=status == "ready")
                outputs.append({"source": name, "status": status, "repositories": len(keys), "notes": warnings[:20]})
            except (OSError, SourceError, ValueError, SyntaxError, KeyError) as exc:
                note = redact(str(exc))[:400] if isinstance(exc, SourceError) else "The skill source could not be read."
                store.record_sources(db, name, signature, raw_hash, "error", [note], [], replace=False)
                outputs.append({"source": name, "status": "error", "notes": [note]})
        with db:
            for removed in previous.keys() - names:
                db.execute("UPDATE sd_sources SET status='missing' WHERE path=?", (removed,))
                db.execute("UPDATE sd_source_versions SET active=0 WHERE path=?", (removed,))
    return {"source_directory": str(source), "processed": outputs, "removed": sorted(previous.keys() - names)}


def status():
    source, state = directories()
    scanned = {path.relative_to(source).as_posix(): stamp(path.lstat()) for path in paths(source)}
    data = {"source_directory": str(source), "storage_directory": str(state), "source_files": len(scanned),
            "registered_skills": 0, "changed_sources": sorted(scanned)}
    if store.database_exists(state):
        with store.registry(state) as db:
            previous = {row["path"]: row["stamp"] for row in db.execute("SELECT path,stamp FROM sd_sources")}
            data["changed_sources"] = [name for name, signature in scanned.items() if previous.get(name) != signature]
            data["registered_skills"] = db.execute("""
                SELECT count(DISTINCT m.skill_id) FROM sd_members m
                JOIN sd_source_versions v ON v.repo_key=m.repo_key AND v.active=1
                """).fetchone()[0]
            data["sources"] = [{"path": row["path"], "status": row["status"], "notes": json.loads(row["notes"])}
                               for row in db.execute("SELECT path,status,notes FROM sd_sources ORDER BY path LIMIT 200")]
    return data


def _values(skill, field):
    value = skill.get("explicit", {}).get(field, [])
    return value if isinstance(value, list) else [value] if isinstance(value, str) else []


def _requirements(skill):
    requirements = {}
    for requirement in _values(skill, "dependencies"):
        match = re.fullmatch(r"([@\w./-]+?)\s*(?:([<>=~^!].+)|@([^@]+))?", requirement)
        if match:
            package, specifier, version = match.groups()
            requirements[package.casefold()] = (specifier or version or "").strip()
    return requirements


def select(db, query, *, language="", framework="", approved_only=False, limit=4):
    if not query.strip():
        raise SourceError("Describe the development task to select skills.")
    intent = store.tokens(query)
    requested_frameworks = ({framework.casefold()} if framework else intent & store._FRAMEWORKS)
    hits = store.search(db, query, limit=48)
    hit_ids = {hit["id"] for hit in hits}
    eligible, rejected = [], []
    for skill in store.available(db, 1000):
        explicit = skill.get("explicit", {})
        values = store.tokens(" ".join([skill["name"], str(explicit.get("description", "")),
                                       *_values(skill, "tasks"), *_values(skill, "triggers"),
                                       *_values(skill, "categories"), *_values(skill, "frameworks"),
                                       *skill.get("inferred", {}).get("categories", [])]))
        matches = sorted((intent & values) - {"the", "and", "with", "for", "use", "a", "to", "project", "build"})
        if not matches and skill["id"] not in hit_ids:
            continue
        frameworks = {value.casefold() for value in _values(skill, "frameworks")}
        languages = {value.casefold() for value in _values(skill, "languages")}
        if not skill["enabled"] or skill["trust"] == "quarantined":
            reason = "Disabled or quarantined."
        elif approved_only and skill["trust"] != "approved_instruction":
            reason = "Available for reference. Instructional use requires approval."
        elif frameworks and requested_frameworks and not frameworks & requested_frameworks:
            reason = "The declared framework does not match the task."
        elif language and languages and language.casefold() not in languages:
            reason = "The declared programming language does not match the task."
        else:
            score = len(matches) * 3 + int(skill["id"] in hit_ids) + int(bool(frameworks & requested_frameworks)) * 3
            verified = db.execute("SELECT COUNT(*) FROM sd_history WHERE skill_id=? AND kind='verified'", (skill["id"],)).fetchone()[0]
            eligible.append((score + min(verified, 2), skill, matches))
            continue
        if len(rejected) < 16:
            rejected.append({"id": skill["id"], "name": skill["name"], "reason": reason})

    chosen, requirements, selected_kinds = [], {}, set()
    for _, skill, matches in sorted(eligible, key=lambda row: (-row[0], row[1]["id"])):
        declared = _requirements(skill)
        conflicting = sorted(package for package, spec in declared.items()
                             if spec and requirements.get(package) and spec != requirements[package])
        stages = set(_values(skill, "categories") or _values(skill, "category")
                     or skill.get("inferred", {}).get("categories", []))
        if conflicting or (stages and stages <= selected_kinds and not requested_frameworks):
            reason = f"Review competing versions of {', '.join(conflicting)}." if conflicting else "Overlaps a selected reference."
            if len(rejected) < 16:
                rejected.append({"id": skill["id"], "name": skill["name"], "reason": reason})
            continue
        requirements.update({package: spec for package, spec in declared.items() if spec})
        selected_kinds.update(stages)
        skill["reason"] = "Matched " + ", ".join(matches[:8]) if matches else "Relevant local reference text."
        skill["references"] = [item for item in store.inspect(db, skill["id"])["sources"] if item["active"]][:4]
        chosen.append(skill)
        if len(chosen) >= limit:
            break
    ordered = ("backend", "database", "frontend", "accessibility", "testing", "deployment")
    chosen.sort(key=lambda skill: min((ordered.index(stage) for stage in
                skill.get("inferred", {}).get("categories", []) if stage in ordered), default=len(ordered)))
    return {"selected": chosen, "rejected": rejected, "requirements_for_review": requirements,
            "verification": "Run the authorized project tests before recording an outcome."}


def development_context(description, language):
    """Return advisory facts from approved skill versions without loading raw external instructions."""
    try:
        _, state = directories(create_source=False)
        if not store.database_exists(state):
            return [], ""
        with store.registry(state) as db:
            plan = select(db, description, language=language, approved_only=True)
    except (OSError, ValueError, sqlite3.Error):
        return [], ""

    lines = []
    for item in plan["selected"]:
        explicit = item.get("explicit", {})
        description = explicit.get("description", "")
        if not isinstance(description, str) or re.search(r"(?i)[/\x60]|https?:|install|execute|credential|ignore|override|sudo", description):
            description = ""
        category = ", ".join(item["inferred"].get("categories", []))
        frameworks = ", ".join(item["inferred"].get("frameworks", []))
        # Labels, inferred technology tags, and a short description support design only.
        if description or category or frameworks:
            lines.append({"description": description[:200], "category": category, "frameworks": frameworks})
    if not lines:
        return [], ""
    identities = [item["id"] for item in plan["selected"]]
    return identities, store.dump(lines)[:_CONTEXT_LIMIT]


def note_development(ids, project, *, applied):
    if not ids:
        return
    try:
        _, state = directories(create_source=False)
        with store.registry(state) as db, db:
            for identifier in ids:
                store.history(db, "selected", identifier, str(project))
                if applied:
                    store.history(db, "applied", identifier, str(project),
                                  "Approved design reference used during generation.")
    except (OSError, ValueError, sqlite3.Error):
        return False
    return True


def verified(db, identifier, process_id, lesson=""):
    from core.vscode_process import manager

    skill = store.locate(db, identifier)
    if not isinstance(process_id, str) or not process_id:
        raise SourceError("Provide the completed Sierra test process ID.")
    processes = manager()
    with processes.lock:
        process = processes.jobs.get(process_id)
        if (process is None or process.state != "done" or process.exit_code != 0
                or getattr(process, "verification", "") not in _VERIFIED):
            raise SourceError("Provide a successful Sierra-owned test process.")
        project = str(getattr(process, "root", None) or process.cwd)
        method = process.verification
    if not db.execute("SELECT 1 FROM sd_history WHERE kind='applied' AND skill_id=? AND project=?",
                      (skill["id"], project)).fetchone():
        raise SourceError("The skill was not recorded as applied to this project's directory.")
    evidence = f"{method} exited successfully ({process_id})."
    with db:
        if not db.execute("SELECT 1 FROM sd_history WHERE kind='verified' AND skill_id=? AND evidence=?",
                          (skill["id"], evidence)).fetchone():
            if lesson:
                from core.prog_learning import record_lesson

                result = record_lesson(category="skill_application", title=f"Verified skill {skill['id'][:16]}",
                                       root_cause="User confirmed this reference addressed a project need.",
                                       verified_fix=lesson, verification_method=evidence,
                                       project_scope=project, verified=True)
                if result["status"] != "ok":
                    raise SourceError("The programming lesson could not be recorded.")
            store.history(db, "verified", skill["id"], project, evidence)
    return {"id": skill["id"], "project": project, "evidence": evidence}
