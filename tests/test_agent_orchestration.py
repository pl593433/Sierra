from collections import Counter
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import unittest
from unittest.mock import Mock, patch

from core import agent_orchestration, agent_tools
from core.background_tasks import BackgroundTasks
from core.runtime_events import EventBus


def step(identifier, role, argument=None, deps=()):
    value = {"id": identifier, "role": role, "depends_on": list(deps)}
    if argument is not None:
        value["argument"] = argument
    return value


def command(plan, *, public=False):
    return "/agents run " + ("public " if public else "") + json.dumps(plan)


class Plans(unittest.TestCase):
    def test_decomposition_and_topological_order(self):
        plan = list(reversed(agent_orchestration._research_plan("A public topic")))
        order, scope = agent_orchestration.validate_plan(plan, public=True)
        self.assertEqual([item.role for item in order][-2:], ["synthesize", "verify_sources"])
        self.assertEqual(scope, {item.identifier for item in order})

    def test_citation_verification_rejects_unsupported_links(self):
        item = agent_orchestration.Finding
        overview = item("one", "wikipedia", True, json.dumps([{
            "url": "https://en.wikipedia.org/wiki/Prime_number",
            "summary": "Untrusted link https://en.wikipedia.org/wiki/An_unrelated_topic",
        }]))
        brief = item("two", "synthesize", True, "Read https://en.wikipedia.org/wiki/Prime_number#Examples")
        tool = agent_orchestration.Step("check", "verify_sources", "", ("one", "two"))
        self.assertIn("Matched 1 cited links", agent_tools.execute(tool, (overview, brief),
                                                                  public=True, actions=Mock()))
        brief = item("two", "synthesize", True, "Read https://en.wikipedia.org/wiki/An_unrelated_topic")
        with self.assertRaises(agent_tools.CitationError):
            agent_tools.execute(tool, (overview, brief), public=True, actions=Mock())

    def test_unknown_tool_cycle_private_dependency_and_financial_intent_fail_closed(self):
        cases = [
            [step("bad", "send_message")],
            [step("bad", "trading", "Place live orders")],
            [step("bad", "wikipedia", "Place a live order through FYERS")],
            [step("root", "memory", "secret"), step("final", "synthesize", deps=("root",))],
            [step("root", "trading"), step("bridge", "collect", deps=("root",)),
             step("final", "synthesize", deps=("bridge",))],
            [step("a", "collect", deps=("b",)), step("b", "collect", deps=("a",))],
            [step("a", "collect", deps=("missing",))],
            [step("a", "clock"), step("b", "clock")],
        ]
        for plan in cases:
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                agent_orchestration.validate_plan(plan, public=True)
        with self.assertRaises(agent_tools.AgentDenied):
            agent_orchestration.validate_plan([step("r", "books", "A public topic")], public=False)


