import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from core import reliability, runtime_events, runtime_metrics, workflows
from core.agent_checkpoints import AgentJournal


class ReliabilityAndWorkflowsTests(unittest.TestCase):
    def test_event_bus_dedup_provenance_and_cancellation_tree(self):
        bus = runtime_events.EventBus(dedup_window_seconds=60.0)
        parent = runtime_events.CancellationToken("root")
        child = runtime_events.CancellationToken(parent=parent)
        seen_reason = []
        child.on_cancel(lambda reason: seen_reason.append(reason))
        bus.register_cancellation("run-1", parent)

        self.assertTrue(bus.publish(runtime_events.Event(
            runtime_events.EventKind.TOOL, "run-1", "done", step="wikipedia",
            provenance="agent_tools", detail="Bearer secret_token_123456", dedup_key="k1",
        )))
        self.assertFalse(bus.publish(runtime_events.Event(
            runtime_events.EventKind.TOOL, "run-1", "done", step="wikipedia",
            provenance="agent_tools", dedup_key="k1",
        )))
        self.assertEqual(bus.deduplicated, 1)
        self.assertTrue(bus.cancel_correlation("run-1", "User stopped run"))
        self.assertTrue(child.is_cancelled)
        self.assertEqual(seen_reason, ["User stopped run"])

        async def drain_once():
            bus.attach(asyncio.get_running_loop())
            await asyncio.sleep(0.05)

        asyncio.run(drain_once())
        report = bus.report("run-1")
        self.assertIn("[agent_tools]", report)
        self.assertNotIn("secret_token_123456", report)

    def test_dag_workflow_parallel_execution_and_cycle_detection(self):
        with self.assertRaises(ValueError):
            workflows.validate_plan([
                {"id": "a", "kind": "research", "query": "topic A", "depends_on": ["b"]},
                {"id": "b", "kind": "research", "query": "topic B", "depends_on": ["a"]},
            ])

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            note1 = root / "n1.md"
            note2 = root / "n2.md"
            combined = root / "final.md"
            note1.write_text("One", encoding="utf-8")
            note2.write_text("Two", encoding="utf-8")
            combined.write_text("Saved", encoding="utf-8")
            plan = workflows.validate_plan([
                {"id": "r1", "kind": "research", "query": "prime numbers", "depends_on": []},
                {"id": "r2", "kind": "research", "query": "fibonacci", "depends_on": []},
                {"id": "save", "kind": "save_note", "depends_on": ["r1", "r2"]},
            ])
            barrier = Barrier(2)

            def fake_run(_tool, args):
                barrier.wait(2)
                if args["query"] == "prime numbers":
                    return f"Saved to: {note1}\n\nOne"
                return f"Saved to: {note2}\n\nTwo"

            with (unittest.mock.patch("core.local_data.RESEARCH_DIR", root),
                  unittest.mock.patch("actions.web_search._save_research_note", return_value=f"Saved to: {combined}\n\nSaved")):
                out = workflows.execute_plan("Math", plan, fake_run)
            self.assertIn("Saved", out)

    def test_reliability_health_recovery_and_interrupted_checkpoints(self):
        reg = reliability.ComponentHealthRegistry(max_recovery_attempts=2, cooldown_seconds=1.0)
        attempts = []
        reg.register("mcp", recover=lambda: attempts.append(1) or True)
        status = reg.report_failure("mcp", TimeoutError("timed out"))
        self.assertEqual(status.last_failure_kind, "timeout")
        self.assertTrue(reg.attempt_recovery("mcp"))
        self.assertEqual(reg.summary()["mcp"]["status"], "healthy")
        self.assertEqual(len(attempts), 1)

        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "runs"
            journal = AgentJournal(root)
            run_id = journal.create([{"id": "c", "role": "clock", "argument": "", "depends_on": []}], False)
            data = journal.load(run_id)
            data["state"] = "running"
            data["steps"]["c"] = {"state": "running"}
            journal.save(run_id, data)
            recovered = reliability.recover_interrupted_agent_runs(root)
            self.assertEqual(recovered, [run_id])
            reloaded = journal.load(run_id)
            self.assertEqual(reloaded["state"], "failed")
            self.assertEqual(reloaded["steps"]["c"]["state"], "failed")

            cfg = Path(tmp) / "api_keys.json"
            cfg.write_text(json.dumps({"model_token_budget": 10000}), encoding="utf-8")
            self.assertEqual(reliability.validate_runtime_config(cfg)["status"], "ok")

        ledger = reliability.IdempotencyLedger()
        self.assertIsNone(ledger.seen("op-1"))
        ledger.record("op-1", "sent")
        self.assertEqual(ledger.seen("op-1"), "sent")

        order = []
        mgr = reliability.ShutdownManager()
        mgr.register("first", lambda: order.append("first"))
        mgr.register("second", lambda: order.append("second"))
        res = mgr.shutdown()
        self.assertEqual(order, ["second", "first"])
        self.assertEqual(len(res), 2)
        self.assertEqual(mgr.shutdown(), [])
        runtime_metrics.record_tokens("gemini", 10, 20)
        self.assertIn("gemini", runtime_metrics.token_usage())
