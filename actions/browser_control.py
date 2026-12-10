
from __future__ import annotations

import asyncio
import concurrent.futures
import os
import platform
import shutil
import subprocess
import threading
import webbrowser
from pathlib import Path
from typing import Optional

from playwright.async_api import (
    async_playwright,
    BrowserContext,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeout,
)
_OS = platform.system()   # "Windows" | "Darwin" | "Linux"

def _normalize_url(url: str) -> str:
    """
    Bare words like "instagram" → "https://instagram.com"
    Domains like "instagram.com" → "https://instagram.com"
    Full URLs pass through unchanged.
    """
    url = url.strip()
    if not url:
        return "about:blank"
    if "://" in url:
        return url
    # No dot at all → assume .com  (e.g. "instagram" → "instagram.com")
    if "." not in url:
        url = url + ".com"
    return "https://" + url


def _user_agent() -> str:
    if _OS == "Windows":
        return (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        )
    if _OS == "Darwin":
        return (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        )
    return (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )


def _real_profile_dir(browser: str) -> str:
    home  = Path.home()
    local = os.environ.get("LOCALAPPDATA", "")
    roam  = os.environ.get("APPDATA", "")

    candidates: list[Path] = []

    if _OS == "Windows":
        m = {
            "chrome":   [Path(local) / "Google"          / "Chrome"          / "User Data"],
            "edge":     [Path(local) / "Microsoft"        / "Edge"            / "User Data"],
            "brave":    [Path(local) / "BraveSoftware"    / "Brave-Browser"   / "User Data"],
            "vivaldi":  [Path(local) / "Vivaldi"          / "User Data"],
            "opera":    [Path(roam)  / "Opera Software"   / "Opera Stable",
                         Path(local) / "Opera Software"   / "Opera Stable"],
            "operagx":  [Path(roam)  / "Opera Software"   / "Opera GX Stable",
                         Path(local) / "Opera Software"   / "Opera GX Stable"],
        }
        candidates = m.get(browser, [])

    elif _OS == "Darwin":
        lib = home / "Library" / "Application Support"
        m = {
            "chrome":   [lib / "Google"             / "Chrome"],
            "edge":     [lib / "Microsoft Edge"],
            "brave":    [lib / "BraveSoftware"       / "Brave-Browser"],
            "vivaldi":  [lib / "Vivaldi"],
            "opera":    [lib / "com.operasoftware.Opera"],
            "operagx":  [lib / "com.operasoftware.OperaGX"],
        }
        candidates = m.get(browser, [])

    elif _OS == "Linux":
        cfg = home / ".config"
        m = {
            "chrome":   [cfg / "google-chrome", cfg / "chromium"],
            "edge":     [cfg / "microsoft-edge"],
            "brave":    [cfg / "BraveSoftware" / "Brave-Browser"],
            "vivaldi":  [cfg / "vivaldi"],
            "opera":    [cfg / "opera"],
            "operagx":  [cfg / "opera-gx"],
        }
        candidates = m.get(browser, [])

    for p in candidates:
        if p.exists():
            print(f"[Browser] ✅ Real profile found for {browser}: {p}")
            return str(p)

    fallback = home / ".sierra_profiles" / browser
    fallback.mkdir(parents=True, exist_ok=True)
    print(f"[Browser] ⚠️  Real profile not found for {browser}, using: {fallback}")
    return str(fallback)

def _firefox_profile_dir() -> Optional[str]:
    home = Path.home()

    if _OS == "Windows":
        base = Path(os.environ.get("APPDATA", "")) / "Mozilla" / "Firefox"
    elif _OS == "Darwin":
        base = home / "Library" / "Application Support" / "Firefox"
    else:
        base = home / ".mozilla" / "firefox"

    ini = base / "profiles.ini"
    if not ini.exists():
        return None

    current: dict[str, str] = {}
    default_path: Optional[str] = None

    for line in ini.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if line.startswith("["):
            p = current.get("Path", "")
            if p and current.get("Default") == "1":
                is_rel = current.get("IsRelative", "1") == "1"
                default_path = str(base / p) if is_rel else p
            current = {}
        elif "=" in line:
            k, _, v = line.partition("=")
            current[k.strip()] = v.strip()

    p = current.get("Path", "")
    if p and current.get("Default") == "1":
        is_rel = current.get("IsRelative", "1") == "1"
        default_path = str(base / p) if is_rel else p

    if default_path and Path(default_path).exists():
        print(f"[Browser] Firefox real profile: {default_path}")
        return default_path
    return None

def _find_opera_windows() -> Optional[str]:
    local  = os.environ.get("LOCALAPPDATA", "")
    prog   = os.environ.get("PROGRAMFILES", "")
    prog86 = os.environ.get("PROGRAMFILES(X86)", "")

    candidates = [
        Path(local)  / "Programs" / "Opera"    / "opera.exe",
        Path(local)  / "Programs" / "Opera GX" / "opera.exe",
        Path(prog)   / "Opera"    / "opera.exe",
        Path(prog86) / "Opera"    / "opera.exe",
    ]
    for p in candidates:
        if p.exists():
            print(f"[Browser] Opera found at: {p}")
            return str(p)

    try:
        import winreg
        keys = [
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\opera.exe",
            r"SOFTWARE\Clients\StartMenuInternet\OperaStable\shell\open\command",
            r"SOFTWARE\Clients\StartMenuInternet\OperaGXStable\shell\open\command",
            r"SOFTWARE\Clients\StartMenuInternet\opera\shell\open\command",
        ]
        for key_path in keys:
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    k   = winreg.OpenKey(hive, key_path)
                    val = winreg.QueryValue(k, None)
                    winreg.CloseKey(k)
                    exe = val.strip().strip('"').split('"')[0].split(" --")[0].strip()
                    if exe and Path(exe).exists():
                        print(f"[Browser] Opera found via registry: {exe}")
                        return exe
                except Exception:
                    continue
    except Exception:
        pass

    return shutil.which("opera") or None

def _find_exe_windows(prog_name: str) -> Optional[str]:
    try:
        import winreg
        paths_to_try = [
            rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{prog_name}.exe",
            rf"SOFTWARE\Clients\StartMenuInternet\{prog_name}\shell\open\command",
        ]
        for key_path in paths_to_try:
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    k   = winreg.OpenKey(hive, key_path)
                    val = winreg.QueryValue(k, None)
                    winreg.CloseKey(k)
                    exe = val.strip().strip('"').split('"')[0].split(" --")[0].strip()
                    if exe and Path(exe).exists():
                        return exe
                except Exception:
                    continue
    except Exception:
        pass
    return None

_BROWSER_SPECS: dict[str, dict] = {
    "Windows": {
        "chrome":   {"engine": "chromium", "channel": "chrome",  "bins": []},
        "edge":     {"engine": "chromium", "channel": "msedge",  "bins": []},
        "firefox":  {"engine": "firefox",  "channel": None,      "bins": ["firefox.exe"]},
        "opera":    {"engine": "chromium", "channel": None,      "bins": ["opera.exe"],  "special": "opera_windows"},
        "operagx":  {"engine": "chromium", "channel": None,      "bins": [],             "special": "opera_windows"},
        "brave":    {"engine": "chromium", "channel": None,      "bins": ["brave.exe"]},
        "vivaldi":  {"engine": "chromium", "channel": None,      "bins": ["vivaldi.exe"]},
        "safari":   None,
    },
    "Darwin": {
        "chrome":   {"engine": "chromium", "channel": "chrome",  "bins": []},
        "edge":     {"engine": "chromium", "channel": "msedge",  "bins": ["microsoft-edge"]},
        "firefox":  {"engine": "firefox",  "channel": None,      "bins": ["firefox"]},
        "opera":    {"engine": "chromium", "channel": None,      "bins": ["opera"]},
        "operagx":  {"engine": "chromium", "channel": None,      "bins": ["opera"]},
        "brave":    {"engine": "chromium", "channel": None,      "bins": ["brave browser", "brave"]},
        "vivaldi":  {"engine": "chromium", "channel": None,      "bins": ["vivaldi"]},
        "safari":   {"engine": "webkit",   "channel": None,      "bins": []},
    },
    "Linux": {
        "chrome":   {"engine": "chromium", "channel": None,
                     "bins": ["google-chrome", "google-chrome-stable", "chromium-browser", "chromium"]},
        "edge":     {"engine": "chromium", "channel": None,
                     "bins": ["microsoft-edge", "microsoft-edge-stable"]},
        "firefox":  {"engine": "firefox",  "channel": None, "bins": ["firefox"]},
        "opera":    {"engine": "chromium", "channel": None, "bins": ["opera", "opera-stable"]},
        "operagx":  {"engine": "chromium", "channel": None, "bins": ["opera", "opera-stable"]},
        "brave":    {"engine": "chromium", "channel": None, "bins": ["brave-browser", "brave"]},
        "vivaldi":  {"engine": "chromium", "channel": None, "bins": ["vivaldi-stable", "vivaldi"]},
        "safari":   None,
    },
}