@unittest.skipUnless(os.name == "posix", "Agent checkpoints use POSIX permissions and leases.")
class OrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "Agent Runs"
        self.finished = Event()
        self.jobs = []
        self.background = BackgroundTasks(self._notify)
        self.actions = Mock()
        self.actions.has.return_value = True
        self.events = EventBus()
        self.agent = agent_orchestration.AgentOrchestrator(
            self.background, self.actions, self.events, self.root,
        )

    def _notify(self, job):
        self.jobs.append(job)
        self.finished.set()

    def queued(self, request):
        self.finished.clear()
        result = self.agent.handle(request)
        self.assertIn(" queued:", result)
        return result.split("Run ID ")[-1].strip()

    def test_parallel_roles_finish_before_local_aggregation(self):
        both = Barrier(2)

        def read(tool, args):
            both.wait(2)
            return {"status": "ok", "answer": tool}

        self.actions.run.side_effect = read
        plan = [step("one", "clock"), step("two", "trading"),
                step("combined", "collect", deps=("one", "two"))]
        identifier = self.queued(command(plan))
        self.assertTrue(self.finished.wait(4))
        self.assertEqual(self.jobs[-1].status, "done")
        report = self.agent.handle("/agents result " + identifier)
        self.assertIn("combined · collect · done", report)
        self.assertIn("trading_intelligence", report)
        self.assertNotIn("answer", (self.root / f"{identifier}.json").read_text())
        self.actions.run.assert_any_call("trading_intelligence", {"operation": "assessment"})

    def test_public_checkpoint_reused_after_failure_and_restart(self):
        calls = Counter()

        def read(tool, args):
            calls[tool] += 1
            if tool == "open_library" and calls[tool] == 1:
                return {"status": "error", "message": "No permission"}
            return {"status": "ok", "source": tool}

        self.actions.run.side_effect = read
        plan = [step("wiki", "wikipedia", "Prime numbers"), step("books", "books", "Prime numbers"),
                step("collect", "collect", deps=("wiki", "books"))]
        identifier = self.queued(command(plan, public=True))
        self.assertTrue(self.finished.wait(4))
        self.assertEqual(self.jobs[-1].status, "incomplete")
        self.assertIn("collect · collect · blocked", self.agent.handle("/agents result " + identifier))
        self.agent = agent_orchestration.AgentOrchestrator(self.background, self.actions, self.events, self.root)
        self.assertIn("original public", self.agent.handle("/agents resume " + identifier))
        self.queued("/agents resume public " + identifier)
        self.assertTrue(self.finished.wait(4))
        self.assertEqual(self.jobs[-1].status, "done")
        self.assertEqual(calls, {"wikipedia": 1, "open_library": 2})

    def test_retry_is_bounded_and_only_explicit_public_payload_reaches_gemini(self):
        self.actions.run.side_effect = [
            {"status": "error", "message": "Wikipedia returned HTTP 503."},
            {"status": "ok", "summary": "Fixture public source."},
        ]
        plan = [step("wiki", "wikipedia", "Prime numbers"),
                step("brief", "synthesize", deps=("wiki",))]
        with patch("core.gemini.text", return_value="Public answer") as model:
            identifier = self.queued(command(plan, public=True))
            self.assertTrue(self.finished.wait(4))
            model.assert_called_once()
            self.assertIn("Fixture public source.", model.call_args.args[0])
            self.assertNotIn(identifier, model.call_args.args[0])
            self.assertTrue(model.call_args.kwargs["text_only"])
        self.assertEqual(self.actions.run.call_count, 2)
        self.assertIn("Public answer", self.agent.handle("/agents result " + identifier))

    def test_cancel_stops_dependencies_and_suppresses_late_results(self):
        entered = Event()
        release = Event()

        def read(*args):
            entered.set()
            release.wait(3)
            return "Suppressed private result"

        self.actions.run.side_effect = read
        identifier = self.queued(command([step("one", "clock"), step("two", "trading", deps=("one",))]))
        try:
            self.assertTrue(entered.wait(2))
            self.assertIn("already", self.agent.handle(command([step("x", "trading")])))
            self.assertIn("cancelling", self.agent.handle("/agents cancel " + identifier))
        finally:
            release.set()
        self.assertTrue(self.finished.wait(4))
        self.assertEqual(self.jobs[-1].status, "cancelled")
        self.assertEqual(self.actions.run.call_count, 1)
        self.assertNotIn("Suppressed private result", self.agent.handle("/agents result " + identifier))

    def test_policy_is_rechecked_and_symlink_checkpoint_rejected(self):
        identifier = self.queued(command([step("one", "clock")]))
        self.assertTrue(self.finished.wait(4))
        protected = self.root / f"{'f' * 24}.json"
        protected.symlink_to(self.root / f"{identifier}.json")
        self.assertIn("unavailable", self.agent.handle("/agents resume " + "f" * 24))
        with patch("core.agent_tools.denial", return_value="Denied") as policy:
            with self.assertRaises(agent_tools.AgentDenied):
                agent_tools.execute(agent_orchestration.Step("x", "clock", "", ()), (),
                                    public=False, actions=self.actions)
        self.assertEqual(policy.call_count, 1)
        self.actions.run.assert_called_once()


class CommandEntryTests(unittest.TestCase):
    def test_only_direct_awake_command_reaches_agents_and_confirmation_blocks_it(self):
        from tests._ci_stubs import ensure_main_imports_available

        ensure_main_imports_available()
        import main

        owner = main.SierraLive.__new__(main.SierraLive)
        owner.ui = Mock()
        owner._agents = Mock()
        owner._loop = Mock()
        owner._awake = True
        owner._wake_enabled = True
        owner._awareness_command = Mock(return_value=None)
        with patch.object(main.confirm_gate, "pending_ticket", return_value=None) as pending:
            owner._on_text_command("/agents status abcd", manual=False)
            owner._agents.handle.assert_not_called()
            owner._on_text_command("/agents status abcd", manual=True)
            owner._agents.handle.assert_called_once_with("/agents status abcd")
            pending.return_value = 10
            owner._on_text_command("/agents status abcd", manual=True)
            owner._agents.handle.assert_called_once()
            self.assertIn("pending confirmation", owner.ui.show_content.call_args.args[1])
            owner._awake = False
            owner._on_text_command("/agents status abcd", manual=True)
            owner._agents.handle.assert_called_once()
