import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from actions import dsa_reference
from core import dsa_library, knowledge
from core.action_loader import discover_actions


def _make_sample_library(root: Path) -> Path:
    dsa_root = root / "Given Data" / "Programming" / "450-DSA-Questions"
    (dsa_root / "Java" / "array").mkdir(parents=True)
    (dsa_root / "Java" / "binnarytree").mkdir(parents=True)
    (dsa_root / "c++" / "array").mkdir(parents=True)
    (dsa_root / "c++" / "BST").mkdir(parents=True)
    (dsa_root / "python" / "Array").mkdir(parents=True)

    (dsa_root / "Java" / "array" / "largestsumsubarray.java").write_text(
        "package array;\npublic class largestsumsubarray {\n    public static void sumsubarray(int[] arr) {}\n}\n",
        encoding="utf-8",
    )
    (dsa_root / "Java" / "binnarytree" / "diagnoltraversal.java").write_text(
        "package binnarytree;\npublic class diagnoltraversal {\n    public static void diagonal() {}\n}\n",
        encoding="utf-8",
    )
    (dsa_root / "c++" / "array" / "Kadane's Algorithm.cpp").write_text(
        "// Maximum contiguous subarray sum\nint maxSubarraySum(int arr[], int n) { return 0; }\n",
        encoding="utf-8",
    )
    (dsa_root / "c++" / "BST" / "brothers_from_different_roots.c++").write_text(
        "// Count pairs from two BSTs\nint countPairs() { return 0; }\n",
        encoding="utf-8",
    )
    (dsa_root / "python" / "Array" / "largest_subarray_sum.py").write_text(
        "# Kadane's algorithm for maximum subarray sum\ndef maxSubArraySum(a):\n    return max(a)\n",
        encoding="utf-8",
    )
    (dsa_root / "python" / "readme.md").write_text(
        "# Python Solutions\n\n"
        "Q. No. | Description | Solution | Topic\n"
        "------ | ----------- | -------- | -----\n"
        "8 | Largest sum of contiguous subarray | [here](https://github.com/example/450-DSA-Questions/blob/main/python/Array/largest_subarray_sum.py) | `Array`\n",
        encoding="utf-8",
    )
    dsa_library.write_installed_metadata(dsa_root, archive_sha256="abc123")
    return dsa_root


