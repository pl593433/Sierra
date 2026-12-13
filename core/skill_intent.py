"""Direct local skill commands in English and Hinglish."""

import json
import re

_COMMANDS = {
    "status": ("skills status", "skillrepo status", "mere paas kitni skills available hain", "स्किल स्टेटस बताओ"),
    "scan": ("scan skillrepo", "skillsrepo folder scan karo", "skillrepo folder scan karo",
             "maine github repository ki zip file add ki hai", "new skills import karo", "स्किल फ़ोल्डर स्कैन करो"),
    "sync": ("sync skills", "download skill repositories", "maine new skills ki docx file add ki hai",
             "docx skills import karo"),
    "list": ("list skills", "skills list", "meri skills batao", "मेरी स्किल्स दिखाओ"),
    "audit": ("skills ka security audit karo", "audit skills"),
    "update": ("new repository updates check karo", "update skill repositories"),
    "cancel": ("skill processing stop karo", "stop skill processing", "स्किल प्रोसेसिंग रोको"),
    "history": ("kaunsi skills use kar rahi ho", "skills history"),
}
_LOOKUP = {phrase: operation for operation, phrases in _COMMANDS.items() for phrase in phrases}
_IDS = r"([0-9a-f]{8,64})"


def parse(command):
    normal = " ".join(command.casefold().rstrip(".?!।").split())
    if operation := _LOOKUP.get(normal):
        return "skills_" + operation, {}
    if slash := re.fullmatch(r"/skills(?:\s+([\w-]+)(?:\s+(.*))?)?", command, re.S | re.I):
        try:
            return "skills_" + (slash.group(1) or "status").lower(), json.loads(slash.group(2) or "{}")
        except ValueError:
            return "skills_invalid", {}
    for operation, pattern in (
        ("inspect", rf"(?:(?:inspect|show) skill {_IDS}|skill {_IDS} ki repository batao)"),
        ("disable", rf"(?:disable skill {_IDS}|skill {_IDS} ko disable karo)"),
        ("search", r"(?:search skills for (.+)|(.+) ki skills batao)"),
        ("select", r"(?:select skills for (.+)|(.+) ki (?:best )?compatible skills select karo)"),
    ):
        if match := re.fullmatch(pattern, command.rstrip(".?!।"), re.I):
            value = next(value for value in match.groups() if value is not None)
            return "skills_" + operation, {"id" if operation in {"inspect", "disable"} else "query": value}
    return None
