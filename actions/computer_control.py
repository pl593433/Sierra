#computer_control.py
import io
import json
import platform
import re
import string
import subprocess
import sys

if platform.system() == "Windows":
    _WIN_HIDE: dict = {"creationflags": subprocess.CREATE_NO_WINDOW}
else:
    _WIN_HIDE: dict = {}
import time
import random
from pathlib import Path
from threading import RLock

_INPUT_LOCK = RLock()

from config import get_os as _get_os
from core.financial_targets import mac_input_target
from core.local_data import MEMORY_FILE as _MEMORY_PATH

try:
    import pyautogui
    pyautogui.FAILSAFE = False
    pyautogui.PAUSE    = 0.05
    _PYAUTOGUI = True
except ImportError:
    _PYAUTOGUI = False

try:
    import pyperclip
    _PYPERCLIP = True
except ImportError:
    _PYPERCLIP = False

def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


_BASE         = _base_dir()
_CONFIG_PATH  = _BASE / "config" / "api_keys.json"

def _load_config() -> dict:
    try:
        return json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}

def _get_api_key() -> str:
    return _load_config().get("gemini_api_key", "")

_SAFE_SCREENSHOT_ROOTS = (
    Path.home(),
)

def _safe_screenshot_path(requested: str | None) -> Path:
    fallback = Path.home() / "Desktop" / "sierra_screenshot.png"
    if not requested:
        return fallback
    try:
        p = Path(requested).expanduser().resolve()
        for root in _SAFE_SCREENSHOT_ROOTS:
            if p.is_relative_to(root.resolve()):
                p.parent.mkdir(parents=True, exist_ok=True)
                return p
    except Exception:
        pass
    return fallback

def _require_pyautogui():
    if not _PYAUTOGUI:
        raise RuntimeError("PyAutoGUI not installed. Run: pip install pyautogui")

_FIRST_NAMES = [
    "Alex", "Jordan", "Taylor", "Morgan", "Casey", "Riley", "Drew", "Quinn",
    "Avery", "Blake", "Cameron", "Dakota", "Emerson", "Finley", "Harper",
]
_LAST_NAMES = [
    "Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller",
    "Davis", "Wilson", "Moore", "Taylor", "Anderson", "Thomas", "Jackson",
]
_DOMAINS = ["gmail.com", "yahoo.com", "outlook.com", "proton.me", "mail.com"]


def _random_data(data_type: str) -> str:
    dt = data_type.lower().strip()

    if dt == "first_name":
        return random.choice(_FIRST_NAMES)

    if dt == "last_name":
        return random.choice(_LAST_NAMES)

    if dt == "name":
        return f"{random.choice(_FIRST_NAMES)} {random.choice(_LAST_NAMES)}"

    if dt == "email":
        first = random.choice(_FIRST_NAMES).lower()
        last  = random.choice(_LAST_NAMES).lower()
        num   = random.randint(10, 999)
        return f"{first}.{last}{num}@{random.choice(_DOMAINS)}"

    if dt == "username":
        return f"{random.choice(_FIRST_NAMES).lower()}{random.randint(100, 9999)}"

    if dt == "password":
        chars = string.ascii_letters + string.digits + "!@#$%"
        raw   = (
            random.choice(string.ascii_uppercase)
            + random.choice(string.digits)
            + random.choice("!@#$%")
            + "".join(random.choices(chars, k=9))
        )
        return "".join(random.sample(raw, len(raw)))

    if dt == "phone":
        return f"+1{random.randint(200,999)}{random.randint(1_000_000, 9_999_999)}"

    if dt == "birthday":
        y = random.randint(1980, 2000)
        m = random.randint(1, 12)
        d = random.randint(1, 28)
        return f"{m:02d}/{d:02d}/{y}"

    if dt == "address":
        num    = random.randint(100, 9999)
        street = random.choice(["Main St", "Oak Ave", "Park Blvd", "Elm St", "Cedar Ln"])
        return f"{num} {street}"

    if dt == "zip_code":
        return str(random.randint(10000, 99999))

    if dt == "city":
        return random.choice(["New York", "Los Angeles", "Chicago", "Houston", "Phoenix"])

    return f"random_{data_type}_{random.randint(1000, 9999)}"

