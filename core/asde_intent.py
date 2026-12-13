"""Local ASDE commands for Sierra text and voice routing."""

import json
import re


_CONTROL = {
    "project ki security audit karo": "audit", "browser errors check karo": "browser_check",
    "project code map": "code_map", "development capabilities": "capabilities",
    "project skills": "skills", "development resource status": "resource_status",
    "प्रोजेक्ट की प्रगति बताओ": "status", "प्रोजेक्ट की जाँच करो": "audit",
    "development status": "status", "project ki progress batao": "status",
    "development pause karo": "pause", "pause development": "pause",
    "last project resume karo": "resume", "resume development": "resume",
    "background mein development continue karo": "resume", "development stop karo": "cancel",
    "cancel development": "cancel", "changes review karo": "review",
    "last checkpoint par rollback karo": "rollback",
    "website ka preview kholo": "preview", "open development preview": "preview",
    "development preview band karo": "stop_preview", "stop development preview": "stop_preview",
    "saare tests run karo": "verify", "verify development": "verify",
    "existing codebase analyze karo": "analyze", "analyze existing codebase": "analyze",
    "project check karo": "status", "development check karo": "status", "website status": "status",
    "resume project": "resume", "project resume karo": "resume",
    "development server hot reload ke saath start karo": "dev_start",
    "start development server": "dev_start", "development server band karo": "dev_stop",
    "stop development server": "dev_stop", "development server status": "dev_status",
    "website ke browser errors check karo": "browser_check", "check website browser errors": "browser_check",
    "dependencies install karne ka plan batao": "dependencies", "dependency installation plan": "dependencies",
    "list development workspaces": "workspaces", "development toolchains": "toolchains",
    "development git status": "git_status", "डेवलपमेंट सर्वर चालू करो": "dev_start",
    "डेवलपमेंट सर्वर बंद करो": "dev_stop",
    "is project ka security audit karo": "audit", "audit development project": "audit",
    "application slow kyun hai, profile karo": "profile", "profile development project": "profile",
}
_NEW_PROJECT = re.compile(
    r"\b(?:website|web app|portfolio|application|e-commerce|full.stack|react|node\.js|software|project)\b"
    r".{0,180}\b(?:banao|ban[a-z]* do|build karo|create karo)\b"
    r"|^(?:(?:please|can you|could you)\s+)?(?:build|create|develop|scaffold|make)\b.{1,180}"
    r"\b(?:website|web app|application|project|backend|api)\b",
    re.I,
)


def parse(command):
    if slash := re.fullmatch(r"/(?:develop|asde)(?:\s+([a-z_-]+)(?:\s+(.*))?)?", command, re.I | re.S):
        try:
            return "asde_" + (slash.group(1) or "status").lower(), json.loads(slash.group(2) or "{}")
        except ValueError:
            return "asde_invalid", {}
    normalized = " ".join(command.lower().rstrip("?.!।").split())
    if normalized in _STARTERS:
        return "asde_start", {"request": command, "template": _STARTERS[normalized]}
    if normalized in _DRAFTS:
        return "asde_prepare", {"kind": _DRAFTS[normalized]}
    if operation := _CONTROL.get(normalized):
        return "asde_" + operation, {}
    if _NEW_PROJECT.search(command):
        return "asde_start", {"request": command}
    return None


_STARTERS = {"mcp server banao": "mcp", "create a local mcp server": "mcp",
                "swiftui mein macos app banao": "swiftui", "flutter mein android app banao": "flutter",
                "full-stack application banao": "sqlite-app", "build a local sqlite inbox": "sqlite-app"}
_DRAFTS = {"docker configuration banao": "docker", "ci/cd pipeline prepare karo": "ci",
              "project deployment ke liye prepare karo": "deploy"}
