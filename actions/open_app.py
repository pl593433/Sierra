import time
import subprocess
import platform
import shutil
import webbrowser
import os
from pathlib import Path

try:
    import psutil
    _PSUTIL = True
except ImportError:
    _PSUTIL = False

_SYSTEM = platform.system()

SOCIAL_WEB_APPS = {
    "WhatsApp": "https://web.whatsapp.com/",
    "Telegram": "https://web.telegram.org/",
    "LinkedIn": "https://www.linkedin.com/feed/",
    "X": "https://x.com/home",
    "Reddit": "https://www.reddit.com/",
}
_SOCIAL_NAMES = {name.casefold(): name for name in SOCIAL_WEB_APPS}
_SOCIAL_NAMES.update({
    "linked in": "LinkedIn", "twitter": "X", "x/twitter": "X",
    "x.com": "X", "twitter.com": "X", "एक्स": "X", "ट्विटर": "X",
    "x (twitter)": "X", "twitter (x)": "X", "x personal": "X",
})


def _open_social_app(name: str, background: bool) -> str:
    url = SOCIAL_WEB_APPS[name]
    try:
        if _SYSTEM == "Darwin" and background:
            subprocess.run(["open", "-g", url], check=True, capture_output=True, timeout=8)
            return f"Opened {name} in your browser in the background."
        if webbrowser.open(url, new=2):
            return f"Opened {name} in your browser. Sign in on the site if prompted."
    except (OSError, subprocess.SubprocessError, webbrowser.Error):
        pass
    return f"Could not open {name} in your browser."