def _user_profile() -> dict:
    """Read identity fields from long-term memory."""
    try:
        if _MEMORY_PATH.exists():
            data     = json.loads(_MEMORY_PATH.read_text(encoding="utf-8"))
            identity = data.get("identity", {})
            return {k: v.get("value", "") for k, v in identity.items()}
    except Exception:
        pass
    return {}

def _contains_unicode(text: str) -> bool:
    return any(ord(c) > 127 for c in text)


_MAC_MODIFIERS = {
    "command": 55,
    "cmd": 55,
    "super": 55,
    "win": 55,
    "meta": 55,
    "ctrl": 59,
    "control": 59,
    "option": 58,
    "opt": 58,
    "alt": 58,
    "shift": 56,
}

_MAC_KEY_ALIASES = {
    "enter": "return",
    "esc": "escape",
    "del": "delete",
    "bksp": "backspace",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "spacebar": "space",
    " ": "space",
}

_MAC_FALLBACK_CODES = {
    "return": 36,
    "tab": 48,
    "space": 49,
    "backspace": 51,
    "escape": 53,
    "delete": 117,
    "left": 123,
    "right": 124,
    "down": 125,
    "up": 126,
    "home": 115,
    "end": 119,
    "pageup": 116,
    "pagedown": 121,
    "0": 29, "1": 18, "2": 19, "3": 20, "4": 21,
    "5": 23, "6": 22, "7": 26, "8": 28, "9": 25,
    "a": 0, "c": 8, "g": 5, "l": 37, "s": 1, "v": 9, "x": 7, "z": 6,
    ";": 41, ":": 41,
}


def _mac_keycode(key: str) -> int:
    k = _MAC_KEY_ALIASES.get(key.lower(), key.lower())
    try:
        from pyautogui import _pyautogui_osx as osx
        code = osx.keyboardMapping.get(k)
        if code is not None:
            return int(code)
    except Exception:
        pass
    if k in _MAC_FALLBACK_CODES:
        return _MAC_FALLBACK_CODES[k]
    raise ValueError(f"Unsupported macOS key: {key!r}")


def _mac_hotkey(*keys) -> None:
    """Post macOS keyboard events with explicit Quartz modifier flags."""
    import Quartz

    flag_map = {
        55: Quartz.kCGEventFlagMaskCommand,
        59: Quartz.kCGEventFlagMaskControl,
        58: Quartz.kCGEventFlagMaskAlternate,
        56: Quartz.kCGEventFlagMaskShift,
    }
    mod_events = []
    tap_keys = []
    flags = 0
    for raw in keys:
        raw_str = str(raw)
        k = raw_str.strip().lower()
        if not k and raw_str == " ":
            k = " "
        if not k:
            continue
        if k in _MAC_MODIFIERS:
            code = _MAC_MODIFIERS[k]
            flag = flag_map[code]
            if not (flags & flag):
                flags |= flag
                mod_events.append((code, flags))
        else:
            tap_keys.append((raw_str, _mac_keycode(k)))

    if not flags and len(tap_keys) == 1:
        raw_single, _ = tap_keys[0]
        if len(raw_single) == 1 and pyautogui.isShiftCharacter(raw_single):
            flags |= Quartz.kCGEventFlagMaskShift
            mod_events.append((56, flags))

    for code, cur_flags in mod_events:
        ev = Quartz.CGEventCreateKeyboardEvent(None, code, True)
        Quartz.CGEventSetFlags(ev, cur_flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.015)

    for _, code in tap_keys:
        for down in (True, False):
            ev = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(ev, flags)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.015)

    for code, _ in reversed(mod_events):
        ev = Quartz.CGEventCreateKeyboardEvent(None, code, False)
        Quartz.CGEventSetFlags(ev, 0)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.01)


def _mac_type_ascii(text: str) -> None:
    """Type simple ASCII (e.g., line:col in Go to Line) without touching the clipboard."""
    for ch in text:
        if ch == ":":
            _mac_hotkey("shift", ";")
        else:
            _mac_hotkey(ch)
        time.sleep(0.02)


