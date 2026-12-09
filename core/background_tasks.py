"""Bounded session-local work queues with an independent worker per active lane."""

from contextvars import ContextVar
from dataclasses import dataclass
from itertools import count
from threading import Condition, Thread
import time
from typing import Callable

ACTIVE = {"queued", "paused", "running", "cancelling"}
FAILED_PREFIXES = (
    "No results", "Search failed", "Tool '", "Processing failed", "File not found", "No file",
    "Path is not", "Unsupported file", "Unknown file type", "Please provide", "AI analysis failed",
    "AI image analysis failed", "AI processing failed",
)


class TaskCancelled(Exception):
    pass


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


_current_task = ContextVar("sierra_background_checkpoint", default=None)


def checkpoint(stage: str, *, final: bool = False) -> None:
    update = _current_task.get()
    if update:
        update(stage, final)


class BackgroundTasks:
    def __init__(self, notify: Callable[[Job], None]):
        self._notify = notify
        self._condition = Condition()
        self._ids = count(1)
        self._jobs = {}
        self._queued = {}
        self._workers = set()

    def is_busy(self):
        with self._condition:
            return any(job.status in {"running", "cancelling"} for job in self._jobs.values())

    def submit(self, kind, title, work, *, lane="default", priority=0, delay=0,
               dependencies=(), timeout=None, intent=None):
        with self._condition:
            if intent and any(job.lane == lane and job.intent == intent and job.status in ACTIVE
                              for job in self._jobs.values()):
                return "An identical background task is already active."
            if sum(job.status in ACTIVE for job in self._jobs.values()) >= 8:
                return "The background queue is full. Check the tasks already running."
            if any(identifier not in self._jobs for identifier in dependencies):
                return "An identified dependency is no longer available."
            while len(self._jobs) >= 24:
                referenced = {identifier for job in self._jobs.values() if job.status in ACTIVE
                              for identifier in job.dependencies} | set(dependencies)
                oldest = next((i for i, job in self._jobs.items()
                               if job.status not in ACTIVE and i not in referenced), None)
                if oldest is None:
                    return "The background task history is full."
                del self._jobs[oldest]
            job = Job(next(self._ids), kind, title, lane=lane, priority=priority,
                      ready_at=time.monotonic() + max(0, delay),
                      dependencies=tuple(dependencies), budget=timeout, intent=intent)
            self._jobs[job.id] = job
            self._queued[job.id] = work
            if lane not in self._workers:
                self._workers.add(lane)
                Thread(target=self._run, args=(lane,), name=f"SierraBackground-{lane}", daemon=True).start()
            self._condition.notify_all()
            return f"Task {job.id} queued: {title}. Sierra can take another command."

    def command(self, action, task_id=None, *, lane=None):
        with self._condition:
            jobs = [job for job in self._jobs.values() if lane is None or job.lane == lane]
            if action == "list":
                return "\n".join(self._describe(job) for job in reversed(jobs[-8:])) or "No background tasks yet."
            if task_id is None:
                if action == "cancel":
                    jobs = [job for job in jobs if job.status in ACTIVE]
                    if len(jobs) > 1:
                        return "More than one task is active. Specify the task number to cancel."
                job = jobs[-1] if jobs else None
            else:
                job = next((item for item in jobs if item.id == task_id), None)
            if job is None:
                return "No matching background task."
            if action == "status":
                summary = job.result.splitlines()[0][:220] if job.result else ""
                return self._describe(job) + (f"\n{summary}" if summary else "")
            if action == "pause":
                if job.status != "queued":
                    return "Only queued tasks can be paused safely."
                job.status, job.stage = "paused", "Paused before starting"
            elif action == "resume":
                if job.status != "paused":
                    return "Only a paused task can be resumed."
                job.status, job.stage = "queued", "Waiting to start"
            elif action == "cancel":
                if job.committing and job.status == "running":
                    return f"Task {job.id} is already performing its final action. Check its result."
                if job.status in {"queued", "paused"}:
                    job.status, job.stage = "cancelled", "Cancelled before starting"
                    self._queued.pop(job.id, None)
                elif job.status == "running":
                    job.status, job.stage = "cancelling", "Stopping at the next safe checkpoint"
            else:
                return "Use status, list, cancel, pause, or resume."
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
                    self._condition.notify_all()
                elif any(status in ACTIVE for status in dependencies):
                    continue
                elif job.ready_at <= now:
                    ready.append(job)
                else:
                    future.append(job.ready_at)
            if ready:
                job = min(ready, key=lambda item: (-item.priority, item.id))
                job.status, job.stage = "running", "Starting"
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
            token = _current_task.set(lambda stage, final: self._progress(job, stage, final))
            try:
                result = work()
                status = "failed" if result.startswith(FAILED_PREFIXES) else "done"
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
                job.status, job.result = status, result
                job.stage = {"done": "Finished", "failed": "Could not complete",
                             "cancelled": "Cancelled"}[status]
                self._condition.notify_all()
            try:
                self._notify(job)
            except Exception:
                print(f"[Background] Could not notify about task {job.id}.")

    def _progress(self, job, stage, final):
        with self._condition:
            if job.status == "cancelling":
                raise TaskCancelled()
            if job.deadline is not None and time.monotonic() >= job.deadline and not job.committing:
                raise TimeoutError()
            job.stage = stage
            job.committing = job.committing or final
