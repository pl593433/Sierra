"""Offline Agent and Intent Dispatcher for SIERRA Desktop Assistant.

Executes laptop controls 100% offline without requiring internet.
Handles natural English, Hindi, and Hinglish voice commands for:
- App launching and closing
- Volume, mute, unmute, brightness
- Typing and dictation (Hindi & English via clipboard paste)
- Window management (minimize all, switch window, close window, tabs)
- Media control (play, pause, next, previous)
- System diagnostics (battery, time, date, CPU, RAM)
- Power management (lock screen, sleep, shutdown, restart)
- Internet-gated queries (web search, weather, AI queries)
"""

from __future__ import annotations

import datetime
import os
import re
import socket
import sys
import time
from urllib.request import Request, urlopen
from typing import Any, Callable

from core.offline_emotion import supportive_reply


_MIXED_COMMAND = re.compile(
    r"(?:[,।;]\s*|\s+(?:and|then|please|aur|phir|और|फिर)\s+|\s+(?=(?:thoda|थोड़ा)\s))"
    r"(?P<command>(?:(?:please|thoda|थोड़ा)\s+)?(?:"
    r"play music|pause music|next song|previous song|volume up|volume down|"
    r"(?:music|gana|gaana)\s+(?:chala\s+do|chalao|bajao)|"
    r"(?:गाना|म्यूजिक|म्यूज़िक|संगीत)\s+(?:चला\s+दो|चलाओ|बजाओ)))"
    r"\s*[.!?।]*$",
    re.IGNORECASE,
)
_LOCAL_MUSIC = re.compile(
    r"(?:(?:please|thoda|थोड़ा)\s+)?(?:"
    r"(?:music|gana|gaana)\s+(?:chala\s+do|chalao|bajao)|"
    r"(?:गाना|म्यूजिक|म्यूज़िक|संगीत)\s+(?:चला\s+दो|चलाओ|बजाओ))"
    r"\s*[.!?।]*$",
    re.IGNORECASE,
)

# Check internet connectivity
def is_online(timeout: float = 1.0) -> bool:
    """Return True if the public web is reachable, False otherwise.

    DNS-over-TCP is commonly blocked on office and mobile networks, even when
    ordinary HTTPS (and Gemini) works.  Prefer a tiny HTTPS probe so Sierra does
    not incorrectly announce that it is offline on those networks.  The socket
    checks remain as a last fallback for restricted HTTPS environments.
    """
    try:
        request = Request(
            "https://clients3.google.com/generate_204",
            headers={"User-Agent": "SIERRA-Assistant/1.0"},
            method="HEAD",
        )
        with urlopen(request, timeout=timeout):
            return True
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(("8.8.8.8", 53))
        s.close()
        return True
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(("1.1.1.1", 53))
        s.close()
        return True
    except Exception:
        return False


