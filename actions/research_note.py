"""Find and reopen locally saved Sierra research notes."""
from datetime import date, timedelta
from pathlib import Path
import re

from core.local_data import RESEARCH_DIR


def _resolve_date(value: str) -> date | None:
    value = value.strip().lower()
    if value == "today":
        return date.today()
    if value == "yesterday":
        return date.today() - timedelta(days=1)
    return date.fromisoformat(value) if value else None


def research_note(parameters: dict, player=None) -> str:
    action = parameters.get("action", "open")
    query = parameters.get("query", "").strip().casefold()
    filename = parameters.get("filename", "").strip()
    if action not in {"list", "open"}:
        return "Use list or open for saved research notes."
    try:
        day = _resolve_date(parameters.get("date", ""))
    except ValueError:
        return "Use today, yesterday, or a date in YYYY-MM-DD format."

    directory = RESEARCH_DIR
    matches = []
    for path in sorted(directory.glob("*.md"), reverse=True):
        if filename and path.name != filename:
            continue
        if path.is_symlink() or not path.is_file():
            continue
        if not re.fullmatch(r"\d{8}-\d{6}-[\w-]+\.md", path.name):
            continue
        if day and not path.name.startswith(day.strftime("%Y%m%d") + "-"):
            continue
        try:
            with path.open(encoding="utf-8") as file:
                heading = file.readline(500).strip().removeprefix("# ").strip()
        except (OSError, UnicodeError):
            continue
        if all(word in heading.casefold() for word in query.split()):
            matches.append((path, heading or path.stem))
        if len(matches) == 12:
            break

    if not matches:
        return "No saved research notes matched."
    if action == "list" or (len(matches) > 1 and (day or query) and not filename):
        listing = "\n".join(
            f"- {title} — {path.name}" for path, title in matches
        )
        return "Matching research notes:\n" + listing

    path, title = matches[0]
    try:
        with path.open(encoding="utf-8") as file:
            note = file.read(100_001)
    except (OSError, UnicodeError):
        return "The saved research note could not be read."
    if len(note) > 100_000:
        note = note[:100_000] + "\n\n[Preview truncated; the full note is in the saved file.]"
    if player:
        player.show_content(f"RESEARCH — {title}", f"Saved to: {path}\n\n{note}")
    return f"Opened saved research note: {title}. File: {path}"


TOOL = {
    "name": "research_note",
    "description": "List or reopen saved research notes. Use for follow-ups like yesterday's research, the latest research, or a note on a topic.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["list", "open"]},
            "query": {"type": "STRING", "description": "Optional words from the note topic."},
            "date": {"type": "STRING", "description": "today, yesterday, or YYYY-MM-DD."},
            "filename": {"type": "STRING", "description": "Exact filename returned by list."},
        },
        "required": ["action"],
    },
    "handler": research_note,
}
