"""Choose one bounded task focus in the current ASDE session, without a second model call."""

from pathlib import Path
import re

_RULES = (
    ("testing", r"(^|/)(tests?/|test_)|\.test\.|_test\.", "Derive success, rejection and boundary cases from acceptance criteria."),
    ("database", r"\.sql|migration|schema", "Use transactions, constraints, indexed relationships and synthetic data."),
    ("mobile", r"\.dart|\.kt|android|ios", "Handle lifecycle changes, accessible controls and offline state."),
    ("desktop", r"\.swift|electron|tkinter|pyside", "Separate window state, local settings and work off the UI thread."),
    ("frontend", r"\.(html|css|jsx|tsx|vue|svelte)|frontend", "Use design tokens, responsive spacing, keyboard focus, reduced motion and loading, error and empty states."),
    ("api", r"openapi|graphql|\bapi\b|endpoint", "Preserve versioned contracts and test validation, error codes and authorization."),
    ("security", r"security|authenticat|authoriz", "Enforce least privilege and validate input at trust boundaries."),
    ("performance", r"profil|optim[iy]|performance", "Use a measured baseline and preserve an equivalent workload."),
    ("devops", r"\.ya?ml|container|pipeline", "Keep configuration local, least-privileged and disabled until authorized."),
    ("documentation", r"\.md|documentation", "Document setup, verification, rollback and untested prerequisites."),
    ("review", r"refactor|migrat|moderni", "Preserve public interfaces, test compatibility and minimize changed lines."),
    ("backend", r".", "Separate domain logic from transport and handle invalid requests explicitly."),
)


def task_focus(session, task, failure):
    from core.skill_engine import development_context

    query = " ".join(task["files"]) + " " + task["objective"]
    if failure:
        role, advice = "debugging", "Use the actual failure evidence. Correct the cause without altering tests."
    else:
        role, advice = next((role, advice) for role, pattern, advice in _RULES if re.search(pattern, query, re.I))
    languages = {Path(path).suffix for path in task["files"]}
    language = {".py": "python", ".ts": "typescript", ".js": "javascript", ".dart": "dart",
                ".swift": "swift"}.get(next(iter(languages)), "") if len(languages) == 1 else ""
    # Recheck approval for each task, including resumed sessions. Never replay persisted skill text.
    ids, guidance = development_context(f"{role} {query[:400]} {session['request'][:600]}", language)
    session.setdefault("roles", {})[task["id"]] = {"role": role, "skills": ids}
    session["skills"] = list(dict.fromkeys([*session["skills"], *ids]))
    return {"role": role, "guidance": advice}, guidance
