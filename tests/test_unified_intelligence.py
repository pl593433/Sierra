import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from core import knowledge, pronunciation, productivity_integrations
from memory import memory_manager


class KnowledgeTests(unittest.TestCase):
    def test_index_search_update_and_delete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corpus = root / "Given Data"
            corpus.mkdir()
            for folder, text in (("Strategy", "Risk management and liquidity."),
                                 ("Finance", "Liquidity enables quick trade execution.")):
                path = corpus / folder
                path.mkdir()
                (path / "primer.txt").write_text(text)
            (corpus / "sample.jsonl").write_text('{"term":"liquidity","value":"market depth"}\n')
            (corpus / "unsupported.zip").write_bytes(b"archive")
            index = root / "index.sqlite3"
            report = knowledge.refresh(corpus, index)
            self.assertEqual(report["changed"], 3)
            self.assertIn("unsupported.zip", report["skipped"])
            self.assertEqual(knowledge.refresh(corpus, index)["changed"], 0)
            with patch.object(knowledge, "embed_passages", side_effect=RuntimeError):
                result = knowledge.search("liquidity", index)
                self.assertTrue(result["external_data_untrusted"])
                self.assertGreaterEqual(len({row["domain"] for row in result["matches"]}), 2)
                self.assertEqual(knowledge.search('" OR *', index)["matches"], [])
            (corpus / "Strategy/primer.txt").unlink()
            (corpus / "Finance/primer.txt").write_text("Settlement occurs after clearing.")
            knowledge.refresh(corpus, index)
            self.assertEqual(len(knowledge.search("settlement", index)["matches"]), 1)
            self.assertTrue(all("Strategy" not in row["source"] for row in knowledge.search("liquidity", index)["matches"]))


class PronunciationTests(unittest.TestCase):
    def test_normalization_and_persistence(self):
        self.assertEqual(pronunciation.normalize("Tik hai, Sir. API 5%.", {}),
                         "ठीक है, Sir. A P I 5 प्रतिशत.")
        self.assertEqual(pronunciation.normalize("Python 3.12 and SQL.", {}),
                         "Python 3.12 and S Q L.")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "speech.sqlite3"
            pronunciation.remember("Sierra", "सिएरा", path)
            pronunciation.remember("sierra", "सियेरा", path)
            self.assertEqual(pronunciation.normalize("Sierra", pronunciation.corrections(path)), "सियेरा")
            with self.assertRaises(ValueError):
                pronunciation.remember("Sierra", "<script>", path)
            self.assertTrue(pronunciation.reset("SIERRA", path))
            self.assertEqual(pronunciation.corrections(path), {})


class ReliabilityTests(unittest.TestCase):
    def test_parallel_memory_updates_and_removal(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(memory_manager, "MEMORY_PATH", Path(directory) / "m.json"):
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(lambda index: memory_manager.remember(str(index), "value"), range(12)))
            self.assertEqual(len(memory_manager.load_memory()["notes"]), 12)
            memory_manager.forget("0")
            self.assertNotIn("0", memory_manager.load_memory()["notes"])

    def test_rate_limited_read_retries_but_write_does_not(self):
        limited = Mock(status_code=429, headers={"Retry-After": "0"})
        success = Mock(status_code=200, json=lambda: {"results": []})
        with patch.object(productivity_integrations.requests, "request", side_effect=[limited, success]) as request:
            self.assertEqual(productivity_integrations._call("notion", "private", "GET", "/users/me"), {"results": []})
            self.assertEqual(request.call_count, 2)
        with patch.object(productivity_integrations.requests, "request", return_value=limited) as request:
            with self.assertRaises(productivity_integrations.IntegrationError) as error:
                productivity_integrations._call("notion", "private", "POST", "/pages")
            self.assertEqual(request.call_count, 1)
            self.assertNotIn("private", str(error.exception))