class DsaLibraryTests(unittest.TestCase):
    def setUp(self):
        dsa_library._cached_catalog.cache_clear()

    def test_overview_topics_and_readme_enrichment(self):
        with tempfile.TemporaryDirectory() as tmp:
            dsa_root = _make_sample_library(Path(tmp))
            ov = dsa_library.overview(dsa_root)
            self.assertEqual(ov["status"], "ok")
            self.assertEqual(ov["total_solutions"], 5)
            self.assertEqual(ov["languages"], {"cpp": 2, "java": 2, "python": 1})
            self.assertTrue(ov["external_data_untrusted"])

            topics = dsa_library.list_topics(dsa_root)
            by_name = {row["topic"]: row for row in topics["topics"]}
            self.assertEqual(by_name["Arrays"]["total"], 3)
            self.assertEqual(by_name["Binary Tree"]["java"], 1)
            self.assertEqual(by_name["Binary Search Tree"]["cpp"], 1)

            py_match = dsa_library.search("largest subarray sum", language="python", root=dsa_root)
            self.assertEqual(py_match["matches"][0]["title"], "Largest sum of contiguous subarray")

    def test_alias_and_typo_search_and_cross_language_siblings(self):
        with tempfile.TemporaryDirectory() as tmp:
            dsa_root = _make_sample_library(Path(tmp))

            kadane = dsa_library.search("kadane", root=dsa_root)
            self.assertGreaterEqual(kadane["count"], 2)
            langs = {m["language"] for m in kadane["matches"]}
            self.assertIn("java", langs)
            self.assertIn("cpp", langs)

            diag = dsa_library.search("diagonal traversal", topic="binary tree", root=dsa_root)
            self.assertEqual(diag["count"], 1)
            self.assertEqual(diag["matches"][0]["title"], "Diagonal Traversal")

            sol = dsa_library.get_solution("largest sum subarray", language="java", root=dsa_root)
            self.assertEqual(sol["status"], "ok")
            self.assertEqual(sol["language"], "java")
            self.assertIn("sumsubarray", sol["code"])
            sibling_langs = {s["language"] for s in sol["other_languages"]}
            self.assertIn("python", sibling_langs)

    def test_path_traversal_guard_and_missing_dataset(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing"
            self.assertEqual(dsa_library.overview(missing)["status"], "unavailable")
            self.assertEqual(dsa_library.search("kadane", root=missing)["status"], "unavailable")

            dsa_root = _make_sample_library(Path(tmp))
            secret = Path(tmp) / "secret.txt"
            secret.write_text("do not leak", encoding="utf-8")
            # Direct traversal path must not resolve outside dsa_root.
            bad = dsa_library.get_solution("../../../secret.txt", root=dsa_root)
            self.assertNotEqual(bad.get("code"), "do not leak")

    def test_practice_deterministic_seed(self):
        with tempfile.TemporaryDirectory() as tmp:
            dsa_root = _make_sample_library(Path(tmp))
            first = dsa_library.practice_problem(topic="arrays", seed=42, root=dsa_root)
            second = dsa_library.practice_problem(topic="arrays", seed=42, root=dsa_root)
            self.assertEqual(first["status"], "ok")
            self.assertEqual(first["id"], second["id"])
            self.assertNotIn("code", first)

    def test_action_discovery_and_hud_display(self):
        root = Path(__file__).resolve().parents[1]
        registry = discover_actions(root / "actions", logger=lambda _: None)
        self.assertTrue(registry.has(dsa_reference.TOOL_NAME))

        with tempfile.TemporaryDirectory() as tmp:
            dsa_root = _make_sample_library(Path(tmp))
            player = Mock()
            with (
                patch.object(dsa_library, "DSA_DIR", dsa_root),
                patch("actions.dsa_reference.get_solution", side_effect=lambda q, language="": dsa_library.get_solution(q, language=language, root=dsa_root)),
            ):
                raw = dsa_reference.run({"action": "get", "query": "kadane", "language": "cpp"}, player=player)
            parsed = json.loads(raw)
            self.assertEqual(parsed["status"], "ok")
            self.assertEqual(parsed["language"], "cpp")
            player.show_content.assert_called_once()

    def test_knowledge_index_handles_code_extensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            corpus = root / "Given Data"
            dsa_root = _make_sample_library(root)
            self.assertTrue(dsa_root.is_dir())
            index = root / "knowledge.sqlite3"
            report = knowledge.refresh(corpus, index)
            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["skipped"], {})
            res = knowledge.search("maxSubarraySum", index, rerank=False)
            self.assertTrue(res["matches"])
            self.assertIn("Programming/450-DSA-Questions", res["matches"][0]["source"])

    def test_installed_dataset_integrity(self):
        try:
            installed = dsa_library.DSA_DIR.is_dir()
        except PermissionError:
            self.skipTest("External Desktop/Sierra Data directory is not accessible in sandbox")
        if not installed:
            self.skipTest("450-DSA-Questions dataset is installed separately")
        ov = dsa_library.overview()
        self.assertEqual(ov["status"], "ok")
        self.assertEqual(ov["total_solutions"], 649)
        self.assertEqual(ov["languages"], {"cpp": 182, "java": 416, "python": 51})
        self.assertEqual(ov["topic_count"], 17)
        sol = dsa_library.get_solution("chocolate distribution", language="python")
        self.assertEqual(sol["status"], "ok")
        self.assertEqual(sol["topic"], "Arrays")
