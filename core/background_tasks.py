"""Bounded, optionally journalled work queues with an independent worker per active lane."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import count
from threading import Condition, Thread
import time
from typing import Callable

from core import runtime_metrics
from core.runtime_events import Event, EventKind

LONG_JOB_KINDS = frozenset({
    "asde", "web_search", "workflow_run", "agent_run", "skill_ingestion", "vscode_development", "prog_intelligence",
})


def foreground_progress_title(name, arguments):
    """Show a progress card only for tools explicitly doing substantial work."""
    if name == "web_search" and arguments.get("mode") == "research" and not arguments.get("items"):
        return "Research"
    if name == "dev_agent":
        return "Develop project"
    if name == "prog_intelligence" and isinstance(arguments.get("operation"), str):
        return {
            "repo_analyze": "Analyze repository",
            "run_tests": "Run project tests",
        }.get(arguments.get("operation"))
    return None


ACTIVE = {"waiting", "queued", "paused", "running", "cancelling"}
FAILED_PREFIXES = (
    "No results", "Search failed", "Tool '", "Processing failed", "File not found", "No file",
    "Path is not", "Unsupported file", "Unknown file type", "Please provide", "AI analysis failed",
    "AI image analysis failed", "AI processing failed",
)


class TaskCancelled(Exception):
    pass


class TaskIncomplete(Exception):
    pass


@dataclass(frozen=True)
class TaskProgress:
    id: int
    title: str
    status: str
    stage: str
    percent: int


@dataclass
class Job:
    id: int
    kind: str
    title: str
    status: str = "queued"
    stage: str = "Waiting to start"
    result: str = ""
    committing: bool = False
    lane: str = "default"
    priority: int = 0
    ready_at: float = 0
    dependencies: tuple[int, ...] = ()
    deadline: float | None = None
    budget: float | None = None
    intent: str | None = None
    percent: int = 0
    correlation: str | None = None
    resume: str | None = None
    pause_requested: bool = False


_current_task = ContextVar("sierra_background_checkpoint", default=None)


_progress_range = ContextVar("sierra_background_progress_range", default=(0, 100))


@contextmanager
def progress_span(start, end):
    low, high = _progress_range.get()
    width = high - low
    token = _progress_range.set((low + width * start / 100, low + width * end / 100))
    try:
        yield
    finally:
        _progress_range.reset(token)


def checkpoint(stage: str, *, final: bool = False, percent: int | None = None) -> None:
    update = _current_task.get()
    if update:
        if percent is not None:
            low, high = _progress_range.get()
            percent = round(low + (high - low) * max(0, min(100, percent)) / 100)
        update(stage, final, percent)


def _completion(result):
    if isinstance(result, dict):
        status = result.get("status", result.get("stage"))
        if status in ("error", "failed", "denied", "unavailable"):
            return "failed"
        if status in ("incomplete", "blocked", "partial", "pending", "paused", "confirmation_pending", "awaiting_confirmation"):
            return "incomplete"
        if status == "cancelled":
            return status
        if status in ("queued", "running") or result.get("task_id") and status != "done":
            return "delegated"
        result = result.get("message") or result.get("result") or ("Done" if status == "ok" else "")
    if not result or isinstance(result, str) and result.startswith(
        FAILED_PREFIXES + ("Could not", "Failed", "Access denied", "Permission denied", "Unknown tool", "No recent folder")
    ):
        return "failed"
    if isinstance(result, str):
        if result == "Task cancelled.":
            return "cancelled"
        if "[CONFIRMATION_PENDING]" in result:
            return "incomplete"
        if result.startswith("Task ") and " queued:" in result:
            return "delegated"
    return "done"


class BackgroundTasks:
    def __init__(self, notify: Callable[[Job], None], observe=None, progress=None, *, progress_kinds=None, events=None, journal=None):
        self._notify = notify
        self._observe = observe
        self._progress_observer = progress
        self._progress_kinds = progress_kinds
        self._events = events
        self._condition = Condition()
        self.journal = journal
        last = journal.rows("SELECT COALESCE(MAX(id),0) AS id FROM jobs")[0]["id"] if journal else 0
        self._ids = count(last+1)
        self._jobs = {}
        self._queued = {}
        self._workers = set()

    def recover(self, factory):
        """Only explicitly restartable work may be reconstructed. Never deserialize closures."""
        if not self.journal:
            return
        with self._condition:
            for row in self.journal.rows("SELECT * FROM jobs ORDER BY id"):
                if row["state"] not in ACTIVE or row["id"] in self._jobs:
                    continue
                job = Job(row["id"], row["kind"], row["kind"].replace("_", " "),
                          priority=row["priority"], resume=row["resume"])
                work = None
                if job.resume and row["state"] != "cancelling" and row["dependencies"] == "[]":
                    work = factory(job.kind, job.resume)
                if work is None:
                    job.status = "cancelled" if row["state"] == "cancelling" else "incomplete"
                    job.stage = "Interrupted at shutdown. Verify effects before retrying."
                    self._changed(job)
                    continue
                job.lane = self._research_lane()
                if row["state"] in ("paused", "waiting"):
                    job.status, job.stage = "paused", "Recovered paused"
                self._schedule(job, work)
                self.journal.post(f"restart:{job.id}:{row['updated']}", "Task recovery",
                                  f"Task {job.id} restored · {job.status}", priority=0)

    def _research_lane(self):
        return min(("research-1", "research-2"), key=lambda name: sum(
            j.lane == name and j.status in ACTIVE for j in self._jobs.values()))

    def _schedule(self, job, work):
        lane = job.lane
        self._jobs[job.id] = job
        self._queued[job.id] = work
        try:
            self._changed(job)
            if lane not in self._workers:
                Thread(target=self._run, args=(lane,), name=f"SierraBackground-{lane}", daemon=True).start()
                self._workers.add(lane)
        except Exception:
            self._jobs.pop(job.id)
            self._queued.pop(job.id)
            if self.journal:
                job.status, job.stage = "failed", "Could not register worker"
                self.journal.save_job(job)
            raise
        self._condition.notify_all()

    def _publish(self, job):
        if self._progress_observer is not None:
            try:
                self._progress_observer(TaskProgress(job.id, job.title, job.status, job.stage, job.percent))
            except Exception:
                pass  # A closed UI must not affect a running task.

    def _changed(self, job):
        if self.journal:
            self.journal.save_job(job)
        if self._events is not None:
            self._events.publish(Event(EventKind.TASK, job.correlation or f"task-{job.id}", job.status))
        if self._reports_progress(job):
            self._publish(job)
        if self._observe is not None:
            try:
                self._observe(job.id, "failed" if job.status == "incomplete" else job.status,
                              job.priority, job.dependencies)
            except Exception:
                # Awareness is optional. Never change job state or execution on observer failure.
                pass

    def _reports_progress(self, job):
        return (job.kind == "foreground" or self._progress_kinds is None
                or job.kind in self._progress_kinds)

    @contextmanager
    def track(self, title):
        """Report a foreground tool with the same checkpoints as queued work."""
        with self._condition:
            job = Job(next(self._ids), "foreground", title, status="running", stage="Starting", percent=1)
            self._publish(job)

        def finish(result):
            with self._condition:
                if job.status == "running":
                    self._finish_progress(job, _completion(result))

        token = _current_task.set(lambda stage, final, percent: self._progress(job, stage, final, percent))
        try:
            yield finish
        finally:
            _current_task.reset(token)
            with self._condition:
                if job.status == "running":
                    self._finish_progress(job, "failed")

    def is_busy(self):
        with self._condition:
            return any(job.status in {"running", "cancelling"} for job in self._jobs.values())

    def submit(self, kind, title, work, *, lane="default", priority=0, delay=0,
               dependencies=(), timeout=None, intent=None):
        _, message = self.enqueue(kind, title, work, lane=lane, priority=priority, delay=delay,
                                  dependencies=dependencies, timeout=timeout, intent=intent)
        return message

    def enqueue(self, kind, title, work, *, lane="default", priority=0, delay=0,
                dependencies=(), timeout=None, intent=None, correlation=None, resume=None):
        """Queue work and return its numeric identifier with the existing status text."""
        with self._condition:
            if lane == "research":
                lane = self._research_lane()
            if intent and any((job.lane == lane or lane.startswith("research-") and job.lane.startswith("research-")) and job.intent == intent and job.status in ACTIVE
                              for job in self._jobs.values()):
                return None, "An identical background task is already active."
            if sum(job.status in ACTIVE for job in self._jobs.values()) >= 8:
                return None, "The background queue is full. Check the tasks already running."
            if any(identifier not in self._jobs for identifier in dependencies):
                return None, "An identified dependency is no longer available."
            while len(self._jobs) >= 24:
                referenced = {identifier for job in self._jobs.values() if job.status in ACTIVE
                              for identifier in job.dependencies} | set(dependencies)
                oldest = next((i for i, job in self._jobs.items()
                               if job.status not in ACTIVE and i not in referenced), None)
                if oldest is None:
                    return None, "The background task history is full."
                del self._jobs[oldest]
            job = Job(next(self._ids), kind, title, lane=lane, priority=priority,
                      ready_at=time.monotonic() + max(0, delay),
                      dependencies=tuple(dependencies), budget=timeout, intent=intent, correlation=correlation)
            job.resume = resume
            self._schedule(job, work)
            return job.id, f"Task {job.id} queued: {title}. Sierra can take another command."

    def local_result(self, task_id):
        """Keep full results in process memory and off the notification channels."""
        with self._condition:
            job = self._jobs.get(task_id)
            if job and job.kind not in {"whatsapp_personal", "x_personal"}:
                return job.result
            return ""

    def task_state(self, task_id):
        """Return a task's current state without exposing its work or result."""
        with self._condition:
            job = self._jobs.get(task_id)
            return job.status if job is not None else None

    def command(self, action, task_id=None, *, lane=None):
        with self._condition:
            jobs = [job for job in self._jobs.values() if lane is None or job.lane == lane]
            if action == "list" and self.journal and lane is None:
                return "\n".join(f"Task {r['id']} · {r['kind']} · {r['state']} · {r['percent']}%"
                                  for r in self.journal.context()) or "No background tasks yet."
            if action == "list":
                return "\n".join(self._describe(job) for job in reversed(jobs[-8:])) or "No background tasks yet."
            if task_id is None:
                if action in {"cancel", "pause", "resume", "prioritize"}:
                    jobs = [job for job in jobs if job.status in ACTIVE]
                    if len(jobs) > 1:
                        return f"More than one task is active. Specify the task number to {action}."
                job = jobs[-1] if jobs else None
            else:
                job = next((item for item in jobs if item.id == task_id), None)
            if job is None:
                if action == "status" and self.journal and lane is None:
                    rows = self.journal.rows("SELECT * FROM jobs WHERE id=? OR ? IS NULL ORDER BY id DESC LIMIT 1",
                                             task_id, task_id)
                    if rows:
                        row = rows[0]
                        return f"Task {row['id']} · {row['kind']} · {row['state']} · {row['stage']}"
                return "No matching background task."
            if action == "status":
                summary = job.result.strip().splitlines()[0][:220] if job.result.strip() else ""
                return self._describe(job) + (f"\n{summary}" if summary else "")
            if action == "pause":
                if job.status == "running" and not job.committing and job.kind == "web_search":
                    job.pause_requested = True
                    job.stage = "Pause requested at next checkpoint"
                    self._changed(job)
                    return self._describe(job)
                if job.status != "queued":
                    return "This task cannot pause safely here."
                job.status, job.stage = "paused", "Paused before starting"
            elif action == "resume":
                if job.pause_requested and job.status in {"running", "waiting"}:
                    job.pause_requested = False
                    job.status, job.stage = "running", "Resuming"
                elif job.status != "paused":
                    return "Only a paused task can be resumed."
                else:
                    job.status, job.stage = "queued", "Waiting to start"
            elif action == "prioritize":
                if job.status != "queued":
                    return "Only queued work can be prioritized."
                job.priority = max([j.priority for j in jobs] + [0]) + 1
            elif action == "cancel":
                if job.committing and job.status == "running":
                    return f"Task {job.id} is already performing its final action. Check its result."
                if job.status in {"queued", "paused"}:
                    job.status, job.stage = "cancelled", "Cancelled before starting"
                    self._queued.pop(job.id, None)
                elif job.status in {"waiting", "running"}:
                    job.status, job.stage = "cancelling", "Stopping at the next safe checkpoint"
            else:
                return "Use status, list, cancel, pause, or resume."
            self._changed(job)
            self._condition.notify_all()
            return self._describe(job)

    @staticmethod
    def _describe(job):
        return f"Task {job.id} · {job.title} · {job.status} · {job.stage}"

    def _take(self, lane):
        while True:
            pending = [job for job in self._jobs.values()
                       if job.lane == lane and job.status in {"queued", "paused"}]
            if not pending:
                self._workers.remove(lane)
                return None, None
            now = time.monotonic()
            ready = []
            future = []
            for job in pending:
                if job.status == "paused":
                    continue
                dependencies = [self._jobs[identifier].status for identifier in job.dependencies]
                if any(status not in ACTIVE and status != "done" for status in dependencies):
                    job.status, job.stage = "cancelled", "A dependency did not complete"
                    self._queued.pop(job.id, None)
                    self._changed(job)
                    self._condition.notify_all()
                elif any(status in ACTIVE for status in dependencies):
                    continue
                elif job.ready_at <= now:
                    ready.append(job)
                else:
                    future.append(job.ready_at)
            if ready:
                job = min(ready, key=lambda item: (-item.priority, item.id))
                job.status, job.stage, job.percent = "running", "Starting", 1
                self._changed(job)
                if job.budget is not None:
                    job.deadline = now + job.budget
                return job, self._queued.pop(job.id)
            if not any(job.status in {"queued", "paused"} for job in pending):
                continue
            self._condition.wait(max(0, min(future) - now) if future else None)

    def _run(self, lane):
        while True:
            with self._condition:
                job, work = self._take(lane)
            if job is None:
                return
            started = time.monotonic()
            token = _current_task.set(lambda stage, final, percent: self._progress(job, stage, final, percent))
            try:
                result = work()
                status = _completion(result)
                if status == "delegated":
                    status = "incomplete"
            except TaskIncomplete as exc:
                result, status = str(exc), "incomplete"
            except TaskCancelled:
                result, status = "", "cancelled"
            except TimeoutError:
                result, status = "Task timed out at a safe checkpoint.", "failed"
            except Exception as exc:
                result, status = str(exc), "failed"
            finally:
                _current_task.reset(token)
            with self._condition:
                if job.status == "cancelling":
                    result, status = "", "cancelled"
                elif (status == "done" and job.deadline is not None and not job.committing
                      and time.monotonic() >= job.deadline):
                    result, status = "Task returned after its deadline. Verify any effects before retrying.", "incomplete"
                if isinstance(result, dict):
                    result = result.get("message") or result.get("result")
                job.result = result if isinstance(result, str) else ""
                self._finish_progress(job, status, notify_awareness=True)
                self._condition.notify_all()
            metric = runtime_metrics.Metric.TASK_DONE if status == "done" else runtime_metrics.Metric.TASK_UNFINISHED
            runtime_metrics.record(metric, time.monotonic() - started)
            try:
                self._notify(job)
            except Exception:
                print(f"[Background] Could not notify about task {job.id}.")

    def _finish_progress(self, job, status, *, notify_awareness=False):
        job.status = status
        job.stage = {"done": "Finished", "failed": "Could not complete",
                     "cancelled": "Cancelled", "incomplete": "Waiting for action or incomplete",
                     "delegated": "Queued as a background task"}[status]
        if status == "done":
            job.percent = 100
        if notify_awareness:
            self._changed(job)
        else:
            self._publish(job)

    def _progress(self, job, stage, final, percent):
        with self._condition:
            if job.status not in ACTIVE:
                return
            if job.pause_requested and job.status == "running":
                job.status, job.stage = "waiting", "Paused at checkpoint"
                self._changed(job)
                self._condition.wait_for(lambda: job.status != "waiting")
            if job.status == "cancelling":
                raise TaskCancelled()
            if job.deadline is not None and time.monotonic() >= job.deadline and not job.committing:
                raise TimeoutError()
            old = (job.stage, job.percent)
            job.stage = stage
            job.committing = job.committing or final
            if percent is not None:
                job.percent = max(job.percent, min(99, percent))
            if self.journal and job.kind != "foreground" and (final or old != (job.stage, job.percent)):
                self.journal.save_job(job)
            if (job.stage, job.percent) != old and self._reports_progress(job):
                self._publish(job)
                if self._events is not None:
                    self._events.publish(Event(EventKind.PROGRESS, job.correlation or f"task-{job.id}",
                                               job.status, "queue", job.percent))
