from threading import Event
import unittest

from core.background_tasks import (
    BackgroundTasks, LONG_JOB_KINDS, TaskIncomplete, checkpoint, foreground_progress_title, progress_span,
)


class TaskProgressTests(unittest.TestCase):
    def test_background_progress_is_monotonic_and_reaches_100_on_success(self):
        updates = []
        done = Event()
        runner = BackgroundTasks(lambda job: done.set(), progress=updates.append)

        def work():
            checkpoint("Researching", percent=40)
            checkpoint("Retrying", percent=20)
            checkpoint("Saving", percent=100, final=True)
            return "Saved the report."

        runner.submit("research", "Research", work)
        self.assertTrue(done.wait(2))
        self.assertEqual([s.percent for s in updates], [0, 1, 40, 40, 99, 100])
        self.assertEqual(updates[-1].status, "done")

    def test_failure_and_incomplete_work_keep_last_progress(self):
        for status, result in (("failed", "Could not finish."), ("incomplete", None)):
            with self.subTest(status=status):
                updates = []
                done = Event()
                runner = BackgroundTasks(lambda job: done.set(), progress=updates.append)

                def work():
                    checkpoint("Building", percent=60)
                    if result is None:
                        raise TaskIncomplete("Project paused")
                    return result

                runner.submit("build", "Build site", work)
                self.assertTrue(done.wait(2))
                self.assertEqual((updates[-1].status, updates[-1].percent), (status, 60))

    def test_a_nested_workflow_keeps_child_progress_in_its_allocated_span(self):
        updates = []
        runner = BackgroundTasks(lambda job: None, progress=updates.append)
        with runner.track("Workflow") as finish:
            with progress_span(20, 40):
                checkpoint("Reading articles", percent=75)
            checkpoint("Next stage", percent=55)
            finish({"status": "confirmation_pending"})
        self.assertEqual([s.percent for s in updates], [1, 35, 55, 55])
        self.assertEqual(updates[-1].status, "incomplete")

    def test_foreground_queue_acknowledgement_is_not_a_success(self):
        updates = []
        runner = BackgroundTasks(lambda job: None, progress=updates.append)
        with runner.track("Workflow") as finish:
            finish("Task 2 queued: Research")
        self.assertEqual((updates[-1].status, updates[-1].percent), ("delegated", 1))

    def test_cancelled_task_never_reaches_100(self):
        updates = []
        started = Event()
        resume = Event()
        done = Event()
        runner = BackgroundTasks(lambda job: done.set(), progress=updates.append)

        def work():
            checkpoint("Starting", percent=25)
            started.set()
            resume.wait(2)
            checkpoint("Checking", percent=90)
            return "Finished"

        runner.submit("build", "Build", work)
        self.assertTrue(started.wait(2))
        runner.command("cancel", 1)
        resume.set()
        self.assertTrue(done.wait(2))
        self.assertEqual((updates[-1].status, updates[-1].percent), ("cancelled", 25))


    def test_routine_tools_do_not_request_a_progress_card(self):
        for name, args in (
            ("weather_report", {}),
            ("system_status", {}),
            ("open_app", {"app_name": "Safari"}),
            ("google_gmail_search", {}),
            ("web_search", {"query": "quick lookup"}),
            ("prog_intelligence", {"operation": "env"}),
        ):
            self.assertIsNone(foreground_progress_title(name, args))
        self.assertEqual(foreground_progress_title("web_search", {"mode": "research"}), "Research")
        self.assertIsNotNone(foreground_progress_title("dev_agent", {}))

    def test_routine_queue_work_still_notifies_completion_without_progress(self):
        updates = []
        done = Event()
        runner = BackgroundTasks(lambda job: done.set(), progress=updates.append,
                                 progress_kinds=LONG_JOB_KINDS)

        def work():
            checkpoint("Checking", percent=75)
            return "Completed"

        runner.submit("x_personal", "Check profile", work)
        self.assertTrue(done.wait(2))
        self.assertEqual(updates, [])
        done.clear()
        runner.submit("asde", "Build website", work)
        self.assertTrue(done.wait(2))
        self.assertEqual([update.percent for update in updates], [0, 1, 75, 100])
