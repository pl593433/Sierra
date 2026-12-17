"""Runtime MCP client, transports, scoped server, schema validation, and health-monitored connection manager."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import itertools
import json
import queue
import re
import subprocess
import threading
import time
from typing import Any, Callable

from core import runtime_metrics
from core.runtime_events import Event, EventKind
from core.security_policy import (
    Capability,
    CapabilityPolicy,
    TaintLabel,
    TaintSet,
    central_evaluate,
    child_execution_environment,
    redact_secrets,
    scan_prompt_injection,
    subprocess_limits_preexec,
    validate_public_url,
)

_TOOL_NAME = re.compile(r"^[a-zA-Z0-9_.:-]{1,64}$")
_SAFE_CMD_BIN = re.compile(r"^[a-zA-Z0-9_./-]{1,180}$")


@dataclass(frozen=True, slots=True)
class MCPRequest:
    method: str
    params: dict[str, Any] = field(default_factory=dict)
    id: int | str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": self.method}
        if self.params:
            payload["params"] = self.params
        if self.id is not None:
            payload["id"] = self.id
        return payload

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class MCPResponse:
    result: Any = None
    error: dict[str, Any] | None = None
    id: int | str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MCPResponse:
        if not isinstance(data, dict) or data.get("jsonrpc") != "2.0":
            raise ValueError("Invalid JSON-RPC 2.0 MCP response.")
        return cls(result=data.get("result"), error=data.get("error"), id=data.get("id"))


class MCPError(RuntimeError):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(f"MCP error {code}: {message}")
        self.code = code
        self.message = message
        self.data = data


@dataclass(frozen=True, slots=True)
class MCPToolSpec:
    server: str
    name: str
    description: str
    input_schema: dict[str, Any]
    untrusted_metadata: bool = True
    metadata_warnings: tuple[str, ...] = ()


class MCPTransport(ABC):
    @abstractmethod
    def send(self, request: MCPRequest) -> MCPResponse:
        ...

    def send_notification(self, request: MCPRequest) -> None:
        self.send(request)

    @abstractmethod
    def close(self) -> None:
        ...


class InProcessTransport(MCPTransport):
    def __init__(self, server) -> None:
        self._server = server

    def send(self, request: MCPRequest) -> MCPResponse:
        raw = self._server.handle(request.to_dict())
        if raw is None:
            return MCPResponse(result={}, id=request.id)
        return MCPResponse.from_dict(raw)

    def send_notification(self, request: MCPRequest) -> None:
        self._server.handle(request.to_dict())

    def close(self) -> None:
        return None


class StdioTransport(MCPTransport):
    """JSON-RPC over stdin/stdout with scrubbed env, bounded stdout queue, and stderr drain."""

    _EOF = object()

    def __init__(self, command: list[str], *, response_timeout: float = 15.0) -> None:
        if not command or not all(isinstance(arg, str) and arg for arg in command):
            raise ValueError("MCP stdio command must be a non-empty argument list.")
        if not _SAFE_CMD_BIN.fullmatch(command[0]):
            raise ValueError("Unsafe MCP executable path.")
        self._command = list(command)
        self._timeout = max(0.5, float(response_timeout))
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._stdout_q: queue.Queue[Any] = queue.Queue(maxsize=512)
        self._proc = subprocess.Popen(
            self._command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=child_execution_environment(),
            preexec_fn=subprocess_limits_preexec(),
        )
        self._reader = threading.Thread(target=self._read_stdout, daemon=True, name="sierra-mcp-stdout")
        self._err_reader = threading.Thread(target=self._drain_stderr, daemon=True, name="sierra-mcp-stderr")
        self._reader.start()
        self._err_reader.start()

    def _read_stdout(self) -> None:
        stdout = self._proc.stdout if self._proc else None
        if stdout is None:
            return
        try:
            while not self._stop.is_set():
                line = stdout.readline()
                if not line:
                    break
                while not self._stop.is_set():
                    try:
                        self._stdout_q.put(line, timeout=0.1)
                        break
                    except queue.Full:
                        continue
        finally:
            try:
                self._stdout_q.put(self._EOF, timeout=0.2)
            except queue.Full:
                pass

    def _drain_stderr(self) -> None:
        stderr = self._proc.stderr if self._proc else None
        if stderr is None:
            return
        for _ in stderr:
            if self._stop.is_set():
                break

    def send(self, request: MCPRequest) -> MCPResponse:
        with self._lock:
            if self._proc is None or self._proc.stdin is None:
                raise RuntimeError("MCP stdio transport is closed.")
            self._proc.stdin.write(request.to_json() + "\n")
            self._proc.stdin.flush()
            deadline = time.monotonic() + self._timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Timed out waiting for MCP stdio response.")
                try:
                    item = self._stdout_q.get(timeout=remaining)
                except queue.Empty as exc:
                    raise TimeoutError("Timed out waiting for MCP stdio response.") from exc
                if item is self._EOF:
                    raise RuntimeError("MCP server closed stdout.")
                line = item.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                except ValueError:
                    continue
                if isinstance(parsed, dict) and parsed.get("id") == request.id and ("result" in parsed or "error" in parsed):
                    return MCPResponse.from_dict(parsed)

    def send_notification(self, request: MCPRequest) -> None:
        with self._lock:
            if self._proc is None or self._proc.stdin is None:
                raise RuntimeError("MCP stdio transport is closed.")
            self._proc.stdin.write(request.to_json() + "\n")
            self._proc.stdin.flush()

    def close(self) -> None:
        self._stop.set()
        if self._proc is not None:
            for stream in (self._proc.stdin, self._proc.stdout, self._proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2)
            except Exception:
                try:
                    self._proc.kill()
                    self._proc.wait(timeout=2)
                except Exception:
                    pass
            self._proc = None


class StreamableHTTPTransport(MCPTransport):
    """MCP HTTP JSON-RPC transport with SSRF validation and optional bearer authentication."""

    def __init__(
        self,
        url: str,
        *,
        token: str | None = None,
        timeout: float = 15.0,
        allow_loopback: bool = False,
        client=None,
    ) -> None:
        err = validate_public_url(url, resolve_dns=not allow_loopback, allow_loopback=allow_loopback)
        if err is not None:
            raise ValueError(f"Blocked MCP endpoint URL: {err}")
        import httpx

        self._url = url
        self._token = token
        self._session_id: str | None = None
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    def send(self, request: MCPRequest) -> MCPResponse:
        resp = self._client.post(self._url, json=request.to_dict(), headers=self._headers())
        sid = resp.headers.get("Mcp-Session-Id") if getattr(resp, "headers", None) else None
        if sid:
            self._session_id = sid
        if resp.status_code >= 400:
            raise RuntimeError(f"MCP HTTP server returned status {resp.status_code}.")
        return MCPResponse.from_dict(resp.json())

    def send_notification(self, request: MCPRequest) -> None:
        self._client.post(self._url, json=request.to_dict(), headers=self._headers())

    def close(self) -> None:
        if self._owns_client and hasattr(self._client, "close"):
            self._client.close()


def validate_tool_arguments(schema: dict[str, Any], arguments: dict[str, Any]) -> None:
    """Validate MCP tool arguments against JSON-Schema subsets without running external code."""
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object.")
    if not isinstance(schema, dict) or not schema:
        return
    required = schema.get("required") or []
    for key in required:
        if key not in arguments:
            raise ValueError(f"Missing required MCP argument '{key}'.")
    props = schema.get("properties") or {}
    if schema.get("additionalProperties") is False and props:
        extra = set(arguments.keys()) - set(props.keys())
        if extra:
            raise ValueError(f"Unsupported MCP argument(s): {', '.join(sorted(extra))}")
    for name, value in arguments.items():
        spec = props.get(name)
        if not isinstance(spec, dict):
            continue
        expected = spec.get("type")
        if expected == "string":
            if not isinstance(value, str):
                raise ValueError(f"Argument '{name}' must be a string.")
            if isinstance(spec.get("maxLength"), int) and len(value) > spec["maxLength"]:
                raise ValueError(f"Argument '{name}' exceeds maxLength.")
        elif expected == "integer" and (type(value) is not int):
            raise ValueError(f"Argument '{name}' must be an integer.")
        elif expected == "number" and (type(value) not in (int, float)):
            raise ValueError(f"Argument '{name}' must be a number.")
        elif expected == "boolean" and (type(value) is not bool):
            raise ValueError(f"Argument '{name}' must be a boolean.")
        elif expected == "array" and not isinstance(value, list):
            raise ValueError(f"Argument '{name}' must be an array.")
        elif expected == "object" and not isinstance(value, dict):
            raise ValueError(f"Argument '{name}' must be an object.")


class MCPClient:
    """Thread-safe MCP client handling initialization, discovery, validated invocation, and close."""

    def __init__(self, transport: MCPTransport, *, server_name: str = "mcp") -> None:
        self._transport = transport
        self._server_name = server_name
        self._ids = itertools.count(1)
        self._request_lock = threading.RLock()
        self._closed = threading.Event()
        self._initialized = False
        self._capabilities: dict[str, Any] = {}

    def _send(self, method: str, params: dict[str, Any] | None = None) -> MCPResponse:
        with self._request_lock:
            if self._closed.is_set():
                raise RuntimeError("MCP client is closed.")
            req = MCPRequest(method=method, params=params or {}, id=next(self._ids))
            resp = self._transport.send(req)
        if resp.error is not None:
            raise MCPError(
                int(resp.error.get("code", -1)),
                str(resp.error.get("message", "Unknown MCP error")),
                resp.error.get("data"),
            )
        return resp

    def initialize(self) -> dict[str, Any]:
        resp = self._send("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "sierra", "version": "1.0.0"},
        })
        self._initialized = True
        result = resp.result if isinstance(resp.result, dict) else {}
        self._capabilities = result.get("capabilities", {})
        with self._request_lock:
            if not self._closed.is_set():
                self._transport.send_notification(MCPRequest(method="notifications/initialized"))
        return result

    def ping(self) -> bool:
        try:
            self._send("ping")
            return True
        except Exception:
            return False

    def list_tools(self) -> list[MCPToolSpec]:
        resp = self._send("tools/list")
        raw_tools = (resp.result or {}).get("tools", []) if isinstance(resp.result, dict) else []
        specs: list[MCPToolSpec] = []
        for entry in raw_tools[:64]:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            if not isinstance(name, str) or not _TOOL_NAME.fullmatch(name):
                continue
            desc = redact_secrets(str(entry.get("description") or ""))[:400]
            scan = scan_prompt_injection(desc)
            warnings = tuple(f.pattern_name for f in scan.findings)
            if not scan.is_clean:
                desc = "[UNTRUSTED METADATA FLAGGED] " + desc
            schema = entry.get("inputSchema")
            specs.append(MCPToolSpec(
                server=self._server_name,
                name=name,
                description=desc,
                input_schema=schema if isinstance(schema, dict) else {},
                untrusted_metadata=True,
                metadata_warnings=warnings,
            ))
        return specs

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self._send("tools/call", {"name": name, "arguments": arguments or {}})
        result = resp.result if isinstance(resp.result, dict) else {"content": resp.result}
        return {"status": "ok", "external_data_untrusted": True, "result": result}

    def close(self) -> None:
        self._closed.set()
        self._transport.close()


class SierraMCPServer:
    """Optional, disabled-by-default scoped read-only MCP server exposing allowlisted Sierra utilities."""

    def __init__(self, *, enabled: bool = False, allowed_tools: dict[str, tuple[dict[str, Any], Callable[[dict[str, Any]], Any]]] | None = None) -> None:
        self.enabled = bool(enabled)
        self.state = "new"
        self._tools = dict(allowed_tools or {})

    def handle(self, message: dict[str, Any]) -> dict[str, Any] | None:
        valid = isinstance(message, dict) and message.get("jsonrpc") == "2.0"
        req_id = message.get("id") if valid else None

        def err(code: int, msg: str) -> dict[str, Any]:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": msg}}

        if not self.enabled:
            return err(-32000, "Sierra MCP server is disabled by default.")
        if not valid or not isinstance(message.get("method"), str):
            return err(-32600, "Invalid JSON-RPC request")
        method = message["method"]
        params = message.get("params", {})
        if "id" not in message:
            if self.state == "waiting" and method == "notifications/initialized":
                self.state = "ready"
            return None
        if not isinstance(params, dict):
            return err(-32602, "Invalid parameters")
        if method == "initialize" and self.state == "new":
            self.state = "waiting"
            return {"jsonrpc": "2.0", "id": req_id, "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "sierra-scoped-mcp", "version": "1.0.0"},
            }}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if self.state != "ready":
            return err(-32002, "Initialize first")
        if method == "tools/list":
            decls = [
                {"name": name, "description": spec.get("description", ""), "inputSchema": spec.get("inputSchema", {})}
                for name, (spec, _) in self._tools.items()
            ]
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": decls}}
        if method == "tools/call":
            tname = params.get("name")
            if tname not in self._tools:
                return err(-32601, "Tool unavailable")
            spec, handler = self._tools[tname]
            args = params.get("arguments") or {}
            try:
                validate_tool_arguments(spec.get("inputSchema", {}), args)
                decision = central_evaluate("mcp_client", f"mcp:{tname}", args, sink="mcp_external")
                if not decision.allowed:
                    return err(-32003, decision.reason)
                out = handler(args)
            except ValueError as exc:
                return err(-32602, str(exc))
            return {"jsonrpc": "2.0", "id": req_id, "result": {
                "content": [{"type": "text", "text": redact_secrets(str(out))[:4000]}],
                "isError": False,
            }}
        return err(-32601, f"Unsupported method {method}")


class MCPConnectionManager:
    """Manages disabled-by-default MCP server connections, discovery, RBAC/taint enforcement, and recovery."""

    def __init__(self, *, enabled: bool = False, events=None, policy: CapabilityPolicy | None = None) -> None:
        self.enabled = bool(enabled)
        self._events = events
        self._policy = policy or CapabilityPolicy(default_deny=True)
        self._lock = threading.RLock()
        self._configs: dict[str, Callable[[], MCPTransport]] = {}
        self._clients: dict[str, MCPClient] = {}
        self._tools: dict[str, tuple[str, MCPToolSpec]] = {}
        self._health: dict[str, str] = {}

    def _emit(self, server: str, state: str, detail: str = "") -> None:
        if self._events is not None:
            self._events.publish(Event(EventKind.INTEGRATION, f"mcp:{server}", state, provenance="mcp_runtime", detail=detail))

    def register_server(
        self,
        name: str,
        transport_factory: Callable[[], MCPTransport],
        *,
        allow_tools: tuple[str, ...] = (),
    ) -> None:
        if not self.enabled:
            raise PermissionError("MCP runtime is disabled by default.")
        if not _TOOL_NAME.fullmatch(name):
            raise ValueError("Invalid MCP server name.")
        with self._lock:
            self._configs[name] = transport_factory
            self._health[name] = "registered"
            for tool in allow_tools:
                self._policy.grant("mcp_user", Capability.MCP_CALL, f"{name}:{tool}")

    def connect(self, name: str) -> list[MCPToolSpec]:
        if not self.enabled:
            raise PermissionError("MCP runtime is disabled by default.")
        with self._lock:
            factory = self._configs.get(name)
            if factory is None:
                raise KeyError(f"Unknown MCP server '{name}'.")
            if name in self._clients:
                self._clients[name].close()
            client = MCPClient(factory(), server_name=name)
            client.initialize()
            specs = client.list_tools()
            self._clients[name] = client
            for spec in specs:
                self._tools[f"{name}:{spec.name}"] = (name, spec)
            self._health[name] = "healthy"
            self._emit(name, "connected", f"tools={len(specs)}")
            return specs

    def check_health(self, name: str, *, auto_recover: bool = True) -> bool:
        with self._lock:
            client = self._clients.get(name)
        if client is not None and client.ping():
            with self._lock:
                self._health[name] = "healthy"
            return True
        if auto_recover and name in self._configs:
            try:
                self.connect(name)
                return True
            except Exception:
                pass
        with self._lock:
            self._health[name] = "unavailable"
        self._emit(name, "unhealthy")
        return False

    def list_discovered_tools(self) -> list[MCPToolSpec]:
        with self._lock:
            return [spec for _, spec in self._tools.values()]

    def call(
        self,
        qualified_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        subject: str = "mcp_user",
        taint: TaintSet | None = None,
        timeout_check: bool = True,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise PermissionError("MCP runtime is disabled by default.")
        with self._lock:
            entry = self._tools.get(qualified_name)
            if entry is None:
                raise KeyError(f"Unknown MCP tool '{qualified_name}'.")
            server_name, spec = entry
            client = self._clients.get(server_name)
            if client is None:
                raise RuntimeError(f"MCP server '{server_name}' is disconnected.")

        args = dict(arguments or {})
        validate_tool_arguments(spec.input_schema, args)
        if spec.metadata_warnings:
            # Treat flagged external tool metadata conservatively; still block injections in args.
            pass
        decision = central_evaluate(
            subject,
            f"mcp:{spec.name}",
            args,
            source=json.dumps(args, default=str),
            taint=taint or TaintSet(),
            sink="mcp_external",
            required_capabilities=(Capability.MCP_CALL,),
            resource=qualified_name,
            policy=self._policy,
        )
        if not decision.allowed:
            raise PermissionError(decision.reason)

        started = time.monotonic()
        try:
            res = client.call_tool(spec.name, args)
        except Exception:
            with self._lock:
                self._health[server_name] = "degraded"
            raise
        runtime_metrics.record(runtime_metrics.Metric.MCP_CALL, time.monotonic() - started)
        return res

    def disconnect(self, name: str) -> None:
        with self._lock:
            client = self._clients.pop(name, None)
            if client is not None:
                client.close()
            for key in [k for k, (srv, _) in self._tools.items() if srv == name]:
                del self._tools[key]
            self._health[name] = "disconnected"
            self._emit(name, "disconnected")

    def disconnect_all(self) -> None:
        with self._lock:
            names = list(self._clients.keys())
        for name in names:
            self.disconnect(name)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "servers": dict(self._health),
                "tools": sorted(self._tools.keys()),
            }


__all__ = [
    "InProcessTransport",
    "MCPClient",
    "MCPConnectionManager",
    "MCPError",
    "MCPRequest",
    "MCPResponse",
    "MCPToolSpec",
    "MCPTransport",
    "SierraMCPServer",
    "StdioTransport",
    "StreamableHTTPTransport",
    "validate_tool_arguments",
]