def _mac_typing_target():
    from Quartz import (
        CGEventSourceFlagsState, kCGEventSourceStateCombinedSessionState,
        kCGEventFlagMaskCommand, kCGEventFlagMaskControl, kCGEventFlagMaskAlternate,
        kCGEventFlagMaskShift,
    )

    modifiers = (kCGEventFlagMaskCommand | kCGEventFlagMaskControl
                 | kCGEventFlagMaskAlternate | kCGEventFlagMaskShift)
    if CGEventSourceFlagsState(kCGEventSourceStateCombinedSessionState) & modifiers:
        raise RuntimeError("Release the keyboard modifier keys before typing.")
    return mac_input_target()


def _paste_clipboard_text(text: str) -> None:
    target = _mac_typing_target() if _get_os() == "mac" else None
    if not text:
        return
    if _PYPERCLIP:
        pyperclip.copy(text)
    elif _get_os() == "mac":
        try:
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
        except Exception as exc:
            raise RuntimeError("Could not prepare the clipboard for typing.") from exc
    else:
        # Fallback to tkinter clipboard if pyperclip missing
        try:
            import tkinter as tk
            r = tk.Tk()
            r.withdraw()
            r.clipboard_clear()
            r.clipboard_append(text)
            r.update()
            r.destroy()
        except Exception as exc:
            raise RuntimeError("Could not prepare the clipboard for typing.") from exc
    time.sleep(0.12)
    if target is not None and _mac_typing_target() != target:
        raise RuntimeError("The foreground app changed before typing.")
    if _get_os() == "mac":
        _mac_hotkey("command", "v")
    else:
        pyautogui.hotkey("ctrl", "v")
    time.sleep(0.10)


def _type(text: str, interval: float = 0.03) -> str:
    _require_pyautogui()
    time.sleep(0.3)
    if _get_os() == "mac" or _contains_unicode(text):
        with _INPUT_LOCK:
            _paste_clipboard_text(text)
        return f"Typed: {text[:60]}{'…' if len(text) > 60 else ''}"
    pyautogui.typewrite(text, interval=interval)
    return f"Typed: {text[:60]}{'…' if len(text) > 60 else ''}"


def _smart_type(text: str, clear_first: bool = True) -> str:
    _require_pyautogui()
    if _get_os() == "mac":
        with _INPUT_LOCK:
            target = _mac_typing_target()
            if clear_first:
                _clear_field()
            if _mac_typing_target() != target:
                raise RuntimeError("The foreground app changed before typing.")
            _paste_clipboard_text(text)
        return f"Typed: {text[:60]}{'…' if len(text) > 60 else ''}"
    if clear_first:
        _clear_field()
        time.sleep(0.1)

    if _contains_unicode(text) or len(text) > 20:
        _paste_clipboard_text(text)
        return f"Smart-typed (clipboard/Unicode): {text[:60]}{'…' if len(text) > 60 else ''}"

    pyautogui.typewrite(text, interval=0.04)
    return f"Smart-typed: {text[:60]}{'…' if len(text) > 60 else ''}"


def _click(x=None, y=None, button: str = "left", clicks: int = 1, *, expected_target=None) -> str:
    _require_pyautogui()
    if (x is None) != (y is None):
        raise ValueError("Provide both click coordinates.")
    if _get_os() == "mac":
        point = (x, y) if x is not None else tuple(pyautogui.position())
        target = mac_input_target(point)
        if expected_target is not None and target != expected_target:
            raise RuntimeError("The click destination changed. Inspect it again.")
    if x is not None and y is not None:
        _validate_pointer(x, y)
        pyautogui.click(x, y, button=button, clicks=clicks, interval=0.10)
        return f"{'Double-c' if clicks == 2 else 'C'}licked ({x}, {y}) [{button}]"
    pyautogui.click(button=button, clicks=clicks)
    return f"Clicked at current position [{button}]"


def _hotkey(*keys) -> str:
    _require_pyautogui()
    with _INPUT_LOCK:
        if _get_os() == "mac":
            mac_input_target()
            _mac_hotkey(*keys)
        else:
            pyautogui.hotkey(*keys)
    return f"Hotkey: {'+'.join(keys)}"


def _press(key: str) -> str:
    _require_pyautogui()
    with _INPUT_LOCK:
        if _get_os() == "mac":
            mac_input_target()
            _mac_hotkey(key)
        else:
            pyautogui.press(key)
    return f"Pressed: {key}"


