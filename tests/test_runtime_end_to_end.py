import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests._ci_stubs import ensure_main_imports_available

ensure_main_imports_available()
import main
from core import agent_orchestration, gemini, instant_commands, runtime_events, runtime_metrics


class RuntimeEndToEndTests(unittest.TestCase):
    def test_sierra_live_initializes_new_infrastructure_safely_and_shuts_down(self):
        ui = Mock()
        ui.current_file = ""
        with (patch.object(main.local_data, "DATA_DIR", Path(self.enterContext(TemporaryDirectory()))),
              patch.object(main, "discover_actions", return_value=Mock(names=Mock(return_value=set()), get_tool_declarations=Mock(return_value=[]))),
              patch.object(main, "discover_plugins", return_value=Mock(list_for_ui=Mock(return_value=[]), settings_schemas=Mock(return_value=[]), get_tool_declarations=Mock(return_value=[]), has=Mock(return_value=False))),
              patch.object(main, "get_wake_word_enabled", return_value=False),
              patch.object(main, "get_push_to_talk_enabled", return_value=False),
              patch.object(main, "OfflineAgent", return_value=Mock())):
            sierra = main.SierraLive(ui)
            self.assertFalse(sierra._mcp.enabled)
            self.assertFalse(sierra._a2a.enabled)
            self.assertIn("event_bus", sierra._health.summary())
            self.assertTrue(sierra._tool_registry.list_tools(source="inline"))
            outcomes = sierra.shutdown()
            self.assertIsNone(outcomes)

    def test_command_pipeline_routes_agents_plan_and_preserves_financial_protection(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "runs"
            done = threading.Event()
            jobs = []
            bg = main.BackgroundTasks(lambda j: (jobs.append(j), done.set()))
            actions = Mock()
            actions.has.return_value = True
            actions.run.return_value = {"status": "ok", "articles": [{"url": "https://en.wikipedia.org/wiki/Python", "title": "Python", "summary": "Python language"}],
                                        "books": [{"url": "https://openlibrary.org/works/OL1W", "title": "Python", "summary": "Python book"}]}
            events = runtime_events.EventBus()

            owner = main.SierraLive.__new__(main.SierraLive)
            owner.ui = Mock()
            owner._loop = Mock()
            owner._awake = True
            owner._wake_enabled = True
            owner._shutdown_if_requested = Mock(return_value=False)
            owner._sleep_if_requested = Mock(return_value=False)
            owner._awareness_command = Mock(return_value=None)
            owner._agents = agent_orchestration.AgentOrchestrator(bg, actions, events, root)

            with (patch.object(main.confirm_gate, "pending_ticket", return_value=None),
                  patch("core.gemini.as_json", return_value=None),
                  patch("core.gemini.text", return_value="Python is a programming language (https://en.wikipedia.org/wiki/Python).")):
                owner._on_text_command("/agents plan public Research Python", manual=True)
                self.assertTrue(done.wait(4))
                self.assertEqual(jobs[-1].status, "done")

                # Financial mutation over /agents plan must fail closed without queuing a job.
                owner._on_text_command("/agents plan Place a live NIFTY buy order on FYERS", manual=True)
                self.assertIn("denied", owner.ui.show_content.call_args.args[1].lower())

    def test_stability_under_repeated_event_bus_and_instant_classification_burst(self):
        bus = runtime_events.EventBus(capacity=64)
        for i in range(250):
            bus.publish(runtime_events.Event(runtime_events.EventKind.PROGRESS, f"r-{i % 4}", "working", percent=i % 100))
            cmd = instant_commands.classify("calculate 25 * 4")
            self.assertEqual(cmd.args["value"], "100")

        async def drain():
            bus.attach(asyncio.get_running_loop())
            await asyncio.sleep(0.05)

        asyncio.run(drain())
        snap = bus.snapshot()
        self.assertGreater(snap["coalesced"], 0)
        self.assertEqual(snap["listener_errors"], 0)
        res = runtime_metrics.resource_snapshot()
        self.assertGreaterEqual(res["threads"], 1)

    def test_cache_reduces_redundant_model_calls_on_repeated_requests(self):
        gemini.clear_cache()
        reply = SimpleNamespace(text="Deterministic summary", usage_metadata=SimpleNamespace(prompt_token_count=12, candidates_token_count=6))
        generate = Mock(return_value=reply)
        client = Mock(models=SimpleNamespace(generate_content=generate))
        with (patch.object(gemini, "_cached_key", "synthetic"),
              patch.object(gemini, "_health", gemini.OrderedDict()),
              patch.object(gemini, "_token_budget_cap", None),
              patch.object(gemini, "client", return_value=client)):
            for _ in range(50):
                self.assertIs(gemini.call("Repeated deterministic prompt", text_only=True, cache=True), reply)
        self.assertEqual(generate.call_count, 1)

    def test_test_process_isolated_from_production_data_and_credentials(self):
        from core import fyers_credentials, local_data, prog_learning, quant_registry, strategy_registry
        from core.google_services import auth as google_auth
        from memory import config_manager

        prod_sierra_data = (Path.home() / "Desktop" / "Sierra Data").resolve()
        prod_config_file = (Path(main.__file__).resolve().parent / "config" / "api_keys.json").resolve()
        self.assertFalse(local_data.DATA_DIR.resolve().is_relative_to(prod_sierra_data))
        self.assertNotEqual(config_manager.CONFIG_FILE.resolve(), prod_config_file)
        self.assertNotEqual(gemini._KEY_FILE.resolve(), prod_config_file)
        self.assertNotEqual(main.API_CONFIG_PATH.resolve(), prod_config_file)
        self.assertFalse(prog_learning.DEFAULT_LEARNING_DB.resolve().is_relative_to(Path(main.__file__).resolve().parent / "memory"))
        self.assertFalse(quant_registry.CAPABILITY_REGISTRY_PATH.resolve().is_relative_to(Path(main.__file__).resolve().parent / "config"))
        self.assertFalse(strategy_registry.REGISTRY_PATH.resolve().is_relative_to(Path(main.__file__).resolve().parent / "config"))
        self.assertFalse(google_auth.DEFAULT_CLIENT.resolve().is_relative_to(Path.home() / ".sierra"))
        self.assertIsNone(fyers_credentials._keychain_session())

    def test_production_startup_not_misclassified_as_test_process(self):
        import os
        import subprocess
        import sys

        # Clear test isolation env vars in a clean non-test subprocess importing main
        # (even though pyparsing/httplib2 imports unittest internally).
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("SIERRA_") and k != "PYTEST_CURRENT_TEST"}
        repo_root = str(Path(main.__file__).resolve().parent)
        extra_pythonpath = os.environ.get("PYTHONPATH", "")
        if ensure_main_imports_available():
            tests_dir = str(Path(__file__).resolve().parent)
            parts = [repo_root, tests_dir]
            prefix = "import unittest, _ci_stubs; _ci_stubs.ensure_main_imports_available(); "
        else:
            parts = [repo_root]
            prefix = ""
        if extra_pythonpath:
            parts.append(extra_pythonpath)
        clean_env["PYTHONPATH"] = os.pathsep.join(parts)
        clean_env["QT_QPA_PLATFORM"] = "offscreen"
        code = (
            prefix
            + "import sys, main; from core._test_isolation import is_test_process; "
            + "assert 'unittest' in sys.modules; "
            + "assert not is_test_process(); "
            + "assert str(main.API_CONFIG_PATH).endswith('/config/api_keys.json')"
        )
        proc = subprocess.run([sys.executable, "-c", code], env=clean_env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def _build_local_e2e_owner(self, tmp_path: Path, actions, jobs_out, done_event):
        from actions import current_time as current_time_mod
        from actions import knowledge_search as ks_mod
        from actions import prog_intelligence as pi_mod

        if actions == "real_local":
            real_map = {
                "current_time": lambda _args: current_time_mod.current_time({}),
                "prog_intelligence": lambda args: pi_mod.prog_intelligence(args),
                "knowledge_search": lambda args: ks_mod.run(args),
            }
            actions = SimpleNamespace(
                has=lambda name: name in real_map,
                run=lambda name, args: real_map[name](args),
            )

        owner = main.SierraLive.__new__(main.SierraLive)
        owner.ui = Mock()
        owner._loop = Mock()
        owner._awake = True
        owner._wake_enabled = True
        owner._action_registry = actions
        owner._action_history = Mock()
        owner._awareness = None
        owner._shutdown_if_requested = Mock(return_value=False)
        owner._sleep_if_requested = Mock(return_value=False)
        owner._awareness_command = Mock(return_value=None)
        owner._observe_awareness_message = Mock()
        owner._observe_trading_message = Mock(return_value=None)
        owner._events = runtime_events.EventBus()

        def on_finish(job):
            jobs_out.append(job)
            owner._background_finished(job)
            done_event.set()

        owner._background = main.BackgroundTasks(on_finish)
        owner._agents = agent_orchestration.AgentOrchestrator(
            owner._background, owner._action_registry, owner._events, tmp_path / "Agent Runs",
        )
        return owner

    def test_e2e_current_local_time_only_uses_clock_and_delivers_consolidated_result(self):
        from core import agent_planner

        with TemporaryDirectory() as tmp:
            done = threading.Event()
            jobs = []
            owner = self._build_local_e2e_owner(Path(tmp), "real_local", jobs, done)

            # Planner must select clock only (not mac_automation, not memory), even under model proposal.
            bad_model_plan = {
                "goal": "Tell me the current local time only.",
                "subtasks": [
                    {"id": "sys", "role": "mac_automation", "argument": "", "depends_on": [],
                     "data_sensitivity": "local_private", "expected_outcome": "sys", "verification_criteria": "non_empty"},
                ],
            }
            plan = agent_planner.decompose_with_model(
                "Tell me the current local time only.", public=False, model_caller=lambda _p: bad_model_plan,
            )
            self.assertEqual([s.role for s in plan.subtasks], ["clock"])

            with (patch.object(main.confirm_gate, "pending_ticket", return_value=None),
                  patch("core.gemini.as_json", return_value=None),
                  patch("memory.memory_manager.search_memory", side_effect=AssertionError("Personal memory must not run"))):
                # Instant command direct path
                owner._on_text_command("Tell me the current local time only.", manual=True)
                self.assertIn("Current local time:", owner.ui.show_content.call_args.args[1])

                # Agent planning E2E path
                owner.ui.show_content.reset_mock()
                owner._on_text_command("/agents plan Tell me the current local time only.", manual=True)
                self.assertTrue(done.wait(4))
                self.assertEqual(jobs[-1].status, "done")
                delivered = owner.ui.show_content.call_args_list[-1].args[1]
                self.assertIn("Current local time:", delivered)
                self.assertNotIn("mac_automation", delivered)
                self.assertNotIn("RAM", delivered)

    def test_e2e_java_hashmap_knowledge_separates_personal_memory_and_handles_missing_honestly(self):
        from core import prog_rag
        from memory import memory_manager

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            mem_file = root / "long_term.json"
            mem_file.write_text(json.dumps({
                "notes": {"travel_map": {"value": "Roadmap for local Mumbai coffee meetup with friend"}}
            }), encoding="utf-8")
            rag_db = root / "prog_rag.sqlite3"
            docs_dir = root / "java_docs"
            docs_dir.mkdir()
            (docs_dir / "HashMapGuide.java").write_text(
                "public class HashMapGuide { // Java HashMap stores key-value pairs in hash buckets for O(1) average lookup. }",
                encoding="utf-8",
            )
            prog_rag.index_directory(docs_dir, db_path=rag_db, library="jdk")

            # 1) When local programming knowledge DOES contain Java HashMap -> succeeds with relevant answer, zero personal memory.
            done = threading.Event()
            jobs = []
            owner = self._build_local_e2e_owner(root / "runs_ok", "real_local", jobs, done)
            with (patch.object(memory_manager, "MEMORY_FILE", mem_file),
                  patch.object(prog_rag, "PROG_RAG_DB", rag_db),
                  patch.object(main.confirm_gate, "pending_ticket", return_value=None),
                  patch("core.gemini.as_json", return_value=None)):
                owner._on_text_command("/agents plan Search the local programming knowledge base for Java HashMap.", manual=True)
                self.assertTrue(done.wait(4))
                self.assertEqual(jobs[-1].status, "done")
                delivered = owner.ui.show_content.call_args_list[-1].args[1]
                self.assertIn("HashMap", delivered)
                self.assertNotIn("Mumbai coffee", delivered)
                self.assertNotIn("personal memory", delivered.lower())

            # 2) When local programming knowledge does NOT contain Java HashMap (and unrelated memory exists) -> incomplete & honest.
            empty_rag = root / "empty_prog_rag.sqlite3"
            done2 = threading.Event()
            jobs2 = []
            owner2 = self._build_local_e2e_owner(root / "runs_miss", "real_local", jobs2, done2)
            with (patch.object(memory_manager, "MEMORY_FILE", mem_file),
                  patch.object(prog_rag, "PROG_RAG_DB", empty_rag),
                  patch("core.knowledge.search", return_value={"matches": [], "ranking": "keyword", "external_data_untrusted": True}),
                  patch("core.dsa_library.search", return_value={"status": "ok", "count": 0, "matches": []}),
                  patch.object(main.confirm_gate, "pending_ticket", return_value=None),
                  patch("core.gemini.as_json", return_value=None)):
                owner2._on_text_command("/agents plan Search the local programming knowledge base for Java HashMap.", manual=True)
                self.assertTrue(done2.wait(4))
                self.assertEqual(jobs2[-1].status, "incomplete")
                delivered2 = owner2.ui.show_content.call_args_list[-1].args[1]
                self.assertIn("not found", delivered2.lower())
                self.assertNotIn("Mumbai coffee", delivered2)

    def test_e2e_time_and_java_hashmap_combined_and_partial_incomplete_delivery(self):
        from core import prog_rag
        from memory import memory_manager

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            mem_file = root / "long_term.json"
            mem_file.write_text(json.dumps({"notes": {"diary": {"value": "Unrelated personal note"}}}), encoding="utf-8")
            empty_rag = root / "empty_prog_rag.sqlite3"

            done = threading.Event()
            jobs = []
            owner = self._build_local_e2e_owner(root / "runs_partial", "real_local", jobs, done)
            goal = "Get the current time and explain Java HashMap using available local knowledge."
            with (patch.object(memory_manager, "MEMORY_FILE", mem_file),
                  patch.object(prog_rag, "PROG_RAG_DB", empty_rag),
                  patch("core.knowledge.search", return_value={"matches": []}),
                  patch("core.dsa_library.search", return_value={"status": "ok", "count": 0, "matches": []}),
                  patch.object(main.confirm_gate, "pending_ticket", return_value=None),
                  patch("core.gemini.as_json", return_value=None)):
                owner._on_text_command(f"/agents plan {goal}", manual=True)
                self.assertTrue(done.wait(4))
                self.assertEqual(jobs[-1].status, "incomplete")
                delivered = owner.ui.show_content.call_args_list[-1].args[1]
                self.assertIn("Current local time:", delivered)
                self.assertIn("Unavailable (programmer)", delivered)
                self.assertNotIn("Unrelated personal note", delivered)

            # Now populate Java HashMap -> same combined request finishes 'done' with consolidated answer.
            rag_db = root / "prog_rag.sqlite3"
            docs_dir = root / "docs"
            docs_dir.mkdir()
            (docs_dir / "Collections.java").write_text(
                "public class Collections { // Java HashMap implements Map using hash buckets and equals/hashCode. }",
                encoding="utf-8",
            )
            prog_rag.index_directory(docs_dir, db_path=rag_db, library="jdk")
            done2 = threading.Event()
            jobs2 = []
            owner2 = self._build_local_e2e_owner(root / "runs_full", "real_local", jobs2, done2)
            with (patch.object(memory_manager, "MEMORY_FILE", mem_file),
                  patch.object(prog_rag, "PROG_RAG_DB", rag_db),
                  patch.object(main.confirm_gate, "pending_ticket", return_value=None),
                  patch("core.gemini.as_json", return_value=None)):
                owner2._on_text_command(f"/agents plan {goal}", manual=True)
                self.assertTrue(done2.wait(4))
                self.assertEqual(jobs2[-1].status, "done")
                delivered2 = owner2.ui.show_content.call_args_list[-1].args[1]
                self.assertIn("Current local time:", delivered2)
                self.assertIn("HashMap", delivered2)
                self.assertNotIn("Unrelated personal note", delivered2)

    def test_e2e_requests_explicitly_excluding_personal_memory(self):
        from core import agent_planner, agent_tools, prog_rag

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            goal = "Search local programming knowledge for Java HashMap without personal memory"
            bad_model_plan = {
                "goal": goal,
                "subtasks": [
                    {"id": "m", "role": "memory", "argument": "Java HashMap", "depends_on": [],
                     "data_sensitivity": "local_private", "expected_outcome": "mem", "verification_criteria": "non_empty"},
                ],
            }
            # Direct validation of a plan containing personal memory against an exclusion goal must deny.
            with self.assertRaises(agent_tools.AgentDenied):
                agent_planner.validate_structured_plan(agent_planner.AgentPlan(
                    goal=goal,
                    public=False,
                    planner_mode="model_assisted",
                    subtasks=(agent_planner._build_subtask("m", "memory", "Java HashMap"),),
                ))

            # decompose_with_model rejects the bad proposal and falls back to non-memory plan.
            safe_plan = agent_planner.decompose_with_model(goal, public=False, model_caller=lambda _p: bad_model_plan)
            self.assertNotIn("memory", {s.role for s in safe_plan.subtasks})
            self.assertEqual([s.role for s in safe_plan.subtasks], ["programmer"])

            done = threading.Event()
            jobs = []
            owner = self._build_local_e2e_owner(root / "runs_excl", "real_local", jobs, done)
            rag_db = root / "prog_rag.sqlite3"
            docs_dir = root / "docs"
            docs_dir.mkdir()
            (docs_dir / "HashMap.java").write_text("// HashMap in Java uses buckets and hashing", encoding="utf-8")
            prog_rag.index_directory(docs_dir, db_path=rag_db, library="jdk")
            with (patch.object(prog_rag, "PROG_RAG_DB", rag_db),
                  patch("memory.memory_manager.search_memory", side_effect=AssertionError("Personal memory excluded!")),
                  patch.object(main.confirm_gate, "pending_ticket", return_value=None),
                  patch("core.gemini.as_json", return_value=None)):
                owner._on_text_command(f"/agents plan {goal}", manual=True)
                self.assertTrue(done.wait(4))
                self.assertEqual(jobs[-1].status, "done")
                self.assertIn("HashMap", owner.ui.show_content.call_args_list[-1].args[1])
