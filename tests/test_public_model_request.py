import unittest
from unittest.mock import patch

from core import public_model_request


class PublicModelRequestTests(unittest.TestCase):
    def setUp(self):
        self.gemini = self.enterContext(patch("core.gemini.text", return_value=""))
        self.groq = self.enterContext(patch("actions.groq_chat.chat", return_value={"status": "error"}))
        self.openrouter = self.enterContext(patch("actions.openrouter_chat.chat", return_value={
            "status": "ok", "source": "OpenRouter", "answer": "Public fixture.",
            "external_data_untrusted": True,
        }))
        self.config = self.enterContext(patch("memory.config_manager.load_api_keys", return_value={
            "public_model_fallback": ["groq", "openrouter", "groq", "unknown"],
        }))

    def test_public_command_requires_exact_prefix(self):
        self.assertEqual(public_model_request.parse("/ask public Explain prime numbers."), "Explain prime numbers.")
        self.assertIsNone(public_model_request.parse("Tell me about /ask public"))
        self.assertIsNone(public_model_request.parse("/ask publicly explain this"))

    def test_configured_order_and_literal_payload(self):
        prompt = "Explain prime numbers."
        self.assertEqual(public_model_request.answer(prompt), "OpenRouter\n\nPublic fixture.")
        self.assertEqual(self.gemini.call_args.args, (prompt,))
        self.groq.assert_called_once_with({"prompt": prompt})
        self.openrouter.assert_called_once_with({"prompt": prompt})

    def test_gemini_success_prevents_fallback(self):
        self.gemini.return_value = "Prime numbers have exactly two positive divisors."
        self.assertTrue(public_model_request.answer("What are primes?").startswith("Gemini"))
        self.groq.assert_not_called()
        self.openrouter.assert_not_called()

    def test_disabled_credential_and_financial_mutation_never_contact_provider(self):
        self.config.return_value = {}
        self.assertIn("disabled", public_model_request.answer("Explain prime numbers"))
        self.config.return_value = {"public_model_fallback": ["groq"]}
        self.assertIn("credential", public_model_request.answer("Explain api_key: private"))
        self.assertIn("read-only", public_model_request.answer("Place a live order through FYERS"))
        self.gemini.assert_not_called()
        self.groq.assert_not_called()
        self.openrouter.assert_not_called()