def _scroll(direction: str = "down", amount: int = 3) -> str:
    _require_pyautogui()
    if _get_os() == "mac":
        mac_input_target(tuple(pyautogui.position()))
    vertical   = direction in ("up", "down")
    clicks     = amount if direction in ("up", "right") else -amount
    pyautogui.scroll(clicks) if vertical else pyautogui.hscroll(clicks)
    return f"Scrolled {direction} ×{amount}"


def _move(x: int, y: int, duration: float = 0.3) -> str:
    _require_pyautogui()
    _validate_pointer(x, y)
    pyautogui.moveTo(x, y, duration=duration)
    return f"Mouse → ({x}, {y})"


def _drag(x1: int, y1: int, x2: int, y2: int, duration: float = 0.5) -> str:
    _require_pyautogui()
    _validate_pointer(x1, y1)
    _validate_pointer(x2, y2)
    target = mac_input_target((x1, y1)) if _get_os() == "mac" else None
    pyautogui.moveTo(x1, y1, duration=0.2)
    if target is not None and (mac_input_target((x1, y1)) != target or mac_input_target((x2, y2)) != target):
        raise RuntimeError("The drag endpoints do not share the same verified window.")
    pyautogui.dragTo(x2, y2, duration=duration, button="left")
    return f"Dragged ({x1},{y1}) → ({x2},{y2})"


def _clipboard_get() -> str:
    if _PYPERCLIP:
        return pyperclip.paste()
    _hotkey("ctrl", "c")
    time.sleep(0.2)
    return "(copied — pyperclip unavailable for read)"


def _clipboard_paste(text: str) -> str:
    if _get_os() == "mac":
        _require_pyautogui()
        with _INPUT_LOCK:
            _paste_clipboard_text(text)
        return f"Pasted: {text[:60]}{'…' if len(text) > 60 else ''}"
    if _PYPERCLIP:
        pyperclip.copy(text)
        time.sleep(0.1)
        _require_pyautogui()
        paste_key = "command" if _get_os() == "mac" else "ctrl"
        pyautogui.hotkey(paste_key, "v")
        return f"Pasted: {text[:60]}{'…' if len(text) > 60 else ''}"
    return "pyperclip not available"


def _validate_pointer(x, y):
    if not isinstance(x, int) or not isinstance(y, int):
        raise ValueError("Mouse coordinates must be integers.")
    if _get_os() == "mac":
        from Quartz import CGDisplayBounds, CGGetActiveDisplayList
        status, displays, _ = CGGetActiveDisplayList(32, None, None)
        if status == 0:
            for display in displays:
                bounds = CGDisplayBounds(display)
                if (bounds.origin.x <= x < bounds.origin.x + bounds.size.width
                        and bounds.origin.y <= y < bounds.origin.y + bounds.size.height):
                    return
            raise ValueError("Mouse target is outside the active displays.")
    width, height = pyautogui.size()
    if not (0 <= x < width and 0 <= y < height):
        raise ValueError("Mouse target is outside the active display.")


def _capture_pointer_screen():
    """Return a screenshot and its bounds in the mouse's desktop coordinate space."""
    _require_pyautogui()
    if _get_os() == "mac":
        from PIL import ImageGrab
        from Quartz import CGDisplayBounds, CGMainDisplayID

        bounds = CGDisplayBounds(CGMainDisplayID())
        left, top = int(bounds.origin.x), int(bounds.origin.y)
        width, height = int(bounds.size.width), int(bounds.size.height)
        if width <= 0 or height <= 0:
            raise RuntimeError("No active Mac display was detected.")
        from actions.screen_processor import desktop_grab
        image = desktop_grab(lambda: ImageGrab.grab(bbox=(left, top, left + width, top + height)),
                             (left, top, width, height))
        return image, (left, top, width, height)

    width, height = pyautogui.size()
    from actions.screen_processor import desktop_grab
    return desktop_grab(pyautogui.screenshot), (0, 0, width, height)


def _image_to_pointer(x: int, y: int, image_size, bounds) -> tuple[int, int] | None:
    image_w, image_h = image_size
    left, top, width, height = bounds
    if not (0 <= x < image_w and 0 <= y < image_h and width > 0 and height > 0):
        return None
    return left + x * width // image_w, top + y * height // image_h


