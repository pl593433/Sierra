"""Bounded session history for actions performed by Sierra."""
from collections import deque
from datetime import datetime
import re
from threading import Lock


class ActionHistory:
    def __init__(self):
        self._items = deque(maxlen=60)
        self._lock = Lock()

    def record(self, name: str, action: str = "", status: str = "returned",
               elapsed: float | None = None):
        # Retain operation identifiers only. Arguments, contents and tool
        # outputs can contain personal information and stay out of this list.
        label = name.replace("_", " ")
        if re.fullmatch(r"[a-z][a-z_]{0,47}", action):
            label += " / " + action.replace("_", " ")
        when = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            self._items.append((when, label, status, elapsed))

    def format(self, limit: int = 18) -> str:
        with self._lock:
            rows = list(self._items)[-limit:][::-1]
        return ("\n".join(
            f"{when}  {label} — {status}" + (f" ({elapsed:.2f} s)" if elapsed is not None else "")
            for when, label, status, elapsed in rows
        ) or "No actions recorded in this Sierra session.")
