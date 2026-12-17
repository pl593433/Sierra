"""Local task journal and transactional notification outbox for the desktop process."""
from contextlib import contextmanager
import json
import sqlite3
from threading import RLock
import time

from core.security_policy import redact_secrets


class Activity:
    def __init__(self, path, clock=time.time):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError("Activity storage must use a local directory and database.")
        self.clock = clock
        self.lock = RLock()
        self.signal = lambda: None
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=2)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS jobs(
                id INTEGER PRIMARY KEY, kind TEXT, state TEXT, stage TEXT, percent INTEGER,
                priority INTEGER, dependencies TEXT, resume TEXT, updated REAL);
            CREATE TABLE IF NOT EXISTS commitments(
                id TEXT PRIMARY KEY, trigger TEXT, created REAL, expires REAL, status TEXT,
                policy TEXT, coverage TEXT, checked REAL);
            CREATE TABLE IF NOT EXISTS notices(
                id TEXT PRIMARY KEY, owner TEXT, title TEXT, body TEXT, speech TEXT,
                priority INTEGER, created REAL, ack REAL, until REAL);
            CREATE TABLE IF NOT EXISTS deliveries(
                notice TEXT, channel TEXT, state TEXT, attempts INTEGER, due REAL, receipt REAL,
                PRIMARY KEY(notice,channel));
            CREATE INDEX IF NOT EXISTS due_delivery ON deliveries(state,due);
            CREATE INDEX IF NOT EXISTS recent_notice ON notices(created);
            UPDATE deliveries SET state='pending',due=0 WHERE state='sending';
        """)

    @contextmanager
    def transaction(self):
        with self.lock, self.db:
            yield self.db

    def rows(self, sql, *args):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def monitoring_gap(self, reason):
        for row in self.pending():
            if row["status"] == "waiting" and row["id"].startswith(("level:", "strategy:", "intel:")):
                if row["coverage"].startswith("scheduled closed"):
                    continue
                self.watch(row["id"], row["trigger"], "gap · " + reason,
                           expires=row["expires"], repeat=row["policy"] == "repeat")

    def _register(self, db, key, trigger, expires=None, policy="once", coverage=""):
        db.execute("""INSERT OR IGNORE INTO commitments VALUES(?,?,?,?,'waiting',?,?,?)""",
                   (key, redact_secrets(trigger), self.clock(), expires, policy, coverage, self.clock()))

    def watch(self, key, trigger, coverage, *, expires=None, state="waiting", repeat=False):
        """Reconcile authoritative monitor state. Only alert on health transitions."""
        with self.transaction() as db:
            self._register(db, key, trigger, expires, "repeat" if repeat else "once", coverage="")
            prior = db.execute("SELECT * FROM commitments WHERE id=?", (key,)).fetchone()
            if prior["status"] in ("pending", "delivered", "acknowledged") and not repeat:
                return
            if (prior["coverage"] == coverage and prior["status"] == state and prior["trigger"] == trigger
                    and prior["expires"] == expires):
                return
            db.execute("""UPDATE commitments SET coverage=?,status=?,checked=?,trigger=?,expires=?
                          WHERE id=?""", (coverage, state, self.clock(), redact_secrets(trigger), expires, key))
            trouble = ("disconnected", "stale", "unavailable", "gap")
            if state == "waiting" and coverage.startswith(trouble) and not prior["coverage"].startswith(coverage.split()[0]):
                self._post(db, f"loss:{key}:{coverage.split()[0]}:{self.clock()}", key, "Monitoring interrupted",
                           f"{trigger} · {coverage}", "Monitoring coverage interrupted. Check the dashboard.", 2, self.clock()+300)
            elif state == "waiting" and prior["coverage"].startswith(trouble) and coverage.startswith("verified"):
                self._post(db, f"restored:{key}:{self.clock()}", key, "Monitoring recovered",
                           f"{trigger} · {coverage}", "", 1, self.clock()+300)
        self.signal()

    def reconcile(self, prefix, keys):
        for row in self.rows("SELECT id,expires FROM commitments WHERE status='waiting' AND id LIKE ?", prefix+"%"):
            if row["id"] not in keys:
                state = "expired" if row["expires"] and row["expires"] <= self.clock() else "inactive"
                with self.transaction() as db:
                    db.execute("UPDATE commitments SET status=? WHERE id=? AND status='waiting'", (state, row["id"]))

    def _post(self, db, key, owner, title, body, speech, priority, until=None):
        created = self.clock()
        if not db.execute("INSERT OR IGNORE INTO notices VALUES(?,?,?,?,?,?,?,NULL,?)",
                          (key, owner, title, redact_secrets(body), redact_secrets(speech), priority, created, until)).rowcount:
            return
        channels = ["dashboard"] if priority == 0 else ["dashboard", "desktop"]
        if speech and priority:
            channels.append("voice")
        db.executemany("INSERT INTO deliveries VALUES(?,?,'pending',0,?,NULL)",
                       [(key, channel, created) for channel in channels])
        if key == owner:
            db.execute("UPDATE commitments SET status='pending' WHERE id=?", (owner,))

    def post(self, key, title, body, speech="", *, priority=1, owner=None, until=None):
        with self.transaction() as db:
            self._post(db, key, owner or key, title, body, speech, priority, until)
        self.signal()

    def save_job(self, job):
        from core.background_tasks import ACTIVE
        key = f"task:{job.id}"
        active = job.status in ACTIVE
        stage = job.stage if job.kind not in {"whatsapp_personal", "x_personal"} else job.status
        with self.transaction() as db:
            db.execute("INSERT OR REPLACE INTO jobs VALUES(?,?,?,?,?,?,?,?,?)",
                       (job.id, job.kind, job.status, redact_secrets(stage)[:160], job.percent,
                        job.priority, json.dumps(job.dependencies),
                        job.resume if active and not job.committing else None, self.clock()))
            label = f"Task {job.id} · {job.kind.replace('_', ' ')}"
            self._register(db, key, label + " ends")
            if not active:
                state = "blocked" if job.status == "incomplete" else job.status
                self._post(db, key, key, f"Task {state}", f"{label} · {stage}",
                           f"Task {job.id} {state}." if state != "cancelled" else "", 1, self.clock()+3600)
        if not active:
            self.signal()

    def due(self):
        return self.rows("""SELECT n.*,d.channel,d.attempts FROM deliveries d JOIN notices n ON n.id=d.notice
            WHERE d.state='pending' AND d.due<=? AND n.ack IS NULL
            ORDER BY n.priority DESC,n.created LIMIT 64""", self.clock())

    def claim(self, item):
        with self.transaction() as db:
            return bool(db.execute("""UPDATE deliveries SET state='sending',attempts=attempts+1
                WHERE notice=? AND channel=? AND state='pending' AND due<=?""",
                (item["id"], item["channel"], self.clock())).rowcount)

    def finish(self, item, ok):
        now = self.clock()
        with self.transaction() as db:
            db.execute("""UPDATE deliveries SET state=?,due=?,receipt=?
                WHERE notice=? AND channel=? AND state='sending'""",
                ("delivered" if ok else "pending", now + min(300, 2**min(9, item["attempts"]+1)),
                 now if ok else None, item["id"], item["channel"]))
            if ok:
                db.execute("UPDATE commitments SET status='delivered' WHERE id=? AND status='pending'", (item["id"],))

    def defer(self, item, seconds=10, *, state="pending"):
        with self.transaction() as db:
            db.execute("UPDATE deliveries SET state=?,due=? WHERE notice=? AND channel=? AND state='pending'",
                       (state, self.clock()+seconds, item["id"], item["channel"]))

    def acknowledge(self, key):
        with self.transaction() as db:
            db.execute("UPDATE notices SET ack=? WHERE id=? AND ack IS NULL", (self.clock(), key))
            db.execute("UPDATE deliveries SET state='acknowledged' WHERE notice=? AND state IN ('pending','sending')", (key,))
            db.execute("UPDATE commitments SET status='acknowledged' WHERE id=? AND status IN ('pending','delivered')", (key,))

    def deadline(self):
        rows = self.rows("SELECT MIN(due) AS due FROM deliveries WHERE state='pending'")
        due = rows[0]["due"]
        return max(.1, min(30, due-self.clock())) if due is not None else 30

    def history(self):
        return self.rows("""SELECT n.*,group_concat(d.channel||' '||d.state||
                    CASE WHEN d.attempts>1 THEN ' ×'||d.attempts ELSE '' END, ' · ') AS delivery
                FROM notices n JOIN deliveries d ON n.id=d.notice GROUP BY n.id
                ORDER BY n.ack IS NULL DESC,n.created DESC""")

    def pending(self):
        return self.rows("SELECT * FROM commitments WHERE status IN ('waiting','pending') ORDER BY created DESC")

    def context(self):
        return self.rows("""SELECT id,kind,state,percent FROM jobs ORDER BY
            state IN ('queued','running','paused','waiting','cancelling') DESC,updated DESC LIMIT 10""")