def _screenshot(save_path: str | None = None) -> str:
    path = _safe_screenshot_path(save_path)
    img, (left, top, width, height) = _capture_pointer_screen()
    if img.size != (width, height):
        img = img.resize((width, height))
    img.save(str(path))
    return f"Screenshot saved: {path} (desktop origin {left},{top}; size {width}×{height})"


def _clear_field() -> str:
    _require_pyautogui()
    if _get_os() == "mac":
        with _INPUT_LOCK:
            target = _mac_typing_target()
            _mac_hotkey("command", "a")
            time.sleep(0.1)
            if _mac_typing_target() != target:
                raise RuntimeError("The active window changed before clearing the field.")
            _mac_hotkey("backspace")
        return "Field cleared"
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.1)
    pyautogui.press("delete")
    return "Field cleared"


def _go_to_line(line: int, column: int | None = None) -> str:
    _require_pyautogui()
    line_num = int(line)
    if line_num < 1:
        raise ValueError("Line number must be 1 or greater.")
    col_num = int(column) if column is not None else None
    if col_num is not None and col_num < 1:
        raise ValueError("Column number must be 1 or greater.")

    with _INPUT_LOCK:
        if _get_os() == "mac":
            target = _mac_typing_target()
            bundle = target.bundle.casefold()
            if bundle == "com.microsoft.vscode":
                _mac_hotkey("ctrl", "g")
                time.sleep(0.20)
                if _mac_typing_target() != target:
                    raise RuntimeError("The foreground app changed before navigating to the line.")
                spec = f"{line_num}:{col_num}" if col_num is not None else str(line_num)
                _mac_type_ascii(spec)
                time.sleep(0.08)
                _mac_hotkey("return")
                time.sleep(0.15)
                return f"Moved cursor to line {spec}"
            if bundle == "com.apple.dt.xcode":
                _mac_hotkey("command", "l")
                time.sleep(0.20)
                if _mac_typing_target() != target:
                    raise RuntimeError("The foreground app changed before navigating to the line.")
                _mac_type_ascii(str(line_num))
                time.sleep(0.08)
                _mac_hotkey("return")
                time.sleep(0.15)
                return f"Moved cursor to line {line_num}"
            raise RuntimeError(
                "go_to_line shortcut is only available in VS Code and Xcode; "
                "use screen_click on the target line first."
            )

        pyautogui.hotkey("ctrl", "g")
        time.sleep(0.20)
        spec = f"{line_num}:{col_num}" if col_num is not None else str(line_num)
        pyautogui.typewrite(spec, interval=0.02)
        time.sleep(0.08)
        pyautogui.press("enter")
        time.sleep(0.15)
        return f"Moved cursor to line {spec}"


def _replace_line(text: str, line: int | None = None) -> str:
    _require_pyautogui()
    if not text:
        return "Provide replacement text for replace_line."
    with _INPUT_LOCK:
        if _get_os() == "mac":
            target = _mac_typing_target()
            if line is not None:
                _go_to_line(int(line))
                if _mac_typing_target() != target:
                    raise RuntimeError("The foreground app changed before replacing the line.")
            _mac_hotkey("command", "right")
            time.sleep(0.05)
            _mac_hotkey("command", "left")
            if text[:1] in (" ", "\t"):
                time.sleep(0.05)
                _mac_hotkey("command", "left")
            time.sleep(0.05)
            _mac_hotkey("command", "shift", "right")
            time.sleep(0.08)
            if _mac_typing_target() != target:
                raise RuntimeError("The foreground app changed before replacing the line.")
            _paste_clipboard_text(text)
        else:
            if line is not None:
                _go_to_line(int(line))
            pyautogui.press("end")
            time.sleep(0.05)
            pyautogui.press("home")
            if text[:1] in (" ", "\t"):
                time.sleep(0.05)
                pyautogui.press("home")
            time.sleep(0.05)
            pyautogui.hotkey("shift", "end")
            time.sleep(0.08)
            _paste_clipboard_text(text)
    label = f" line {line}" if line is not None else ""
    return f"Replaced{label} with: {text[:60]}{'…' if len(text) > 60 else ''}"

