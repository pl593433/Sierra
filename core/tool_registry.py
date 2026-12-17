"""Shared tool registry unifying inline, action, plugin, MCP, and skill capabilities."""

from __future__ import annotations

from dataclasses import dataclass, field
import threading
from typing import Any

from core.security_policy import DEFAULT_TOOL_CAPABILITIES, Capability, TaintSet, central_evaluate


@dataclass(frozen=True, slots=True)
class ToolDescriptor:
    name: str
    source: str  # inline | action | plugin | mcp | skill
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)
    capabilities: tuple[Capability, ...] = (Capability.TOOL_INVOKE,)
    sensitivity: str = "local"  # local | public | external_untrusted
    enabled: bool = True


class SharedToolRegistry:
    """Single read/query/dispatch view over Sierra's existing registries without duplicating handlers."""

    def __init__(
        self,
        *,
        inline_declarations: list[dict[str, Any]] | None = None,
        action_registry=None,
        plugin_registry=None,
        mcp_manager=None,
    ) -> None:
        self._inline = list(inline_declarations or [])
        self._actions = action_registry
        self._plugins = plugin_registry
        self._mcp = mcp_manager
        self._lock = threading.RLock()
        self._cache: dict[str, ToolDescriptor] = {}
        self.refresh()

    def refresh(self) -> int:
        entries: dict[str, ToolDescriptor] = {}
        for decl in self._inline:
            name = str(decl.get("name") or "")
            if not name:
                continue
            entries[name] = ToolDescriptor(
                name=name,
                source="inline",
                description=str(decl.get("description") or "")[:300],
                parameters=dict(decl.get("parameters") or {}),
                capabilities=DEFAULT_TOOL_CAPABILITIES.get(name, (Capability.TOOL_INVOKE,)),
                sensitivity="public" if name in {"web_search", "wikipedia", "open_library"} else "local",
            )
        if self._actions is not None:
            for decl in self._actions.get_tool_declarations():
                name = str(decl.get("name") or "")
                if name and name not in entries:
                    entries[name] = ToolDescriptor(
                        name=name,
                        source="action",
                        description=str(decl.get("description") or "")[:300],
                        parameters=dict(decl.get("parameters") or {}),
                        capabilities=DEFAULT_TOOL_CAPABILITIES.get(name, (Capability.TOOL_INVOKE,)),
                        sensitivity="public" if name in {"wikipedia", "open_library", "arxiv_search", "web_search"} else "local",
                    )
        if self._plugins is not None:
            for decl in self._plugins.get_tool_declarations():
                name = str(decl.get("name") or "")
                if name and name not in entries:
                    entries[name] = ToolDescriptor(
                        name=name,
                        source="plugin",
                        description=str(decl.get("description") or "")[:300],
                        parameters=dict(decl.get("parameters") or {}),
                        capabilities=(Capability.TOOL_INVOKE,),
                        sensitivity="external_untrusted",
                    )
        if self._mcp is not None and getattr(self._mcp, "enabled", False):
            for spec in self._mcp.list_discovered_tools():
                qname = f"{spec.server}:{spec.name}"
                entries[qname] = ToolDescriptor(
                    name=qname,
                    source="mcp",
                    description=spec.description[:300],
                    parameters=dict(spec.input_schema or {}),
                    capabilities=(Capability.MCP_CALL,),
                    sensitivity="external_untrusted",
                )
        with self._lock:
            self._cache = entries
            return len(entries)

    def lookup(self, name: str) -> ToolDescriptor | None:
        with self._lock:
            return self._cache.get(name)

    def list_tools(self, *, source: str | None = None, capability: Capability | None = None) -> list[ToolDescriptor]:
        with self._lock:
            items = list(self._cache.values())
        if source is not None:
            items = [item for item in items if item.source == source]
        if capability is not None:
            items = [item for item in items if capability in item.capabilities]
        return sorted(items, key=lambda item: item.name)

    def invoke(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        subject: str = "sierra_runtime",
        taint: TaintSet | None = None,
        source_text: str = "",
    ) -> Any:
        desc = self.lookup(name)
        if desc is None:
            raise KeyError(f"Tool '{name}' is not registered.")
        args = dict(arguments or {})
        decision = central_evaluate(
            subject,
            name,
            args,
            source=source_text,
            taint=taint or TaintSet(),
            plugin=(desc.source == "plugin"),
            sink="mcp_external" if desc.source == "mcp" else name,
            required_capabilities=desc.capabilities,
            resource=name,
        )
        if not decision.allowed:
            raise PermissionError(decision.reason)
        if desc.source == "action" and self._actions is not None:
            return self._actions.run(name, args)
        if desc.source == "plugin" and self._plugins is not None:
            return self._plugins.run(name, args)
        if desc.source == "mcp" and self._mcp is not None:
            return self._mcp.call(name, args, subject=subject, taint=taint)
        raise RuntimeError(f"Tool '{name}' requires inline runtime execution.")


__all__ = ["SharedToolRegistry", "ToolDescriptor"]
