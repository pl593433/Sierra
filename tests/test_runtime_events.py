import asyncio
from collections import deque
from unittest.mock import patch
import unittest

from core.runtime_events import CriticalEventOverflowError, Event, EventBus, EventKind


class EventBusTests(unittest.IsolatedAsyncioTestCase):
    async def test_progress_coalesces_and_lifecycle_events_survive_pressure(self):
        bus = EventBus(capacity=2)
        seen = []
        done = asyncio.Event()

        async def observe(event):
            seen.append(event)
            if event.state == "done":
                done.set()

        bus.subscribe(None, observe)
        bus.publish(Event(EventKind.PROGRESS, "run", "work", percent=10))
        bus.publish(Event(EventKind.PROGRESS, "run", "work", percent=20))
        bus.publish(Event(EventKind.STEP, "run", "running", "one"))
        self.assertFalse(bus.publish(Event(EventKind.PROGRESS, "another", "work")))
        await asyncio.to_thread(bus.publish, Event(EventKind.RUN, "run", "done"))
        bus.attach(asyncio.get_running_loop())
        await asyncio.wait_for(done.wait(), 2)
        self.assertEqual([event.state for event in seen], ["running", "done"])
        self.assertEqual((bus.dropped, bus.coalesced), (2, 1))

    async def test_slow_and_failing_listeners_are_isolated_and_can_unsubscribe(self):
        bus = EventBus(delivery_timeout=.03)
        seen = asyncio.Event()

        async def hang(_event):
            await asyncio.sleep(30)

        async def fail(_event):
            raise RuntimeError("untrusted detail")

        async def receive(_event):
            seen.set()

        unsubscribe = bus.subscribe(EventKind.RUN, hang)
        bus.subscribe(EventKind.RUN, fail)
        bus.subscribe(EventKind.RUN, receive)
        bus.attach(asyncio.get_running_loop())
        bus.publish(Event(EventKind.RUN, "fixture", "done"))
        await asyncio.wait_for(seen.wait(), 2)
        unsubscribe()
        self.assertEqual(bus.listener_errors, 2)
        self.assertNotIn("untrusted detail", bus.report())

    async def test_agent_delivery_is_visible_in_runtime_diagnostics(self):
        from core import runtime_metrics

        bus = EventBus()
        ack = asyncio.Event()

        async def notified(_):
            ack.set()

        bus.subscribe(None, runtime_metrics.observe_event)
        bus.subscribe(None, notified)
        bus.attach(asyncio.get_running_loop())
        with patch.object(runtime_metrics, "_samples", deque(maxlen=8)):
            bus.publish(Event(EventKind.PERMISSION, "fixture", "denied"))
            await asyncio.wait_for(ack.wait(), 1)
            self.assertIn("Agent permission denials · 1", runtime_metrics.summary())

    async def test_critical_events_never_silently_dropped_under_saturation(self):
        bus = EventBus(capacity=4)
        delivered = []
        done = asyncio.Event()

        async def consume(event):
            delivered.append(event)
            if len(delivered) >= 12:
                done.set()

        bus.subscribe(None, consume)
        # Saturate queue with 40 progress events + 12 critical lifecycle/security/checkpoint events
        for i in range(40):
            bus.publish(Event(EventKind.PROGRESS, f"bg-{i % 5}", "working", percent=i))
        expected = []
        for idx, (kind, state, step) in enumerate([
            (EventKind.PERMISSION, "denied", ""),
            (EventKind.STEP, "running", "checkpoint-1"),
            (EventKind.TOOL, "failed", "web_search"),
            (EventKind.RUN, "cancelled", ""),
            (EventKind.TASK, "incomplete", ""),
            (EventKind.AGENT, "paused", ""),
            (EventKind.AGENT, "resumed", ""),
            (EventKind.MODEL, "throttled", ""),
            (EventKind.RESEARCH, "blocked", ""),
            (EventKind.TASK, "done", ""),
            (EventKind.RUN, "failed", ""),
            (EventKind.RUN, "done", ""),
        ]):
            ev = Event(kind, f"c-{idx}", state, step=step)
            expected.append((kind.value, f"c-{idx}", state))
            self.assertTrue(bus.publish(ev))
        # Non-critical event arriving while critical queue is saturated is shed rather than evicting critical events
        self.assertFalse(bus.publish(Event(EventKind.RESEARCH, "low", "scanning")))

        bus.attach(asyncio.get_running_loop())
        await asyncio.wait_for(done.wait(), 2.0)
        got = [(e.kind.value, e.correlation, e.state) for e in delivered]
        self.assertEqual(got, expected)
        self.assertGreater(bus.snapshot()["critical_overflow"], 0)

    async def test_critical_overflow_never_evicts_queued_events_and_records_explicit_failure(self):
        rejected = []
        bus = EventBus(
            capacity=2,
            critical_capacity=3,
            on_critical_failure=lambda ev, msg: rejected.append((ev.correlation, msg)),
        )
        delivered = []
        done = asyncio.Event()

        async def consume(event):
            delivered.append(event.correlation)
            if len(delivered) >= 5:
                done.set()

        bus.subscribe(None, consume)
        # First 5 critical events fill pending (2) + critical_overflow (3)
        for idx in range(5):
            self.assertTrue(bus.publish(Event(EventKind.RUN, f"keep-{idx}", "done")))
        # Events beyond critical_capacity must NOT evict keep-0..4; they fail explicitly and observably
        with self.assertLogs("core.runtime_events", level="ERROR") as logs:
            self.assertFalse(bus.publish(Event(EventKind.RUN, "excess-5", "failed")))
            self.assertFalse(bus.publish(Event(EventKind.PERMISSION, "excess-6", "denied")))
            with self.assertRaises(CriticalEventOverflowError):
                bus.publish(Event(EventKind.TASK, "excess-7", "cancelled"), strict=True)

        self.assertEqual(len(logs.output), 3)
        self.assertEqual([item[0] for item in rejected], ["excess-5", "excess-6", "excess-7"])
        snap = bus.snapshot()
        self.assertEqual(snap["critical_rejected"], 3)
        self.assertEqual(snap["critical_capacity"], 3)
        self.assertEqual([f["correlation"] for f in bus.critical_failures()], ["excess-5", "excess-6", "excess-7"])
        self.assertIn("Critical rejected 3", bus.report())
        from core.security_policy import _DEFAULT_AUDIT
        self.assertTrue(any(e.get("action") == "critical_event_rejected" for e in _DEFAULT_AUDIT.recent(10)))

        # Drain: every single accepted critical event must arrive intact in strict FIFO order
        bus.attach(asyncio.get_running_loop())
        await asyncio.wait_for(done.wait(), 2.0)
        self.assertEqual(delivered, [f"keep-{i}" for i in range(5)])

    async def test_critical_delivery_exceeds_critical_capacity_across_draining_waves(self):
        bus = EventBus(capacity=2, critical_capacity=4)
        delivered = []
        wave_done = asyncio.Event()
        target_count = 0

        async def consume(event):
            delivered.append(event.correlation)
            if len(delivered) >= target_count:
                wave_done.set()

        bus.subscribe(None, consume)
        bus.attach(asyncio.get_running_loop())

        # Deliver 8 consecutive full-buffer waves (8 * 6 = 48 critical events >> critical_capacity=4)
        for wave in range(8):
            wave_done.clear()
            target_count += 6
            for slot in range(6):
                self.assertTrue(bus.publish(Event(EventKind.RUN, f"wave-{wave}-{slot}", "completed")))
            await asyncio.wait_for(wave_done.wait(), 2.0)

        self.assertEqual(len(delivered), 48)
        self.assertGreater(len(delivered), bus.snapshot()["critical_capacity"])
        self.assertEqual(bus.snapshot()["critical_rejected"], 0)
        self.assertEqual(bus.snapshot()["dropped"], 0)

    async def test_critical_backpressure_retry_records_failures_without_silent_loss(self):
        bus = EventBus(capacity=2, critical_capacity=4)
        delivered = []
        total = 20
        done = asyncio.Event()

        async def consume(event):
            delivered.append(event.correlation)
            if len(delivered) >= total:
                done.set()

        bus.subscribe(None, consume)
        bus.attach(asyncio.get_running_loop())
        with self.assertLogs("core.runtime_events", level="ERROR"):
            for idx in range(total):
                ev = Event(EventKind.RUN, f"retry-{idx}", "completed")
                while not bus.publish(ev):
                    await asyncio.sleep(0)
        await asyncio.wait_for(done.wait(), 3.0)
        self.assertEqual(delivered, [f"retry-{i}" for i in range(total)])
        self.assertGreater(bus.snapshot()["critical_rejected"], 0)