def _focus_window(title: str) -> str:
    os_name = _get_os()

    if os_name == "windows":
        try:
            script = f'(New-Object -ComObject WScript.Shell).AppActivate("{title}")'
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, timeout=5, **_WIN_HIDE,
            )
            time.sleep(0.3)
            return f"Focused window: {title}"
        except Exception as e:
            return f"focus_window (Windows) failed: {e}"

    if os_name == "mac":
        script = (
            f'tell application "System Events" to '
            f'set frontmost of (first process whose name contains "{title}") to true'
        )
        try:
            subprocess.run(
                ["osascript", "-e", script],
                capture_output=True, timeout=5,
            )
            time.sleep(0.3)
            return f"Focused window: {title}"
        except Exception as e:
            return f"focus_window (macOS) failed: {e}"

    if os_name == "linux":
        try:
            result = subprocess.run(
                ["wmctrl", "-a", title],
                capture_output=True, timeout=5,
            )
            if result.returncode == 0:
                time.sleep(0.3)
                return f"Focused window: {title}"
        except FileNotFoundError:
            pass
        try:
            result = subprocess.run(
                ["xdotool", "search", "--name", title, "windowactivate"],
                capture_output=True, timeout=5,
            )
            time.sleep(0.3)
            return f"Focused window: {title}"
        except FileNotFoundError:
            return "focus_window (Linux) requires wmctrl or xdotool"
        except Exception as e:
            return f"focus_window (Linux) failed: {e}"

    return f"focus_window: unknown OS '{os_name}'"