_ALIASES: dict[str, str] = {
    "google chrome":   "chrome",
    "google-chrome":   "chrome",
    "microsoft edge":  "edge",
    "ms edge":         "edge",
    "msedge":          "edge",
    "mozilla firefox": "firefox",
    "opera gx":        "operagx",
    "opera_gx":        "operagx",
}


def _resolve_browser(name: str) -> dict | None:
    name   = _ALIASES.get(name.lower().strip(), name.lower().strip())
    os_map = _BROWSER_SPECS.get(_OS, {})
    spec   = os_map.get(name)
    if spec is None:
        return None

    engine  = spec["engine"]
    channel = spec.get("channel")
    bins    = spec.get("bins", [])
    exe     = None

    if spec.get("special") == "opera_windows":
        exe = _find_opera_windows()
        if not exe:
            print(f"[Browser] ⚠️  Opera executable not found on Windows.")
        return {"engine": engine, "exe": exe, "channel": channel}

    for b in bins:
        found = shutil.which(b)
        if found:
            exe = found
            break

    if not exe and _OS == "Darwin":
        app_names = {
            "chrome":  ["Google Chrome.app"],
            "edge":    ["Microsoft Edge.app"],
            "firefox": ["Firefox.app"],
            "opera":   ["Opera.app", "Opera GX.app"],
            "brave":   ["Brave Browser.app"],
            "vivaldi": ["Vivaldi.app"],
        }
        for app in app_names.get(name, []):
            app_dir = Path("/Applications") / app / "Contents" / "MacOS"
            if app_dir.exists():
                found_bins = list(app_dir.iterdir())
                if found_bins:
                    exe = str(found_bins[0])
                    break

    if not exe and _OS == "Windows" and not channel:
        exe = _find_exe_windows(name)

    return {"engine": engine, "exe": exe, "channel": channel}


def _detect_default_browser() -> str:
    try:
        if _OS == "Windows":
            import winreg
            k = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\Shell\Associations"
                r"\UrlAssociations\http\UserChoice",
            )
            prog_id = winreg.QueryValueEx(k, "ProgId")[0].lower()
            winreg.CloseKey(k)
            for kw in ("edge", "firefox", "opera", "brave", "vivaldi", "chrome"):
                if kw in prog_id:
                    return kw
        elif _OS == "Darwin":
            out = subprocess.run(
                ["defaults", "read",
                 "com.apple.LaunchServices/com.apple.launchservices.secure",
                 "LSHandlers"],
                capture_output=True, text=True, timeout=5,
            ).stdout.lower()
            for kw in ("firefox", "opera", "brave", "vivaldi", "safari", "chrome", "edge"):
                if kw in out:
                    return kw
        elif _OS == "Linux":
            out = subprocess.run(
                ["xdg-settings", "get", "default-web-browser"],
                capture_output=True, text=True, timeout=5,
            ).stdout.lower()
            for kw in ("firefox", "opera", "brave", "vivaldi", "chrome", "edge"):
                if kw in out:
                    return kw
    except Exception:
        pass
    return "chrome"


_SEARCH_ENGINES: dict[str, str] = {
    "google":     "https://www.google.com/search?q=",
    "bing":       "https://www.bing.com/search?q=",
    "duckduckgo": "https://duckduckgo.com/?q=",
    "yandex":     "https://yandex.com/search/?text=",
}

_MAC_APP_NAMES: dict[str, str] = {
    "chrome":  "Google Chrome",
    "edge":    "Microsoft Edge",
    "firefox": "Firefox",
    "opera":   "Opera",
    "operagx": "Opera GX",
    "brave":   "Brave Browser",
    "vivaldi": "Vivaldi",
    "safari":  "Safari",
}

# Windows registry lookup names for browsers whose spec has no explicit binary
_WIN_EXE_HINTS: dict[str, str] = {"chrome": "chrome", "edge": "msedge"}


_NATIVE_MAC_TABS = {
    "com.google.Chrome": ("chrome", "active tab"),
    "com.apple.Safari": ("safari", "current tab"),
    "com.microsoft.edgemac": ("edge", "active tab"),
    "com.brave.Browser": ("brave", "active tab"),
    "com.vivaldi.Vivaldi": ("vivaldi", "active tab"),
}


