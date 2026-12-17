from collections import deque
from threading import Event
import unittest
from unittest.mock import patch

from core import runtime_metrics
from core.background_tasks import BackgroundTasks, checkpoint


class InfrastructureRuntimeTests(unittest.TestCase):
    def test_diagnostics_are_bounded_and_contain_no_payload(self):
        with patch.object(runtime_metrics, "_samples", deque(maxlen=3)):
            for _ in range(8):
                runtime_metrics.record(runtime_metrics.Metric.GEMINI_SKIPPED)
            runtime_metrics.record(runtime_metrics.Metric.LOCAL_COMMAND, .014)
            self.assertIn("Gemini attempts skipped by cooldown · 2", runtime_metrics.summary())
            self.assertIn("median 14.0 ms", runtime_metrics.summary())

    def test_structured_job_result_remains_readable_in_status_and_completion(self):
        done = Event()
        results = []

        def finished(job):
            results.append(job.result)
            done.set()

        tasks = BackgroundTasks(finished)
        tasks.submit("synthetic", "Structured result", lambda: {"status": "ok", "message": "Fixture verified"})
        self.assertTrue(done.wait(2))
        self.assertEqual(results, ["Fixture verified"])
        self.assertIn("Fixture verified", tasks.command("status", 1))

    def test_expired_job_cannot_report_success_or_unlock_dependency(self):
        started, resume, finished, cancelled = Event(), Event(), Event(), Event()
        later = []

        def observe(identifier, status, *_):
            if identifier == 2 and status == "cancelled":
                cancelled.set()

        tasks = BackgroundTasks(lambda _: finished.set(), observe=observe)

        def work():
            started.set()
            resume.wait(2)
            return "Synthetic late reply"

        tasks.submit("synthetic", "Run bounded job", work, timeout=0)
        self.assertTrue(started.wait(2))
        tasks.submit("synthetic", "Needs successful predecessor", lambda: later.append(1),
                     lane="dependent", dependencies=(1,))
        resume.set()
        self.assertTrue(finished.wait(2))
        self.assertTrue(cancelled.wait(2))
        self.assertEqual(tasks.task_state(1), "incomplete")
        self.assertEqual(tasks.task_state(2), "cancelled")
        self.assertEqual(later, [])

    def test_commit_checkpoint_preserves_completion_after_deadline(self):
        done = Event()
        tasks = BackgroundTasks(lambda job: done.set())

        def work():
            checkpoint("Completing permitted action", final=True)
            with tasks._condition:
                tasks._jobs[1].deadline = 0
            return "Completed once"

        tasks.submit("synthetic", "Complete action", work, timeout=30)
        self.assertTrue(done.wait(2))
        self.assertEqual(tasks.task_state(1), "done")
