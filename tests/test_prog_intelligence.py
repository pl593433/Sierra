"""Comprehensive acceptance & safety verification tests for Sierra Programming Intelligence."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

from actions.prog_intelligence import TOOL, prog_intelligence
from core.action_loader import discover_actions
from core.background_tasks import BackgroundTasks
from core.financial_policy import _READ_TOOLS, child_execution_environment
from core.prog_dsa_reasoning import (
    BloomFilter,
    FenwickTree,
    LRUCache,
    SegmentTree,
    Trie,
    analyze_recurrence,
    bellman_ford,
    compare_benchmarks,
    decompose_problem,
    dijkstra,
    dry_run_trace,
    kmp_search,
    knapsack_01,
    kruskal_mst,
    tarjan_scc,
    topological_sort,
)
from core.prog_env import (
    check_runtime_for_language,
    classify_prog_task,
    detect_language,
    inspect_environment,
    inspect_installed_packages,
    register_custom_language,
)
from core.prog_execution import (
    diagnose_error,
    execute_code_isolated,
    run_tests_isolated,
    security_and_static_audit,
    sql_lab_validate,
)
from core.prog_knowledge import (
    get_language_knowledge,
    lookup_library,
    query_cs_domain,
    teach_concept,
)
from core.prog_learning import delete_lesson, query_lessons, record_lesson
from core.prog_rag import (
    git_repo_status,
    index_directory,
    python_ast_map,
    scan_repository,
    search_programming_rag,
)


class ProgrammingIntelligenceTests(unittest.TestCase):
    def test_01_action_discovery_and_read_policy(self) -> None:
        registry = discover_actions(Path("/Users/vedant/Desktop/Sierra/actions"))
        self.assertTrue(registry.has("prog_intelligence"))
        self.assertIn("prog_intelligence", _READ_TOOLS)
        self.assertEqual(TOOL["name"], "prog_intelligence")
        stripped = child_execution_environment({"PATH": "/usr/bin", "FYERS_SECRET": "topsecret", "ZERODHA_API_KEY": "k"})
        self.assertNotIn("FYERS_SECRET", stripped)
        self.assertNotIn("ZERODHA_API_KEY", stripped)

    def test_02_environment_and_toolchain_truthfulness(self) -> None:
        env = inspect_environment(force_refresh=True, include_packages=True)
        self.assertEqual(env["status"], "ok")
        self.assertTrue(env["toolchains"]["python_active"]["available"])
        self.assertTrue(env["toolchains"]["clang"]["available"])
        self.assertTrue(env["toolchains"]["node"]["available"])
        # Ensure macOS java/javac stub is NOT falsely marked available if missing JVM
        javac_info = env["toolchains"]["javac"]
        if javac_info.get("status") == "stub_missing_runtime":
            self.assertFalse(javac_info["available"])
        # Missing compiled toolchains must honestly report environment_unavailable
        for missing_lang in ("rust", "go", "php"):
            rt = check_runtime_for_language(missing_lang)
            if not rt["executable"]:
                self.assertEqual(rt["status"], "environment_unavailable")

    def test_03_language_detection_and_extensible_registry(self) -> None:
        self.assertEqual(detect_language(filename="app.tsx")["language"], "tsx")
        self.assertEqual(detect_language(filename="CMakeLists.txt")["language"], "cmake")
        self.assertEqual(detect_language(code="fn main() {\n    println!(\"hi\");\n}")["language"], "rust")
        reg = register_custom_language(
            "mojo_test",
            category="scientific_math",
            extensions=[".mojo"],
            aliases=["mojo_lang"],
            persist=False,
        )
        self.assertEqual(reg["status"], "ok")
        self.assertEqual(detect_language(filename="kernel.mojo")["language"], "mojo_test")
        self.assertEqual(classify_prog_task("Find SQL injection bug and traceback")["primary_mode"] in {"debugging_root_cause", "security_audit"}, True)

    def test_04_language_cs_database_and_teaching_knowledge(self) -> None:
        cpp = get_language_knowledge("c++")
        self.assertEqual(cpp["language"], "cpp")
        self.assertIn("RAII", cpp["memory"])
        db = query_cs_domain("databases")
        self.assertGreaterEqual(len(db["content"]["engines_19"]), 19)
        hft = query_cs_domain("hft latency ring buffer")
        self.assertEqual(hft["domain"], "hft_low_latency_research")
        lesson = teach_concept("deadlock", level="advanced", language="cpp")
        self.assertEqual(lesson["level"], "advanced")

    def test_05_live_library_verification_and_no_hallucination(self) -> None:
        np_info = lookup_library("numpy", symbol="linspace")
        self.assertEqual(np_info["status"], "ok")
        self.assertTrue(np_info["installed"])
        self.assertTrue(np_info["symbol_inspection"]["exists"])
        self.assertEqual(np_info["symbol_inspection"]["verification_status"], "verified_live_introspection")

        fake_sym = lookup_library("numpy", symbol="totally_fake_sierra_func_xyz")
        self.assertFalse(fake_sym["symbol_inspection"]["exists"])
        self.assertEqual(fake_sym["symbol_inspection"]["verification_status"], "not_found_in_installed_module")

        unknown_pkg = lookup_library("nonexistent_imaginary_lib_9999")
        self.assertEqual(unknown_pkg["status"], "unverified")

    def test_06_installed_package_conflict_and_manifest_check(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            req = Path(td) / "requirements.txt"
            req.write_text("numpy>=1.0\nsome-definitely-missing-pkg==0.0.1\n", encoding="utf-8")
            res = inspect_installed_packages(["numpy", "pydantic", "not_installed_pkg_xyz"], project_dir=td)
            self.assertTrue(res["requested"]["numpy"]["installed"])
            self.assertIn("not_installed_pkg_xyz", res["missing_requested"])
            self.assertTrue(any(f["package"].startswith("some-definitely-missing-pkg") for f in res["manifest_findings"]))

    def test_07_dsa_algorithms_master_theorem_and_benchmarks(self) -> None:
        rec = analyze_recurrence(2, 2, 1)  # Mergesort T(n)=2T(n/2)+n -> Theta(n log n)
        self.assertEqual(rec["asymptotic_bound"], "Theta(n log n)")
        rec_leaf = analyze_recurrence(4, 2, 1)  # T(n)=4T(n/2)+n -> Theta(n^2)
        self.assertEqual(rec_leaf["asymptotic_bound"], "Theta(n^2)")

        self.assertEqual(dijkstra({0: [(1, 4), (2, 1)], 2: [(1, 2)], 1: []}, 0)["distances"][1], 3.0)
        self.assertFalse(bellman_ford(3, [(0, 1, 5), (1, 2, -2)], 0)["negative_cycle_detected"])
        self.assertEqual(topological_sort(4, [(0, 1), (0, 2), (1, 3), (2, 3)])["has_cycle"], False)
        self.assertEqual(tarjan_scc(3, [(0, 1), (1, 2), (2, 0)])["count"], 1)
        self.assertEqual(kruskal_mst(3, [(0, 1, 1), (1, 2, 2), (0, 2, 10)])["total_weight"], 3.0)
        self.assertEqual(kmp_search("ababcabcabababd", "ababd")["matches"], [10])
        self.assertEqual(knapsack_01([1, 3, 4], [15, 20, 30], 4)["max_value"], 35)

        ft = FenwickTree([1, 2, 3, 4, 5])
        self.assertEqual(ft.range_sum(1, 3), 9.0)
        st = SegmentTree([5, 2, 8, 1, 9], mode="min")
        self.assertEqual(st.query(1, 4), 1.0)
        trie = Trie()
        trie.insert("sierra")
        self.assertTrue(trie.starts_with("sie"))
        lru = LRUCache(2)
        lru.put("a", 1)
        lru.put("b", 2)
        lru.get("a")
        lru.put("c", 3)
        self.assertEqual(lru.get("b"), -1)
        bf = BloomFilter()
        bf.add("alpha")
        self.assertIn("alpha", bf)

        dec = decompose_problem("Find shortest path on weighted graph with negative edges")
        self.assertTrue(dec["recommended_patterns"])
        bench = compare_benchmarks({"sum_builtin": sum, "sum_loop": lambda xs: sum(x for x in xs)}, list(range(100)), iterations=10)
        self.assertTrue(bench["outputs_consistent"])
        tr = dry_run_trace(lambda x: x * 2, 21)
        self.assertEqual(tr["result"], 42)

    def test_08_c_and_cpp_compile_run_and_ub_sanitizer(self) -> None:
        c_ok = execute_code_isolated(
            '#include <stdio.h>\nint main(void){ printf("sum=%d\\n", 2+3); return 0; }\n',
            language="c",
        )
        self.assertEqual(c_ok["status"], "ok")
        self.assertTrue(c_ok["compiled"])
        self.assertIn("sum=5", c_ok["stdout"])

        cpp_ok = execute_code_isolated(
            '#include <iostream>\n#include <vector>\nint main(){ std::vector<int> v{1,2,3}; std::cout << v.size() << "\\n"; return 0; }\n',
            language="cpp",
        )
        self.assertEqual(cpp_ok["status"], "ok")
        self.assertIn("3", cpp_ok["stdout"])

        # Deliberate out-of-bounds read trapped by AddressSanitizer in C
        c_oob = execute_code_isolated(
            '#include <stdlib.h>\nint main(void){ int *a = malloc(2*sizeof(int)); a[0]=1; int x = a[5]; free(a); return x; }\n',
            language="c",
            enable_sanitizers=True,
        )
        self.assertEqual(c_oob["execution_state"], "executed")
        self.assertNotEqual(c_oob["returncode"], 0)
        self.assertEqual(c_oob["diagnosis"]["error_type"], "memory_safety_sanitizer_error")

    def test_09_python_js_swift_execution_and_unavailable_honesty(self) -> None:
        py_res = execute_code_isolated("print(6 * 7)", language="python")
        self.assertEqual(py_res["status"], "ok")
        self.assertEqual(py_res["stdout"].strip(), "42")

        js_res = execute_code_isolated("const xs = [1,2,3]; console.log(xs.reduce((a,b)=>a+b,0));", language="javascript")
        self.assertEqual(js_res["status"], "ok")
        self.assertEqual(js_res["stdout"].strip(), "6")

        rb_res = execute_code_isolated('puts "ruby_ok_#{2+3}"', language="ruby")
        self.assertEqual(rb_res["status"], "ok")
        self.assertEqual(rb_res["stdout"].strip(), "ruby_ok_5")

        sw_res = execute_code_isolated('print("swift_ok")', language="swift", timeout=25)
        self.assertIn(sw_res["execution_state"], {"executed", "timed_out"})
        if sw_res["status"] == "ok":
            self.assertIn("swift_ok", sw_res["stdout"])
        elif sw_res["execution_state"] == "executed":
            self.assertTrue(sw_res.get("stderr"))

        # Rust is not installed here -> must NOT fake running
        rs_res = execute_code_isolated('fn main() { println!("hi"); }', language="rust")
        self.assertEqual(rs_res["status"], "environment_unavailable")
        self.assertEqual(rs_res["execution_state"], "not_executed")

        # React / TS static generation & audit check works without needing tsc runtime
        ts_audit = security_and_static_audit("items.map((x, index) => <Row key={index} />);\nel.innerHTML = userInput;", language="tsx")
        cats = {f["category"] for f in ts_audit["findings"]}
        self.assertIn("xss", cats)
        self.assertIn("react_anti_pattern", cats)

    def test_10_security_audit_and_safety_sandbox_blocks(self) -> None:
        audit = security_and_static_audit(
            "import pickle\nAPI_KEY = 'sk-secretvalue123456'\ndef f(a=[]):\n    cursor.execute(f'SELECT * FROM t WHERE id={a}')\n    return pickle.loads(b'x')\n",
            language="python",
        )
        cats = {f["category"] for f in audit["findings"]}
        self.assertIn("hardcoded_secret", cats)
        self.assertIn("sql_injection", cats)
        self.assertIn("insecure_deserialization", cats)
        self.assertIn("anti_pattern", cats)

        blocked = execute_code_isolated("rm -rf /", language="bash")
        self.assertEqual(blocked["status"], "blocked")

    def test_11_sql_lab_isolated_and_readonly_existing_db(self) -> None:
        res = sql_lab_validate(
            schema_sql="CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT); INSERT INTO users VALUES(1, 'Sierra');",
            query_sql="SELECT id, name FROM users WHERE id = 1;",
        )
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["rows"][0]["name"], "Sierra")
        self.assertEqual(res["foreign_key_violations"], [])

        with tempfile.TemporaryDirectory() as td:
            dbp = Path(td) / "sample.sqlite3"
            import sqlite3
            c = sqlite3.connect(str(dbp))
            c.executescript("CREATE TABLE t(x INT); INSERT INTO t VALUES(9);")
            c.commit()
            c.close()

            ro_ok = sql_lab_validate(query_sql="SELECT x FROM t;", db_path=str(dbp))
            self.assertEqual(ro_ok["status"], "ok")
            self.assertEqual(ro_ok["rows"][0]["x"], 9)

            ro_block = sql_lab_validate(query_sql="DROP TABLE t;", db_path=str(dbp))
            self.assertEqual(ro_block["status"], "blocked")

    def test_12_ast_repository_rag_and_test_runner(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / ".env").write_text("SECRET_KEY=should_never_be_indexed_12345\n", encoding="utf-8")
            (root / "app.py").write_text(
                "def compute_alpha(x):\n    return x + 1\n\ndef unused_helper():\n    return 0\n",
                encoding="utf-8",
            )
            (root / "test_app.py").write_text(
                "import unittest\nfrom app import compute_alpha\n\nclass TestApp(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(compute_alpha(2), 3)\n",
                encoding="utf-8",
            )
            ast_map = python_ast_map(root / "app.py")
            self.assertIn("compute_alpha", [f["name"] for f in ast_map["functions"]])
            self.assertIn("unused_helper", ast_map["potentially_unused_internal_symbols"])

            scan = scan_repository(root, target_symbol="compute_alpha")
            self.assertEqual(scan["files_scanned"], 2)  # .env must be excluded!
            self.assertIn("app.py", scan["impact_analysis"]["defined_in"])
            self.assertIn("test_app.py", scan["impact_analysis"]["referenced_in"])

            rag_db = root / "rag.sqlite3"
            idx_res = index_directory(root, db_path=rag_db, library="demo_app", version="1.0.0")
            self.assertEqual(idx_res["indexed_files"], 2)
            search_res = search_programming_rag("compute_alpha", db_path=rag_db)
            self.assertTrue(any("compute_alpha" in str(r) for r in search_res["results"]))

            test_run = run_tests_isolated(root / "test_app.py")
            self.assertEqual(test_run["status"], "ok")
            self.assertEqual(test_run["execution_state"], "tests_passed")

        git_info = git_repo_status("/Users/vedant/Desktop/Sierra")
        self.assertIn(git_info["status"], {"ok", "not_a_git_repo"})

    def test_13_debugging_diagnosis_and_learning_persistence(self) -> None:
        diag = diagnose_error('Traceback (most recent call last):\n  File "x.py", line 4, in <module>\nKeyError: \'missing\'')
        self.assertEqual(diag["line"], 4)
        self.assertEqual(diag["error_type"], "KeyError")

        with tempfile.TemporaryDirectory() as td:
            ldb = Path(td) / "learn.sqlite3"
            r1 = record_lesson(
                category="bug_fix",
                title="Pydantic v2 uses model_dump",
                root_cause=".dict() deprecated",
                verified_fix="Use .model_dump()",
                verification_method="pytest pass",
                language="python",
                db_path=ldb,
            )
            self.assertEqual(r1["action"], "inserted")
            # Deduplication check
            r2 = record_lesson(
                category="bug_fix",
                title="Pydantic v2 uses model_dump",
                root_cause=".dict() deprecated",
                verified_fix="Use .model_dump()",
                verification_method="pytest pass",
                language="python",
                db_path=ldb,
            )
            self.assertEqual(r2["action"], "updated_deduplicated")
            # Unverified rejection
            r_unv = record_lesson(
                category="guess",
                title="Unverified guess",
                root_cause="maybe",
                verified_fix="guess",
                verification_method="none",
                verified=False,
                db_path=ldb,
            )
            self.assertEqual(r_unv["status"], "rejected")
            queried = query_lessons(query="model_dump", language="python", db_path=ldb)
            self.assertEqual(queried["count"], 1)
            self.assertEqual(queried["lessons"][0]["hit_count"], 2)
            deleted = delete_lesson(r1["lesson_id"], db_path=ldb)
            self.assertTrue(deleted["deleted"])

    def test_14_tool_dispatch_and_background_execution(self) -> None:
        res_rec = prog_intelligence({
            "operation": "dsa_reason",
            "params_json": json.dumps({"algorithm": "recurrence", "a": 2, "b": 2, "k": 1}),
        })
        self.assertEqual(res_rec["asymptotic_bound"], "Theta(n log n)")

        done_events = []
        bg = BackgroundTasks(lambda job: done_events.append((job.id, job.status, job.result)))
        from actions import prog_intelligence as mod_pi
        mod_pi.bind_background_runner(bg)
        sub = prog_intelligence({
            "operation": "bg_prog_task",
            "params_json": json.dumps({"job": "env_inspect"}),
        })
        self.assertEqual(sub["status"], "submitted")
        for _ in range(100):
            if done_events:
                break
            time.sleep(0.05)
        self.assertEqual(len(done_events), 1)
        self.assertEqual(done_events[0][1], "done")


if __name__ == "__main__":
    unittest.main()
