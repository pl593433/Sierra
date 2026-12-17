"""Integration health checks and optional, disabled-by-default HMAC-verified webhook dispatcher."""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import hmac
import json
import threading
import time
from typing import Any, Callable

from core.runtime_events import Event, EventKind
from core.security_policy import ThreatLevel, central_evaluate, redact_secrets, scan_prompt_injection


class IntegrationHealthMonitor:
    """Aggregates connector/provider availability checks without triggering paid calls."""

    def __init__(self, *, events=None) -> None:
        self._events = events
        self._checks: dict[str, Callable[[], tuple[bool, str]]] = {}
        self._status: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def register(self, name: str, probe: Callable[[], tuple[bool, str]]) -> None:
        with self._lock:
            self._checks[name] = probe

    def run_all(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            probes = list(self._checks.items())
        results: dict[str, dict[str, Any]] = {}
        for name, probe in probes:
            try:
                ok, detail = probe()
            except Exception as exc:
                ok, detail = False, redact_secrets(str(exc))[:140]
            status = "healthy" if ok else "degraded"
            results[name] = {"healthy": bool(ok), "status": status, "detail": redact_secrets(detail)[:160]}
            if self._events is not None:
                self._events.publish(Event(
                    EventKind.INTEGRATION, name, status, provenance="integration_health", detail=detail,
                ))
        with self._lock:
            self._status = results
        return results

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return dict(self._status)


class ScopedWebhookReceiver:
    """Disabled-by-default webhook dispatcher requiring HMAC-SHA256 signature, replay protection, and route allowlist."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        secret: str = "",
        replay_window_seconds: float = 300.0,
        events=None,
    ) -> None:
        self.enabled = bool(enabled)
        self._secret = secret.encode("utf-8") if secret else b""
        self._window = max(10.0, float(replay_window_seconds))
        self._events = events
        self._routes: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self._seen_nonces: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()

    def register_route(self, route: str, handler: Callable[[dict[str, Any]], Any]) -> None:
        self._routes[route] = handler

    def verify_signature(self, payload: bytes, signature_header: str) -> bool:
        if not self._secret or not signature_header:
            return False
        expected = "sha256=" + hmac.new(self._secret, payload, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature_header.strip())

    def handle(
        self,
        route: str,
        payload_bytes: bytes,
        *,
        signature: str,
        timestamp: float,
        nonce: str,
        now: float | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            return {"status": "disabled", "message": "Webhooks are disabled by default."}
        if not self.verify_signature(payload_bytes, signature):
            return {"status": "denied", "message": "Invalid webhook signature."}
        ref = time.time() if now is None else float(now)
        if abs(ref - float(timestamp)) > self._window:
            return {"status": "denied", "message": "Webhook timestamp outside replay window."}
        with self._lock:
            if not nonce or nonce in self._seen_nonces:
                return {"status": "denied", "message": "Duplicate or missing webhook nonce."}
            self._seen_nonces[nonce] = ref
            while len(self._seen_nonces) > 512:
                self._seen_nonces.popitem(last=False)

        handler = self._routes.get(route)
        if handler is None:
            return {"status": "denied", "message": f"Webhook route '{route}' is not allowlisted."}
        try:
            data = json.loads(payload_bytes.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return {"status": "error", "message": "Invalid JSON webhook payload."}
        if not isinstance(data, dict):
            return {"status": "error", "message": "Webhook payload must be a JSON object."}

        raw_text = json.dumps(data, ensure_ascii=False)
        scan = scan_prompt_injection(raw_text)
        if not scan.is_clean and scan.threat_level in {ThreatLevel.HIGH, ThreatLevel.CRITICAL}:
            return {"status": "denied", "message": "Webhook payload flagged for injection."}
        decision = central_evaluate("webhook", f"webhook:{route}", data, source=raw_text)
        if not decision.allowed:
            return {"status": "denied", "message": decision.reason}

        result = handler(data)
        if self._events is not None:
            self._events.publish(Event(EventKind.INTEGRATION, f"webhook:{route}", "handled", provenance="webhook"))
        return {"status": "ok", "result": result}


__all__ = ["IntegrationHealthMonitor", "ScopedWebhookReceiver"]