_APP_ALIASES: dict[str, dict[str, str]] = {

    "chrome":             {"Windows": "chrome",                  "Darwin": "Google Chrome",        "Linux": "google-chrome"},
    "google chrome":      {"Windows": "chrome",                  "Darwin": "Google Chrome",        "Linux": "google-chrome"},
    "firefox":            {"Windows": "firefox",                 "Darwin": "Firefox",              "Linux": "firefox"},
    "edge":               {"Windows": "msedge",                  "Darwin": "Microsoft Edge",       "Linux": "microsoft-edge"},
    "brave":              {"Windows": "brave",                   "Darwin": "Brave Browser",        "Linux": "brave-browser"},
    "safari":             {"Windows": "msedge",                  "Darwin": "Safari",               "Linux": "firefox"},
    "opera":              {"Windows": "opera",                   "Darwin": "Opera",                "Linux": "opera"},
    "whatsapp":           {"Windows": "WhatsApp",                "Darwin": "WhatsApp",             "Linux": "whatsapp"},
    "telegram":           {"Windows": "Telegram",                "Darwin": "Telegram",             "Linux": "telegram"},
    "discord":            {"Windows": "Discord",                 "Darwin": "Discord",              "Linux": "discord"},
    "slack":              {"Windows": "Slack",                   "Darwin": "Slack",                "Linux": "slack"},
    "zoom":               {"Windows": "Zoom",                    "Darwin": "zoom.us",              "Linux": "zoom"},
    "teams":              {"Windows": "msteams",                 "Darwin": "Microsoft Teams",      "Linux": "teams"},
    "skype":              {"Windows": "skype",                   "Darwin": "Skype",                "Linux": "skype"},
    "signal":             {"Windows": "signal",                  "Darwin": "Signal",               "Linux": "signal"},
    "spotify":            {"Windows": "Spotify",                 "Darwin": "Spotify",              "Linux": "spotify"},
    "vlc":                {"Windows": "vlc",                     "Darwin": "VLC",                  "Linux": "vlc"},
    "netflix":            {"Windows": "Netflix",                 "Darwin": "Netflix",              "Linux": "firefox"},
    "vscode":             {"Windows": "code",                    "Darwin": "Visual Studio Code",   "Linux": "code"},
    "visual studio code": {"Windows": "code",                    "Darwin": "Visual Studio Code",   "Linux": "code"},
    "code":               {"Windows": "code",                    "Darwin": "Visual Studio Code",   "Linux": "code"},
    "terminal":           {"Windows": "wt",                      "Darwin": "Terminal",             "Linux": "x-terminal-emulator"},
    "cmd":                {"Windows": "cmd.exe",                 "Darwin": "Terminal",             "Linux": "bash"},
    "powershell":         {"Windows": "powershell.exe",          "Darwin": "Terminal",             "Linux": "bash"},
    "postman":            {"Windows": "Postman",                 "Darwin": "Postman",              "Linux": "postman"},
    "git":                {"Windows": "git-bash",                "Darwin": "Terminal",             "Linux": "bash"},
    "figma":              {"Windows": "Figma",                   "Darwin": "Figma",                "Linux": "figma"},
    "blender":            {"Windows": "blender",                 "Darwin": "Blender",              "Linux": "blender"},
    "word":               {"Windows": "winword",                 "Darwin": "Microsoft Word",       "Linux": "libreoffice --writer"},
    "excel":              {"Windows": "excel",                   "Darwin": "Microsoft Excel",      "Linux": "libreoffice --calc"},
    "powerpoint":         {"Windows": "powerpnt",                "Darwin": "Microsoft PowerPoint", "Linux": "libreoffice --impress"},
    "libreoffice":        {"Windows": "soffice",                 "Darwin": "LibreOffice",          "Linux": "libreoffice"},
    "notepad":            {"Windows": "notepad.exe",             "Darwin": "TextEdit",             "Linux": "gedit"},
    "textedit":           {"Windows": "notepad.exe",             "Darwin": "TextEdit",             "Linux": "gedit"},
    "explorer":           {"Windows": "explorer.exe",            "Darwin": "Finder",               "Linux": "nautilus"},
    "file explorer":      {"Windows": "explorer.exe",            "Darwin": "Finder",               "Linux": "nautilus"},
    "finder":             {"Windows": "explorer.exe",            "Darwin": "Finder",               "Linux": "nautilus"},
    "task manager":       {"Windows": "taskmgr.exe",             "Darwin": "Activity Monitor",     "Linux": "gnome-system-monitor"},
    "settings":           {"Windows": "ms-settings:",            "Darwin": "System Preferences",   "Linux": "gnome-control-center"},
    "calculator":         {"Windows": "calc.exe",                "Darwin": "Calculator",           "Linux": "gnome-calculator"},
    "paint":              {"Windows": "mspaint.exe",             "Darwin": "Preview",              "Linux": "gimp"},
    "instagram":          {"Windows": "Instagram",               "Darwin": "Instagram",            "Linux": "firefox"},
    "tiktok":             {"Windows": "TikTok",                  "Darwin": "TikTok",               "Linux": "firefox"},
    "notion":             {"Windows": "Notion",                  "Darwin": "Notion",               "Linux": "notion"},
    "obsidian":           {"Windows": "Obsidian",                "Darwin": "Obsidian",             "Linux": "obsidian"},
    "capcut":             {"Windows": "CapCut",                  "Darwin": "CapCut",               "Linux": "capcut"},
    "steam":              {"Windows": "steam",                   "Darwin": "Steam",                "Linux": "steam"},
    "epic":               {"Windows": "EpicGamesLauncher",       "Darwin": "Epic Games Launcher",  "Linux": "legendary"},
    "epic games":         {"Windows": "EpicGamesLauncher",       "Darwin": "Epic Games Launcher",  "Linux": "legendary"},
}


def _normalize(raw: str) -> str:
    key = raw.lower().strip()

    if key in _APP_ALIASES:
        return _APP_ALIASES[key].get(_SYSTEM, raw)

    for alias_key, os_map in _APP_ALIASES.items():
        if alias_key in key or key in alias_key:
            return os_map.get(_SYSTEM, raw)

    return raw  


