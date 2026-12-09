"""Apply explicit corrections to Sierra's existing long-term memory."""
import re

from memory.memory_manager import forget, remember

CATEGORIES = ["identity", "preferences", "projects", "relationships", "wishes", "notes"]


def run(parameters):
    mode = parameters.get("mode")
    category = parameters.get("category")
    key = str(parameters.get("key", "")).strip()
    if category not in CATEGORIES or not re.fullmatch(r"[a-z0-9_]{1,64}", key):
        return "Choose a valid memory category and exact snake_case key from recall_memory."
    if mode == "forget":
        return forget(key, category)
    if mode == "update":
        value = str(parameters.get("value", "")).strip()
        if not value:
            return "Provide the corrected value."
        remember(key, value, category)
        return f"Updated the saved entry {category}/{key}."
    return "Choose update or forget."


TOOL = {
    "name": "manage_memory",
    "description": "Update or forget a saved preference, project, goal, decision, or other memory only at the user's explicit request. Resolve the exact key using recall_memory when needed.",
    "parameters": {"type": "OBJECT", "properties": {
        "mode": {"type": "STRING", "enum": ["update", "forget"]},
        "category": {"type": "STRING", "enum": CATEGORIES},
        "key": {"type": "STRING", "description": "Exact saved memory key."},
        "value": {"type": "STRING", "description": "New user-approved value for update."},
    }, "required": ["mode", "category", "key"]},
    "handler": run,
}
