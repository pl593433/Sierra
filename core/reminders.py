"""Durable timed reminders for Sierra's desktop alert loop."""

from contextlib import closing, contextmanager
from datetime import datetime
import sqlite3
import time

from core.local_data import DATA_DIR

DATABASE = DATA_DIR / "Reminders" / "reminders.sqlite3"


@contextmanager
def database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATABASE)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY,
                message TEXT NOT NULL,
                due INTEGER NOT NULL,
                dispatched INTEGER,
                UNIQUE(message, due)
            )
        """)
        yield db


def save(message, due):
    if not message.strip():
        raise ValueError("Tell me what you want to be reminded about.")
    if due <= time.time():
        raise ValueError("That time has already passed. Say a future time for the reminder.")
    with database() as db:
        db.execute("INSERT OR IGNORE INTO reminders (message, due) VALUES (?, ?)", (message, due))
        return db.execute(
            "SELECT * FROM reminders WHERE message = ? AND due = ?", (message, due),
        ).fetchone()


def due_now():
    with database() as db:
        return db.execute("""
            SELECT * FROM reminders WHERE due <= ? AND dispatched IS NULL ORDER BY due, id
        """, (int(time.time()),)).fetchall()


def mark_dispatched(identifier):
    with database() as db:
        db.execute("UPDATE reminders SET dispatched = ? WHERE id = ?", (int(time.time()), identifier))


def latest():
    with database() as db:
        return db.execute("SELECT * FROM reminders ORDER BY id DESC LIMIT 10").fetchall()


def local_time(epoch):
    return datetime.fromtimestamp(epoch).astimezone().strftime("%d %b %Y, %I:%M:%S %p %Z")


def describe(row):
    if row["dispatched"] is not None:
        status = f"handed to the notification queue at {local_time(row['dispatched'])}"
    elif row["due"] <= time.time():
        status = "due, awaiting delivery"
    else:
        status = "scheduled"
    return f"Reminder #{row['id']} · {row['message']} · due {local_time(row['due'])} · {status}"


def pending():
    with database() as db:
        return db.execute("SELECT * FROM reminders WHERE dispatched IS NULL ORDER BY due").fetchall()
