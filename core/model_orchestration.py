"""Unified model capability classification, task-specific selection, budgeting, and safe routing."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Iterator

from core import gemini, runtime_metrics
from core.runtime_events import Event, EventKind
from core.security_policy import TaintLabel, TaintSet, central_evaluate, redact_secrets


@dataclass(frozen=True, slots=True)
class ModelCapability:
    provider: str
    model_id: str
    tier: str
    context_tokens: int
    max_output_tokens: int
    supports_json: bool = True
    supports_grounding: bool = False
    supports_streaming: bool = True
    supports_thinking: bool = False
    cost_tier: str = "low"  # free | low | medium
    privacy_scope: str = "google_primary"  # google_primary | local_only | public_opt_in


MODEL_CATALOG: tuple[ModelCapability, ...] = (
    ModelCapability(
        provider="gemini",
        model_id="gemini-3.1-flash-live-preview",
        tier=gemini.LIVE,
        context_tokens=128_000,
        max_output_tokens=4096,
        supports_json=False,
        supports_grounding=False,
        supports_streaming=True,
        supports_thinking=True,
        cost_tier="low",
        privacy_scope="google_primary",
    ),
    ModelCapability(
        provider="gemini",
        model_id="gemini-2.5-flash-lite",
        tier=gemini.FAST,
        context_tokens=1_000_000,
        max_output_tokens=8192,
        supports_json=True,
        supports_grounding=True,
        supports_streaming=True,
        supports_thinking=False,
        cost_tier="low",
        privacy_scope="google_primary",
    ),
    ModelCapability(
        provider="gemini",
        model_id="gemini-2.5-flash",
        tier=gemini.SMART,
        context_tokens=1_000_000,
        max_output_tokens=8192,
        supports_json=True,
        supports_grounding=True,
        supports_streaming=True,
        supports_thinking=True,
        cost_tier="medium",
        privacy_scope="google_primary",
    ),
    ModelCapability(
        provider="groq",
        model_id="openai/gpt-oss-20b",
        tier=gemini.FAST,
        context_tokens=128_000,
        max_output_tokens=2048,
        supports_json=True,
        supports_grounding=False,
        supports_streaming=False,
        cost_tier="low",
        privacy_scope="public_opt_in",
    ),
    ModelCapability(
        provider="openrouter",
        model_id="openrouter/free",
        tier=gemini.FAST,
        context_tokens=64_000,
        max_output_tokens=1024,
        supports_json=False,
        supports_grounding=False,
        supports_streaming=False,
        cost_tier="free",
        privacy_scope="public_opt_in",
    ),
    ModelCapability(
        provider="local_llm",
        model_id="configured_local",
        tier=gemini.FAST,
        context_tokens=32_000,
        max_output_tokens=2048,
        supports_json=True,
        supports_grounding=False,
        supports_streaming=True,
        cost_tier="free",
        privacy_scope="local_only",
    ),
)

_COMPLEX_CUES = re.compile(
    r"\b(?:architect|plan|decompose|compare|analyze|audit|synthesize|verify|multi[- ]step|trade[- ]off|prove)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class TaskProfile:
    complexity: str  # low | medium | high
    tier: str
    reasoning_depth: str  # minimal | balanced | deep
    max_output_tokens: int
    max_input_chars: int


def classify_task(
    prompt: str,
    *,
    require_json: bool = False,
    require_search: bool = False,
    max_output_tokens: int | None = None,
) -> TaskProfile:
    """Classify task complexity and map to tier, reasoning depth, and token/context limits."""
    text = str(prompt or "")
    if require_search:
        return TaskProfile("medium", gemini.SEARCH, "balanced", max_output_tokens or 2048, 48_000)

    is_complex = len(text) > 1200 or bool(_COMPLEX_CUES.search(text))
    if is_complex:
        return TaskProfile("high", gemini.SMART, "deep", max_output_tokens or 4096, 96_000)
    if require_json or len(text) > 350:
        return TaskProfile("medium", gemini.FAST, "balanced", max_output_tokens or 1536, 48_000)
    return TaskProfile("low", gemini.FAST, "minimal", max_output_tokens or 768, 24_000)


def capabilities_for(provider: str | None = None) -> list[ModelCapability]:
    if provider is None:
        return list(MODEL_CATALOG)
    return [item for item in MODEL_CATALOG if item.provider == provider]


class ModelOrchestrator:
    """Central coordinator for model selection, context budgeting, caching, streaming, and permitted fallback."""

    def __init__(self, *, events=None) -> None:
        self._events = events

    def _emit(self, correlation: str, state: str, detail: str = "") -> None:
        if self._events is not None:
            self._events.publish(Event(
                EventKind.MODEL, correlation, state, provenance="model_orchestration", detail=detail,
            ))

    def generate(
        self,
        prompt: str,
        *,
        sensitivity: str = "private",
        require_json: bool = False,
        require_search: bool = False,
        max_output_tokens: int | None = None,
        cache: bool = False,
        dedup: bool = True,
        allow_public_fallback: bool = False,
        timeout_ms: int = gemini.DEFAULT_TIMEOUT_MS,
        correlation: str = "model",
    ) -> dict[str, Any]:
        """Execute a bounded model request respecting sensitivity and explicit opt-in fallback."""
        profile = classify_task(
            prompt,
            require_json=require_json,
            require_search=require_search,
            max_output_tokens=max_output_tokens,
        )
        bounded_prompt = gemini.fit_contents_to_budget(prompt, max_chars=profile.max_input_chars)
        taint = (
            TaintSet() if sensitivity == "public"
            else TaintSet.from_labels(TaintLabel.USER_PRIVATE)
        )

        # Enforce boundary before any external fallback or public routing.
        if sensitivity == "public":
            decision = central_evaluate(
                "model_orchestrator",
                "public_model_request",
                {"prompt": bounded_prompt},
                source=bounded_prompt,
                taint=taint,
                sink="public_model",
            )
            if not decision.allowed:
                self._emit(correlation, "denied", decision.reason)
                return {"status": "denied", "provider": "", "text": "", "reason": decision.reason}

        cfg: dict[str, Any] = {"max_output_tokens": profile.max_output_tokens}
        if require_json:
            cfg["response_mime_type"] = "application/json"

        self._emit(correlation, "routing", f"tier={profile.tier} depth={profile.reasoning_depth}")
        reply = gemini.call(
            bounded_prompt,
            tier=profile.tier,
            config=cfg,
            timeout_ms=timeout_ms,
            text_only=True,
            cache=cache,
            dedup=dedup,
        )
        text = (getattr(reply, "text", None) or "").strip() if reply is not None else ""
        if text:
            self._emit(correlation, "completed", "provider=gemini")
            return {
                "status": "ok",
                "provider": "gemini",
                "tier": profile.tier,
                "reasoning_depth": profile.reasoning_depth,
                "text": text,
                "response": reply,
            }

        # Never route non-public data or unapproved requests to Groq/OpenRouter.
        if sensitivity == "public" and allow_public_fallback:
            from core import public_model_request

            fallback = public_model_request.answer(bounded_prompt)
            if not fallback.startswith(("Use /ask public", "The public question", "Public model fallback",
                                        "A public model request", "The configured providers", "Financial execution")):
                provider_label, _, body = fallback.partition("\n\n")
                self._emit(correlation, "fallback", f"provider={provider_label.lower()}")
                return {
                    "status": "ok",
                    "provider": provider_label.lower(),
                    "tier": profile.tier,
                    "reasoning_depth": profile.reasoning_depth,
                    "text": body or fallback,
                    "response": None,
                }

        self._emit(correlation, "failed", "no_provider_answer")
        return {
            "status": "unavailable",
            "provider": "",
            "tier": profile.tier,
            "reasoning_depth": profile.reasoning_depth,
            "text": "",
            "reason": "No configured model provider returned an answer.",
        }

    def stream_text(
        self,
        prompt: str,
        *,
        sensitivity: str = "private",
        max_output_tokens: int | None = None,
        timeout_ms: int = gemini.DEFAULT_TIMEOUT_MS,
        correlation: str = "model-stream",
    ) -> Iterator[str]:
        profile = classify_task(prompt, max_output_tokens=max_output_tokens)
        bounded = gemini.fit_contents_to_budget(prompt, max_chars=profile.max_input_chars)
        if sensitivity == "public":
            decision = central_evaluate(
                "model_orchestrator", "public_model_request", {"prompt": bounded},
                source=bounded, sink="public_model",
            )
            if not decision.allowed:
                self._emit(correlation, "denied", decision.reason)
                return
        self._emit(correlation, "streaming", f"tier={profile.tier}")
        emitted = False
        for chunk in gemini.stream(
            bounded,
            tier=profile.tier,
            config={"max_output_tokens": profile.max_output_tokens},
            timeout_ms=timeout_ms,
            text_only=True,
        ):
            emitted = True
            yield chunk
        self._emit(correlation, "completed" if emitted else "failed", "stream")

    @staticmethod
    def status_summary() -> dict[str, Any]:
        return {
            "gemini_routes": gemini.health_snapshot(),
            "tokens": runtime_metrics.token_usage(),
            "catalog_count": len(MODEL_CATALOG),
            "last_probe_error_redacted": redact_secrets(""),
        }


__all__ = [
    "MODEL_CATALOG",
    "ModelCapability",
    "ModelOrchestrator",
    "TaskProfile",
    "capabilities_for",
    "classify_task",
]
