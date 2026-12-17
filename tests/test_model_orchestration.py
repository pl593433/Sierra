from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core import gemini, model_orchestration, runtime_metrics


class ModelOrchestrationTests(unittest.TestCase):
    def setUp(self):
        gemini.clear_cache()
        self.enterContext(patch.object(gemini, "_cached_key", "synthetic-key"))
        self.enterContext(patch.object(gemini, "_secondary_models", {}))
        self.enterContext(patch.object(gemini, "_token_budget_cap", None))
        self.enterContext(patch.object(gemini, "_health", gemini.OrderedDict()))
        self.enterContext(patch.dict(runtime_metrics._tokens, {}, clear=True))

    def test_response_cache_and_inflight_dedup_prevent_duplicate_sdk_calls(self):
        reply = SimpleNamespace(text="Cached result", usage_metadata=SimpleNamespace(prompt_token_count=4, candidates_token_count=3))
        generate = Mock(return_value=reply)
        client = Mock(models=SimpleNamespace(generate_content=generate))
        with patch.object(gemini, "client", return_value=client):
            first = gemini.call("Explain primes", text_only=True, cache=True)
            second = gemini.call("Explain primes", text_only=True, cache=True)
        self.assertIs(first, reply)
        self.assertIs(second, reply)
        generate.assert_called_once()

        entered = threading.Event()
        release = threading.Event()

        def slow_generate(**kwargs):
            entered.set()
            release.wait(2)
            return SimpleNamespace(text="Shared inflight")

        client2 = Mock(models=SimpleNamespace(generate_content=slow_generate))
        gemini.clear_cache()
        with patch.object(gemini, "client", return_value=client2):
            with ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(gemini.call, "Parallel same prompt", text_only=True, dedup=True)
                self.assertTrue(entered.wait(2))
                f2 = pool.submit(gemini.call, "Parallel same prompt", text_only=True, dedup=True)
                release.set()
                r1, r2 = f1.result(2), f2.result(2)
        self.assertEqual(r1.text, "Shared inflight")
        self.assertEqual(r2.text, "Shared inflight")

    def test_token_budget_blocks_overbudget_calls_and_streaming_works(self):
        with TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "keys.json"
            cfg.write_text(json.dumps({"gemini_api_key": "synthetic", "model_token_budget": 10}), encoding="utf-8")
            with (patch.object(gemini, "_KEY_FILE", cfg),
                  patch.dict(runtime_metrics._tokens, {}, clear=True)):
                gemini.api_key(refresh=True)
                runtime_metrics.record_tokens("gemini", 8, 5)
                self.assertIsNone(gemini.call("hello", text_only=True))

        with patch.object(gemini, "_token_budget_cap", None):
            chunks = [SimpleNamespace(text="Hello "), SimpleNamespace(text="world")]
            client = Mock(models=SimpleNamespace(generate_content_stream=Mock(return_value=iter(chunks))))
            with patch.object(gemini, "client", return_value=client):
                out = list(gemini.stream("Stream test", text_only=True))
            self.assertEqual(out, ["Hello ", "world"])

    def test_model_orchestrator_task_classification_and_private_no_fallback(self):
        low = model_orchestration.classify_task("hello")
        high = model_orchestration.classify_task("Analyze and audit multi-step architecture trade-offs")
        self.assertEqual(low.tier, gemini.FAST)
        self.assertEqual(high.tier, gemini.SMART)
        self.assertEqual(high.reasoning_depth, "deep")

        orch = model_orchestration.ModelOrchestrator()
        with (patch("core.gemini.call", return_value=None),
              patch("core.public_model_request.answer", return_value="OpenRouter\n\nPublic fixture.") as pub):
            res = orch.generate("My private diary note", sensitivity="private", allow_public_fallback=True)
            self.assertEqual(res["status"], "unavailable")
            pub.assert_not_called()

            res_pub = orch.generate(
                "Explain prime numbers",
                sensitivity="public",
                allow_public_fallback=True,
            )
            pub.assert_called_once()
            self.assertEqual(res_pub["status"], "ok")
