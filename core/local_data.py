"""Persistent desktop storage for Sierra's conversations and user files."""

import os
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from core._test_isolation import bootstrap_if_testing

bootstrap_if_testing()
DATA_DIR = Path(os.environ["SIERRA_DATA_DIR"]) if os.environ.get("SIERRA_DATA_DIR") else (Path.home() / "Desktop" / "Sierra Data")
MEMORY_FILE = DATA_DIR / "Memory" / "long_term.json"
RESEARCH_DIR = DATA_DIR / "Research"
MY_FILES = DATA_DIR / "My Files"
GIVEN_DATA = DATA_DIR / "Given Data"
DOWNLOADS_DIR = DATA_DIR / "Downloads"
HISTORY_FILE = DATA_DIR / "Conversations" / "history.sqlite3"


def projects_directory() -> Path:
    return DATA_DIR / "Projects"


def create_project_directory(name: str) -> Path:
    """Reserve a fresh, named directory for a locally created project."""
    name = name.strip() if isinstance(name, str) else ""
    if (not name or name in {".", ".."} or name.endswith(".") or len(name.encode("utf-8")) > 200
            or any(character in '<>:"/\\|?*' or ord(character) < 32 for character in name)):
        raise ValueError("Choose a project name without path separators or special filename characters.")

    root = projects_directory()
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    if DATA_DIR.is_symlink():
        raise ValueError("Sierra Data must be a local directory.")
    root.mkdir(mode=0o700, exist_ok=True)
    if root.is_symlink():
        raise ValueError("The Sierra Data Projects folder must be a local directory.")
    root = root.resolve(strict=True)
    for index in range(1, 1001):
        candidate = root / (name if index == 1 else f"{name}-{index}")
        try:
            candidate.mkdir(mode=0o700)
        except FileExistsError:
            continue
        return candidate
    raise FileExistsError("Too many projects share that name. Choose a different project name.")


def prepare(project: Path) -> None:
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    for directory in (MEMORY_FILE.parent, RESEARCH_DIR, MY_FILES, DOWNLOADS_DIR, HISTORY_FILE.parent):
        directory.mkdir(parents=True, exist_ok=True)

    marker = DATA_DIR / ".project-data-imported"
    if not marker.exists():
        old_memory = project / "memory" / "long_term.json"
        if old_memory.is_file() and not MEMORY_FILE.exists():
            shutil.copy2(old_memory, MEMORY_FILE)
        for note in (project / "research_notes").glob("*.md"):
            destination = RESEARCH_DIR / note.name
            if note.is_file() and not note.is_symlink() and not destination.exists():
                shutil.copy2(note, destination)
        marker.touch()
    with sqlite3.connect(HISTORY_FILE) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY, saved_at TEXT NOT NULL,
                role TEXT NOT NULL, text TEXT NOT NULL
            )
        """)


def record(role: str, text: str) -> None:
    if not text or not text.strip():
        return
    try:
        with sqlite3.connect(HISTORY_FILE) as db:
            db.execute(
                "INSERT INTO messages (saved_at, role, text) VALUES (?, ?, ?)",
                (datetime.now().astimezone().isoformat(timespec="seconds"), role, text),
            )
    except sqlite3.Error as exc:
        print(f"[Local data] Could not save conversation: {exc}")



# Serialize live-turn writes in submission order without blocking audio.
_live_history_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sierra-history")


def record_live(role: str, text: str) -> None:
    _live_history_writer.submit(record, role, text)

def history(query: str = "") -> str:
    with sqlite3.connect(HISTORY_FILE) as db:
        rows = db.execute(
            """SELECT saved_at, role, substr(text, 1, 1000) FROM messages
               WHERE instr(lower(text), lower(?)) > 0 OR ? = ''
               ORDER BY id DESC LIMIT 12""",
            (query, query),
        ).fetchall()
    if not rows:
        return "No saved conversation entries matched."
    return "\n\n".join(f"{stamp} · {role}: {text}" for stamp, role, text in reversed(rows))


def user_file(name: str) -> Path:
    relative = Path(name)
    roots = (MY_FILES, GIVEN_DATA)
    if relative.parts and relative.parts[0] == GIVEN_DATA.name:
        roots = (GIVEN_DATA,)
        relative = Path(*relative.parts[1:])

    for root in roots:
        path = (root / relative).resolve()
        if path.is_relative_to(root.resolve()) and path.is_file():
            return path
    raise ValueError("Choose an existing file from My Files or Given Data in Desktop/Sierra Data.")


def searchable_name(name: str) -> str:
    return "".join(character for character in name.casefold() if character.isalnum())


def matching_user_files(query: str = "") -> list[str]:
    keyword = searchable_name(query)
    given_prefix = searchable_name(GIVEN_DATA.name)
    directories = (GIVEN_DATA,) if keyword.startswith(given_prefix) else (GIVEN_DATA, MY_FILES)
    files = []
    for directory in directories:
        root = directory.resolve()
        matches = []
        for path in root.rglob("*"):
            relative = path.relative_to(root)
            if any(part.startswith(".") for part in relative.parts):
                continue
            if not path.is_file() or not path.resolve().is_relative_to(root):
                continue
            listed = Path(directory.name) / relative if directory == GIVEN_DATA else relative
            if keyword in searchable_name(str(listed)):
                matches.append(str(listed))
        files.extend(sorted(matches))
    return files


def find_user_file(query: str) -> Path:
    try:
        return user_file(query)
    except ValueError:
        if not searchable_name(query):
            raise ValueError("Provide a document title or path from Given Data or My Files.") from None
    matches = matching_user_files(query)
    if len(matches) == 1:
        return user_file(matches[0])
    if matches:
        raise ValueError("Matching documents. Choose one of these paths:\n" + "\n".join(matches[:100]))
    raise ValueError("No matching document in Given Data or My Files.")
