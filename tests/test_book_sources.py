import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from actions.local_data import access_local_data
from core.book_sources import overview, ranked_passages
from core import local_data


class BookSourceTests(unittest.TestCase):
    def test_overview_draws_from_later_pages(self):
        sections = tuple((f"Page {index}", f"Sample {index}") for index in range(1, 101))
        result = overview(sections)
        self.assertIn("[Page 1]", result)
        self.assertIn("[Page 100]", result)

    def test_relevant_passages_rank_distinct_pages(self):
        sections = (
            ("Page 1", "The book describes leadership and negotiation."),
            ("Page 27", "Negotiation leverage depends on having credible alternatives."),
            ("Page 65", "Leverage and negotiation can shift during a bargaining process."),
        )
        passages = ranked_passages(sections, "what is negotiation leverage")
        self.assertIn("[Page 27]", passages[0][1])
        self.assertIn("[Page 65]", passages[1][1])
        self.assertEqual(len(passages), 3)

    def test_nested_folder_search_uses_contents_and_reads_file_updates(self):
        with tempfile.TemporaryDirectory() as location:
            root = Path(location) / "Given Data"
            folder = root / "Emotional & Social" / "Power & Social Strategy"
            folder.mkdir(parents=True)
            first = folder / "Book One.txt"
            first.write_text("Bargaining leverage can come from having alternatives.", encoding="utf-8")
            (folder / "Book Two.txt").write_text("Bargaining can create leverage through information.", encoding="utf-8")
            (folder / ".private.txt").write_text("Bargaining leverage.", encoding="utf-8")
            with patch.object(local_data, "GIVEN_DATA", root):
                folders = access_local_data({"action": "list_folders"}).splitlines()
                nested = "Given Data/Emotional & Social/Power & Social Strategy"
                self.assertIn(nested, folders)
                args = {"action": "search_books", "query": nested, "topic": "bargaining leverage"}
                result = access_local_data(args)
                self.assertIn("Source: Book One.txt", result)
                self.assertIn("Source: Book Two.txt", result)
                self.assertNotIn(".private.txt", result)
                first.write_text("Revised: bargaining leverage can come from credible alternatives.", encoding="utf-8")
                self.assertIn("Revised:", access_local_data(args))
