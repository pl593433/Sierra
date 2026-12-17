"""Skill manifest validation, SemVer dependency resolution, local import, and versioned lifecycle."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any

from core import skill_registry as store
from core.security_policy import ThreatLevel, scan_prompt_injection, validate_safe_path
from core.skill_sources import digest

_SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_DEP_SPEC = re.compile(r"^([a-zA-Z0-9_.-]+)\s*(?:(>=|<=|==|>|<|\^)\s*(\d+\.\d+\.\d+))?$")
_UNSAFE_SCRIPT = re.compile(r"(?im)curl[^\n|]*\|\s*(?:ba|z)?sh\b|\brm\s+-[a-z]*r[a-z]*f\b|\bsudo\s+|\b(?:eval|exec)\s*\(")


def parse_semver(version: str) -> tuple[int, int, int]:
    match = _SEMVER.fullmatch(str(version or "").strip())
    if not match:
        raise ValueError(f"Invalid semantic version: {version!r}")
    return int(match[1]), int(match[2]), int(match[3])


def satisfies_constraint(version: str, constraint: str) -> bool:
    if not constraint:
        return True
    v = parse_semver(version)
    match = re.fullmatch(r"(>=|<=|==|>|<|\^)?\s*(\d+\.\d+\.\d+)", constraint.strip())
    if not match:
        return False
    op = match[1] or "=="
    target = parse_semver(match[2])
    if op == "==":
        return v == target
    if op == ">=":
        return v >= target
    if op == "<=":
        return v <= target
    if op == ">":
        return v > target
    if op == "<":
        return v < target
    if op == "^":
        return v[0] == target[0] and v >= target
    return False


@dataclass(frozen=True, slots=True)
class SkillManifest:
    name: str
    version: str
    description: str
    dependencies: dict[str, str]
    trust: str = "reference_only"


def validate_skill_manifest(manifest: dict[str, Any], body: str = "") -> SkillManifest:
    if not isinstance(manifest, dict):
        raise ValueError("Skill manifest must be a JSON object.")
    name = str(manifest.get("name") or "").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{2,64}", name):
        raise ValueError("Invalid skill name.")
    version = str(manifest.get("version") or "1.0.0").strip()
    parse_semver(version)
    description = str(manifest.get("description") or "").strip()
    if not description:
        raise ValueError("Skill description is required.")
    raw_deps = manifest.get("dependencies") or {}
    if not isinstance(raw_deps, dict):
        raise ValueError("Skill dependencies must map package name to SemVer constraint.")
    deps: dict[str, str] = {}
    for dep_name, constraint in raw_deps.items():
        if not isinstance(dep_name, str) or not isinstance(constraint, str):
            raise ValueError("Invalid dependency specification.")
        if constraint and not re.fullmatch(r"(?:>=|<=|==|>|<|\^)?\s*\d+\.\d+\.\d+", constraint.strip()):
            raise ValueError(f"Unsupported SemVer constraint {constraint!r} for {dep_name}.")
        deps[dep_name.strip()] = constraint.strip()

    combined = f"{name}\n{description}\n{body}"
    scan = scan_prompt_injection(combined)
    if not scan.is_clean and scan.threat_level in {ThreatLevel.HIGH, ThreatLevel.CRITICAL}:
        raise ValueError("Skill rejected by prompt-injection security validation.")
    if _UNSAFE_SCRIPT.search(combined):
        raise ValueError("Skill rejected due to unsafe shell/eval pattern.")
    if re.search(r"\b(?:place|execute)\s+(?:live\s+)?(?:orders?|trades?)\b", combined, re.I):
        raise ValueError("Skill rejected by financial read-only policy.")

    return SkillManifest(name=name, version=version, description=description[:300], dependencies=deps)


def resolve_dependencies(manifests: list[SkillManifest]) -> list[SkillManifest]:
    """Topologically resolve skill dependencies and reject missing/conflicting versions or cycles."""
    by_name: dict[str, SkillManifest] = {}
    for m in manifests:
        prev = by_name.get(m.name)
        if prev is None or parse_semver(m.version) > parse_semver(prev.version):
            by_name[m.name] = m

    ordered: list[SkillManifest] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(name: str) -> None:
        if name in visited:
            return
        if name in visiting:
            raise ValueError(f"Circular skill dependency detected involving '{name}'.")
        manifest = by_name.get(name)
        if manifest is None:
            raise ValueError(f"Missing required skill dependency '{name}'.")
        visiting.add(name)
        for dep, constraint in manifest.dependencies.items():
            target = by_name.get(dep)
            if target is None:
                raise ValueError(f"Skill '{name}' requires missing dependency '{dep}'.")
            if not satisfies_constraint(target.version, constraint):
                raise ValueError(
                    f"Skill '{name}' requires '{dep} {constraint}', found {target.version}."
                )
            visit(dep)
        visiting.remove(name)
        visited.add(name)
        ordered.append(manifest)

    for skill_name in sorted(by_name.keys()):
        visit(skill_name)
    return ordered


class SkillLifecycleManager:
    """Import, upgrade, enable/disable, and rollback local skills inside Sierra's existing SQLite registry."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = Path(state_dir)

    def import_local_skill(self, bundle_dir: Path, *, allowed_roots: list[Path] | None = None) -> dict[str, Any]:
        roots = allowed_roots or [bundle_dir.parent]
        safe_dir = validate_safe_path(bundle_dir, roots)
        manifest_path = validate_safe_path(safe_dir / "manifest.json", [safe_dir])
        doc_path = validate_safe_path(safe_dir / "SKILL.md", [safe_dir])
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        body = doc_path.read_text(encoding="utf-8")
        validated = validate_skill_manifest(raw_manifest, body)

        skill_id = digest(f"{validated.name}:{validated.version}".encode())
        repo_key = digest(f"local-skill:{validated.name}:{validated.version}".encode())
        meta = {
            "kind": "agent_skill",
            "explicit": {"name": validated.name, "version": validated.version,
                         "description": validated.description,
                         "dependencies": [f"{k} {v}".strip() for k, v in validated.dependencies.items()]},
            "inferred": {"categories": [], "frameworks": []},
            "audit": [],
            "license": str(raw_manifest.get("license") or ""),
            "code_reuse": "reference_only",
        }
        with store.registry(self.state_dir) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO sd_repositories VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (repo_key, f"local:{validated.name}", validated.version, "", "local", "user", meta["license"], 0),
            )
            # Disable prior versions of the same skill name on upgrade while keeping rollback history.
            for row in db.execute("SELECT id, metadata FROM sd_skills WHERE name=? AND id!=?", (validated.name, skill_id)):
                db.execute("UPDATE sd_skills SET enabled=0 WHERE id=?", (row["id"],))
            db.execute(
                "INSERT OR REPLACE INTO sd_skills(id, name, metadata, doc, trust, enabled) VALUES (?, ?, ?, ?, ?, 1)",
                (skill_id, validated.name, store.dump(meta), body[:8000], "reference_only"),
            )
            db.execute("INSERT OR IGNORE INTO sd_members VALUES (?, ?, ?, ?)", (repo_key, skill_id, "SKILL.md", ""))
            store.history(db, "imported", skill_id, validated.name, f"version={validated.version}")
        return {"status": "ok", "id": skill_id, "name": validated.name, "version": validated.version}

    def rollback_version(self, skill_name: str, target_version: str) -> dict[str, Any]:
        parse_semver(target_version)
        target_id = digest(f"{skill_name}:{target_version}".encode())
        with store.registry(self.state_dir) as db, db:
            target = db.execute("SELECT id FROM sd_skills WHERE id=? AND name=?", (target_id, skill_name)).fetchone()
            if target is None:
                raise ValueError(f"Version {target_version} of skill '{skill_name}' is not installed.")
            db.execute("UPDATE sd_skills SET enabled=0 WHERE name=?", (skill_name,))
            db.execute("UPDATE sd_skills SET enabled=1 WHERE id=?", (target_id,))
            store.history(db, "rollback", target_id, skill_name, f"version={target_version}")
        return {"status": "ok", "name": skill_name, "active_version": target_version}


__all__ = [
    "SkillLifecycleManager",
    "SkillManifest",
    "parse_semver",
    "resolve_dependencies",
    "satisfies_constraint",
    "validate_skill_manifest",
]
