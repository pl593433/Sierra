"""An explicit Command Input route for a standalone public text prompt."""

import re
from threading import BoundedSemaphore

_PREFIX = re.compile(r"^/ask public(?:\s+|$)", re.IGNORECASE)
_CREDENTIAL = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bbearer\s+\S+|\b(?:api[_ -]?key|password|"
    r"access[_ -]?token|client[_ -]?secret)\s*[:=]\s*\S|"
    r"\b(?:AIza[\w-]{20,}|sk-[\w-]{12,}|gsk_[\w-]{12,}|gh[pousr]_[\w-]{12,}|ya29\.[\w-]{12,})",
    re.IGNORECASE,
)
_PROVIDERS = ("groq", "openrouter")
_MAX_PROMPT = 4000
_SLOT = BoundedSemaphore(1)


def parse(text: str) -> str | None:
    text = text.strip()
    match = _PREFIX.match(text)
    return text[match.end():].strip() if match else None


def _provider_order(raw):
    if not isinstance(raw, list):
        return ()
    return tuple(dict.fromkeys(name for name in raw[:8] if isinstance(name, str) and name in _PROVIDERS))


def answer(prompt: str) -> str:
    """Send only the literal text from the user's explicit public request."""
    from core import gemini
    from core.financial_policy import denial
    from memory.config_manager import load_api_keys

    if not prompt or len(prompt) > _MAX_PROMPT:
        return f"Use /ask public followed by a public question of up to {_MAX_PROMPT:,} characters."
    if _CREDENTIAL.search(prompt):
        return "The public question contains a possible credential. Remove it before sending."
    if refused := denial("public_model_request", {"prompt": prompt}, prompt):
        return refused
    try:
        providers = _provider_order(load_api_keys().get("public_model_fallback"))
    except AttributeError:
        providers = ()
    if not providers:
        return "Public model fallback is disabled. Configure public_model_fallback first."

    if not _SLOT.acquire(blocking=False):
        return "A public model request is already running."
    try:
        text = gemini.text(prompt, tier=gemini.FAST, text_only=True, config={"max_output_tokens": 1024})
        if text:
            return f"Gemini\n\n{text}"

        for provider in providers:
            if provider == "groq":
                from actions.groq_chat import chat
            else:
                from actions.openrouter_chat import chat
            result = chat({"prompt": prompt})
            if result.get("status") == "ok" and result.get("answer"):
                return f"{result['source']}\n\n{result['answer']}"
        return "The configured providers did not return a public text answer."
    finally:
        _SLOT.release()
