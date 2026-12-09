"""Read the Mac or PC clock at the moment Sierra is asked."""

from datetime import datetime


def current_time(parameters=None):
    now = datetime.now().astimezone()
    return (
        f"Current local time: {now:%H:%M:%S} ({now:%I:%M:%S %p}) {now:%Z} "
        f"(UTC{now:%z}). Local date: {now:%A, %Y-%m-%d}."
    )


TOOL = {
    "name": "current_time",
    "description": (
        "Read the live local system clock and date. Call on every request for the current time or date, "
        "including Hindi and Hinglish such as abhi kitne baje hain or abhi kitne minute hue. "
        "Read this before calculating relative reminders or deciding whether a requested time has passed."
    ),
    "parameters": {"type": "OBJECT", "properties": {}},
    "handler": current_time,
}
