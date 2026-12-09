import asyncio
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from actions.conversation_emotion import (
    KNOWLEDGE_DIR,
    LABELS,
    TOOL_NAME,
    conversation_emotion,
    conversation_guidance,
)
from core.action_loader import discover_actions


class ConversationEmotionTests(unittest.TestCase):
    def test_all_official_labels(self):
        self.assertEqual(len(set(LABELS)), 28)
        self.assertEqual(LABELS[-1], "neutral")
        for label in LABELS:
            with self.subTest(label=label):
                result = conversation_emotion({"labels": [label], "confidence": "clear"})
                self.assertEqual(result["labels"], [label])

    def test_mixed_joy_and_nervousness(self):
        # "I'm happy I got the job, but nervous about starting."
        result = conversation_emotion({
            "labels": ["joy", "nervousness", "joy", "neutral"], "confidence": "clear",
        })
        self.assertEqual(result["labels"], ["joy", "nervousness"])
        self.assertIn("positive moment", result["guidance"])
        self.assertIn("difficulty", result["guidance"])

    def test_tentative_hinglish(self):
        # "Haan, bahut badhiya..." could be sincere or sarcastic.
        result = conversation_emotion({"labels": ["annoyance"], "confidence": "tentative"})
        self.assertIn("tentative wording", result["guidance"])

    def test_ambiguous_and_invalid_predictions(self):
        for params in (
            {"labels": [], "confidence": "unknown"},
            {"labels": ["sadness"], "confidence": "unknown"},
            {"labels": ["clinical_depression"], "confidence": "clear"},
            {"labels": "sadness", "confidence": "clear"},
        ):
            with self.subTest(params=params):
                result = conversation_emotion(params)
                self.assertEqual(result["labels"], [])
                self.assertEqual(result["confidence"], "unknown")

    def test_missing_dataset_keeps_model_guidance(self):
        with tempfile.TemporaryDirectory() as directory:
            guidance = conversation_guidance(Path(directory))
        self.assertIn("Hindi, or Hinglish", guidance)
        self.assertNotIn("annotation examples", guidance)

    @unittest.skipUnless((KNOWLEDGE_DIR / "train.tsv").is_file(), "GoEmotions is installed separately")
    def test_installed_examples_and_storage(self):
        guidance = conversation_guidance()
        self.assertIn("annotation examples", guidance)
        self.assertIn('"labels": ["gratitude", "optimism"]', guidance)
        size = sum(path.stat().st_size for path in KNOWLEDGE_DIR.rglob("*") if path.is_file())
        self.assertLessEqual(size, 6_000_000)

    def test_live_dispatch_for_hindi_grief_does_not_log_or_cache_labels(self):
        from main import SierraLive

        root = Path(__file__).resolve().parents[1]
        registry = discover_actions(root / "actions", logger=lambda _: None)
        self.assertTrue(registry.has(TOOL_NAME))
        app = SimpleNamespace(
            ui=SimpleNamespace(set_state=lambda _: None, muted=True),
            _action_registry=registry,
            _plugin_registry=SimpleNamespace(scheduling=lambda _: None),
            speak=None,
        )
        app._execute_tool_once = SierraLive._execute_tool_once.__get__(app)
        # Simulate the Live model's call after "मुझे अपने पिता की बहुत याद आ रही है।"
        call = SimpleNamespace(
            name=TOOL_NAME, args={"labels": ["grief", "sadness"], "confidence": "clear"}, id="test",
        )
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            response = asyncio.run(SierraLive._execute_tool(app, call))
        self.assertEqual(response.response["result"]["labels"], ["grief", "sadness"])
        self.assertNotIn("grief", log.getvalue())
        self.assertNotIn("sadness", log.getvalue())
