"""Local, single-user task demo. Data is discarded when the process stops."""

import json
from pathlib import Path
import sqlite3

base = Path(__file__).parent


def database():
    db = sqlite3.connect(":memory:")
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("BEGIN;\n" + (base / "schema.sql").read_text() + "\nCOMMIT;")
    return db


db = database()


def application(env, respond):
    def reply(status, data):
        respond(status, [("Content-Type", "application/json"), ("Cache-Control", "no-store")])
        return [json.dumps(data).encode()]

    path, method = env["PATH_INFO"], env["REQUEST_METHOD"]
    if path == "/" and method == "GET":
        respond("200 OK", [("Content-Type", "text/html; charset=utf-8"),
                           ("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")])
        return [(base / "index.html").read_bytes()]
    if path == "/client.js" and method == "GET":
        respond("200 OK", [("Content-Type", "text/javascript")])
        return [(base / "client.js").read_bytes()]
    if path == "/health" and method == "GET":
        return reply("200 OK", {"ready": db.execute("SELECT 1").fetchone()[0] == 1})
    if path != "/api/v1/tasks":
        return reply("404 Not Found", {})
    if method == "GET":
        rows = db.execute("SELECT id,title FROM tasks WHERE list_id=1 ORDER BY id DESC LIMIT 50")
        return reply("200 OK", [{"id": key, "title": title} for key, title in rows])
    if method != "POST":
        return reply("405 Method Not Allowed", {})
    try:
        size = int(env.get("CONTENT_LENGTH") or 0)
        if not 0 < size <= 1024 or env.get("CONTENT_TYPE") != "application/json":
            raise ValueError
        payload = json.loads(env["wsgi.input"].read(size))
        if not isinstance(payload, dict) or set(payload) != {"title"} or not isinstance(payload["title"], str):
            raise ValueError
        title = payload["title"].strip()
        if not 1 <= len(title) <= 80 or "\x00" in title:
            raise ValueError
        title.encode()
    except (ValueError, RecursionError):
        return reply("400 Bad Request", {"error": "Provide a short task title."})
    with db:
        key = db.execute("INSERT INTO tasks(list_id,title) VALUES (1,?)", (title,)).lastrowid
    return reply("201 Created", {"id": key, "title": title})
