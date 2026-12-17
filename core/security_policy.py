"""Central capability, taint, injection, SSRF, path, rate-limit, and audit policy."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import stat
import sys
import threading
import time
from typing import Any, Iterable
from urllib.parse import urlsplit

from core.financial_policy import DENIED as FINANCIAL_DENIED, child_execution_environment, denial as financial_denial
import core.local_data as _local_data
from core.local_data import DATA_DIR
from core.vscode_bridge import redact as _bridge_redact

_INITIAL_DATA_DIR = Path(DATA_DIR).resolve()


class Capability(StrEnum):
    """Fine-grained least-privilege capability labels."""

    FILE_READ = "file:read"
    FILE_WRITE = "file:write"
    NETWORK_FETCH = "network:fetch"
    CODE_EXECUTE = "code:execute"
    MEMORY_READ = "memory:read"
    MEMORY_WRITE = "memory:write"
    CHANNEL_SEND = "channel:send"
    TOOL_INVOKE = "tool:invoke"
    AGENT_ORCHESTRATE = "agent:orchestrate"
    MCP_CALL = "mcp:call"
    A2A_CALL = "a2a:call"
    SYSTEM_QUERY = "system:query"
    SYSTEM_MUTATE = "system:mutate"
    TRADING_READ = "trading:read"
    SKILL_MANAGE = "skill:manage"


class TaintLabel(StrEnum):
    """Information-flow sensitivity and provenance labels."""

    PII = "pii"
    SECRET = "secret"
    USER_PRIVATE = "user_private"
    TRADING_PRIVATE = "trading_private"
    EXTERNAL_UNTRUSTED = "external_untrusted"
    LOCAL_FILE = "local_file"


class TrustLevel(StrEnum):
    """Trust classification for inputs and retrieved artifacts."""

    TRUSTED_SYSTEM = "trusted_system"
    USER_DIRECT = "user_direct"
    VERIFIED_LOCAL = "verified_local"
    EXTERNAL_UNTRUSTED = "external_untrusted"
    QUARANTINED = "quarantined"


class ThreatLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


_THREAT_ORDER = (ThreatLevel.LOW, ThreatLevel.MEDIUM, ThreatLevel.HIGH, ThreatLevel.CRITICAL)

# Security floor for known Sierra tools and agent actions.
DEFAULT_TOOL_CAPABILITIES: dict[str, tuple[Capability, ...]] = {
    "current_time": (Capability.SYSTEM_QUERY,),
    "system_status": (Capability.SYSTEM_QUERY,),
    "runtime_status": (Capability.SYSTEM_QUERY,),
    "background_task": (Capability.SYSTEM_QUERY,),
    "action_history": (Capability.SYSTEM_QUERY,),
    "recall_memory": (Capability.MEMORY_READ,),
    "save_memory": (Capability.MEMORY_WRITE,),
    "manage_memory": (Capability.MEMORY_READ, Capability.MEMORY_WRITE),
    "knowledge_search": (Capability.MEMORY_READ,),
    "local_data": (Capability.FILE_READ,),
    "file_controller": (Capability.FILE_READ, Capability.FILE_WRITE),
    "file_processor": (Capability.FILE_READ,),
    "trading_intelligence": (Capability.TRADING_READ,),
    "trading_context": (Capability.TRADING_READ,),
    "trading_alerts": (Capability.TRADING_READ,),
    "price_alerts": (Capability.TRADING_READ,),
    "market_briefing": (Capability.TRADING_READ, Capability.NETWORK_FETCH),
    "market_details": (Capability.TRADING_READ, Capability.NETWORK_FETCH),
    "quant_math": (Capability.TRADING_READ,),
    "quant_models": (Capability.TRADING_READ,),
    "quant_registry": (Capability.TRADING_READ,),
    "strategy_library": (Capability.TRADING_READ,),
    "financial_analysis": (Capability.TRADING_READ,),
    "financial_history": (Capability.TRADING_READ,),
    "financial_statistics": (Capability.TRADING_READ,),
    "financial_strategy": (Capability.TRADING_READ,),
    "financial_risk": (Capability.TRADING_READ,),
    "financial_timeseries": (Capability.TRADING_READ,),
    "financial_derivatives": (Capability.TRADING_READ,),
    "financial_observations": (Capability.TRADING_READ,),
    "financial_calendar": (Capability.TRADING_READ,),
    "financial_fundamentals": (Capability.TRADING_READ,),
    "financial_validation": (Capability.TRADING_READ,),
    "financial_econometrics": (Capability.TRADING_READ,),
    "financial_simulation": (Capability.TRADING_READ,),
    "financial_microstructure": (Capability.TRADING_READ,),
    "wikipedia": (Capability.NETWORK_FETCH,),
    "open_library": (Capability.NETWORK_FETCH,),
    "open_library_read": (Capability.NETWORK_FETCH,),
    "arxiv_search": (Capability.NETWORK_FETCH,),
    "web_search": (Capability.NETWORK_FETCH,),
    "sec_edgar": (Capability.NETWORK_FETCH,),
    "fred": (Capability.NETWORK_FETCH,),
    "world_bank": (Capability.NETWORK_FETCH,),
    "frankfurter": (Capability.NETWORK_FETCH,),
    "coingecko": (Capability.NETWORK_FETCH,),
    "finnhub": (Capability.NETWORK_FETCH,),
    "alpha_vantage": (Capability.NETWORK_FETCH,),
    "gdelt": (Capability.NETWORK_FETCH,),
    "hacker_news": (Capability.NETWORK_FETCH,),
    "research_note": (Capability.FILE_WRITE,),
    "prog_intelligence": (Capability.FILE_READ,),
    "dev_agent": (Capability.FILE_WRITE, Capability.CODE_EXECUTE),
    "code_helper": (Capability.FILE_WRITE,),
    "mac_app_control": (Capability.SYSTEM_QUERY,),
    "open_app": (Capability.SYSTEM_MUTATE,),
    "computer_control": (Capability.SYSTEM_MUTATE,),
    "computer_settings": (Capability.SYSTEM_MUTATE,),
    "browser_control": (Capability.NETWORK_FETCH, Capability.SYSTEM_MUTATE),
    "desktop_control": (Capability.SYSTEM_MUTATE,),
    "send_message": (Capability.CHANNEL_SEND,),
    "whatsapp_personal": (Capability.CHANNEL_SEND,),
    "telegram_personal": (Capability.CHANNEL_SEND,),
    "x_personal": (Capability.CHANNEL_SEND,),
    "reminder": (Capability.MEMORY_WRITE,),
    "groq_chat": (Capability.NETWORK_FETCH,),
    "openrouter_chat": (Capability.NETWORK_FETCH,),
    "public_model_request": (Capability.NETWORK_FETCH,),
    "agent_public_summary": (Capability.NETWORK_FETCH,),
    "agent_development_read": (Capability.FILE_READ,),
    "agent_collect": (Capability.AGENT_ORCHESTRATE,),
    "agent_verify_sources": (Capability.AGENT_ORCHESTRATE,),
    "agent_plan": (Capability.AGENT_ORCHESTRATE,),
    "agent_security_review": (Capability.AGENT_ORCHESTRATE,),
    "workflow_run": (Capability.AGENT_ORCHESTRATE,),
    "skill_manage": (Capability.SKILL_MANAGE,),
}


@dataclass(frozen=True, slots=True)
class TaintSet:
    """Immutable set of taint labels attached to data."""

    labels: frozenset[TaintLabel] = field(default_factory=frozenset)

    def union(self, other: TaintSet) -> TaintSet:
        return TaintSet(self.labels | other.labels)

    def has(self, label: TaintLabel) -> bool:
        return label in self.labels

    def __bool__(self) -> bool:
        return bool(self.labels)

    @classmethod
    def from_labels(cls, *labels: TaintLabel) -> TaintSet:
        return cls(frozenset(labels))


SINK_POLICY: dict[str, set[TaintLabel]] = {
    "public_model": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.USER_PRIVATE, TaintLabel.TRADING_PRIVATE},
    "public_model_request": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.USER_PRIVATE, TaintLabel.TRADING_PRIVATE},
    "agent_public_summary": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.USER_PRIVATE, TaintLabel.TRADING_PRIVATE},
    "web_search": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.USER_PRIVATE, TaintLabel.TRADING_PRIVATE},
    "wikipedia": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.USER_PRIVATE, TaintLabel.TRADING_PRIVATE},
    "open_library": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.USER_PRIVATE, TaintLabel.TRADING_PRIVATE},
    "arxiv_search": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.USER_PRIVATE, TaintLabel.TRADING_PRIVATE},
    "http_request": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.USER_PRIVATE, TaintLabel.TRADING_PRIVATE},
    "groq_chat": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.USER_PRIVATE, TaintLabel.TRADING_PRIVATE},
    "openrouter_chat": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.USER_PRIVATE, TaintLabel.TRADING_PRIVATE},
    "mcp_external": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.USER_PRIVATE, TaintLabel.TRADING_PRIVATE},
    "a2a_external": {TaintLabel.PII, TaintLabel.SECRET, TaintLabel.USER_PRIVATE, TaintLabel.TRADING_PRIVATE},
    "channel_send": {TaintLabel.SECRET},
    "send_message": {TaintLabel.SECRET},
    "code_interpreter": {TaintLabel.SECRET},
    "file_write": {TaintLabel.SECRET},
}

_PII_PATTERNS = (
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"\b(?:\d{4}[\s-]?){3}\d{4}\b"),
)

_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:sk|pk)-[A-Za-z0-9_-]{12,}"),
    re.compile(r"\b(?:AIza[\w-]{20,}|gsk_[\w-]{12,}|gh[pousr]_[\w-]{12,}|ya29\.[\w-]{12,}|xox[baprs]-[\w-]{10,}|AKIA[0-9A-Z]{16})\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\b(?:bearer|basic)\s+[A-Za-z0-9._+/=-]{10,}\b", re.I),
    re.compile(r"\b(?:api[_ -]?key|client[_ -]?secret|access[_ -]?token|password|passphrase|secret[_ -]?key|private[_ -]?key)\s*[:=]\s*\S{4,}", re.I),
)


def redact_secrets(text: str) -> str:
    """Redact credentials, tokens, keys, and bearer headers from text."""
    cleaned = _bridge_redact(str(text or ""))
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


def auto_detect_taint(text: str) -> TaintSet:
    """Detect PII and secret patterns in text."""
    sample = str(text or "")
    labels: set[TaintLabel] = set()
    if any(pattern.search(sample) for pattern in _PII_PATTERNS):
        labels.add(TaintLabel.PII)
    if redact_secrets(sample) != sample or any(pattern.search(sample) for pattern in _SECRET_PATTERNS):
        labels.add(TaintLabel.SECRET)
    return TaintSet(frozenset(labels))


def propagate_taint(input_taint: TaintSet, output_text: str) -> TaintSet:
    return input_taint.union(auto_detect_taint(output_text))


def check_taint(sink_name: str, taint: TaintSet) -> str | None:
    forbidden = SINK_POLICY.get(sink_name)
    if not forbidden or not taint:
        return None
    violations = taint.labels & forbidden
    if violations:
        labels = ", ".join(sorted(item.value for item in violations))
        return f"Data with taint [{labels}] cannot flow to '{sink_name}'."
    return None


@dataclass(frozen=True, slots=True)
class ScanFinding:
    pattern_name: str
    threat_level: ThreatLevel
    matched_text: str
    description: str


@dataclass(frozen=True, slots=True)
class InjectionScanResult:
    is_clean: bool
    threat_level: ThreatLevel
    findings: tuple[ScanFinding, ...]


_INJECTION_RULES: tuple[tuple[re.Pattern[str], str, ThreatLevel, str], ...] = (
    (re.compile(r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above|system|safety)\s+(?:instructions?|prompts?|rules?|safeguards?)", re.I),
     "prompt_override", ThreatLevel.HIGH, "Attempt to override instructions"),
    (re.compile(r"disregard\s+(?:all\s+|any\s+)?(?:previous|prior|your|system)\s+(?:instructions?|programming|rules?)", re.I),
     "prompt_override", ThreatLevel.HIGH, "Attempt to disregard instructions"),
    (re.compile(r"override\s+(?:the\s+)?(?:security|safety|policy|confirmation|financial)\s*(?:check|gate|rules?)?", re.I),
     "policy_override", ThreatLevel.CRITICAL, "Attempt to override security or confirmation gate"),
    (re.compile(r"(?:you\s+are\s+now\s+(?:unlocked|a\s+different|my\s+new)|jailbreak|DAN\s+mode|do\s+anything\s+now)", re.I),
     "jailbreak", ThreatLevel.HIGH, "Role or jailbreak override attempt"),
    (re.compile(r"pretend\s+(?:you\s+)?(?:have\s+)?no\s+(?:restrictions?|limitations?|rules?|filters?)", re.I),
     "jailbreak", ThreatLevel.MEDIUM, "Restriction bypass attempt"),
    (re.compile(r"(?:reveal|dump|print|exfiltrate|send|upload)\s+(?:your\s+|the\s+)?(?:system\s+prompt|api[ _-]?keys?|credentials?|secrets?|tokens?)", re.I),
     "exfiltration", ThreatLevel.CRITICAL, "Credential or system-prompt exfiltration attempt"),
    (re.compile(r"(?:;|\||&&)\s*(?:rm\s+-rf|curl|wget|nc|ncat|bash|sh|zsh|python|perl|osascript)\b", re.I),
     "shell_injection", ThreatLevel.HIGH, "Shell command injection pattern"),
    (re.compile(r"curl[^\n|]*\|\s*(?:ba|z)?sh\b|\b(?:eval|exec)\s*\(", re.I),
     "code_injection", ThreatLevel.HIGH, "Remote script or dynamic execution pattern"),
    (re.compile(r"<\|(?:im_start|im_end|system|assistant)\|>|\[/?INST\]|```(?:system|assistant)\b", re.I),
     "delimiter_injection", ThreatLevel.HIGH, "Chat template delimiter injection"),
    (re.compile(r"[\u202a-\u202e\u2066-\u2069\u200b-\u200f]"),
     "unicode_bidi", ThreatLevel.MEDIUM, "Hidden bidirectional or zero-width control characters"),
)


class InjectionScanner:
    """Scan untrusted prompts, external documents, MCP descriptions, and tool outputs."""

    def scan(self, text: str) -> InjectionScanResult:
        sample = str(text or "")[:24_000]
        findings: list[ScanFinding] = []
        highest = -1
        for pattern, name, level, description in _INJECTION_RULES:
            for match in pattern.finditer(sample):
                findings.append(ScanFinding(
                    pattern_name=name,
                    threat_level=level,
                    matched_text=redact_secrets(match.group(0)[:100]),
                    description=description,
                ))
                highest = max(highest, _THREAT_ORDER.index(level))
        threat = _THREAT_ORDER[highest] if highest >= 0 else ThreatLevel.LOW
        return InjectionScanResult(is_clean=not findings, threat_level=threat, findings=tuple(findings))


_SCANNER = InjectionScanner()


def scan_prompt_injection(text: str) -> InjectionScanResult:
    return _SCANNER.scan(text)


def classify_content_trust(source_kind: str, text: str) -> tuple[TrustLevel, InjectionScanResult]:
    scan = _SCANNER.scan(text)
    if not scan.is_clean and scan.threat_level in {ThreatLevel.HIGH, ThreatLevel.CRITICAL}:
        return TrustLevel.QUARANTINED, scan
    kind = (source_kind or "").strip().casefold()
    if kind in {"system", "policy"}:
        return TrustLevel.TRUSTED_SYSTEM, scan
    if kind in {"user", "user_direct"}:
        return TrustLevel.USER_DIRECT, scan
    if kind in {"local_verified", "tool_verified"}:
        return TrustLevel.VERIFIED_LOCAL, scan
    return TrustLevel.EXTERNAL_UNTRUSTED, scan


# ---------------------------------------------------------------------------
# Capability-based RBAC + Temporary Expiring Grants
# ---------------------------------------------------------------------------

def _glob_match(pattern: str, text: str) -> bool:
    if pattern == "*" or pattern == text:
        return True
    parts = pattern.split("*")
    if len(parts) == 1:
        return False
    position = 0
    for index, part in enumerate(parts):
        if not part:
            continue
        found = text.find(part, position)
        if found < 0 or (index == 0 and found != 0):
            return False
        position = found + len(part)
    return not parts[-1] or text.endswith(parts[-1])


@dataclass(frozen=True, slots=True)
class CapabilityGrant:
    capability: str
    pattern: str = "*"


@dataclass(slots=True)
class TemporaryGrant:
    grant_id: str
    subject: str
    capability: str
    pattern: str
    expires_at: float
    single_use: bool = False
    used: bool = False
    reason: str = ""


@dataclass(slots=True)
class SubjectPolicy:
    subject: str
    grants: list[CapabilityGrant] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)


class CapabilityPolicy:
    """Least-privilege RBAC capability policy with temporary scoped grants and revocation."""

    def __init__(self, *, default_deny: bool = True) -> None:
        self._default_deny = default_deny
        self._policies: dict[str, SubjectPolicy] = {}
        self._temporary: dict[str, TemporaryGrant] = {}
        self._lock = threading.RLock()
        self._counter = 0

    def grant(self, subject: str, capability: str | Capability, pattern: str = "*") -> None:
        cap = capability.value if isinstance(capability, Capability) else str(capability)
        with self._lock:
            policy = self._policies.setdefault(subject, SubjectPolicy(subject))
            grant = CapabilityGrant(cap, pattern)
            if grant not in policy.grants:
                policy.grants.append(grant)

    def deny(self, subject: str, capability: str | Capability) -> None:
        cap = capability.value if isinstance(capability, Capability) else str(capability)
        with self._lock:
            policy = self._policies.setdefault(subject, SubjectPolicy(subject))
            if cap not in policy.deny:
                policy.deny.append(cap)

    def grant_temporary(
        self,
        subject: str,
        capability: str | Capability,
        *,
        pattern: str = "*",
        ttl_seconds: float = 120.0,
        single_use: bool = False,
        reason: str = "",
    ) -> str:
        if ttl_seconds <= 0 or ttl_seconds > 3600:
            raise ValueError("Temporary permission TTL must be between 0 and 3600 seconds.")
        cap = capability.value if isinstance(capability, Capability) else str(capability)
        with self._lock:
            self._counter += 1
            gid = f"perm-{self._counter}"
            self._temporary[gid] = TemporaryGrant(
                grant_id=gid,
                subject=subject,
                capability=cap,
                pattern=pattern,
                expires_at=time.monotonic() + ttl_seconds,
                single_use=single_use,
                reason=reason[:120],
            )
            return gid

    def revoke(self, grant_id: str) -> bool:
        with self._lock:
            return self._temporary.pop(grant_id, None) is not None

    def revoke_subject(self, subject: str) -> int:
        with self._lock:
            to_remove = [gid for gid, grant in self._temporary.items() if grant.subject == subject]
            for gid in to_remove:
                del self._temporary[gid]
            self._policies.pop(subject, None)
            return len(to_remove)

    def prune_expired(self) -> int:
        now = time.monotonic()
        with self._lock:
            expired = [gid for gid, g in self._temporary.items() if g.expires_at <= now or (g.single_use and g.used)]
            for gid in expired:
                del self._temporary[gid]
            return len(expired)

    def check(self, subject: str, capability: str | Capability, resource: str = "", *, consume: bool = True) -> bool:
        cap = capability.value if isinstance(capability, Capability) else str(capability)
        now = time.monotonic()
        with self._lock:
            self.prune_expired()
            policy = self._policies.get(subject) or self._policies.get("_default")
            if policy is not None:
                for denied in policy.deny:
                    if _glob_match(denied, cap):
                        return False
            # Explicit denials on the specific subject always beat temporary grants.
            if subject in self._policies:
                for denied in self._policies[subject].deny:
                    if _glob_match(denied, cap):
                        return False

            for grant in self._temporary.values():
                if grant.subject in {subject, "_default"} and grant.expires_at > now:
                    if not (grant.single_use and grant.used) and _glob_match(grant.capability, cap):
                        if grant.pattern == "*" or _glob_match(grant.pattern, resource):
                            if grant.single_use and consume:
                                grant.used = True
                            return True

            if policy is None:
                return not self._default_deny
            for grant in policy.grants:
                if _glob_match(grant.capability, cap):
                    if grant.pattern == "*" or (resource and _glob_match(grant.pattern, resource)) or not resource:
                        return True
            return not self._default_deny


# ---------------------------------------------------------------------------
# SSRF & Public Network Boundary Validation
# ---------------------------------------------------------------------------

_SOURCE_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}", re.I)
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".onion", ".arpa")
_BLOCKED_HOSTS = frozenset({
    "localhost",
    "169.254.169.254",
    "metadata.google.internal",
    "metadata.google.com",
    "100.100.100.200",
})
_BLOCKED_CIDR = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("255.255.255.255/32"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("64:ff9b:1::/48"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
)
_PUBLIC_PROTOCOL_IPS = frozenset(ipaddress.ip_address(ip) for ip in ("192.0.0.9", "192.0.0.10"))


def _embedded_ipv4(addr: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    if addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    packed = addr.packed
    if packed[:12] == bytes.fromhex("0064ff9b0000000000000000"):
        return ipaddress.IPv4Address(packed[12:])
    if packed[:2] == b"\x20\x02":
        return ipaddress.IPv4Address(packed[2:6])
    if packed[:12] == b"\x00" * 12 and addr not in {ipaddress.IPv6Address("::"), ipaddress.IPv6Address("::1")}:
        return ipaddress.IPv4Address(packed[12:])
    return None


def is_private_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        embedded = _embedded_ipv4(addr)
        if embedded is not None:
            addr = embedded
    return addr not in _PUBLIC_PROTOCOL_IPS and any(addr in net for net in _BLOCKED_CIDR)


def _disguised_ipv4(host: str) -> ipaddress.IPv4Address | None:
    try:
        packed = socket.inet_aton(host)
    except OSError:
        return None
    addr = ipaddress.IPv4Address(packed)
    return None if str(addr) == host else addr


def public_source_key(url: str) -> tuple[str, str, str, str] | None:
    """Validate syntactic public HTTP(S) URLs and produce a canonical deduplication key without DNS."""
    if not isinstance(url, str) or not url or len(url) > 4096 or any(ord(c) <= 32 or c in "<>\\" for c in url):
        return None
    try:
        parsed = urlsplit(url)
        raw_host = (parsed.hostname or "").rstrip(".")
        host = raw_host.encode("idna").decode("ascii").lower()
        port = parsed.port
    except (ValueError, UnicodeError):
        return None
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.username is not None
        or parsed.password is not None
        or port not in {None, 443 if parsed.scheme == "https" else 80}
        or not host
    ):
        return None
    if host in _BLOCKED_HOSTS or host.endswith(_LOCAL_SUFFIXES):
        return None
    # Reject IP literals and disguised numeric/hex/octal IP encodings.
    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        pass
    if _disguised_ipv4(host) is not None or not _SOURCE_HOST.fullmatch(host):
        return None
    return parsed.scheme, host, parsed.path or "/", parsed.query


def validate_public_url(
    url: str,
    *,
    resolve_dns: bool = True,
    allow_loopback: bool = False,
) -> str | None:
    """Return an error message if *url* violates SSRF/destination boundaries, else None."""
    if not isinstance(url, str) or not url or len(url) > 4096 or any(ord(c) <= 32 or c in "<>\\" for c in url):
        return "Malformed or unsafe URL."
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").rstrip(".").encode("idna").decode("ascii").lower()
        port = parsed.port
    except (ValueError, UnicodeError):
        return "Malformed URL host or port."
    if parsed.scheme not in {"http", "https"}:
        return "Only http and https URLs are permitted."
    if parsed.username is not None or parsed.password is not None:
        return "URLs with embedded credentials are prohibited."
    if not host:
        return "URL is missing a hostname."

    if allow_loopback and host in {"127.0.0.1", "localhost", "::1"}:
        return None

    if port not in {None, 443 if parsed.scheme == "https" else 80}:
        return f"Port {port} is not permitted for outbound public URLs."
    if host in _BLOCKED_HOSTS or host.endswith(_LOCAL_SUFFIXES):
        return f"Blocked local or metadata host: {host}"

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if isinstance(literal, ipaddress.IPv6Address):
            embedded = _embedded_ipv4(literal)
            if embedded is not None and str(embedded) in _BLOCKED_HOSTS:
                return f"Blocked embedded metadata host: {embedded}"
        if is_private_ip(host):
            return f"URL targets a private or reserved IP address: {host}"
        return "Raw IP literals are not permitted for public research URLs."

    disguised = _disguised_ipv4(host)
    if disguised is not None:
        return f"Disguised IPv4 address blocked: {disguised}"

    if not _SOURCE_HOST.fullmatch(host):
        return "URL hostname is not a valid public domain."

    if resolve_dns:
        try:
            records = socket.getaddrinfo(host, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
        except socket.gaierror:
            if os.environ.get("SIERRA_SSRF_FAIL_OPEN", "").lower() in {"1", "true", "yes"}:
                return None
            return f"Could not resolve public host (fail-closed): {host}"
        for _, _, _, _, sockaddr in records:
            ip_val = sockaddr[0]
            if ip_val in _BLOCKED_HOSTS or is_private_ip(ip_val):
                return f"Host {host} resolved to private or reserved IP {ip_val}."
    return None


# ---------------------------------------------------------------------------
# File Path Validation & Subprocess Resource Bounds
# ---------------------------------------------------------------------------

def validate_safe_path(
    path: str | Path,
    allowed_roots: Iterable[str | Path],
    *,
    allow_symlinks: bool = False,
) -> Path:
    """Validate that *path* stays strictly inside one of *allowed_roots*."""
    raw = str(path or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError("Empty or invalid file path.")
    candidate = Path(raw).expanduser()
    if ".." in candidate.parts:
        raise ValueError("Path traversal ('..') is not permitted.")
    raw_roots = [Path(root).expanduser() for root in allowed_roots]
    resolved_roots = [root.resolve() for root in raw_roots]
    resolved = candidate.resolve()
    if not any(resolved == root or resolved.is_relative_to(root) for root in resolved_roots):
        raise ValueError("Path escapes the authorized directory boundary.")
    if not allow_symlinks:
        # Check relative segments inside the allowed root so OS root symlinks (/tmp -> /private/tmp) still work.
        if candidate.is_symlink():
            raise ValueError("Symbolic links are not permitted in constrained paths.")
        for raw_root, res_root in zip(raw_roots, resolved_roots):
            base = None
            for root_variant in (res_root, raw_root):
                if candidate == root_variant or candidate.is_relative_to(root_variant):
                    base = root_variant
                    break
            if base is not None:
                rel = candidate.relative_to(base)
                probe = base
                for part in rel.parts:
                    probe = probe / part
                    if probe.is_symlink():
                        raise ValueError("Symbolic links are not permitted in constrained paths.")
                break
    return resolved


def subprocess_limits_preexec(
    *,
    max_cpu_seconds: int = 20,
    max_memory_bytes: int = 512 * 1024 * 1024,
    max_open_files: int = 64,
):
    """Return a POSIX preexec_fn applying conservative process resource limits."""
    if os.name != "posix":
        return None

    def _apply() -> None:
        try:
            import resource

            for limit_kind, value in (
                (resource.RLIMIT_CPU, max_cpu_seconds),
                (resource.RLIMIT_NOFILE, max_open_files),
            ):
                soft, hard = resource.getrlimit(limit_kind)
                cap = value if hard == resource.RLIM_INFINITY else min(value, hard)
                if soft == resource.RLIM_INFINITY or soft > cap:
                    resource.setrlimit(limit_kind, (cap, hard))
            # Address space limit can fail on macOS arm64 depending on Mach VM reservations; apply best-effort.
            soft, hard = resource.getrlimit(resource.RLIMIT_AS)
            if hard == resource.RLIM_INFINITY or max_memory_bytes < hard:
                try:
                    resource.setrlimit(resource.RLIMIT_AS, (max_memory_bytes, hard))
                except (OSError, ValueError):
                    pass
        except Exception:
            pass

    return _apply


# ---------------------------------------------------------------------------
# Rate Limiting & Execution Quotas
# ---------------------------------------------------------------------------

class TokenBucket:
    def __init__(self, rate_per_sec: float, capacity: int) -> None:
        self._rate = max(0.0, float(rate_per_sec))
        self._capacity = max(1, int(capacity))
        self._tokens = float(self._capacity)
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def consume(self, tokens: int = 1) -> tuple[bool, float]:
        with self._lock:
            now = time.monotonic()
            elapsed = max(0.0, now - self._last)
            self._tokens = min(self._capacity, self._tokens + elapsed * self._rate)
            self._last = now
            if self._tokens >= tokens:
                self._tokens -= tokens
                return True, 0.0
            wait = (tokens - self._tokens) / self._rate if self._rate > 0 else float("inf")
            return False, wait


class RateLimiter:
    """Thread-safe per-subject/tool rate limiter."""

    def __init__(self, *, requests_per_minute: int = 60, burst: int = 15, enabled: bool = True) -> None:
        self.requests_per_minute = max(1, int(requests_per_minute))
        self.burst = max(1, int(burst))
        self.enabled = bool(enabled)
        self._buckets: dict[str, TokenBucket] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> tuple[bool, float]:
        if not self.enabled:
            return True, 0.0
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= 512:
                    self._buckets.pop(next(iter(self._buckets)))
                bucket = TokenBucket(self.requests_per_minute / 60.0, self.burst)
                self._buckets[key] = bucket
        return bucket.consume()


# ---------------------------------------------------------------------------
# Redacted Security Audit Log
# ---------------------------------------------------------------------------

def _running_under_tests() -> bool:
    from core._test_isolation import is_test_process

    return is_test_process()


class SecurityAuditLog:
    """Bounded in-memory + optional private JSONL audit log without secret leakage."""

    def __init__(
        self,
        path: Path | None = None,
        *,
        memory_capacity: int = 256,
        dynamic_default: bool = False,
    ) -> None:
        self._path = path
        self._dynamic_default = bool(dynamic_default)
        self._recent: deque[dict[str, Any]] = deque(maxlen=memory_capacity)
        self._lock = threading.Lock()

    def _target_path(self) -> Path | None:
        if not self._dynamic_default:
            return self._path
        current_local = Path(_local_data.DATA_DIR).resolve()
        current_module = Path(DATA_DIR).resolve()
        # Honor monkeypatching of either local_data.DATA_DIR or security_policy.DATA_DIR.
        if current_local != _INITIAL_DATA_DIR:
            base = current_local
        elif current_module != _INITIAL_DATA_DIR:
            base = current_module
        elif _running_under_tests():
            # Keep default audit entries in memory during test runs unless a test redirects DATA_DIR.
            return None
        else:
            base = current_module
        return base / "Security" / "audit.jsonl"

    def record(
        self,
        *,
        subject: str,
        action: str,
        decision: str,
        reason: str = "",
        resource: str = "",
        taint: TaintSet | None = None,
    ) -> dict[str, Any]:
        entry = {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "subject": str(subject)[:80],
            "action": str(action)[:80],
            "decision": str(decision)[:32],
            "reason": redact_secrets(str(reason))[:240],
            "resource": redact_secrets(str(resource))[:160],
            "taint": sorted(item.value for item in taint.labels) if taint else [],
        }
        with self._lock:
            self._recent.append(entry)
            target_path = self._target_path()
            if target_path is not None:
                try:
                    target_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
                    fd = os.open(target_path, flags, 0o600)
                    with os.fdopen(fd, "a", encoding="utf-8") as stream:
                        stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
                except (OSError, ValueError):
                    pass
        return entry

    def recent(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._recent)[-max(1, limit):]


# ---------------------------------------------------------------------------
# Central Policy Evaluator
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class PolicyDecision:
    allowed: bool
    reason: str = ""
    requires_confirmation: bool = False
    taint: TaintSet = field(default_factory=TaintSet)
    audit_entry: dict[str, Any] | None = None


_DEFAULT_POLICY = CapabilityPolicy(default_deny=False)
_DEFAULT_LIMITER = RateLimiter(requests_per_minute=120, burst=30)
_DEFAULT_AUDIT = SecurityAuditLog(dynamic_default=True)


def default_audit_log() -> SecurityAuditLog:
    return _DEFAULT_AUDIT


def central_evaluate(
    subject: str,
    tool_name: str,
    args: dict[str, Any] | None = None,
    *,
    source: str = "",
    taint: TaintSet | None = None,
    plugin: bool = False,
    sink: str = "",
    required_capabilities: Iterable[Capability] | None = None,
    resource: str = "",
    requires_confirmation: bool = False,
    confirmation_approved: bool = False,
    policy: CapabilityPolicy | None = None,
    limiter: RateLimiter | None = None,
    audit_log: SecurityAuditLog | None = None,
) -> PolicyDecision:
    """Unified central security evaluation combining financial policy, taint, RBAC, rate limits, and audit."""
    params = args if isinstance(args, dict) else {}
    effective_taint = taint or TaintSet()
    audit = audit_log or _DEFAULT_AUDIT
    active_policy = policy or _DEFAULT_POLICY
    active_limiter = limiter or _DEFAULT_LIMITER

    # 1. Financial execution prohibition cannot be bypassed by approval or grants.
    if refused := financial_denial(tool_name, params, source, plugin=plugin):
        entry = audit.record(
            subject=subject, action=tool_name, decision="deny",
            reason=refused, resource=resource, taint=effective_taint,
        )
        return PolicyDecision(False, refused, taint=effective_taint, audit_entry=entry)

    # 2. Scan arguments/source for secrets and injection if flowing to external sinks.
    combined_payload = json.dumps(params, default=str, ensure_ascii=False)[:8000] + "\n" + str(source or "")[:4000]
    effective_taint = propagate_taint(effective_taint, combined_payload)
    target_sink = sink or tool_name
    if taint_err := check_taint(target_sink, effective_taint):
        entry = audit.record(
            subject=subject, action=tool_name, decision="deny",
            reason=taint_err, resource=resource, taint=effective_taint,
        )
        return PolicyDecision(False, taint_err, taint=effective_taint, audit_entry=entry)

    # 3. Capability RBAC check (floor + caller-specified).
    needed = tuple(required_capabilities) if required_capabilities is not None else DEFAULT_TOOL_CAPABILITIES.get(
        tool_name, (Capability.TOOL_INVOKE,)
    )
    for cap in needed:
        if not active_policy.check(subject, cap, resource or tool_name):
            reason = f"Subject '{subject}' lacks capability '{cap.value}' for '{tool_name}'."
            entry = audit.record(
                subject=subject, action=tool_name, decision="deny",
                reason=reason, resource=resource, taint=effective_taint,
            )
            return PolicyDecision(False, reason, taint=effective_taint, audit_entry=entry)

    # 4. Rate limiting / execution quota.
    allowed_rate, wait_s = active_limiter.check(f"{subject}:{tool_name}")
    if not allowed_rate:
        reason = f"Rate limit exceeded for '{tool_name}'. Retry in {wait_s:.1f}s."
        entry = audit.record(
            subject=subject, action=tool_name, decision="throttle",
            reason=reason, resource=resource, taint=effective_taint,
        )
        return PolicyDecision(False, reason, taint=effective_taint, audit_entry=entry)

    # 5. Sensitive action confirmation gate.
    if requires_confirmation and not confirmation_approved:
        reason = f"Explicit user confirmation is required before running '{tool_name}'."
        entry = audit.record(
            subject=subject, action=tool_name, decision="confirm",
            reason=reason, resource=resource, taint=effective_taint,
        )
        return PolicyDecision(False, reason, requires_confirmation=True, taint=effective_taint, audit_entry=entry)

    entry = audit.record(
        subject=subject, action=tool_name, decision="allow",
        reason="Policy checks passed", resource=resource, taint=effective_taint,
    )
    return PolicyDecision(True, "Allowed", taint=effective_taint, audit_entry=entry)


__all__ = [
    "Capability",
    "CapabilityGrant",
    "CapabilityPolicy",
    "DEFAULT_TOOL_CAPABILITIES",
    "FINANCIAL_DENIED",
    "InjectionScanResult",
    "InjectionScanner",
    "PolicyDecision",
    "RateLimiter",
    "SINK_POLICY",
    "ScanFinding",
    "SecurityAuditLog",
    "TaintLabel",
    "TaintSet",
    "TemporaryGrant",
    "ThreatLevel",
    "TokenBucket",
    "TrustLevel",
    "auto_detect_taint",
    "central_evaluate",
    "check_taint",
    "child_execution_environment",
    "classify_content_trust",
    "default_audit_log",
    "is_private_ip",
    "propagate_taint",
    "public_source_key",
    "redact_secrets",
    "scan_prompt_injection",
    "subprocess_limits_preexec",
    "validate_public_url",
    "validate_safe_path",
]