def _front_mac_browser() -> str:
    """Read the foreground app without bringing another app forward."""
    result = subprocess.run(
        ["osascript", "-l", "JavaScript", "-e",
         'ObjC.import("AppKit"); $.NSWorkspace.sharedWorkspace.frontmostApplication.bundleIdentifier.js'],
        capture_output=True, text=True, timeout=4,
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def _native_mac_tab(action: str, browser: str | None = None, payload: str = "",
                    expected_url: str = "", javascript: str = "") -> str | None:
    if _OS != "Darwin":
        return None

    if browser:
        browser = browser.lower().strip()
        browser = _ALIASES.get(browser, browser)
    identifiers = [key for key, (name, _) in _NATIVE_MAC_TABS.items() if name == browser]
    if browser and not identifiers:
        return None
    if not browser:
        front = _front_mac_browser()
        if front in _NATIVE_MAC_TABS:
            identifiers = [front]
    if not identifiers:
        return None
    bundle_id = identifiers[0]
    _, tab = _NATIVE_MAC_TABS[bundle_id]
    if tab == "current tab":
        new_tab = (
            'set previousTab to current tab of front window\n'
            'tell front window to make new tab at end of tabs with properties {URL:item 1 of argv}\n'
            'set current tab of front window to previousTab'
        )
    else:
        new_tab = (
            'set previousIndex to active tab index of front window\n'
            'tell front window to make new tab at end of tabs with properties {URL:item 1 of argv}\n'
            'set active tab index of front window to previousIndex'
        )
    active_index = ("index of current tab of front window" if tab == "current tab"
                    else "active tab index of front window")
    select_tab = ("set current tab of front window to tab chosenIndex of front window"
                  if tab == "current tab" else "set active tab index of front window to chosenIndex")
    title_property = "name" if tab == "current tab" else "title"
    read_tabs = f'''set activeIndex to {active_index}
set tabCount to count of tabs of front window
set outputText to ""
repeat with n from 1 to tabCount
    set entry to tab n of front window
    set marker to ""
    if n is activeIndex then set marker to " (active)"
    set outputText to outputText & n & marker & ". " & {title_property} of entry & " — " & URL of entry & linefeed
end repeat
return outputText'''
    check_target = '''set chosenIndex to (item 1 of argv) as integer
set tabCount to count of tabs of front window
if chosenIndex < 1 or chosenIndex > tabCount then return "That browser tab number does not exist."
set currentURL to URL of tab chosenIndex of front window
set expectedURL to item 2 of argv
if expectedURL is not "" and currentURL is not expectedURL then return "The tab changed. List tabs again before acting."
'''
    statements = {
        "list_tabs": read_tabs,
        "evaluate_index": check_target + (
            "return do JavaScript (item 3 of argv) in tab chosenIndex of front window"
            if tab == "current tab" else
            "tell tab chosenIndex of front window to return execute javascript (item 3 of argv)"
        ),
        "select_tab": check_target + select_tab + f'\nif ({active_index}) is chosenIndex then return "Selected tab " & chosenIndex & ": " & currentURL\nreturn "Tab selection could not be verified."',
        "close_index": check_target + '''set initialWindowCount to count of windows
close tab chosenIndex of front window
if tabCount is 1 then
    if (count of windows) < initialWindowCount then return "Closed tab " & chosenIndex & "."
else if (count of tabs of front window) < tabCount then
    return "Closed tab " & chosenIndex & "."
end if
return "Tab closure could not be verified."''',
        "background_tab": new_tab + '\nreturn "Opened background tab."',
        "url": f"return URL of {tab} of front window",
        "close": f"close {tab} of front window\nreturn \"Tab closed.\"",
        "navigate": f"set URL of {tab} of front window to item 1 of argv\nreturn \"Opened video.\"",
        "evaluate": (f"return do JavaScript (item 1 of argv) in {tab} of front window"
                     if tab == "current tab" else
                     f"tell {tab} of front window to return execute javascript (item 1 of argv)"),
    }
    script = f'''on run argv
if application id "{bundle_id}" is not running then return ""
tell application id "{bundle_id}"
if not (exists front window) then return ""
{statements[action]}
end tell
end run'''
    result = subprocess.run(
        ["osascript", "-e", script, "--", payload, expected_url, javascript],
        capture_output=True, text=True, timeout=8,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "The browser declined the macOS request.")
    return result.stdout.strip() or None


def foreground_browser_name() -> str | None:
    if _OS == "Darwin":
        try:
            browser = _NATIVE_MAC_TABS.get(_front_mac_browser())
            return browser[0] if browser else None
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def active_browser_url(browser: str | None = None) -> str | None:
    return _native_mac_tab("url", browser)


def evaluate_active_browser(script: str, browser: str | None = None):
    # Callers provide fixed scripts. User arguments are encoded as JSON data.
    try:
        value = _native_mac_tab("evaluate", browser, script)
        if value is not None:
            return value
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        if not _registry.has(browser):
            raise
    if _registry.has(browser):
        session = _registry.get(browser)

        async def evaluate():
            if session._page and not session._page.is_closed():
                return await session._page.evaluate(script)
            return None

        return session.run(evaluate(), timeout=10)
    return None


def navigate_active_browser(url: str, browser: str | None = None) -> bool:
    try:
        if _native_mac_tab("navigate", browser, url):
            return True
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        pass
    if _registry.has(browser):
        session = _registry.get(browser)
        return session.run(session.go_to(url), timeout=20).startswith("Opened")
    return False


def _open_native(url: str, browser_name: Optional[str], *, background: bool = False) -> str:
    """
    Opens the user's REAL browser normally — with their own profile,
    logged-in accounts and extensions. No automation attaches, so an
    about:blank tab or a blank profile NEVER shows up.
    If url is empty the browser starts with no URL (its own start page /
    session restore) — exactly as if the user had opened it themselves.
    Works on all three of Windows / macOS / Linux.
    """
    url = _normalize_url(url) if url and url.strip() else ""
    if url == "about:blank":
        url = ""

    if background and _OS == "Darwin":
        browser = _ALIASES.get(browser_name, browser_name) if browser_name else None
        try:
            if url and _native_mac_tab("background_tab", browser, url):
                return "Opened background browser tab."
            command = ["open", "-g"]
            if browser in _MAC_APP_NAMES:
                command.extend(["-a", _MAC_APP_NAMES[browser]])
            if url:
                command.append(url)
            if len(command) == 2:
                return "No browser or URL was specified."
            subprocess.run(command, check=True, timeout=10)
            return "Opened browser in the background."
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return "Could not open a background browser tab. Check macOS Automation permissions."

    name = None
    if browser_name:
        name = _ALIASES.get(browser_name.lower().strip(), browser_name.lower().strip())
    elif not url:
        # No URL → only a window will open; needs the default browser's exe
        name = _detect_default_browser()

    # Specific browser → launch its own executable, exactly like the user would.
    if name:
        if _OS == "Darwin":
            app = _MAC_APP_NAMES.get(name)
            if app:
                cmd = ["open", "-a", app] + ([url] if url else [])
                try:
                    subprocess.run(cmd, check=True, timeout=10)
                    return f"Opened in {name}: {url}" if url else f"Opened {name}."
                except Exception as e:
                    print(f"[Browser] 'open -a {app}' failed ({e}), trying binary…")

        spec = _resolve_browser(name)
        exe  = spec.get("exe") if spec else None
        if not exe and _OS == "Windows":
            if name in ("opera", "operagx"):
                exe = _find_opera_windows()
            else:
                exe = _find_exe_windows(_WIN_EXE_HINTS.get(name, name))
        if exe:
            try:
                subprocess.Popen(
                    [exe, url] if url else [exe],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                return f"Opened in {name}: {url}" if url else f"Opened {name}."
            except Exception as e:
                print(f"[Browser] Native launch failed for {name}: {e}")
        print(f"[Browser] '{name}' not found — falling back to default browser.")

    if not url:
        return "Could not find a browser to open."

    # Default browser via the OS — exactly like the user clicking a link.
    try:
        if _OS == "Windows":
            os.startfile(url)                       # ShellExecute → default browser
        elif _OS == "Darwin":
            subprocess.run(["open", url], check=True, timeout=10)
        else:
            subprocess.Popen(
                ["xdg-open", url],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        return f"Opened in your default browser: {url}"
    except Exception:
        try:
            if webbrowser.open(url):
                return f"Opened in your default browser: {url}"
        except Exception:
            pass
        return f"Could not open a browser for: {url}"


class _BrowserSession:
    """
    A full session for one browser instance.
    All browsers open on the real profile via launch_persistent_context.
    """

    def __init__(self, browser_name: str):
        self.browser_name = browser_name
        self._spec        = _resolve_browser(browser_name)

        self._loop:    asyncio.AbstractEventLoop | None = None
        self._thread:  threading.Thread | None          = None
        self._ready    = threading.Event()

        self._pw:      Playwright     | None = None
        self._context: BrowserContext | None = None
        self._page:    Page           | None = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._run_loop,
            daemon=True,
            name=f"BrowserThread-{self.browser_name}",
        )
        self._thread.start()
        self._ready.wait(timeout=20)

    def _run_loop(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._async_init())
        self._ready.set()
        self._loop.run_forever()

    async def _async_init(self):
        self._pw = await async_playwright().start()

    def run(self, coro, timeout: int = 60) -> str:
        if not self._loop:
            raise RuntimeError(f"Session for '{self.browser_name}' not started.")
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result(timeout=timeout)

    def close(self):
        if self._loop:
            asyncio.run_coroutine_threadsafe(self._async_close(), self._loop).result(10)

    async def _async_close(self):
        if self._context:
            try:
                await self._context.close()
            except Exception:
                pass
        if self._pw:
            try:
                await self._pw.stop()
            except Exception:
                pass
        self._context = self._page = None

    async def _adopt_page(self) -> Page:
        """
        launch_persistent_context already opens a starting tab.
        Instead of opening a new blank tab (about:blank), it adopts that tab —
        so the user never sees an extra blank tab.
        """
        await asyncio.sleep(0.3)
        pages = self._context.pages
        return pages[0] if pages else await self._context.new_page()

    async def _launch(self):
        """
        Launches the browser with the real user profile.
        Does nothing if the context is already open.
        """
        if self._context is not None:
            return

        if self._spec is None:
            raise RuntimeError(
                f"'{self.browser_name}' bu platformda ({_OS}) desteklenmiyor."
            )

        engine_name = self._spec["engine"]
        exe         = self._spec["exe"]
        channel     = self._spec["channel"]
        engine_obj  = getattr(self._pw, engine_name)

        if engine_name == "firefox":
            profile = _firefox_profile_dir() or str(
                Path.home() / ".sierra_profiles" / "firefox"
            )
            kwargs: dict = {
                "headless":    False,
                "slow_mo":     0,
                "viewport":    None,
                "no_viewport": True,
                "timeout":     25_000,
            }
            if exe:
                kwargs["executable_path"] = exe
            try:
                self._context = await engine_obj.launch_persistent_context(profile, **kwargs)
            except Exception as e:
                print(f"[Browser] Firefox real profile failed ({e}), using SIERRA profile")
                sierra = str(Path.home() / ".sierra_profiles" / "firefox_sierra")
                Path(sierra).mkdir(parents=True, exist_ok=True)
                self._context = await engine_obj.launch_persistent_context(sierra, **kwargs)

            self._page = await self._adopt_page()
            print(f"[Browser] ✅ Firefox launched")
            return

        if engine_name == "webkit":
            safari_profile = str(Path.home() / ".sierra_profiles" / "safari")
            Path(safari_profile).mkdir(parents=True, exist_ok=True)
            kwargs = {
                "headless":    False,
                "slow_mo":     0,
                "viewport":    None,
                "no_viewport": True,
                "timeout":     25_000,
            }
            self._context = await engine_obj.launch_persistent_context(safari_profile, **kwargs)
            self._page = await self._adopt_page()
            print(f"[Browser] ✅ Safari launched")
            return

        profile = _real_profile_dir(self.browser_name)

        kwargs = {
            "headless":    False,
            "slow_mo":     0,
            "viewport":    None,
            "no_viewport": True,
            "timeout":     25_000,
            "args": [
                "--start-maximized",
                "--disable-blink-features=AutomationControlled",
                "--no-first-run",
                "--disable-default-apps",
                "--no-default-browser-check",
            ],
        }

        if exe:
            kwargs["executable_path"] = exe
        elif channel:
            kwargs["channel"] = channel

        label = (
            f"{self.browser_name}"
            + (f"/{channel}" if channel else "")
            + (f" @ {exe}" if exe else "")
        )

        try:
            self._context = await engine_obj.launch_persistent_context(profile, **kwargs)
            self._page = await self._adopt_page()
            print(f"[Browser] ✅ Launched [{label}] profile={profile}")
            return
        except Exception as e:
            print(f"[Browser] ⚠️  Real profile failed for {label}: {e}")

        # The real profile could not be opened (browser already open / locked
        # profile / newer Chrome versions block the real profile under
        # automation). Fall back to a persistent SIERRA automation profile —
        # accounts logged in here once stay logged in on later sessions too.
        sierra_profile = str(Path.home() / ".sierra_profiles" / self.browser_name)
        Path(sierra_profile).mkdir(parents=True, exist_ok=True)
        print(f"[Browser] Retrying with SIERRA profile: {sierra_profile}")

        try:
            self._context = await engine_obj.launch_persistent_context(sierra_profile, **kwargs)
            self._page = await self._adopt_page()
            print(f"[Browser] ✅ Launched [{label}] with SIERRA profile "
                  f"(sign-ins persist across sessions)")
        except Exception as e2:
            raise RuntimeError(f"Could not launch {self.browser_name}: {e2}") from e2


    async def _get_page(self) -> Page:
        await self._launch()
        # If somehow page got closed, open a fresh one
        if self._page is None or self._page.is_closed():
            self._page = await self._context.new_page()
            await asyncio.sleep(0.2)
        return self._page

    @staticmethod
    async def _verify_input_page(page, expected_url):
        from core.financial_targets import browser_input_reason

        if page.is_closed() or page.url != expected_url:
            raise RuntimeError("The browser page changed. Inspect it again before acting.")
        reason = browser_input_reason(expected_url, await page.title())
        if reason:
            raise RuntimeError(reason)
        if page.is_closed() or page.url != expected_url:
            raise RuntimeError("The browser page changed during verification.")

    async def go_to(self, url: str) -> str:

        url      = _normalize_url(url)
        page     = await self._get_page()
        prev_url = page.url

        async def _do_goto(p: Page) -> str:
            """Attempt navigation and return the resulting URL (may still be blank)."""
            try:
                await p.goto(url, wait_until="domcontentloaded", timeout=30_000)
                await asyncio.sleep(0.3)
            except PlaywrightTimeout:
                pass   # page may have partially loaded — check URL below
            except Exception as e:
                print(f"[Browser] goto exception (non-fatal): {e}")
            return p.url

        result_url = await _do_goto(page)

        if result_url in ("about:blank", "", None, prev_url) and prev_url in ("about:blank", "", None):
            print(f"[Browser] Still blank after goto — retrying on new tab: {url}")
            try:
                new_page   = await self._context.new_page()
                self._page = new_page
                result_url = await _do_goto(new_page)
            except Exception as e:
                print(f"[Browser] New-tab retry failed: {e}")

        if result_url and result_url not in ("about:blank", "", None):
            return f"Opened: {result_url}"
        return f"Could not open: {url}"

    async def search(self, query: str, engine: str = "google") -> str:
        base = _SEARCH_ENGINES.get(engine.lower(), _SEARCH_ENGINES["google"])
        return await self.go_to(base + query.replace(" ", "+"))

    async def _control_snapshot(self, locator):
        return await locator.evaluate("""element => ({
            url: location.href,
            label: (element.getAttribute('aria-label') || element.innerText || element.value || '').trim().slice(0, 240),
            href: element.href || '',
            destination: element.formAction || (element.form && element.form.action) || '',
            form: element.form ? Array.from(element.form.elements)
                .filter(input => !['password', 'hidden', 'file'].includes(input.type))
                .map(input => [input.name, input.value, input.checked]) : [],
            download: element.hasAttribute('download'),
            submits: Boolean(element.form && element.type === 'submit'),
            search: Boolean(element.form && (element.form.role === 'search' || element.form.querySelector('input[type="search"], [role="searchbox"]'))) 
        })""", timeout=5_000)

    async def review_control(self, selector: str, *, attachment: bool = False):
        from core.financial_targets import browser_control_reason

        page = self._page
        if page and not page.is_closed():
            await self._verify_input_page(page, page.url)
            control = page.locator(selector)
            if await control.count() == 1:
                usable = ((await control.get_attribute("type")) == "file"
                          if attachment else await control.is_visible())
                if usable:
                    snapshot = await self._control_snapshot(control)
                    reason = browser_control_reason(snapshot)
                    if reason:
                        raise RuntimeError(reason)
                    return page, snapshot
        return None

    async def execute_reviewed_control(self, page, selector, snapshot, action: str,
                                       filename: str = "", upload=None) -> str:
        from tempfile import TemporaryDirectory
        from core.local_data import DOWNLOADS_DIR
        from core.financial_targets import browser_control_reason

        if page.is_closed() or page.url != snapshot["url"]:
            return "The page changed before confirmation. Review it again."
        await self._verify_input_page(page, snapshot["url"])
        locator = page.locator(selector)
        if await locator.count() != 1 or await self._control_snapshot(locator) != snapshot:
            return "The control or form details changed before confirmation. Review it again."
        await self._verify_input_page(page, snapshot["url"])
        reason = browser_control_reason(snapshot)
        if reason:
            return reason
        if action == "attach_file":
            if not upload or _file_identity(upload[0]) != upload[1]:
                return "The local file changed before confirmation. Review it again."
            await locator.set_input_files(str(upload[0]), timeout=10_000)
            attached = await locator.evaluate(
                "el => [...el.files].map(file => file.name)"
            )
            if upload[0].name not in attached:
                return "The site did not report the file as attached."
            return f"Attached {upload[0].name}. Final form submission is a separate action."

        if action == "download":
            destination = DOWNLOADS_DIR
            destination.mkdir(mode=0o700, parents=True, exist_ok=True)
            async with page.expect_download(timeout=45_000) as pending:
                await locator.click(timeout=8_000)
            download = await pending.value
            with TemporaryDirectory(dir=destination, prefix=".sierra-") as folder:
                temporary = Path(folder) / "file"
                await download.save_as(temporary)
                saved = _publish_download(temporary, destination, filename or download.suggested_filename)
            return f"Download complete: {saved} ({saved.stat().st_size:,} bytes)."

        await locator.click(timeout=8_000)
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=8_000)
        except PlaywrightTimeout:
            pass
        return f"Submit control clicked. Current page: {await page.title()}. Check the site for confirmation."

    async def _click_needs_confirmation(self, locator) -> str:
        import re

        from core.financial_targets import browser_control_reason

        details = await self._control_snapshot(locator)
        reason = browser_control_reason(details)
        if reason:
            return reason
        label = details["label"]
        if details["download"] or re.search(r"\b(download|डाउनलोड)\b", label, re.IGNORECASE):
            return "Use the download action so Sir can confirm before the file is downloaded."
        if ((details["submits"] and not details["search"]
             and not re.search(r"\b(search|next|continue)\b", label, re.IGNORECASE))
                or re.search(r"\b(pay now|place order|book now|confirm booking|confirm payment|submit)\b",
                             label, re.IGNORECASE)):
            return "Use submit_form to show Sir the final review and ask for confirmation."
        return ""

    async def click(self, selector: str = None, text: str = None) -> str:
        page = await self._get_page()
        expected_url = page.url
        await self._verify_input_page(page, expected_url)
        try:
            if not text and not selector:
                return "No selector or text provided."
            locator = (page.get_by_text(text, exact=False) if text else page.locator(selector)).first
            gate = await self._click_needs_confirmation(locator)
            if gate:
                return gate
            await self._verify_input_page(page, expected_url)
            await locator.click(timeout=8_000)
            return f"Clicked: {text or selector}"
        except PlaywrightTimeout:
            return "Element not found (timeout)."
        except Exception as e:
            return f"Click error: {e}"

    async def _focus_editor_line(self, page: Page, line: int, anchor: str = "end") -> str:
        line_num = max(1, int(line))
        at_start = str(anchor or "end").lower().strip() in {"start", "left"}
        return await page.evaluate("""([lineNum, atStart]) => {
            const idx = Math.max(1, Number(lineNum) || 1);
            if (window.monaco && window.monaco.editor && typeof window.monaco.editor.getEditors === 'function') {
                const editors = window.monaco.editor.getEditors();
                if (editors && editors.length > 0) {
                    const ed = editors.find(e => e.hasTextFocus && e.hasTextFocus()) || editors[0];
                    const model = ed.getModel && ed.getModel();
                    const maxLine = model && model.getLineCount ? model.getLineCount() : idx;
                    const targetLine = Math.min(idx, maxLine);
                    const col = atStart ? 1 : (model && model.getLineMaxColumn ? model.getLineMaxColumn(targetLine) : 1);
                    ed.setPosition({ lineNumber: targetLine, column: col });
                    ed.revealLineInCenterIfOutsideViewport && ed.revealLineInCenterIfOutsideViewport(targetLine);
                    ed.focus();
                    return 'monaco:' + targetLine + ':' + col;
                }
            }
            const aceEl = document.querySelector('.ace_editor');
            if (aceEl) {
                const ed = (window.ace && window.ace.edit) ? window.ace.edit(aceEl) : aceEl.env && aceEl.env.editor;
                if (ed && ed.gotoLine) {
                    const len = ed.session ? ed.session.getLength() : idx;
                    const targetLine = Math.min(idx, len);
                    const lineText = ed.session ? ed.session.getLine(targetLine - 1) : '';
                    ed.gotoLine(targetLine, atStart ? 0 : lineText.length, true);
                    ed.focus();
                    return 'ace:' + targetLine;
                }
            }
            const cm5 = document.querySelector('.CodeMirror');
            if (cm5 && cm5.CodeMirror) {
                const cm = cm5.CodeMirror;
                const targetLine = Math.min(idx - 1, Math.max(0, cm.lineCount() - 1));
                const lineText = cm.getLine(targetLine) || '';
                cm.focus();
                cm.setCursor({ line: targetLine, ch: atStart ? 0 : lineText.length });
                return 'cm5:' + (targetLine + 1);
            }
            const cmContent = document.querySelector('.cm-editor .cm-content');
            if (cmContent) {
                const view = cmContent.cmView && cmContent.cmView.view;
                if (view && view.state && view.state.doc) {
                    const targetLine = Math.min(idx, view.state.doc.lines);
                    const lineInfo = view.state.doc.line(targetLine);
                    view.focus();
                    view.dispatch({
                        selection: { anchor: atStart ? lineInfo.from : lineInfo.to },
                        scrollIntoView: true,
                    });
                    return 'cm6:' + targetLine;
                }
                const lines = cmContent.querySelectorAll('.cm-line');
                if (lines.length > 0) {
                    const lineEl = lines[Math.min(idx - 1, lines.length - 1)];
                    lineEl.scrollIntoView({ block: 'center' });
                    cmContent.focus();
                    const range = document.createRange();
                    range.selectNodeContents(lineEl);
                    range.collapse(atStart);
                    const sel = window.getSelection();
                    sel.removeAllRanges();
                    sel.addRange(range);
                    return 'cm6dom:' + Math.min(idx, lines.length);
                }
            }
            const active = document.activeElement;
            const ta = (active && active.tagName === 'TEXTAREA') ? active : document.querySelector('textarea');
            if (ta) {
                const lines = (ta.value || '').split('\\n');
                const targetIdx = Math.min(idx - 1, Math.max(0, lines.length - 1));
                let offset = 0;
                for (let i = 0; i < targetIdx; i++) offset += lines[i].length + 1;
                if (!atStart) offset += lines[targetIdx].length;
                ta.focus();
                ta.setSelectionRange(offset, offset);
                return 'textarea:' + (targetIdx + 1);
            }
            return '';
        }""", [line_num, at_start])

    async def go_to_line(self, line: int, anchor: str = "end") -> str:
        page = await self._get_page()
        expected_url = page.url
        await self._verify_input_page(page, expected_url)
        try:
            hit = await self._focus_editor_line(page, line, anchor=anchor)
            if not hit:
                return "Could not find a supported code editor or textarea on this page."
            return f"Moved cursor to line {int(line)} ({hit})."
        except Exception as e:
            return f"Go to line error: {e}"

    async def replace_line(self, text: str = "", line: int | None = None) -> str:
        page = await self._get_page()
        expected_url = page.url
        await self._verify_input_page(page, expected_url)
        if not text:
            return "Provide replacement text for replace_line."
        try:
            if line is not None:
                hit = await self._focus_editor_line(page, int(line), anchor="end")
                if not hit:
                    return "Could not find a supported code editor or textarea on this page."
            await self._verify_input_page(page, expected_url)
            if _OS == "Darwin":
                await page.keyboard.press("Meta+ArrowRight")
                await page.keyboard.press("Meta+ArrowLeft")
                if text[:1] in (" ", "\t"):
                    await page.keyboard.press("Meta+ArrowLeft")
                await page.keyboard.press("Meta+Shift+ArrowRight")
            else:
                await page.keyboard.press("End")
                await page.keyboard.press("Home")
                if text[:1] in (" ", "\t"):
                    await page.keyboard.press("Home")
                await page.keyboard.press("Shift+End")
            await self._verify_input_page(page, expected_url)
            await page.keyboard.insert_text(text)
            return f"Replaced line{f' {line}' if line is not None else ''}."
        except Exception as e:
            return f"Replace line error: {e}"

    async def type_text(self, selector: str = None, text: str = "",
                        clear_first: bool = True, line: int | None = None,
                        anchor: str = "end") -> str:
        page = await self._get_page()
        expected_url = page.url
        await self._verify_input_page(page, expected_url)
        try:
            if line is not None:
                hit = await self._focus_editor_line(page, int(line), anchor=anchor)
                if not hit:
                    return "Could not find a supported code editor or textarea on this page."
                await self._verify_input_page(page, expected_url)
                await page.keyboard.insert_text(text)
                return "Text typed."

            el = page.locator(selector).first if selector else page.locator(":focus")
            if clear_first:
                await self._verify_input_page(page, expected_url)
                try:
                    await el.clear()
                except Exception:
                    select_all = "Meta+a" if _OS == "Darwin" else "Control+a"
                    await page.keyboard.press(select_all)
                    await page.keyboard.press("Backspace")
            await self._verify_input_page(page, expected_url)
            is_code = (not selector) or any(ch in text for ch in "\n\t(){}[]\"';<>")
            if is_code:
                if selector:
                    await el.focus()
                await page.keyboard.insert_text(text)
            else:
                await el.type(text, delay=50)
            return "Text typed."
        except Exception as e:
            return f"Type error: {e}"

    async def scroll(self, direction: str = "down", amount: int = 500) -> str:
        page = await self._get_page()
        try:
            y = amount if direction == "down" else -amount
            await page.mouse.wheel(0, y)
            return f"Scrolled {direction}."
        except Exception as e:
            return f"Scroll error: {e}"

    async def press(self, key: str) -> str:
        page = await self._get_page()
        expected_url = page.url
        await self._verify_input_page(page, expected_url)
        try:
            if key.casefold() in {"enter", "return", "numpadenter", "space", " "}:
                from core.financial_targets import browser_control_reason

                focused = page.locator(":focus")
                if await focused.count() == 1:
                    reason = browser_control_reason(await self._control_snapshot(focused))
                    if reason:
                        return reason
            if key.casefold() in {"enter", "return", "numpadenter"}:
                submits = await page.evaluate("""() => {
                    const field = document.activeElement;
                    const form = field && field.form;
                    return Boolean(form && field.tagName !== 'TEXTAREA' &&
                        field.type !== 'search' && field.getAttribute('role') !== 'searchbox' &&
                        form.role !== 'search' &&
                        !form.querySelector('input[type="search"], [role="searchbox"]'));
                }""")
                if submits:
                    return "Use submit_form to review and confirm before sending the form."
            await self._verify_input_page(page, expected_url)
            await page.keyboard.press(key)
            return f"Pressed: {key}"
        except Exception as e:
            return f"Key error: {e}"

    async def find_on_page(self, text: str) -> str:
        page = await self._get_page()
        body = await page.locator("body").inner_text(timeout=8_000)
        matches = [line.strip()[:400] for line in body.splitlines()
                   if text.casefold() in line.casefold()]
        return "\n".join(matches[:10]) if matches else f"No page text matched '{text}'."

    async def next_page(self) -> str:
        page = await self._get_page()
        expected_url = page.url
        await self._verify_input_page(page, expected_url)
        before_url = page.url
        before = (await page.locator("body").inner_text(timeout=8_000))[:4000]
        for locator in (
            page.locator("a[rel='next']"),
            page.get_by_role("link", name="Next", exact=True),
            page.get_by_role("button", name="Next", exact=True),
        ):
            if await locator.count() == 1 and await locator.is_visible() and await locator.is_enabled():
                gate = await self._click_needs_confirmation(locator)
                if gate:
                    return gate
                await self._verify_input_page(page, expected_url)
                await locator.click(timeout=8_000)
                for _ in range(8):
                    current = (await page.locator("body").inner_text(timeout=4_000))[:4000]
                    if page.url != before_url or current != before:
                        return f"Next page opened: {page.url}"
                    await page.wait_for_timeout(250)
                return "Clicked Next, but the page change could not be verified."
        return "No unique, available Next control was found."

    async def get_text(self) -> str:
        page = await self._get_page()
        try:
            text = await page.inner_text("body")
            return text[:4_000]
        except Exception as e:
            return f"Could not get page text: {e}"

    async def get_url(self) -> str:
        page = await self._get_page()
        return page.url

    async def fill_form(self, fields: dict) -> str:
        page    = await self._get_page()
        expected_url = page.url
        await self._verify_input_page(page, expected_url)
        results = []
        for selector, value in fields.items():
            try:
                el = page.locator(selector)
                if await el.count() != 1:
                    results.append(f"{selector}: needs a unique match")
                    continue
                tag, field_type, autocomplete = await el.evaluate(
                    "el => [el.tagName, el.type, el.autocomplete || '']"
                )
                if field_type in {"password", "hidden", "file", "submit", "button"} or autocomplete.startswith(("cc-", "one-time-code")):
                    results.append(f"{selector}: please fill this field yourself")
                    continue
                if tag == "SELECT":
                    await self._verify_input_page(page, expected_url)
                    await el.select_option(label=str(value), timeout=4_000)
                elif field_type in {"checkbox", "radio"}:
                    await self._verify_input_page(page, expected_url)
                    await el.set_checked(str(value).lower() in {"true", "yes", "on", "1"}, timeout=4_000)
                else:
                    await self._verify_input_page(page, expected_url)
                    await el.fill(str(value), timeout=4_000)
                results.append(f"{selector}: filled")
            except Exception:
                results.append(f"{selector}: could not fill")
        return ("Form fields: " + "; ".join(results) if results else "No form fields were supplied.")

    async def smart_click(self, description: str) -> str:
        page = await self._get_page()
        expected_url = page.url
        await self._verify_input_page(page, expected_url)
        for locator in (
            *(page.get_by_role(role, name=description, exact=True)
              for role in ("button", "link", "searchbox", "textbox", "menuitem", "tab")),
            page.get_by_text(description, exact=True),
            page.get_by_placeholder(description, exact=True),
        ):
            try:
                if await locator.count() == 1:
                    gate = await self._click_needs_confirmation(locator)
                    if gate:
                        return gate
                    await self._verify_input_page(page, expected_url)
                    await locator.click(timeout=5_000)
                    return f"Clicked: '{description}'"
            except PlaywrightTimeout:
                continue
        return f"No single matching control for '{description}'."

    async def smart_type(self, description: str, text: str) -> str:
        page = await self._get_page()
        expected_url = page.url
        await self._verify_input_page(page, expected_url)
        candidates = [
            ("placeholder", page.get_by_placeholder(description, exact=False)),
            ("label",       page.get_by_label(description, exact=False)),
            ("role",        page.get_by_role("textbox", name=description)),
            ("searchbox",   page.get_by_role("searchbox")),
            ("combobox",    page.get_by_role("combobox", name=description)),
        ]
        for method, loc in candidates:
            try:
                el = loc.first
                if await el.count() == 0:
                    continue
                await self._verify_input_page(page, expected_url)
                await el.clear()
                await self._verify_input_page(page, expected_url)
                await el.type(text, delay=50)
                return f"Typed into ({method}): '{description}'"
            except Exception:
                continue
        return f"Could not find input: '{description}'"

    async def new_tab(self, url: str = "") -> str:
        page = await self._get_page()
        ctx  = page.context
        new  = await ctx.new_page()
        self._page = new
        if url:
            return await self.go_to(url)
        return "New tab opened."

    async def list_tabs(self) -> str:
        if not self._context or not self._context.pages:
            return "No active browser tabs."
        lines = []
        for index, page in enumerate(self._context.pages, 1):
            marker = " (active)" if page == self._page else ""
            try:
                title = await page.title()
            except Exception:
                title = ""
            lines.append(f"{index}{marker}. {title} — {page.url}")
        return "\n".join(lines)

    async def operate_tab(self, index: int, action: str, expected_url: str = "") -> str:
        pages = self._context.pages if self._context else []
        if not 1 <= index <= len(pages):
            return "That browser tab number does not exist."
        page = pages[index - 1]
        if expected_url and expected_url != page.url:
            return "The tab changed. List tabs again before acting."
        if action == "select_tab":
            await page.bring_to_front()
            self._page = page
            return f"Selected tab {index}: {page.url}"
        await page.close()
        if not page.is_closed():
            return "Tab closure could not be verified."
        if self._page == page:
            remaining = self._context.pages
            self._page = remaining[-1] if remaining else None
        return f"Closed tab {index}."

    async def close_tab(self) -> str:
        page = self._page
        if (not page or page.is_closed()) and self._context and self._context.pages:
            page = self._context.pages[-1]
        if page and not page.is_closed():
            ctx   = page.context
            await page.close()
            pages = ctx.pages
            self._page = pages[-1] if pages else None
            return "Tab closed."
        return "No active tab to close."

    async def screenshot(self, path: str = None) -> str:
        from core.screen_privacy import access

        ticket = access.ticket()
        try:
            access.require(ticket)
            page = await self._get_page()
            save_path = path or str(Path.home() / "Desktop" / "sierra_screenshot.png")
            access.require(ticket)
            image = await page.screenshot(type="jpeg" if Path(save_path).suffix.lower() in {".jpg", ".jpeg"} else "png",
                                          full_page=False)
            access.require(ticket)
            Path(save_path).write_bytes(image)
            return f"Screenshot saved: {save_path}"
        except Exception as e:
            return f"Screenshot error: {e}"

    async def back(self) -> str:
        page = await self._get_page()
        try:
            await page.go_back(timeout=10_000)
            return f"Navigated back: {page.url}"
        except Exception as e:
            return f"Back error: {e}"

    async def forward(self) -> str:
        page = await self._get_page()
        try:
            await page.go_forward(timeout=10_000)
            return f"Navigated forward: {page.url}"
        except Exception as e:
            return f"Forward error: {e}"

    async def reload(self) -> str:
        page = await self._get_page()
        try:
            await page.reload(timeout=15_000)
            return f"Page reloaded: {page.url}"
        except Exception as e:
            return f"Reload error: {e}"

    async def close_browser(self) -> str:
        await self._async_close()
        return f"{self.browser_name} closed."

class _SessionRegistry:
    """Manages all active browser sessions."""

    def __init__(self):
        self._sessions:        dict[str, _BrowserSession] = {}
        self._active_browser:  str                        = ""
        self._lock             = threading.Lock()
        self._last_native_url: str                        = ""

    def has(self, browser_name: str | None = None) -> bool:
        """Is there an active automation session for this browser (or any)?"""
        with self._lock:
            if not browser_name:
                return bool(self._sessions)
            name = _ALIASES.get(browser_name.lower().strip(), browser_name.lower().strip())
            return name in self._sessions

    def note_native_url(self, url: str) -> None:
        self._last_native_url = url

    def pop_native_url(self) -> str:
        """Returns the last natively-opened URL once (consumed to avoid repeats)."""
        url, self._last_native_url = self._last_native_url, ""
        return url

    def _get_or_create(self, browser_name: str) -> _BrowserSession:
        with self._lock:
            if browser_name not in self._sessions:
                sess = _BrowserSession(browser_name)
                sess.start()
                self._sessions[browser_name] = sess
                print(f"[Registry] New session: {browser_name}")
            return self._sessions[browser_name]

    def get(self, browser_name: str | None = None) -> _BrowserSession:
        if not browser_name:
            browser_name = self._active_browser or _detect_default_browser()
        browser_name = _ALIASES.get(browser_name.lower().strip(), browser_name.lower().strip())
        sess = self._get_or_create(browser_name)
        self._active_browser = browser_name
        return sess

    def switch(self, browser_name: str) -> str:
        browser_name = _ALIASES.get(browser_name.lower().strip(), browser_name.lower().strip())
        self._get_or_create(browser_name)
        self._active_browser = browser_name
        return f"Active browser → {browser_name}"

    def close_one(self, browser_name: str) -> str:
        with self._lock:
            sess = self._sessions.pop(browser_name, None)
        if sess:
            sess.close()
            if self._active_browser == browser_name:
                self._active_browser = ""
            return f"{browser_name} closed."
        return f"No active session for: {browser_name}"

    def close_all(self) -> str:
        with self._lock:
            names    = list(self._sessions.keys())
            sessions = list(self._sessions.values())
            self._sessions.clear()
            self._active_browser = ""
        for s in sessions:
            try:
                s.close()
            except Exception:
                pass
        return "All browsers closed: " + (", ".join(names) if names else "none")

    def list_sessions(self) -> str:
        with self._lock:
            if not self._sessions:
                return "No active browser sessions."
            lines = []
            for name in self._sessions:
                marker = " ◀ active" if name == self._active_browser else ""
                lines.append(f"  • {name}{marker}")
            return "Open browsers:\n" + "\n".join(lines)


_registry = _SessionRegistry()

def _download_direct(url: str, filename: str = "") -> str:
    from email.message import Message
    from tempfile import NamedTemporaryFile
    from urllib.parse import unquote, urlsplit
    import requests
    from core.local_data import DOWNLOADS_DIR

    destination = DOWNLOADS_DIR
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    with requests.get(url, stream=True, timeout=(10, 45)) as response:
        response.raise_for_status()
        headers = Message()
        headers["Content-Disposition"] = response.headers.get("Content-Disposition", "")
        filename = filename or headers.get_filename() or Path(unquote(urlsplit(response.url).path)).name or "download"
        with NamedTemporaryFile(dir=destination, prefix=".sierra-", delete=False) as temporary:
            temporary_path = Path(temporary.name)
            try:
                for chunk in response.iter_content(65536):
                    temporary.write(chunk)
                temporary.close()
                saved = _publish_download(temporary_path, destination, filename)
            finally:
                temporary_path.unlink(missing_ok=True)
    return f"Download complete: {saved} ({saved.stat().st_size:,} bytes)."


def _publish_download(temporary: Path, directory: Path, suggested_name: str) -> Path:
    # Publish without replacing a file that already exists, even if another
    # download finished between choosing the name and creating it.
    name = Path(suggested_name.replace("\\", "/")).name.strip()
    original = Path(name if name not in {"", ".", ".."} else "download")
    for index in range(1000):
        target = directory / (original.name if index == 0 else f"{original.stem} ({index}){original.suffix}")
        try:
            os.link(temporary, target)
            return target
        except FileExistsError:
            continue
    raise RuntimeError("Could not pick a unique filename for the download.")


def _file_identity(path: Path) -> tuple[int, int, int, int]:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _confirmed_browser_action(params: dict, browser: str | None) -> str:
    from urllib.parse import urlsplit
    from core import confirm

    action = params["action"]
    url = str(params.get("url") or "").strip()
    selector = str(params.get("selector") or "").strip()
    review = str(params.get("review") or "").strip()
    from actions.file_controller import _is_safe_path, _resolve_path
    from core.local_data import DOWNLOADS_DIR

    destination = DOWNLOADS_DIR
    filename = str(params.get("filename") or "").strip()
    upload = None
    if action == "download":
        if not _is_safe_path(destination) or (destination.exists() and not destination.is_dir()):
            return "Could not use the Sierra Data Downloads folder."
        if filename and (filename in {".", ".."} or "/" in filename or "\\" in filename):
            return "Enter only the filename, without any folder components."
    if action == "attach_file":
        if not params.get("file_path"):
            return "Provide the exact local file you want to attach."
        path = _resolve_path(params["file_path"]).resolve()
        if not _is_safe_path(path) or not path.is_file():
            return "The attachment must be an existing file inside your home directory."
        upload = (path, _file_identity(path))

    if action == "download" and url:
        try:
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                    or parsed.password):
                return "Provide an HTTPS download link without embedded credentials."
        except ValueError:
            return "That download URL is invalid."
        return confirm.request("browser-download", "Download file",
                               f"Source: {parsed.hostname}{parsed.path[:220]}\nFolder: {destination}\nFilename: {filename or 'From the server'}",
                               lambda: _download_direct(url, filename))
    if not selector:
        return "Provide the exact download or submit control on the current browser page."
    if action == "submit_form" and not review:
        return "Provide a review summary with the final details, including price for bookings or purchases."
    if not _registry.has(browser):
        return "Open the form in a Sierra browser automation session first, or provide the direct HTTPS download link."

    session = _registry.get(browser)
    state = session.run(session.review_control(selector, attachment=action == "attach_file"), timeout=12)
    if not state:
        return "The current browser page or requested control could not be uniquely identified."
    page, snapshot = state
    detail = f"Site: {urlsplit(page.url).hostname or page.url}\nControl: {snapshot['label'] or selector}"
    if action == "submit_form":
        detail += f"\nReview: {review[:900]}"
    elif action == "download":
        detail += f"\nFolder: {destination}\nFilename: {filename or 'From the website'}"
    else:
        detail += f"\nFile: {upload[0].name} ({upload[1][2]:,} bytes)"

    title = {"download": "Download file", "submit_form": "Submit form or booking",
             "attach_file": "Attach local file"}[action]

    def execute():
        return session.run(session.execute_reviewed_control(page, selector, snapshot, action, filename, upload), timeout=105)

    return confirm.request(f"browser-{action}", title, detail, execute)


