import unittest
from types import SimpleNamespace

from actions.web_search import _open_research_tab, _public_source_key, _source_links


class ResearchSourceTests(unittest.TestCase):
    def test_direct_local_and_credential_urls_are_rejected_before_open(self):
        for url in ("http://localhost/index", "http://127.0.0.1/news", "http://[::1]/",
                    "http://2130706433/", "http://0x7f.0.0.1/", "https://printer.local/",
                    "https://account:secret@example.com/", "https://example.com:8123/",
                    "file:///tmp/report", "https://example.com/\npage"):
            with self.subTest(url=url):
                self.assertIsNone(_public_source_key(url))
                self.assertFalse(_open_research_tab(url))
        self.assertIsNotNone(_public_source_key("https://example.com/report?id=12"))
        self.assertNotEqual(_public_source_key("https://example.com/report?id=12"),
                            _public_source_key("https://example.com/report?id=13"))

    def test_grounding_and_retrieval_metadata_deduplicate_and_preserve_original_url(self):
        source = "https://example.com/report#findings"
        chunk = SimpleNamespace(web=SimpleNamespace(uri=source, title="Primary report"))
        grounded = SimpleNamespace(grounding_chunks=[chunk, SimpleNamespace()])
        successful = "URL_RETRIEVAL_STATUS_SUCCESS"
        retrieved = SimpleNamespace(url_metadata=[
            SimpleNamespace(retrieved_url="https://EXAMPLE.com:443/report#intro",
                            url_retrieval_status=successful),
            SimpleNamespace(retrieved_url="http://service.internal/report", url_retrieval_status=successful),
            SimpleNamespace(retrieved_url="https://example.org/", url_retrieval_status="FAILED"),
        ])
        response = SimpleNamespace(candidates=[
            SimpleNamespace(grounding_metadata=grounded, url_context_metadata=retrieved)
        ])
        self.assertEqual(_source_links(response), {source: "Primary report"})