def _desktop_path() -> Path:
    """Resolve the real Desktop location, including redirected Windows folders."""
    if _SYSTEM == "Windows":
        try:
            import ctypes
            folder = ctypes.create_unicode_buffer(260)
            # CSIDL_DESKTOPDIRECTORY asks Windows for the user's actual Desktop,
            # which may be redirected to OneDrive or a company profile.
            if ctypes.windll.shell32.SHGetFolderPathW(
                    None, 0x10, None, 0, folder) == 0 and folder.value:
                return Path(folder.value)
        except Exception:
            pass
    return Path.home() / "Desktop"


def resolve_target_path(raw: str) -> Path:
    """Resolve natural folder shortcuts and relative names to real paths."""
    from core.local_data import DOWNLOADS_DIR

    value = os.path.expandvars((raw or "").strip().strip('"').strip("'"))
    if not value:
        raise ValueError("No folder path was provided.")
    if value.startswith("~"):
        return Path(value).expanduser()

    candidate = Path(value)
    if candidate.is_absolute():
        return candidate

    parts = list(candidate.parts)
    aliases = {
        "desktop": _desktop_path(),
        "downloads": Path.home() / "Downloads",
        "sierra downloads": DOWNLOADS_DIR,
        "documents": Path.home() / "Documents",
        "pictures": Path.home() / "Pictures",
        "photos": Path.home() / "Pictures",
        "home": Path.home(),
    }
    if parts and parts[0].casefold().rstrip(":") in aliases:
        return aliases[parts[0].casefold().rstrip(":")].joinpath(*parts[1:])

    # Voice requests commonly name only a Desktop folder ("open Sumit in VS
    # Code"). Prefer that match before interpreting the name relative to cwd.
    desktop_match = _desktop_path() / candidate
    if desktop_match.exists():
        return desktop_match
    home_match = Path.home() / candidate
    return home_match if home_match.exists() else desktop_match


