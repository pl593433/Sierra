"""Local alert checks that can run while Sierra's voice session is asleep."""
import subprocess
import sys

from memory.config_manager import get_local_alert

_CALENDAR_SCRIPT = '''
if application id "com.apple.iCal" is not running then return ""
set currentTime to current date
set windowEnd to currentTime + 10 * minutes
set outputText to ""
tell application id "com.apple.iCal"
    repeat with aCalendar in calendars
        set upcoming to (every event of aCalendar whose start date ≥ currentTime and start date ≤ windowEnd and allday event is false)
        repeat with anEvent in upcoming
            set secondsAway to (start date of anEvent) - currentTime
            set occurrence to (start date of anEvent) as text
            set outputText to outputText & (uid of anEvent) & tab & occurrence & tab & secondsAway & tab & (summary of anEvent) & linefeed
        end repeat
    end repeat
end tell
return outputText
'''


def _calendar_upcoming():
    result = subprocess.run(
        ["osascript", "-e", _CALENDAR_SCRIPT], capture_output=True,
        text=True, check=True, timeout=10,
    )
    events = []
    for line in result.stdout.splitlines():
        fields = line.split("\t", 3)
        if len(fields) != 4:
            continue
        identifier, occurrence, seconds, title = fields
        try:
            minutes = max(0, (int(float(seconds)) + 59) // 60)
        except ValueError:
            continue
        events.append(((identifier, occurrence), minutes, title.strip() or "Calendar event"))
    return events


class LocalAlerts:
    def __init__(self):
        self._low_battery_seen = False
        self._calendar_seen = set()
        self._calendar_error_logged = False

    def check(self, notify, log):
        if get_local_alert("battery"):
            try:
                import psutil

                battery = psutil.sensors_battery()
                if battery and (battery.power_plugged or battery.percent > 25):
                    self._low_battery_seen = False
                if battery and not battery.power_plugged and battery.percent <= 20 and not self._low_battery_seen:
                    self._low_battery_seen = True
                    notify("Low battery", f"Battery is at {battery.percent:.0f}%.")
            except Exception as exc:
                print(f"[LocalAlerts] Battery check unavailable: {exc}")
        else:
            self._low_battery_seen = False

        if sys.platform != "darwin" or not get_local_alert("calendar"):
            self._calendar_seen.clear()
            self._calendar_error_logged = False
            return
        try:
            upcoming = _calendar_upcoming()
        except (OSError, subprocess.SubprocessError):
            if not self._calendar_error_logged:
                log("SYS: Calendar alerts could not read Apple Calendar. Check macOS Automation permissions.")
                self._calendar_error_logged = True
            return
        self._calendar_error_logged = False

        current = {key for key, _, _ in upcoming}
        for key, minutes, title in upcoming:
            if key not in self._calendar_seen:
                self._calendar_seen.add(key)
                time_label = "starting now" if minutes == 0 else f"starts in {minutes} min"
                notify("Upcoming calendar event", f"{title} · {time_label}")
        self._calendar_seen.intersection_update(current)
