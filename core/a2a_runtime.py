"""Runtime Agent-to-Agent (A2A) JSON-RPC 2.0 protocol, scoped server, and peer client."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import json
import secrets
import threading
import time
from typing import Any, Callable
import uuid

from core import runtime_metrics
from core.runtime_events import Event, EventKind
from core.security_policy import (
    Capability,
    CapabilityPolicy,
    TaintLabel,
    TaintSet,
    central_evaluate,
    redact_secrets,
    scan_prompt_injection,
    validate_public_url,
)


class TaskState(StrEnum):
    SUBMITTED = "submitted"
    WORKING = "working"
    INPUT_REQUIRED = "input-required"
    COMPLETED = "completed"
    CANCELED = "canceled"
    FAILED = "failed"


@dataclass(slots=True)
class AgentCard:
    name: str
    description: str = ""
    url: str = ""
    version: str = "1.0.0"
    capabilities: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    authentication: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "url": self.url,
            "version": self.version,
            "capabilities": list(self.capabilities),
            "skills": list(self.skills),
            "authentication": dict(self.authentication),
        }


@dataclass
class A2ATask:
    task_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    state: TaskState = TaskState.SUBMITTED
    input_text: str = ""
    output_text: str = ""
    history: list[dict[str, str]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.task_id,
            "state": self.state.value,
            "input": self.input_text,
            "output": self.output_text,
            "history": self.history,
            "metadata": self.metadata,
        }


class A2AServer:
    """Scoped, disabled-by-default A2A JSON-RPC 2.0 server with bearer auth and sensitivity boundaries."""

    def __init__(
        self,
        agent_card: AgentCard,
        *,
        enabled: bool = False,
        handler: Callable[[str], str] | None = None,
        events=None,
        auth_token: str | None = None,
    ) -> None:
        self._card = agent_card
        self.enabled = bool(enabled)
        self._handler = handler
        self._events = events
        self._auth_token = auth_token or None
        self._tasks: dict[str, A2ATask] = {}
        self._lock = threading.Lock()
        if self._auth_token:
            self._card.authentication = {"schemes": ["bearer"]}

    @property
    def agent_card(self) -> AgentCard:
        return self._card

    def authenticate(self, token: str | None) -> bool:
        if not self._auth_token:
            return True
        return bool(token) and secrets.compare_digest(token, self._auth_token)

    def handle_request(self, request_data: dict[str, Any], *, token: str | None = None) -> dict[str, Any]:
        req_id = request_data.get("id", "") if isinstance(request_data, dict) else ""
        if not self.enabled:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": "A2A server is disabled"}}
        if not self.authenticate(token):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32001, "message": "Unauthorized"}}
        if not isinstance(request_data, dict) or request_data.get("jsonrpc") != "2.0":
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Invalid Request"}}

        method = str(request_data.get("method") or "")
        params = request_data.get("params") or {}
        if method == "tasks/send":
            return self._send(params, req_id)
        if method == "tasks/get":
            return self._get(params, req_id)
        if method == "tasks/cancel":
            return self._cancel(params, req_id)
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}

    def _send(self, params: dict[str, Any], req_id: Any) -> dict[str, Any]:
        msg = params.get("message", {}) if isinstance(params, dict) else {}
        parts = msg.get("parts", [{}]) if isinstance(msg, dict) else [{}]
        text = str((parts[0].get("text") if parts and isinstance(parts[0], dict) else "") or params.get("input", ""))[:4000]

        scan = scan_prompt_injection(text)
        if not scan.is_clean and scan.threat_level.value in {"high", "critical"}:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32003, "message": "Blocked potential prompt injection"}}

        decision = central_evaluate("a2a_peer", "a2a_task", {"input": text}, source=text, sink="a2a_external")
        if not decision.allowed:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32003, "message": decision.reason}}

        task = A2ATask(input_text=text, state=TaskState.WORKING)
        with self._lock:
            self._tasks[task.task_id] = task
        if self._events is not None:
            self._events.publish(Event(EventKind.AGENT, f"a2a:{task.task_id}", "working", provenance="a2a_server"))

        try:
            out = self._handler(text) if self._handler else f"Scoped A2A handler received: {text}"
            task.output_text = redact_secrets(str(out))[:4000]
            task.state = TaskState.COMPLETED
            task.history.append({"role": "agent", "content": task.output_text})
        except Exception as exc:
            task.output_text = redact_secrets(str(exc))[:300]
            task.state = TaskState.FAILED

        if self._events is not None:
            self._events.publish(Event(EventKind.AGENT, f"a2a:{task.task_id}", task.state.value, provenance="a2a_server"))
        return {"jsonrpc": "2.0", "id": req_id, "result": task.to_dict()}

    def _get(self, params: dict[str, Any], req_id: Any) -> dict[str, Any]:
        tid = str(params.get("id") or "")
        with self._lock:
            task = self._tasks.get(tid)
        if task is None:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"Task not found: {tid}"}}
        return {"jsonrpc": "2.0", "id": req_id, "result": task.to_dict()}

    def _cancel(self, params: dict[str, Any], req_id: Any) -> dict[str, Any]:
        tid = str(params.get("id") or "")
        with self._lock:
            task = self._tasks.get(tid)
            if task is None:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"Task not found: {tid}"}}
            task.state = TaskState.CANCELED
        return {"jsonrpc": "2.0", "id": req_id, "result": task.to_dict()}


class A2AClient:
    """Client for discovering A2A peers and exchanging structured tasks safely."""

    def __init__(
        self,
        base_url: str = "",
        *,
        token: str | None = None,
        allow_loopback: bool = False,
        local_server: A2AServer | None = None,
        http_client=None,
    ) -> None:
        self._local = local_server
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._http = http_client
        if local_server is None:
            err = validate_public_url(self._base_url, resolve_dns=not allow_loopback, allow_loopback=allow_loopback)
            if err is not None:
                raise ValueError(f"Blocked A2A peer URL: {err}")

    def discover(self) -> AgentCard:
        if self._local is not None:
            return self._local.agent_card
        import httpx

        client = self._http or httpx.Client(timeout=10.0, follow_redirects=False)
        try:
            resp = client.get(f"{self._base_url}/.well-known/agent.json")
            resp.raise_for_status()
            data = resp.json()
            return AgentCard(
                name=str(data.get("name") or ""),
                description=redact_secrets(str(data.get("description") or ""))[:300],
                url=self._base_url,
                version=str(data.get("version") or "1.0.0"),
                capabilities=list(data.get("capabilities") or []),
                skills=list(data.get("skills") or []),
                authentication=dict(data.get("authentication") or {}),
            )
        finally:
            if self._http is None:
                client.close()

    def send_task(
        self,
        text: str,
        *,
        taint: TaintSet | None = None,
        policy: CapabilityPolicy | None = None,
    ) -> dict[str, Any]:
        decision = central_evaluate(
            "a2a_client",
            "a2a_send",
            {"input": text},
            source=text,
            taint=taint or TaintSet(),
            sink="a2a_external",
            required_capabilities=(Capability.A2A_CALL,),
            resource=self._base_url or "local-a2a",
            policy=policy or CapabilityPolicy(default_deny=False),
        )
        if not decision.allowed:
            raise PermissionError(decision.reason)

        req = {
            "jsonrpc": "2.0",
            "id": uuid.uuid4().hex[:8],
            "method": "tasks/send",
            "params": {"message": {"role": "user", "parts": [{"type": "text", "text": text}]}},
        }
        started = time.monotonic()
        if self._local is not None:
            res = self._local.handle_request(req, token=self._token)
        else:
            import httpx

            headers = {"Content-Type": "application/json"}
            if self._token:
                headers["Authorization"] = f"Bearer {self._token}"
            client = self._http or httpx.Client(timeout=15.0, follow_redirects=False)
            try:
                resp = client.post(f"{self._base_url}/a2a/tasks", json=req, headers=headers)
                resp.raise_for_status()
                res = resp.json()
            finally:
                if self._http is None:
                    client.close()
        runtime_metrics.record(runtime_metrics.Metric.A2A_CALL, time.monotonic() - started)
        return res


class A2APeerRegistry:
    """Registry of peer A2A endpoints (disabled by default unless configured)."""

    def __init__(self, *, enabled: bool = False, events=None) -> None:
        self.enabled = bool(enabled)
        self._events = events
        self._peers: dict[str, tuple[A2AClient, AgentCard | None]] = {}
        self._lock = threading.Lock()

    def register(self, peer_id: str, client: A2AClient) -> AgentCard:
        if not self.enabled:
            raise PermissionError("A2A peer registry is disabled by default.")
        card = client.discover()
        with self._lock:
            self._peers[peer_id] = (client, card)
        if self._events is not None:
            self._events.publish(Event(EventKind.INTEGRATION, f"a2a:{peer_id}", "discovered", provenance="a2a_runtime"))
        return card

    def send(self, peer_id: str, text: str, *, taint: TaintSet | None = None) -> dict[str, Any]:
        if not self.enabled:
            raise PermissionError("A2A peer registry is disabled by default.")
        with self._lock:
            pair = self._peers.get(peer_id)
        if pair is None:
            raise KeyError(f"Unknown A2A peer '{peer_id}'.")
        return pair[0].send_task(text, taint=taint)

    def peers(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {pid: card.to_dict() if card else {} for pid, (_, card) in self._peers.items()}


__all__ = [
    "A2AClient",
    "A2APeerRegistry",
    "A2AServer",
    "A2ATask",
    "AgentCard",
    "TaskState",
]
