import contextlib
import io
import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core import gemini


class ProviderFailure(Exception):
    def __init__(self, code, retry=None):
        super().__init__("private-provider-response")
        self.code = code
        self.response = SimpleNamespace(headers={"Retry-After": retry} if retry else {})


class ModelRoutingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(gemini, "_cached_key", "synthetic-default"))
        self.enterContext(patch.object(gemini, "_secondary_models", {}))
        self.enterContext(patch.object(gemini, "_health", gemini.OrderedDict()))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.generate = Mock()
        self.client = Mock(models=SimpleNamespace(generate_content=self.generate))
        self.enterContext(patch.object(gemini, "client", return_value=self.client))

    def test_exhausted_ladder_is_not_reissued_for_that_credential(self):
        reply = SimpleNamespace(text="other account")
        self.generate.side_effect = [ProviderFailure(429), ProviderFailure(429), reply]
        self.assertIsNone(gemini.call("first", text_only=True))
        self.assertIsNone(gemini.call("second", text_only=True))
        self.assertEqual(self.generate.call_count, 2)
        self.assertIs(gemini.call("third", key="synthetic-other", text_only=True), reply)
        self.assertNotIn("private-provider-response", self.output.getvalue())
        self.assertEqual(self.client.close.call_count, 2)

    def test_configured_rest_route_preserves_schema_response_and_attempt_limit(self):
        settings = {"gemini_api_key": "synthetic",
                    "gemini_secondary_models": {"smart": ["models/gemini-custom", "https://wrong.invalid",
                                                         "gemini-custom"]}}
        cfg = {"response_schema": {"type": "OBJECT"}}
        result = SimpleNamespace(text="{}", usage_metadata=object())
        self.generate.return_value = result
        with TemporaryDirectory() as temp:
            config_file = Path(temp) / "config.json"
            config_file.write_text(json.dumps(settings))
            with patch.object(gemini, "_KEY_FILE", config_file), patch.object(gemini, "_live_call") as live:
                gemini.api_key(refresh=True)
                self.assertIs(gemini.call("fixture", tier=gemini.SMART, config=cfg, max_attempts=1), result)
                live.assert_not_called()
        self.generate.assert_called_once_with(model="gemini-custom", contents="fixture", config=cfg)

    def test_backoff_honors_header_and_probes_once(self):
        with patch.object(gemini.time, "monotonic", return_value=10.0) as clock:
            route = (b"scope", "text", "gemini-fixture")
            self.assertTrue(gemini._admit(route))
            gemini._record(route, "quota", gemini._retry_after(ProviderFailure(429, "500")))
            clock.return_value = 509.9
            self.assertFalse(gemini._admit(route))
            clock.return_value = 510
            self.assertTrue(gemini._admit(route))
            self.assertFalse(gemini._admit(route))
            gemini._record(route, "healthy")
            self.assertTrue(gemini._admit(route))

    def test_grounded_quota_does_not_disable_plain_text_for_same_model(self):
        reply = SimpleNamespace(text="plain text")
        self.generate.side_effect = [ProviderFailure(429), reply]
        self.assertIsNone(gemini.call("fixture", tier=gemini.SEARCH, max_attempts=1))
        self.assertIs(gemini.call("fixture", tier="gemini-2.5-flash", text_only=True, max_attempts=1), reply)

    def test_timeout_fails_over_but_authentication_failure_stops(self):
        result = SimpleNamespace(text="ok")
        self.generate.side_effect = [TimeoutError(), result, ProviderFailure(401)]
        self.assertIs(gemini.call("fixture", text_only=True), result)
        self.assertIsNone(gemini.call("fixture", key="another", text_only=True))
        self.assertEqual(self.generate.call_count, 3)

    def test_incomplete_live_worker_keeps_slot_until_transport_exits(self):
        release = threading.Event()
        done = threading.Event()
        slots = threading.BoundedSemaphore(1)

        async def fake_turn(*args):
            release.wait(timeout=2)
            return "ok"

        real_thread = threading.Thread

        class NoWaitThread(real_thread):
            def join(self, timeout=None):
                return super().join(0)

            def run(self):
                try:
                    super().run()
                finally:
                    done.set()

        with (patch.object(gemini, "_LIVE_SLOTS", slots),
              patch.object(gemini, "_live_turn", side_effect=fake_turn),
              patch.object(gemini.threading, "Thread", NoWaitThread)):
            try:
                with self.assertRaises(TimeoutError):
                    gemini._live_call("fixture", None, 10_000, "synthetic")
                self.assertFalse(slots.acquire(blocking=False))
            finally:
                release.set()
                self.assertTrue(done.wait(2))
            self.assertTrue(slots.acquire(blocking=False))
            slots.release()