class OfflineAgent:
    """Offline intelligence engine for laptop control."""

    def __init__(self, action_registry=None, speak_fn: Callable[[str], None] | None = None, ui=None):
        self.action_registry = action_registry
        self.speak_fn = speak_fn
        self.ui = ui

    def speak(self, text: str) -> None:
        if self.speak_fn:
            try:
                self.speak_fn(text)
            except Exception as e:
                print(f"[OfflineAgent] Speak error: {e}")
        else:
            print(f"[OfflineAgent] Speak: {text}")

    def execute_text_command(self, raw_text: str) -> str:
        """Process a text command from local STT and return a response message."""
        reply = self._execute_text_command(raw_text)
        if reply and not re.search(r"Sir", reply, re.IGNORECASE):
            return f"Sir, {reply}"
        return reply

    def _execute_text_command(self, raw_text: str) -> str:
        text = raw_text.strip()
        if not text:
            return ""

        lower = text.lower()
        print(f"[OfflineAgent] Processing command: '{text}'")

        # Strip leading wake words if present
        for prefix in ("hello sierra", "hey sierra", "ok sierra", "sierra"):
            if lower.startswith(prefix):
                lower = lower[len(prefix):].strip(" ,.:;!")
                break

        if not lower:
            return "Aap kahiye, main sun rahi hoon."

        mixed = _MIXED_COMMAND.search(lower)
        if mixed:
            acknowledgment = supportive_reply(lower[:mixed.start()].strip(), follow_up=False)
            if acknowledgment:
                command = mixed.group("command")
                result = self._execute_text_command(command)
                return f"{acknowledgment} {result}"

        # ── 1. VOLUME & SOUND CONTROLS ───────────────────────────────────────────
        if any(w in lower for w in ("volume up", "sound up", "aawaj badhao", "awaz badhao", "volume badhao", "increase volume", "volume increase", "sound increase")):
            return self._volume_up()

        if any(w in lower for w in ("volume down", "sound down", "aawaj kam", "awaz kam", "volume kam", "decrease volume", "volume decrease", "sound decrease")):
            return self._volume_down()

        if any(w in lower for w in ("unmute", "aawaj chalu", "sound on", "volume unmute")):
            return self._volume_unmute()

        if any(w in lower for w in ("mute", "aawaj band", "sound off", "silent", "volume mute")):
            return self._volume_mute()

        m_vol = re.search(r"volume\s+(?:to\s+|karo\s+)?(\d{1,3})", lower)
        if m_vol:
            val = int(m_vol.group(1))
            return self._volume_set(val)

        # ── 2. BRIGHTNESS CONTROLS ───────────────────────────────────────────────
        if any(w in lower for w in ("brightness up", "increase brightness", "brightness badhao", "light badhao", "roshni badhao", "brightness increase")):
            return self._brightness_up()

        if any(w in lower for w in ("brightness down", "decrease brightness", "brightness kam", "light kam", "roshni kam", "brightness decrease")):
            return self._brightness_down()

        m_bri = re.search(r"brightness\s+(?:to\s+|karo\s+)?(\d{1,3})", lower)
        if m_bri:
            val = int(m_bri.group(1))
            return self._brightness_set(val)

        # ── 3. SYSTEM STATUS, BATTERY, TIME, DATE, STORAGE ───────────────────────
        if any(w in lower for w in ("system status", "system info", "system information", "system details", "laptop details", "computer details", "system report", "system ki information", "system ka status", "hardware info", "full system", "spec", "specs", "cpu usage", "ram usage", "memory status", "processor status")):
            return self._get_system_status()

        if any(w in lower for w in ("storage", "disk space", "hard drive", "c drive", "space kitna")):
            return self._get_storage()

        if any(w in lower for w in ("battery", "battery kitni", "charging", "charge", "battery status", "charge kitna", "power status")):
            return self._get_battery()

        if any(w in lower for w in ("time", "samay", "kitne baje", "kya time", "current time", "what time", "clock")):
            return self._get_time()

        if any(w in lower for w in ("date", "tarikh", "aaj konsi tarikh", "today date", "what date", "aaj kya date", "konsa din", "what day")):
            return self._get_date()

        # ── 4. SCREEN LOCK, POWER, SHUTDOWN, RESTART ─────────────────────────────
        if any(w in lower for w in ("lock screen", "lock computer", "lock laptop", "screen lock", "laptop lock karo", "pc lock karo")):
            return self._lock_screen()

        if lower.strip(" .!?") in {
            "shutdown laptop", "shut down laptop", "shut down the laptop",
            "shutdown computer", "shut down computer", "shut down the computer",
            "laptop band karo", "computer band karo", "power off laptop",
        }:
            return self._shutdown()

        if any(w in lower for w in ("restart", "reboot", "laptop restart karo", "computer restart karo")):
            return self._restart()

        if any(w in lower for w in ("sleep mode", "sleep computer", "laptop ko sleep karo")):
            return self._sleep()

        # ── 5. SCREENSHOT & WINDOW MANAGEMENT ────────────────────────────────────
        if any(w in lower for w in ("screenshot", "screen capture", "screen shot", "screenshot lo")):
            return self._screenshot()

        if any(w in lower for w in ("minimize all", "sab minimize karo", "show desktop", "desktop dikhao", "go to desktop")):
            return self._show_desktop()

        if any(w in lower for w in ("restore window", "maximize", "restore windows", "wapas lao")):
            return self._restore_windows()

        if any(w in lower for w in ("switch window", "window badlo", "alt tab", "next window")):
            return self._switch_window()

        if any(w in lower for w in ("close window", "window band karo", "alt f4")):
            return self._close_active_window()

        if any(w in lower for w in ("new tab", "naya tab")):
            return self._new_tab()

        if any(w in lower for w in ("close tab", "tab band karo")):
            return self._close_tab()

        if any(w in lower for w in ("next tab", "agla tab")):
            return self._next_tab()

        # ── 6. SCROLLING & MOUSE ─────────────────────────────────────────────────
        if any(w in lower for w in ("scroll down", "niche scroll", "niche jao", "page down")):
            return self._scroll_down()

        if any(w in lower for w in ("scroll up", "upar scroll", "upar jao", "page up")):
            return self._scroll_up()

        # ── 7. CLIPBOARD & SHORTCUTS ─────────────────────────────────────────────
        if any(w in lower for w in ("copy karo", "copy that", "copy this", "copy")):
            return self._copy()

        if any(w in lower for w in ("paste karo", "paste that", "paste here", "paste")):
            return self._paste()

        if any(w in lower for w in ("select all", "sab select karo", "poora select")):
            return self._select_all()

        if any(w in lower for w in ("save karo", "save file", "save document")):
            return self._save()

        if any(w in lower for w in ("undo karo", "undo that")):
            return self._undo()

        # ── 8. KEYBOARD PRESS ────────────────────────────────────────────────────
        if any(w in lower for w in ("press enter", "enter dabao", "hit enter")):
            return self._press_key("enter")

        if any(w in lower for w in ("press space", "space dabao", "spacebar")):
            return self._press_key("space")

        if any(w in lower for w in ("press backspace", "backspace dabao", "delete text")):
            return self._press_key("backspace")

        if any(w in lower for w in ("press escape", "escape dabao")):
            return self._press_key("esc")

        if any(w in lower for w in ("press tab", "tab dabao")):
            return self._press_key("tab")

        # ── 9. TYPING / DICTATION (ENGLISH & HINDI) ──────────────────────────────
        m_type = re.search(r"^(?:type karo|likhiye|type|write|likho)\s+(?:text\s+|that\s+)?(.+)$", text, re.IGNORECASE)
        if m_type:
            content_to_type = m_type.group(1).strip()
            return self._type_text(content_to_type)

        # ── 10. APP OPEN / LAUNCH / CLOSE (ROBUST MATCHING) ─────────────────────
        app_keywords = {
            "notepad": "notepad",
            "chrome": "chrome",
            "calculator": "calculator",
            "calc": "calculator",
            "camera": "camera",
            "word": "word",
            "excel": "excel",
            "settings": "settings",
            "task manager": "task manager",
            "file explorer": "file explorer",
            "vscode": "vscode",
            "vs code": "vscode",
            "whatsapp": "whatsapp",
            "telegram": "telegram",
            "spotify": "spotify",
            "vlc": "vlc",
            "paint": "paint",
            "cmd": "cmd",
        }
        for kw, app_name in app_keywords.items():
            if kw in lower and not any(ign in lower for ign in ("password", "wake", "todo")):
                if any(k in lower for k in ("close", "band", "exit", "kill")):
                    return self._close_app(app_name)
                else:
                    return self._open_app(app_name)

        m_open = re.search(r"(?:open|start|launch|chalao|kholo)\s+([a-zA-Z0-9\s]+?)(?:\s+kholo|\s+start|\s+open|\s+app)?$", lower)
        if m_open:
            app_target = m_open.group(1).strip()
            if app_target:
                return self._open_app(app_target)

        # ── 12. MEDIA PLAY / PAUSE ───────────────────────────────────────────────
        if _LOCAL_MUSIC.fullmatch(lower) or any(w in lower for w in ("play music", "pause music", "gana roko", "gana chalao", "play video", "pause video", "play", "pause")):
            return self._media_play_pause()

        if any(w in lower for w in ("next song", "agla gana", "next track")):
            return self._media_next()

        if any(w in lower for w in ("previous song", "pichla gana", "previous track")):
            return self._media_prev()

        # ── 13. AUTONOMOUS PROJECT CREATION IN VS CODE ───────────────────────────
        if any(w in lower for w in ("project banana hai", "project banao", "create project", "make project", "vs code me banao", "build project", "make a project", "naya project")):
            desc = text
            for remove_phrase in ("project banana hai", "project banao", "create project", "make project", "vs code me banao", "build project", "make a project", "naya project", "sierra", "hey sierra"):
                desc = re.sub(re.escape(remove_phrase), "", desc, flags=re.IGNORECASE)
            desc = desc.strip(" :,-")
            if not desc:
                desc = "useful python utility project"
            return self._handle_dev_agent(desc)

        # ── 14. AUTONOMOUS CODE DEBUGGING & PROBLEM SOLVING ──────────────────────
        if any(w in lower for w in ("problem solve", "problem hai", "error solve", "code fix", "ise solve karo", "debug karo", "error aa raha hai", "fix error", "solve this", "fix this")):
            return self._handle_code_fix(text)

        # ── 15. INTERNET-GATED QUERIES ───────────────────────────────────────────
        online_indicators = (
            "google", "search", "who is", "what is", "weather", "news",
            "koun hai", "kya hai", "explain", "tell me about", "youtube par",
            "find online", "batao"
        )
        if any(ind in lower for ind in online_indicators):
            if not is_online():
                msg = "Is jaankari ke liye internet chahiye. Aap Wi-Fi connect kar lijiye."
                self.speak(msg)
                return msg
            else:
                return self._handle_online_query(text)

        reply = supportive_reply(lower)
        if reply:
            return reply

        # Generic fallback
        msg = f"Command received: {text}. Checking action."
        self.speak("Done Sir.")
        return msg

    # ── ACTION IMPLEMENTATIONS ──────────────────────────────────────────────────

    def _volume_up(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            for _ in range(5):
                pyautogui.press("volumeup")
            self.speak("Volume increased.")
            return "Volume increased."
        except Exception as e:
            return f"Volume error: {e}"

    def _volume_down(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            for _ in range(5):
                pyautogui.press("volumedown")
            self.speak("Volume decreased.")
            return "Volume decreased."
        except Exception as e:
            return f"Volume error: {e}"

    def _volume_mute(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.press("volumemute")
            self.speak("Muted.")
            return "Audio muted."
        except Exception as e:
            return f"Mute error: {e}"

    def _volume_unmute(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.press("volumemute")
            self.speak("Unmuted.")
            return "Audio unmuted."
        except Exception as e:
            return f"Unmute error: {e}"

    def _volume_set(self, val: int) -> str:
        try:
            from actions.computer_settings import volume_set
            val = max(0, min(100, val))
            volume_set(val)
            self.speak(f"Volume set to {val} percent.")
            return f"Volume set to {val}%"
        except Exception as e:
            return f"Volume set error: {e}"

    def _brightness_up(self) -> str:
        try:
            from actions.computer_settings import brightness_up
            brightness_up()
            self.speak("Brightness increased.")
            return "Brightness increased."
        except Exception as e:
            return f"Brightness error: {e}"

    def _brightness_down(self) -> str:
        try:
            from actions.computer_settings import brightness_down
            brightness_down()
            self.speak("Brightness decreased.")
            return "Brightness decreased."
        except Exception as e:
            return f"Brightness error: {e}"

    def _brightness_set(self, val: int) -> str:
        try:
            from actions.computer_settings import brightness_set
            val = max(0, min(100, val))
            brightness_set(val)
            self.speak(f"Brightness set to {val} percent.")
            return f"Brightness set to {val}%"
        except Exception as e:
            return f"Brightness set error: {e}"

    def _get_battery(self) -> str:
        try:
            import psutil
            batt = psutil.sensors_battery()
            if batt:
                percent = batt.percent
                charging = "plugged in and charging" if batt.power_plugged else "discharging on battery"
                msg = f"Battery is at {percent} percent, {charging}."
                self.speak(msg)
                return msg
            return "Battery information is unavailable."
        except Exception as e:
            return f"Battery error: {e}"

    def _get_storage(self) -> str:
        try:
            import shutil
            c_disk = shutil.disk_usage("C:\\")
            c_total = round(c_disk.total / (1024**3), 1)
            c_free = round(c_disk.free / (1024**3), 1)
            c_used = round(c_disk.used / (1024**3), 1)
            msg = f"C drive has {c_free} GB free out of {c_total} GB total space. {c_used} GB is currently used."
            self.speak(msg)
            return msg
        except Exception as e:
            return f"Storage error: {e}"

    def _get_time(self) -> str:
        now = datetime.datetime.now()
        t_str = now.strftime("%I:%M %p")
        msg = f"The time is {t_str}."
        self.speak(msg)
        return msg

    def _get_date(self) -> str:
        now = datetime.datetime.now()
        d_str = now.strftime("%A, %B %d, %Y")
        msg = f"Today is {d_str}."
        self.speak(msg)
        return msg

    def _get_system_status(self) -> str:
        try:
            import psutil, platform, shutil
            cpu_pct = psutil.cpu_percent(interval=0.4)
            cpu_count = psutil.cpu_count(logical=True)
            mem = psutil.virtual_memory()
            total_ram = round(mem.total / (1024**3), 1)
            used_ram = round(mem.used / (1024**3), 1)
            free_ram = round(mem.available / (1024**3), 1)

            # C: drive storage
            c_disk = shutil.disk_usage("C:\\")
            c_total = round(c_disk.total / (1024**3), 1)
            c_free = round(c_disk.free / (1024**3), 1)

            # Battery status
            batt = psutil.sensors_battery()
            batt_str = f"Battery is at {batt.percent} percent" if batt else "Running on AC power"
            if batt and batt.power_plugged:
                batt_str += " and charging"
            elif batt:
                batt_str += " on battery"

            os_str = f"{platform.system()} {platform.release()}"
            msg = (
                f"Sir, here is your complete system status: Running {os_str}. "
                f"CPU utilization is {cpu_pct} percent across {cpu_count} processor threads. "
                f"RAM usage is {used_ram} GB out of {total_ram} GB, with {free_ram} GB free. "
                f"C drive has {c_free} GB free out of {c_total} GB. "
                f"{batt_str}."
            )
            self.speak(msg)
            return msg
        except Exception as e:
            return f"System status error: {e}"

    def _lock_screen(self) -> str:
        try:
            self.speak("Locking screen.")
            time.sleep(0.5)
            import ctypes
            ctypes.windll.user32.LockWorkStation()
            return "Screen locked."
        except Exception as e:
            return f"Lock error: {e}"

    def _shutdown(self) -> str:
        if sys.platform == "darwin":
            return 'Mac power-off is disabled. Say "Goodbye" to close only Sierra.'
        try:
            self.speak("Shutting down the computer.")
            time.sleep(1.0)
            os.system("shutdown /s /t 5")
            return "Shutdown initiated."
        except Exception as e:
            return f"Shutdown error: {e}"

    def _restart(self) -> str:
        try:
            self.speak("Restarting the computer.")
            time.sleep(1.0)
            os.system("shutdown /r /t 5")
            return "Restart initiated."
        except Exception as e:
            return f"Restart error: {e}"

    def _sleep(self) -> str:
        try:
            self.speak("Putting computer to sleep.")
            time.sleep(0.5)
            os.system("rundll32.exe powrprof.dll,SetSuspendState 0,1,0")
            return "Sleep initiated."
        except Exception as e:
            return f"Sleep error: {e}"

    def _screenshot(self) -> str:
        try:
            from actions.computer_control import computer_control
            res = computer_control({"action": "screenshot"})
            self.speak("Screenshot taken and saved to your Desktop.")
            return str(res)
        except Exception as e:
            return f"Screenshot error: {e}"

    def _show_desktop(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.hotkey("win", "d")
            self.speak("Showing desktop.")
            return "Showing desktop."
        except Exception as e:
            return f"Desktop error: {e}"

    def _restore_windows(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.hotkey("win", "d")
            self.speak("Restoring windows.")
            return "Restoring windows."
        except Exception as e:
            return f"Restore error: {e}"

    def _switch_window(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.hotkey("alt", "tab")
            return "Switched window."
        except Exception as e:
            return f"Switch window error: {e}"

    def _close_active_window(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.hotkey("alt", "f4")
            self.speak("Window closed.")
            return "Window closed."
        except Exception as e:
            return f"Close window error: {e}"

    def _new_tab(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.hotkey("ctrl", "t")
            return "New tab opened."
        except Exception as e:
            return f"New tab error: {e}"

    def _close_tab(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.hotkey("ctrl", "w")
            return "Tab closed."
        except Exception as e:
            return f"Close tab error: {e}"

    def _next_tab(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.hotkey("ctrl", "tab")
            return "Next tab."
        except Exception as e:
            return f"Next tab error: {e}"

    def _scroll_down(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.scroll(-500)
            return "Scrolled down."
        except Exception as e:
            return f"Scroll error: {e}"

    def _scroll_up(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.scroll(500)
            return "Scrolled up."
        except Exception as e:
            return f"Scroll error: {e}"

    def _copy(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.hotkey("ctrl", "c")
            self.speak("Copied.")
            return "Copied."
        except Exception as e:
            return f"Copy error: {e}"

    def _paste(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.hotkey("ctrl", "v")
            self.speak("Pasted.")
            return "Pasted."
        except Exception as e:
            return f"Paste error: {e}"

    def _select_all(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.hotkey("ctrl", "a")
            return "Selected all."
        except Exception as e:
            return f"Select all error: {e}"

    def _save(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.hotkey("ctrl", "s")
            self.speak("Saved.")
            return "Saved."
        except Exception as e:
            return f"Save error: {e}"

    def _undo(self) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.hotkey("ctrl", "z")
            return "Undo executed."
        except Exception as e:
            return f"Undo error: {e}"

    def _press_key(self, key_name: str) -> str:
        try:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.press(key_name)
            return f"Pressed {key_name}."
        except Exception as e:
            return f"Press key error: {e}"

    def _type_text(self, text_to_type: str) -> str:
        try:
            from actions.computer_control import computer_control
            res = computer_control({"action": "type", "text": text_to_type})
            self.speak("Typed.")
            return str(res)
        except Exception as e:
            return f"Type error: {e}"

    def _open_app(self, app_name: str) -> str:
        try:
            from actions.open_app import open_app
            res = open_app({"app_name": app_name})
            self.speak(f"Opening {app_name}.")
            return str(res)
        except Exception as e:
            return f"Open app error: {e}"

    def _close_app(self, app_name: str) -> str:
        try:
            import psutil
            cleaned = app_name.lower().strip()
            # Map alias to process names
            proc_map = {
                "chrome": ["chrome.exe"],
                "notepad": ["notepad.exe"],
                "word": ["winword.exe"],
                "excel": ["excel.exe"],
                "powerpoint": ["powerpnt.exe"],
                "calculator": ["calculator.exe", "calculatorapp.exe"],
                "settings": ["systemsettings.exe"],
                "camera": ["windowscamera.exe"],
                "whatsapp": ["whatsapp.exe"],
                "telegram": ["telegram.exe"],
                "spotify": ["spotify.exe"],
                "vlc": ["vlc.exe"],
                "vscode": ["code.exe"],
                "cmd": ["cmd.exe"],
            }
            targets = proc_map.get(cleaned, [f"{cleaned}.exe"])
            killed = 0
            for proc in psutil.process_iter(['name']):
                if proc.info['name'] and proc.info['name'].lower() in targets:
                    try:
                        proc.terminate()
                        killed += 1
                    except Exception:
                        pass
            if killed > 0:
                self.speak(f"Closed {app_name}.")
                return f"Closed {app_name}."
            else:
                # Fallback to alt+f4
                import pyautogui
                pyautogui.hotkey("alt", "f4")
                self.speak(f"Closed {app_name}.")
                return f"Closed {app_name} via Alt+F4."
        except Exception as e:
            return f"Close app error: {e}"

    def _media_play_pause(self) -> str:
        try:
            import pyautogui
            pyautogui.press("playpause")
            return "Play/Pause toggled."
        except Exception as e:
            return f"Media error: {e}"

    def _media_next(self) -> str:
        try:
            import pyautogui
            pyautogui.press("nexttrack")
            return "Next track."
        except Exception as e:
            return f"Next track error: {e}"

    def _media_prev(self) -> str:
        try:
            import pyautogui
            pyautogui.press("prevtrack")
            return "Previous track."
        except Exception as e:
            return f"Prev track error: {e}"

    def _handle_online_query(self, query: str) -> str:
        """Execute web search or online knowledge search when internet is available."""
        try:
            from actions.web_search import web_search
            self.speak("Searching the web.")
            res = web_search({"mode": "search", "query": query})
            # Provide concise summary
            lines = [line.strip() for line in str(res).splitlines() if line.strip() and not line.startswith("http")]
            summary = " ".join(lines[:3]) if lines else "Search completed."
            if len(summary) > 300:
                summary = summary[:297] + "..."
            self.speak(summary)
            return summary
        except Exception as e:
            err_msg = f"Search failed: {e}"
            self.speak("Sorry, I could not complete the search.")
            return err_msg

    def _handle_dev_agent(self, description: str) -> str:
        """Autonomously plan, code, install libraries, open VSCode, and test a project."""
        if not is_online():
            msg = "Sir, project plan karne aur AI se code likhwane ke liye internet ki jarurat hai. Kripya WiFi connect karein."
            self.speak(msg)
            return msg

        self.speak("Zaroor, main aapke project ki planning karke VS Code mein files bana rahi hoon aur libraries install kar rahi hoon.")
        try:
            from actions.dev_agent import dev_agent
            res = dev_agent(
                parameters={"description": description, "language": "python"},
                player=self.ui,
                speak=self.speak,
            )
            return str(res)
        except Exception as e:
            err = f"Project build error: {e}"
            self.speak("Sir, project banane me error aaya.")
            return err

    def _handle_code_fix(self, description: str) -> str:
        """Analyze screen/VS Code error and automatically fix the code."""
        if not is_online():
            msg = "Sir, code error diagnose karne ke liye internet ki jarurat hai. Kripya WiFi connect karein."
            self.speak(msg)
            return msg

        self.speak("Main aapki screen par code ka error dekh rahi hoon aur use theek karne par kaam kar rahi hoon.")
        try:
            from actions.code_helper import code_helper
            res = code_helper(
                parameters={"action": "screen_debug", "description": description},
                player=self.ui,
                speak=self.speak,
            )
            return str(res)
        except Exception as e:
            err = f"Code fix error: {e}"
            self.speak("Sir, code fix karne me error aaya.")
            return err
