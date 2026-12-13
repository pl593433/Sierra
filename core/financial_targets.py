"""Destination verification for interactive desktop and browser input."""
from dataclasses import dataclass
import re
from urllib.parse import urljoin, urlsplit

from core.financial_policy import DENIED, denial

# Raw macOS input is intentionally constrained. Browsers get their own verified
# page path, and native apps without an approved bundle ID require manual input.
_NATIVE_APPS = frozenset({
    "com.apple.finder", "com.apple.notes", "com.apple.textedit", "com.apple.preview",
    "com.apple.calculator", "com.apple.iwork.pages", "com.apple.iwork.numbers",
    "com.apple.iwork.keynote", "com.apple.mail", "com.apple.reminders",
    "com.apple.ical", "com.apple.messages", "com.apple.systempreferences",
    "com.microsoft.vscode", "com.microsoft.word", "com.microsoft.excel",
    "com.microsoft.powerpoint", "com.apple.dt.xcode", "net.whatsapp.whatsapp",
    "ru.keepcoder.telegram", "org.telegram.desktop", "com.tinyspeck.slackmacgap",
})
_BROKER_DOMAINS = frozenset({
    "fyers.in", "zerodha.com", "upstox.com", "groww.in", "dhan.co",
    "angelone.in", "interactivebrokers.com", "binance.com", "binance.us",
    "coinbase.com", "schwab.com", "fidelity.com", "robinhood.com", "webull.com",
    "kraken.com", "bybit.com", "okx.com", "metatrader5.com", "tradingview.com",
})
_BROKER_LABEL = re.compile(
    r"\b(?:broker(?:age)?|trading panel|order entry|trade ticket|live orders?|"
    r"trade confirmation|fyers|zerodha|upstox|interactive brokers|binance|coinbase|"
    r"robinhood|webull|metatrader|tradingview|withdraw funds|transfer funds)\b", re.I,
)
_EMBEDDED_SHELL = re.compile(r"\b(?:integrated terminal|debug console|terminal panel|shell session)\b", re.I)
_UNVERIFIED = "Sierra could not verify a permitted input target. Use the app manually or use its dedicated Sierra tool."


def broker_url(url):
    try:
        hostname = (urlsplit(url).hostname or "").rstrip(".").casefold()
    except (TypeError, ValueError):
        return False
    return any(hostname == name or hostname.endswith("." + name) for name in _BROKER_DOMAINS)


def browser_input_reason(url, title=""):
    try:
        parts = urlsplit(url)
        if (parts.scheme not in {"https", "http"} or not parts.hostname
                or parts.username is not None or parts.password is not None):
            return _UNVERIFIED
    except (TypeError, ValueError):
        return _UNVERIFIED
    if broker_url(url) or _BROKER_LABEL.search(title or ""):
        return DENIED
    return None


def browser_control_reason(snapshot):
    """Check the actual link or form destination resolved by DOM inspection."""
    url = snapshot.get("url", "")
    label = snapshot.get("label", "")
    reason = browser_input_reason(url, label)
    if reason:
        return reason
    if denial("browser_control", {"control": label, "form": snapshot.get("form", [])}):
        return DENIED
    for key in ("href", "destination"):
        raw = snapshot.get(key)
        if not raw:
            continue
        try:
            target = urljoin(url, raw)
            scheme = urlsplit(target).scheme
        except (TypeError, ValueError):
            return _UNVERIFIED
        if scheme not in {"http", "https"}:
            return _UNVERIFIED
        reason = browser_input_reason(target, label)
        if reason:
            return reason
    return None


def native_input_reason(bundle_id, label=""):
    if _BROKER_LABEL.search(str(label)) or broker_url(str(label)):
        return DENIED
    if str(bundle_id).casefold() not in _NATIVE_APPS:
        return _UNVERIFIED
    return None


@dataclass(frozen=True)
class MacInputTarget:
    pid: int
    bundle: str
    window: int


def mac_input_target(point=None):
    """Identify the foreground window and, for a click, verify point ownership."""
    from AppKit import NSWorkspace
    import Quartz

    workspace = NSWorkspace.sharedWorkspace()
    app = workspace.frontmostApplication()
    if app is None:
        raise RuntimeError(_UNVERIFIED)
    pid = app.processIdentifier()
    bundle = str(app.bundleIdentifier() or "")
    reason = native_input_reason(bundle, app.localizedName() or "")
    if reason:
        raise RuntimeError(reason)
    windows = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
        Quartz.kCGNullWindowID,
    )
    for info in windows or ():
        if info.get("kCGWindowLayer") != 0 or not info.get("kCGWindowNumber"):
            continue
        if point is not None:
            bounds = info.get("kCGWindowBounds", {})
            try:
                x, y = point
                if not (bounds["X"] <= x < bounds["X"] + bounds["Width"]
                        and bounds["Y"] <= y < bounds["Y"] + bounds["Height"]):
                    continue
            except (KeyError, TypeError):
                continue
        elif info.get("kCGWindowOwnerPID") != pid:
            continue
        if info.get("kCGWindowOwnerPID") != pid:
            raise RuntimeError(_UNVERIFIED)
        reason = native_input_reason(bundle, info.get("kCGWindowName", ""))
        if reason:
            raise RuntimeError(reason)
        _verify_mac_control(pid, bundle, point)
        return MacInputTarget(pid, bundle, info["kCGWindowNumber"])
    raise RuntimeError(_UNVERIFIED)


def _verify_mac_control(pid, bundle, point):
    """Match hit-tested controls to the window's owning process."""
    import ApplicationServices as ax

    def attr(node, key):
        status, value = ax.AXUIElementCopyAttributeValue(node, key, None)
        return value if status == ax.kAXErrorSuccess else None

    if point is not None:
        root = ax.AXUIElementCreateSystemWide()
        status, node = ax.AXUIElementCopyElementAtPosition(root, *point, None)
        if status != ax.kAXErrorSuccess or node is None:
            raise RuntimeError(_UNVERIFIED)
    else:
        root = ax.AXUIElementCreateApplication(pid)
        node = attr(root, "AXFocusedUIElement")
        if node is None:
            if bundle.casefold() in {"com.microsoft.vscode", "com.apple.dt.xcode"}:
                raise RuntimeError(_UNVERIFIED)
            return
    status, owner = ax.AXUIElementGetPid(node, None)
    if status != ax.kAXErrorSuccess or owner != pid:
        raise RuntimeError(_UNVERIFIED)
    for _ in range(8):
        title = " ".join(str(attr(node, key) or "") for key in ("AXTitle", "AXDescription"))
        reason = native_input_reason(bundle, title)
        if reason or _EMBEDDED_SHELL.search(title):
            raise RuntimeError(reason or _UNVERIFIED)
        node = attr(node, "AXParent")
        if node is None:
            break