def _launch_vscode(folder: Path) -> bool:
    """Open a project directory in VS Code without relying on Start-menu typing."""
    if _SYSTEM == "Windows":
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        candidates = [
            shutil.which("Code.exe"),
            str(local / "Programs" / "Microsoft VS Code" / "Code.exe"),
            str(program_files / "Microsoft VS Code" / "Code.exe"),
            str(Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
                / "Microsoft VS Code" / "Code.exe"),
        ]
        for executable in candidates:
            if not executable or not Path(executable).is_file():
                continue
            try:
                subprocess.Popen(
                    [executable, "--reuse-window", str(folder)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                return True
            except Exception as exc:
                print(f"[open_app] VS Code launch failed for {executable}: {exc}")

        # Some installations expose only code.cmd on PATH.
        command = shutil.which("code")
        if command:
            try:
                subprocess.Popen(
                    ["cmd.exe", "/d", "/s", "/c",
                     f'""{command}" --reuse-window "{folder}""'],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                return True
            except Exception as exc:
                print(f"[open_app] VS Code command-line launch failed: {exc}")
        return False

    executable = shutil.which("code")
    if executable:
        try:
            subprocess.Popen(
                [executable, "--reuse-window", str(folder)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            return True
        except Exception as exc:
            print(f"[open_app] VS Code launch failed: {exc}")

    if _SYSTEM == "Darwin":
        try:
            return subprocess.run(
                ["open", "-a", "Visual Studio Code", "--args", "--reuse-window", str(folder)],
                capture_output=True, timeout=8,
            ).returncode == 0
        except Exception:
            pass
    return False

def _launch_windows(app_name: str) -> bool:

    if shutil.which(app_name) or shutil.which(app_name.split(".")[0]):
        try:
            subprocess.Popen(
                app_name,
                shell=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(1.5)
            return True
        except Exception as e:
            print(f"[open_app] subprocess failed: {e}")

    if ":" in app_name:
        try:
            os.startfile(app_name)
            time.sleep(1.0)
            return True
        except Exception:
            pass

    try:
        import pyautogui
        pyautogui.PAUSE = 0.1
        pyautogui.press("win")
        time.sleep(0.7)
        pyautogui.write(app_name, interval=0.05)
        time.sleep(0.9)
        pyautogui.press("enter")
        time.sleep(2.5)
        return True
    except Exception as e:
        print(f"[open_app] Start Menu search failed: {e}")

    return False


def _launch_macos(app_name: str) -> bool:

    try:
        result = subprocess.run(
            ["open", "-a", app_name],
            capture_output=True, timeout=8
        )
        if result.returncode == 0:
            time.sleep(1.0)
            return True
    except Exception:
        pass

    try:
        result = subprocess.run(
            ["open", "-a", f"{app_name}.app"],
            capture_output=True, timeout=8
        )
        if result.returncode == 0:
            time.sleep(1.0)
            return True
    except Exception:
        pass

    binary = shutil.which(app_name) or shutil.which(app_name.lower())
    if binary:
        try:
            subprocess.Popen(
                [binary],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            time.sleep(1.0)
            return True
        except Exception:
            pass

    return False


_LINUX_TERMINAL_FALLBACKS = [
    "x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal",
    "xterm", "lxterminal", "mate-terminal", "tilix", "alacritty", "kitty",
]

def _launch_linux(app_name: str) -> bool:

    # terminal emulators: try common ones in order
    if app_name in ("x-terminal-emulator", "gnome-terminal", "terminal"):
        for term in _LINUX_TERMINAL_FALLBACKS:
            if shutil.which(term):
                try:
                    subprocess.Popen([term], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    time.sleep(1.0)
                    return True
                except Exception:
                    continue

    binary = (
        shutil.which(app_name) or
        shutil.which(app_name.lower()) or
        shutil.which(app_name.lower().replace(" ", "-")) or
        shutil.which(app_name.lower().replace(" ", "_"))
    )
    if binary:
        try:
            subprocess.Popen(
                [binary],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            time.sleep(1.0)
            return True
        except Exception:
            pass

    try:
        subprocess.run(
            ["xdg-open", app_name],
            capture_output=True, timeout=5
        )
        return True
    except Exception:
        pass

    for desktop_name in [
        app_name.lower(),
        app_name.lower().replace(" ", "-"),
        app_name.lower().replace(" ", ""),
    ]:
        try:
            result = subprocess.run(
                ["gtk-launch", desktop_name],
                capture_output=True, timeout=5
            )
            if result.returncode == 0:
                return True
        except Exception:
            pass

    return False


_OS_LAUNCHERS = {
    "Windows": _launch_windows,
    "Darwin":  _launch_macos,
    "Linux":   _launch_linux,
}

def open_app(
    parameters=None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    app_name = str(params.get("app_name", "")).strip()
    folder_value = str(params.get("folder_path", params.get("path", "")) or "").strip()

    if not app_name:
        return "No application name provided."

    social = _SOCIAL_NAMES.get(app_name.casefold())
    if _SYSTEM == "Darwin":
        from core.x_personal import normalize_x_url

        destination = normalize_x_url(app_name)
        if social == "X" or destination:
            from actions.x_personal import manual_handoff, manual_url_handoff

            return (manual_url_handoff(destination) if destination else manual_handoff("home"))["message"]
    if _SYSTEM == "Darwin" and social == "WhatsApp" and params.get("web") is not True:
        from actions.whatsapp_personal import handle

        return handle({"action": "open_app"}, player)
    if social and not folder_value and (
        params.get("web") is True or social not in {"WhatsApp", "Telegram"}
    ):
        return _open_social_app(social, params.get("background") is True)

    if app_name.casefold() in {"gallery", "file explorer gallery", "windows gallery"}:
        if _SYSTEM == "Windows":
            try:
                subprocess.Popen(["explorer.exe", "shell:::{E88865EA-0E1C-4E20-9AA6-EDCD0212C87C}"])
                return "Opened File Explorer Gallery."
            except Exception as exc:
                return f"Could not open File Explorer Gallery: {exc}"
        folder_value = folder_value or "pictures"
        app_name = "File Explorer"

    if _SYSTEM == "Darwin" and params.get("background") is True:
        command = ["open", "-g"]
        if app_name.casefold() in {"instagram", "insta", "ig"}:
            command.append("https://www.instagram.com/")
        else:
            command.extend(["-a", _normalize(app_name)])
            if folder_value:
                try:
                    target = resolve_target_path(folder_value)
                except (OSError, ValueError) as exc:
                    return f"Could not resolve the folder: {exc}"
                if not target.exists():
                    return f"Folder not found: {target}"
                command.append(str(target))
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=8)
            return f"Opened {app_name} in the background."
        except (OSError, subprocess.SubprocessError):
            return f"Could not open {app_name} in the background."

    if folder_value:
        try:
            target = resolve_target_path(folder_value)
        except Exception as exc:
            return f"Could not resolve folder '{folder_value}': {exc}"
        if not target.exists():
            return f"Folder not found: {target}"

        if app_name.casefold() in {"vscode", "code", "visual studio code", "vs code"}:
            if _launch_vscode(target):
                return f"Opened {target} in Visual Studio Code."
            return "VS Code was not found. Install it or add its command-line launcher to PATH."

        if app_name.casefold() in {"explorer", "file explorer", "finder"}:
            try:
                if _SYSTEM == "Windows":
                    subprocess.Popen(["explorer.exe", str(target)])
                elif _SYSTEM == "Darwin":
                    subprocess.Popen(["open", str(target)])
                else:
                    subprocess.Popen(["xdg-open", str(target)])
                return f"Opened {target} in the file manager."
            except Exception as exc:
                return f"Could not open {target}: {exc}"

    # Instagram's Windows Store alias is inconsistent across machines. Opening
    # its official site through the normal browser is predictable and keeps
    # later profile requests in the same web workflow.
    if app_name.casefold().strip() in {"instagram", "insta", "ig"}:
        try:
            if webbrowser.open("https://www.instagram.com/", new=0, autoraise=True):
                return "Opened Instagram in your default browser."
        except Exception as e:
            print(f"[open_app] Instagram browser launch failed: {e}")
        return "Could not open Instagram in your default browser."

    launcher = _OS_LAUNCHERS.get(_SYSTEM)
    if launcher is None:
        return f"Unsupported operating system: {_SYSTEM}"

    normalized = _normalize(app_name)
    print(f"[open_app] Launching: '{app_name}' → '{normalized}' ({_SYSTEM})")

    if player:
        player.write_log(f"[open_app] {app_name}")

    try:
        if launcher(normalized):
            return f"Opened {app_name}."
        if normalized.lower() != app_name.lower():
            if launcher(app_name):
                return f"Opened {app_name}."
        return (
            f"Could not confirm that {app_name} launched. "
            f"It may still be loading, or it might not be installed."
        )
    except Exception as e:
        print(f"[open_app] Error: {e}")
        return f"Failed to open {app_name}: {e}"


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "open_app",
    "description": "Opens desktop applications and named folders. For a VS Code project, pass app_name='VS Code' and folder_path (for example 'Desktop/Sumit'); it resolves the actual redirected Desktop path and opens that workspace. File Explorer Gallery can be opened with app_name='Gallery'. Carry the current app through short follow-up requests. Instagram, LinkedIn, X (Twitter), and Reddit open in the browser. Pass web=true for WhatsApp Web or Telegram Web. For a specific website or social profile, use browser_control. Always call a tool; never just claim success.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "app_name": {
                "type": "STRING",
                "description": "Application name (e.g. 'WhatsApp', 'Chrome', 'VS Code', 'Gallery')"
            },
            "background": {
                "type": "BOOLEAN",
                "description": "On macOS, opens the application without activating it or taking foreground focus."
            },
            "web": {
                "type": "BOOLEAN",
                "description": "Open the browser version of a supported social app."
            },
            "folder_path": {
                "type": "STRING",
                "description": "Optional folder/workspace to open in VS Code or File Explorer. Supports Desktop/Sumit, downloads, documents, pictures, home, and absolute paths."
            }
        },
        "required": [
            "app_name"
        ]
    },
    "handler": open_app,
}