def browser_control(
    parameters:    dict = None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params  = parameters or {}
    action  = params.get("action", "").lower().strip()
    browser = params.get("browser", "").lower().strip() or None
    result  = "Unknown action."

    if action in ("download", "submit_form", "attach_file"):
        try:
            return _confirmed_browser_action({**params, "action": action}, browser)
        except (OSError, RuntimeError, TimeoutError, PlaywrightTimeout) as exc:
            return f"Could not prepare the confirmed browser action: {exc}"

    if action == "switch":
        target = browser or params.get("target", "").lower().strip()
        result = _registry.switch(target) if target else "Please specify a browser."
        _log(player, result)
        return result

    if action == "list_browsers":
        result = _registry.list_sessions()
        _log(player, result)
        return result

    if action == "close_all":
        result = _registry.close_all()
        _log(player, result)
        return result

    if action == "close":
        target = browser or _registry._active_browser
        result = _registry.close_one(target) if target else "No browser specified."
        _log(player, result)
        return result

    # ── Navigation is ALWAYS native ──────────────────────────────────────────
    # go_to / search / new_tab open the site in the user's own browser —
    # their own profile, logged-in accounts and start page; exactly as if the
    # user had opened it themselves. A controlled window with about:blank never
    # opens here. The only exception: if an automation flow is already running,
    # navigation continues in that window (so multi-step tasks aren't split).
    if action in ("go_to", "search", "new_tab"):
        if _OS == "Darwin":
            from core.x_personal import normalize_x_url

            raw_x = params.get("query" if action == "search" else "url", "")
            if action != "search" or str(params.get("engine", "")).casefold() in {"x", "twitter"}:
                destination = normalize_x_url(raw_x)
                if destination or (action == "search" and raw_x):
                    from actions.x_personal import manual_handoff, manual_url_handoff

                    answer = (manual_url_handoff(destination) if destination else
                              manual_handoff("search", query=raw_x))
                    return answer["message"]
        background = _OS == "Darwin" and params.get("background") is True
        if _registry.has(browser) and not background:
            sess = _registry.get(browser)
            try:
                if action == "search":
                    result = sess.run(sess.search(params.get("query", ""),
                                                  params.get("engine", "google")))
                elif action == "new_tab":
                    result = sess.run(sess.new_tab(params.get("url", "")))
                else:
                    result = sess.run(sess.go_to(params.get("url", "")))
            except concurrent.futures.TimeoutError:
                result = f"Browser action '{action}' timed out (60s)."
            except Exception as e:
                result = f"Browser error ({action}): {e}"
            _log(player, result)
            return result

        if action == "search":
            base    = _SEARCH_ENGINES.get(params.get("engine", "google").lower(),
                                          _SEARCH_ENGINES["google"])
            nav_url = base + params.get("query", "").replace(" ", "+")
        else:
            nav_url = params.get("url", "").strip()

        result = _open_native(nav_url, browser, background=background)
        if result.startswith("Opened") and nav_url and not background:
            _registry.note_native_url(_normalize_url(nav_url))
        _log(player, result)
        return result

    if action in ("mute_tab", "unmute_tab"):
        tab_index = params.get("tab_index")
        if type(tab_index) is not int or tab_index < 1 or not params.get("expected_url"):
            return "List tabs and pass the exact URL and number of the tab to mute."
        muted = "true" if action == "mute_tab" else "false"
        script = """(() => {
            const media = [...document.querySelectorAll("video, audio")];
            if (!media.length) return "No audio or video player was found in this tab.";
            for (const player of media) player.muted = MUTED;
            return media.every(player => player.muted === MUTED)
                ? "Audio and video players updated in this tab."
                : "Could not verify the player volume change.";
        })()""".replace("MUTED", muted)
        try:
            result = _native_mac_tab("evaluate_index", browser, str(tab_index), params["expected_url"], script)
            if result:
                return result
            if _registry.has(browser):
                session = _registry.get(browser)

                async def apply():
                    pages = session._context.pages if session._context else []
                    if not 1 <= tab_index <= len(pages):
                        return "That browser tab number does not exist."
                    page = pages[tab_index - 1]
                    if page.url != params["expected_url"]:
                        return "The tab changed. List tabs again before muting."
                    return await page.evaluate(script)

                return session.run(apply(), timeout=12)
        except (OSError, RuntimeError, TimeoutError, subprocess.SubprocessError):
            return "The browser did not permit access to that tab's media controls."
        return "No controllable browser window was found."

    if action in ("list_tabs", "find_tab", "select_tab") or (action == "close_tab" and "tab_index" in params):
        tab_index = params.get("tab_index")
        if action not in ("list_tabs", "find_tab") and (type(tab_index) is not int or tab_index < 1):
            return "Please specify a tab number starting from 1."
        expected_url = params.get("expected_url") or ""
        native_action = {"close_tab": "close_index", "find_tab": "list_tabs"}.get(action, action)
        text = str(params.get("text") or "").strip().casefold()
        if action == "find_tab" and not text:
            return "Specify a title or URL to find."

        def filter_tabs(result):
            if action == "find_tab":
                return "\n".join(line for line in result.splitlines() if text in line.casefold()) or "No matching open tab."
            return result
        try:
            result = _native_mac_tab(native_action, browser, str(tab_index or ""), expected_url)
            if result:
                return filter_tabs(result)
            if _registry.has(browser):
                session = _registry.get(browser)
                if action in ("list_tabs", "find_tab"):
                    return filter_tabs(session.run(session.list_tabs()))
                return session.run(session.operate_tab(tab_index, action, expected_url))
        except (OSError, RuntimeError, TimeoutError, subprocess.TimeoutExpired):
            return "Could not complete the tab request. Check browser Automation permissions and list tabs again."
        return "No controllable browser window found. Bring the browser to the front or name it explicitly."

    if action in ("close_tab", "get_url"):
        try:
            result = _native_mac_tab("close" if action == "close_tab" else "url", browser)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            if not _registry.has(browser):
                result = f"Could not access the active browser tab. Check macOS Automation permissions. ({exc})"
                _log(player, result)
                return result
            result = None
        if result:
            _log(player, result)
            return result
        if action == "close_tab" and not _registry.has(browser):
            return "No controllable browser tab found. Bring the browser to the front or name it explicitly."

    # ── Interactive actions (click/type/read…) ───────────────────────────────
    # These require a physically controllable browser; the automation window
    # only opens here, and as soon as it opens it goes to the user's last
    # navigated page — it doesn't sit on a blank page.
    try:
        sess = _registry.get(browser)
    except Exception as e:
        result = f"Could not start browser session: {e}"
        _log(player, result)
        return result

    try:
        last = _registry.pop_native_url()
        if last:
            try:
                sess.run(sess.go_to(last))
            except Exception as e:
                print(f"[Browser] Could not resume last page ({last}): {e}")

        if action == "click":
            result = sess.run(sess.click(params.get("selector"), params.get("text")))
        elif action == "type":
            selector = params.get("selector")
            clear_first = params.get("clear_first")
            if clear_first is None:
                clear_first = bool(selector) and params.get("line") is None
            line = params.get("line")
            result = sess.run(sess.type_text(
                selector,
                params.get("text", ""),
                bool(clear_first),
                line=int(line) if line is not None else None,
                anchor=params.get("anchor", "end"),
            ))
        elif action == "go_to_line":
            result = sess.run(sess.go_to_line(
                int(params.get("line", 1)),
                anchor=params.get("anchor", "end"),
            ))
        elif action == "replace_line":
            line = params.get("line")
            result = sess.run(sess.replace_line(
                params.get("text", ""),
                line=int(line) if line is not None else None,
            ))
        elif action == "scroll":
            result = sess.run(sess.scroll(params.get("direction", "down"), int(params.get("amount", 500))))
        elif action == "fill_form":
            fields = params.get("fields") or {
                field["selector"]: field["value"] for field in params.get("field_entries", [])
                if isinstance(field, dict) and "selector" in field and "value" in field
            }
            result = sess.run(sess.fill_form(fields))
        elif action == "smart_click":
            result = sess.run(sess.smart_click(params.get("description", "")))
        elif action == "smart_type":
            result = sess.run(sess.smart_type(params.get("description", ""), params.get("text", "")))
        elif action == "find_on_page":
            text = str(params.get("text", "")).strip()
            result = sess.run(sess.find_on_page(text)) if text else "Specify what to look for."
        elif action == "next_page":
            result = sess.run(sess.next_page())
        elif action == "get_text":
            result = sess.run(sess.get_text())
        elif action == "get_url":
            result = sess.run(sess.get_url())
        elif action == "press":
            result = sess.run(sess.press(params.get("key", "Enter")))
        elif action == "close_tab":
            result = sess.run(sess.close_tab())
        elif action == "screenshot":
            result = sess.run(sess.screenshot(params.get("path")))
        elif action == "back":
            result = sess.run(sess.back())
        elif action == "forward":
            result = sess.run(sess.forward())
        elif action == "reload":
            result = sess.run(sess.reload())
        else:
            result = f"Unknown browser action: '{action}'"

    except concurrent.futures.TimeoutError:
        result = f"Browser action '{action}' timed out (60s)."
    except Exception as e:
        result = f"Browser error ({action}): {e}"

    _log(player, result)
    return result


def _log(player, text: str):
    short = str(text)[:80]
    print(f"[Browser] {short}")
    if player:
        player.write_log(f"[browser] {short[:60]}")


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "browser_control",
    "description": "Controls any web browser. Use for opening websites, navigation, and follow-up requests in the current site. For a social profile without an exact @username, use web_search to identify the matching profile first, then navigate here to its exact URL; never guess a username. Simple open/search requests launch the user's own browser normally (their real profile and logged-in accounts); interactive actions attach an automation browser. Always pass `browser` when specified. Multiple browsers can run simultaneously.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "go_to | search | download | attach_file | submit_form | find_on_page | next_page | click | type | go_to_line | replace_line | scroll | fill_form | smart_click | smart_type | get_text | get_url | press | new_tab | list_tabs | find_tab | select_tab | close_tab | mute_tab | unmute_tab | screenshot | back | forward | reload | switch | list_browsers | close | close_all"
            },
            "tab_index": {
                "type": "INTEGER",
                "description": "One-based tab number for select_tab or to close a specific tab. Omit for active-tab close."
            },
            "expected_url": {
                "type": "STRING",
                "description": "Exact URL from list_tabs when referring back to a previously listed tab."
            },
            "background": {
                "type": "BOOLEAN",
                "description": "On macOS, open a search or page without taking app focus. Use for background work."
            },
            "browser": {
                "type": "STRING",
                "description": "Target browser: chrome | edge | firefox | opera | operagx | brave | vivaldi | safari. Omit to use the currently active browser."
            },
            "url": {
                "type": "STRING",
                "description": "URL for go_to / new_tab action"
            },
            "query": {
                "type": "STRING",
                "description": "Search query for search action"
            },
            "engine": {
                "type": "STRING",
                "description": "Search engine: google | bing | duckduckgo | yandex (default: google)"
            },
            "filename": {"type": "STRING", "description": "Optional filename. Downloads are saved in Desktop/Sierra Data/Downloads."},
            "file_path": {"type": "STRING", "description": "Exact local file path for attach_file."},
            "field_entries": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "selector": {"type": "STRING"},
                        "value": {"type": "STRING", "description": "Text, visible option label, or true/false for a checkbox."},
                    },
                    "required": ["selector", "value"],
                },
            },
            "review": {
                "type": "STRING",
                "description": "Final details shown to the user before submit_form, including price, currency, route/date, and fare terms if applicable."
            },
            "selector": {
                "type": "STRING",
                "description": "CSS selector for click/type"
            },
            "text": {
                "type": "STRING",
                "description": "Text to click, type, or write in replace_line"
            },
            "line": {
                "type": "INTEGER",
                "description": "1-based line number for go_to_line, replace_line, or type in a web code editor/textarea."
            },
            "anchor": {
                "type": "STRING",
                "enum": ["start", "end"],
                "description": "Cursor placement on the line for go_to_line or type with line: start or end (default)."
            },
            "description": {
                "type": "STRING",
                "description": "Element description for smart_click/smart_type"
            },
            "direction": {
                "type": "STRING",
                "description": "up | down for scroll"
            },
            "amount": {
                "type": "INTEGER",
                "description": "Scroll amount in pixels (default: 500)"
            },
            "key": {
                "type": "STRING",
                "description": "Key name for press action (e.g. Enter, Escape, F5)"
            },
            "path": {
                "type": "STRING",
                "description": "Save path for screenshot"
            },
            "incognito": {
                "type": "BOOLEAN",
                "description": "Open in private/incognito mode"
            },
            "clear_first": {
                "type": "BOOLEAN",
                "description": "Clear field before typing (default: true when selector is given, false at current focus or with line)"
            }
        },
        "required": [
            "action"
        ]
    },
    "handler": browser_control,
}
