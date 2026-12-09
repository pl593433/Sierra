"""Desktop delivery for confirmed market alerts."""

import subprocess
import sys

from core.price_alerts import clock

_NOTIFICATION = """
on run argv
    display notification (item 2 of argv) with title (item 1 of argv)
end run
"""


def notify_macos(title, message):
    if sys.platform != "darwin":
        return False
    try:
        subprocess.run(
            ["/usr/bin/osascript", "-e", _NOTIFICATION, title, message],
            capture_output=True, check=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def price_announcement(row):
    return (
        f"Nifty alert. Nifty closed {row['direction']} {row['level']:g}. "
        f"The one-minute close was {row['price']:.2f} at {clock(row['triggered'])}."
    )