def _screen_find(description: str, *, verify_still_visible: bool = False,
                 anchor: str = "center") -> tuple[int, int] | None:
    api_key = _get_api_key()
    if not api_key:
        print("[ComputerControl] ⚠️ No API key for screen_find")
        return None

    try:
        from google.genai import types as gtypes

        img, bounds = _capture_pointer_screen()
        # Send at most logical desktop resolution; the result uses a
        # normalized box to avoid confusing Retina pixels with mouse points.
        reference = img.copy()
        reference.thumbnail((bounds[2], bounds[3]))
        buf = io.BytesIO()
        reference.save(buf, format="PNG")
        image_bytes = buf.getvalue()

        prompt = (
            f"Locate the unique visible target described by {json.dumps(description)}. "
            "If it refers to a code line, text position, or typing spot "
            "(e.g. 'line 5', 'end of line 8', 'after printf(', 'empty line 12'), "
            "target the editable code/text area (NOT the line-number gutter unless the gutter number itself is requested), "
            "and make the bounding box tightly cover that text span or insertion spot. "
            "Return ONLY its bounding box as y_min,x_min,y_max,x_max on a 0-1000 scale "
            "relative to the screenshot (0 top/left, 1000 bottom/right). "
            "If it is ambiguous or absent, return NOT_FOUND."
        )

        from core import gemini
        response = gemini.call(
            [gtypes.Part.from_bytes(data=image_bytes, mime_type="image/png"), prompt],
            tier=gemini.SMART, timeout_ms=20_000,
        )
        if response is None:
            return None

        text = (response.text or "").strip()
        if "NOT_FOUND" in text.upper():
            return None

        cleaned = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text).strip().strip("[]()")
        match = re.fullmatch(
            r"\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*",
            cleaned,
        )
        if match:
            y0, x0, y1, x1 = (int(round(float(v))) for v in match.groups())
            if not (0 <= x0 <= x1 <= 1000 and 0 <= y0 <= y1 <= 1000):
                return None
            anchor_norm = (anchor or "center").lower().strip()
            if anchor_norm in ("start", "left"):
                x = max(0, min(img.width - 1, x0 * img.width // 1000))
            elif anchor_norm in ("end", "right"):
                x = max(0, min(img.width - 1, x1 * img.width // 1000 + 2))
            else:
                x = (x0 + x1) * img.width // 2000
            y = (y0 + y1) * img.height // 2000
            if verify_still_visible:
                from PIL import ImageChops, ImageStat

                current, current_bounds = _capture_pointer_screen()
                if current_bounds != bounds or current.size != img.size:
                    return None
                radius = max(16, img.width // 60)
                area = (max(0, x - radius), max(0, y - radius),
                        min(img.width, x + radius), min(img.height, y + radius))
                diff = ImageChops.difference(img.crop(area).convert("RGB"),
                                             current.crop(area).convert("RGB"))
                if sum(ImageStat.Stat(diff).mean) / 3 > 12:
                    return None
            return _image_to_pointer(x, y, img.size, bounds)

    except Exception as e:
        print(f"[ComputerControl] ⚠️ screen_find failed: {e}")

    return None

def computer_control(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    """
    Dispatch table for all computer control actions.

    parameters keys (all optional unless noted):
      action        : (required) one of the actions listed below
      text          : text to type or paste
      x, y          : screen coordinates
      button        : 'left' | 'right' (default: left)
      keys          : hotkey string, e.g. 'ctrl+c'
      key           : single key name, e.g. 'enter'
      direction     : 'up' | 'down' | 'left' | 'right'
      amount        : scroll amount (default: 3)
      seconds       : wait duration
      title         : window title fragment for focus_window
      description   : natural-language element description for screen_find/click
      type          : data type for random_data
      field         : memory field name for user_data
      clear_first   : bool, replace the focused field (default: false)
      path          : save path for screenshot (must be inside home dir)

    Actions:
      type          — type text at cursor
      smart_type    — clear field + type (clipboard-backed)
      click         — left click
      double_click  — double left click
      right_click   — right click
      move          — move mouse
      drag          — click-drag between two points
      hotkey        — key combination
      press         — single key
      scroll        — scroll the wheel
      copy          — read clipboard
      paste         — write + paste clipboard
      screenshot    — capture screen (safe path only)
      wait          — sleep N seconds
      clear_field   — select-all + delete
      focus_window  — bring window to foreground
      screen_find   — AI element finder (returns x,y)
      screen_click  — AI element finder + click
      random_data   — generate fake form data
      user_data     — pull real data from memory
    """
    params = parameters or {}
    action = params.get("action", "").lower().strip()

    if not action:
        return "No action specified for computer_control."

    if player:
        player.write_log(f"[Computer] {action}")

    print(f"[ComputerControl] ▶ {action}")

    try:

        if action == "type":
            line = params.get("line")
            if line is not None:
                _go_to_line(int(line), params.get("column"))
                anchor = str(params.get("anchor", "")).lower().strip()
                if anchor in ("end", "right"):
                    if _get_os() == "mac":
                        with _INPUT_LOCK:
                            _mac_hotkey("command", "right")
                    else:
                        pyautogui.press("end")
                    time.sleep(0.05)
            return _type(params.get("text", ""))

        if action == "go_to_line":
            return _go_to_line(int(params.get("line", 0)), params.get("column"))

        if action == "replace_line":
            line = params.get("line")
            return _replace_line(
                params.get("text", ""),
                line=int(line) if line is not None else None,
            )

        if action == "smart_type":
            return _smart_type(
                params.get("text", ""),
                clear_first=params.get("clear_first", False),
            )

        if action in ("click", "left_click"):
            return _click(params.get("x"), params.get("y"), "left", 1)

        if action == "double_click":
            return _click(params.get("x"), params.get("y"), "left", 2)

        if action == "right_click":
            return _click(params.get("x"), params.get("y"), "right", 1)

        if action == "move":
            return _move(int(params.get("x", 0)), int(params.get("y", 0)))

        if action == "drag":
            return _drag(
                int(params.get("x1", 0)), int(params.get("y1", 0)),
                int(params.get("x2", 0)), int(params.get("y2", 0)),
            )

        if action == "hotkey":
            raw  = params.get("keys", "")
            keys = [k.strip() for k in raw.split("+")] if isinstance(raw, str) else raw
            return _hotkey(*keys)

        if action == "press":
            return _press(params.get("key", "enter"))

        if action == "scroll":
            return _scroll(
                direction=params.get("direction", "down"),
                amount=int(params.get("amount", 3)),
            )

        if action == "copy":
            return _clipboard_get()

        if action == "paste":
            return _clipboard_paste(params.get("text", ""))

        if action == "screenshot":
            return _screenshot(params.get("path"))

        if action == "screen_find":
            coords = _screen_find(
                params.get("description", ""),
                anchor=params.get("anchor", "center"),
            )
            return f"{coords[0]},{coords[1]}" if coords else "NOT_FOUND"

        if action == "screen_click":
            desc   = params.get("description", "")
            expected_target = mac_input_target() if _get_os() == "mac" else None
            coords = _screen_find(
                desc,
                verify_still_visible=True,
                anchor=params.get("anchor", "center"),
            )
            if coords:
                button = params.get("button", "left")
                _click(x=coords[0], y=coords[1], button=button if button in {"left", "right"} else "left",
                       expected_target=expected_target)
                return f"Clicked '{desc}' at {coords}"
            return f"Element not found on screen: '{desc}'"

        if action == "wait":
            secs = float(params.get("seconds", 1.0))
            secs = min(secs, 30.0)
            time.sleep(secs)
            return f"Waited {secs}s"

        if action == "clear_field":
            return _clear_field()

        if action == "focus_window":
            return _focus_window(params.get("title", ""))

        if action == "random_data":
            dt     = params.get("type", "name")
            result = _random_data(dt)
            print(f"[ComputerControl] 🎲 random {dt} → {result}")
            return result

        if action == "user_data":
            field   = params.get("field", "name")
            profile = _user_profile()
            value   = profile.get(field, "")
            if not value:
                value = _random_data(field)
                print(f"[ComputerControl] ⚠️ No '{field}' in memory, using random: {value}")
            return value

        return f"Unknown action: '{action}'"

    except Exception as e:
        print(f"[ComputerControl] ❌ {action}: {e}")
        return f"computer_control '{action}' failed: {e}"


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "computer_control",
    "description": "Direct computer control: type, click, hotkeys, scroll, move mouse, screenshots, and find elements on screen. For OS-level actions such as locking Windows, use computer_settings with action=lock_screen instead of emulating a keyboard shortcut.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "type | smart_type | go_to_line | replace_line | click | double_click | right_click | hotkey | press | scroll | move | copy | paste | screenshot | wait | clear_field | focus_window | screen_find | screen_click | random_data | user_data"
            },
            "text": {
                "type": "STRING",
                "description": "Text to type, paste, or write in replace_line"
            },
            "line": {
                "type": "INTEGER",
                "description": "1-based line number for go_to_line, replace_line, or type in supported editors (VS Code/Xcode)."
            },
            "column": {
                "type": "INTEGER",
                "description": "Optional 1-based column number for go_to_line in VS Code."
            },
            "anchor": {
                "type": "STRING",
                "enum": ["center", "start", "end"],
                "description": "For screen_click/screen_find (or type with line): click center (default), start (left edge), or end (right edge/end of line)."
            },
            "button": {"type": "STRING", "enum": ["left", "right"], "description": "Mouse button for screen_click."},
            "x": {
                "type": "INTEGER",
                "description": "Desktop pointer X coordinate. For a visible element prefer screen_click, which maps screenshot pixels."
            },
            "y": {
                "type": "INTEGER",
                "description": "Desktop pointer Y coordinate."
            },
            "keys": {
                "type": "STRING",
                "description": "Key combination e.g. 'ctrl+c'"
            },
            "key": {
                "type": "STRING",
                "description": "Single key e.g. 'enter'"
            },
            "direction": {
                "type": "STRING",
                "description": "up | down | left | right"
            },
            "amount": {
                "type": "INTEGER",
                "description": "Scroll amount (default: 3)"
            },
            "seconds": {
                "type": "NUMBER",
                "description": "Seconds to wait"
            },
            "title": {
                "type": "STRING",
                "description": "Window title for focus_window"
            },
            "description": {
                "type": "STRING",
                "description": "Element description for screen_find/screen_click"
            },
            "type": {
                "type": "STRING",
                "description": "Data type for random_data"
            },
            "field": {
                "type": "STRING",
                "description": "Field for user_data: name|email|city"
            },
            "clear_first": {
                "type": "BOOLEAN",
                "description": "Clear the focused field only when replacement was requested (default: false in tool calls)."
            },
            "path": {
                "type": "STRING",
                "description": "Save path for screenshot"
            }
        },
        "required": [
            "action"
        ]
    },
    "handler": computer_control,
}
