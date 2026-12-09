"""Operate the official macOS WhatsApp app using its accessibility controls."""

from contextlib import contextmanager
import re
import subprocess
import sys
from threading import RLock
import time

from actions.mac_app_control import _attribute, _children, _describe
from core.background_tasks import checkpoint

BUNDLE = "net.whatsapp.WhatsApp"
SEARCH = "TokenizedSearchBar_TextView"
CHAT_LIST = "ChatListView_TableView"
HEADER = "NavigationBar_HeaderViewButton"
HISTORY = "ChatMessagesTableView"
BUBBLE = "WAMessageBubbleTableViewCell"
COMPOSER = "ChatBar_ComposerTextView"
LOCK = RLock()
DIRECTION_MARKS = dict.fromkeys(map(ord, "\u200e\u200f\u202a\u202b\u202c\u2066\u2067\u2068\u2069"))


class WhatsAppError(Exception):
    pass


class ForegroundRequired(WhatsAppError):
    pass


def application_status():
    if sys.platform != "darwin":
        return {"installed": False, "platform": sys.platform}
    import ApplicationServices as ax
    from AppKit import NSWorkspace, NSBundle

    workspace = NSWorkspace.sharedWorkspace()
    application = workspace.URLForApplicationWithBundleIdentifier_(BUNDLE)
    app = next((item for item in workspace.runningApplications() if item.bundleIdentifier() == BUNDLE), None)
    bundle = NSBundle.bundleWithURL_(application) if application else None
    info = bundle.infoDictionary() if bundle else {}
    result = {
        "installed": bool(application), "version": str(info.get("CFBundleShortVersionString", "")),
        "running": app is not None, "accessibility": bool(ax.AXIsProcessTrusted()),
        "windows": None, "accessible_window": False, "account": "unknown",
    }
    if app is not None and result["accessibility"]:
        desktop = Desktop()
        result["windows"] = len(desktop.attr(desktop.root, "AXWindows") or ())
        result["accessible_window"] = desktop.window() is not None
        if desktop.by_id(CHAT_LIST) is not None or desktop.by_id(COMPOSER) is not None:
            result["account"] = "linked interface visible"
    return result


def launch_background():
    if sys.platform != "darwin":
        raise WhatsAppError("The official macOS app is required.")
    from AppKit import NSWorkspace

    workspace = NSWorkspace.sharedWorkspace()
    before = workspace.frontmostApplication()
    before_pid = before.processIdentifier() if before is not None else None
    launched = subprocess.run(
        ["/usr/bin/open", "-g", "-j", "-b", BUNDLE], capture_output=True, timeout=8,
    )
    if launched.returncode:
        raise WhatsAppError("WhatsApp could not launch. Verify that the official Mac app is installed.")
    Desktop.wait_for(
        lambda: any(app.bundleIdentifier() == BUNDLE for app in workspace.runningApplications()),
        "WhatsApp did not start in the background.",
    )
    after = workspace.frontmostApplication()
    if (after.processIdentifier() if after is not None else None) != before_pid:
        raise WhatsAppError("The active application changed during launch. A background launch could not be verified.")
    return "WhatsApp is running and foreground focus was preserved."


@contextmanager
def foreground_session(*, restore=True):
    import Quartz
    from AppKit import NSWorkspace

    workspace = NSWorkspace.sharedWorkspace()
    previous = workspace.frontmostApplication()
    if previous is not None and previous.bundleIdentifier() != BUNDLE:
        # Delay briefly after approval so a click or keypress used to approve
        # does not get mistaken for interference with an ongoing task.
        time.sleep(0.6)
        last_input = min(Quartz.CGEventSourceSecondsSinceLastEventType(
            Quartz.kCGEventSourceStateHIDSystemState, kind,
        ) for kind in (Quartz.kCGEventKeyDown, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventMouseMoved))
        if last_input < 0.35:
            raise WhatsAppError("You are still using the keyboard or mouse. Request the foreground operation again when ready.")
    checkpoint("Opening WhatsApp with foreground approval")
    desktop = None
    try:
        desktop = Desktop(activate=True)
        yield desktop
    finally:
        active = workspace.frontmostApplication()
        if (restore and previous is not None and previous.bundleIdentifier() != BUNDLE
                and active is not None and active.bundleIdentifier() == BUNDLE
                and not previous.isTerminated()):
            previous.activateWithOptions_(0)


def clean(text):
    return str(text or "").translate(DIRECTION_MARKS).strip()


def chat_name(text):
    return re.sub(r",\s*\d+\s+unread messages?$", "", clean(text), flags=re.I).strip()


class Desktop:
    def __init__(self, *, activate=False):
        if sys.platform != "darwin":
            raise WhatsAppError("WhatsApp Personal chat access is supported on macOS.")
        import ApplicationServices as ax
        from AppKit import NSWorkspace
        import Quartz

        self.ax = ax
        self.quartz = Quartz
        self.workspace = NSWorkspace.sharedWorkspace()
        if not ax.AXIsProcessTrusted():
            raise WhatsAppError("Allow Sierra or its launcher in macOS Privacy & Security → Accessibility.")
        self.authorized_foreground = activate
        active_app = self.workspace.frontmostApplication()
        already_active = active_app is not None and active_app.bundleIdentifier() == BUNDLE
        if activate and not already_active:
            location = self.workspace.URLForApplicationWithBundleIdentifier_(BUNDLE)
            if location is None:
                raise WhatsAppError("Install the official WhatsApp app for Mac and link your account first.")
            code = subprocess.run(
                ["/usr/bin/open", "-a", str(location.path())], capture_output=True, timeout=8,
            ).returncode
            if code:
                raise WhatsAppError("WhatsApp could not open. Check the official WhatsApp installation.")

        def running_pid():
            front = self.workspace.frontmostApplication()
            if front is not None and front.bundleIdentifier() == BUNDLE:
                return front.processIdentifier()
            return next((app.processIdentifier() for app in self.workspace.runningApplications()
                         if app.bundleIdentifier() == BUNDLE and not app.isTerminated()), None)

        self.pid = self.wait_for(running_pid, "WhatsApp is not running.") if activate else running_pid()
        if self.pid is None:
            raise ForegroundRequired("WhatsApp is not running. It can be opened after authorization.")
        self.root = ax.AXUIElementCreateApplication(self.pid)
        ax.AXUIElementSetMessagingTimeout(self.root, 0.35)
        if activate:
            app = next(item for item in self.workspace.runningApplications()
                       if item.processIdentifier() == self.pid)
            if app.isHidden():
                app.unhide()
            if not self.foreground():
                app.activateWithOptions_(0)
            self.wait_for(self.foreground, "macOS did not activate WhatsApp. Open its window before retrying.", seconds=7)
            self.wait_for(self.window, "Open the WhatsApp window and complete Linked Devices setup if prompted.", seconds=7)

    @staticmethod
    def wait_for(check, message, seconds=4):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            checkpoint("Checking WhatsApp accessibility controls")
            value = check()
            if value:
                return value
            time.sleep(0.1)
        raise WhatsAppError(message)

    def attr(self, item, key):
        return _attribute(self.ax, item, key) if item is not None else None

    def label(self, item):
        description = _describe(self.ax, item)
        return clean(description[1]) if description else ""

    def window(self):
        windows = self.attr(self.root, "AXWindows") or ()
        return windows[0] if len(windows) == 1 else self.attr(self.root, "AXFocusedWindow")

    def walk(self, root=None):
        initial = root if root is not None else self.window()
        stack = [(initial, 0)] if initial is not None else []
        visited = 0
        while stack and visited < 650:
            node, depth = stack.pop()
            visited += 1
            yield node
            if depth < 15:
                stack.extend((child, depth + 1) for child in reversed(_children(self.ax, node)))

    def by_id(self, identifier):
        return next((node for node in self.walk() if self.attr(node, "AXIdentifier") == identifier), None)

    def foreground(self):
        app = self.workspace.frontmostApplication()
        return app is not None and app.processIdentifier() == self.pid

    def click(self, node, *, exact_chat=None):
        if not self.authorized_foreground or not self.foreground():
            raise WhatsAppError("Keep the WhatsApp window in the foreground while Sierra selects the chat.")
        position = self.attr(node, "AXPosition")
        size = self.attr(node, "AXSize")
        if position is None or size is None:
            raise WhatsAppError("The intended WhatsApp control is outside the visible window.")
        pos_ok, origin = self.ax.AXValueGetValue(position, self.ax.kAXValueCGPointType, None)
        size_ok, extent = self.ax.AXValueGetValue(size, self.ax.kAXValueCGSizeType, None)
        if not pos_ok or not size_ok or extent.width <= 0 or extent.height <= 0:
            raise WhatsAppError("The intended WhatsApp control is outside the visible window.")
        system = self.ax.AXUIElementCreateSystemWide()
        offsets = (0.50,) if exact_chat is None else (0.23, 0.50, 0.72)
        for offset in offsets:
            point = (origin.x + extent.width * offset, origin.y + extent.height / 2)
            status, item = self.ax.AXUIElementCopyElementAtPosition(system, *point, None)
            if status != self.ax.kAXErrorSuccess or item is None:
                continue
            for _ in range(7):
                if item == node or (exact_chat is not None
                        and self.attr(node, "AXIdentifier") != "ChatListSearchView_ChatResult"
                        and self._same_visible_chat_row(item, exact_chat)):
                    if not self.foreground():
                        raise WhatsAppError("WhatsApp lost authorized foreground focus.")
                    q = self.quartz
                    for kind in (q.kCGEventLeftMouseDown, q.kCGEventLeftMouseUp):
                        q.CGEventPost(q.kCGHIDEventTap, q.CGEventCreateMouseEvent(None, kind, point, q.kCGMouseButtonLeft))
                    return
                item = self.attr(item, "AXParent")
        raise WhatsAppError("Sierra could not safely hit the exact WhatsApp result. Keep the chat list unobstructed and retry.")

    def _same_visible_chat_row(self, item, target):
        if item is None or self.attr(item, "AXRole") not in {"AXButton", "AXStaticText"}:
            return False
        status, pid = self.ax.AXUIElementGetPid(item, None)
        if (status != self.ax.kAXErrorSuccess or pid != self.pid
                or chat_name(self.label(item)).casefold() != target.casefold()):
            return False
        parent = self.attr(item, "AXParent")
        for _ in range(6):
            if parent is None:
                break
            if self.attr(parent, "AXIdentifier") == CHAT_LIST:
                return True
            parent = self.attr(parent, "AXParent")
        return False

    def focused(self, identifier):
        element = self.attr(self.root, "AXFocusedUIElement")
        return element if self.attr(element, "AXIdentifier") == identifier else None

    def key(self, code, text=None, modifier=0):
        if not self.authorized_foreground or not self.foreground():
            raise WhatsAppError("WhatsApp lost authorized foreground focus.")
        q = self.quartz
        for down in (True, False):
            event = q.CGEventCreateKeyboardEvent(None, code, down)
            if modifier:
                q.CGEventSetFlags(event, modifier)
            if text is not None:
                q.CGEventKeyboardSetUnicodeString(event, len(text.encode("utf-16-le")) // 2, text)
            q.CGEventPostToPid(self.pid, event)

    def type_text(self, text, field):
        for start in range(0, len(text), 16):
            if not self.focused(field):
                raise WhatsAppError("WhatsApp focus changed before Sierra could finish entering text.")
            self.key(0, text[start:start + 16])

    def chat_ready(self, target):
        header = self.by_id(HEADER)
        if header is not None and self.label(header).casefold() == target.casefold():
            composer = self.by_id(COMPOSER)
            if composer is not None:
                return composer
        return None

    def search_chat_matches(self, target):
        section = ""
        matches = []
        for node in self.walk():
            role = self.attr(node, "AXRole")
            if role == "AXHeading":
                heading = self.label(node).casefold()
                if heading in {"chats", "contacts", "groups in common", "messages"}:
                    section = heading
            elif (section == "chats" and role in {"AXButton", "AXStaticText"}
                  and self.attr(node, "AXIdentifier") == "ChatListSearchView_ChatResult"
                  and chat_name(self.label(node)).casefold() == target.casefold()):
                if node not in matches:
                    matches.append(node)
        return matches

    def open_chat(self, target):
        if not self.authorized_foreground:
            raise ForegroundRequired("Selecting a different chat requires foreground access.")
        search = self.wait_for(
            lambda: self.by_id(SEARCH),
            "WhatsApp search is unavailable. Link the Mac in WhatsApp → Linked Devices and open Chats.",
        )
        if self.ax.AXUIElementPerformAction(search, "AXPress") != self.ax.kAXErrorSuccess:
            self.click(search)
        self.wait_for(lambda: self.focused(SEARCH), "The WhatsApp search field did not take focus.")
        self.key(0, modifier=self.quartz.kCGEventFlagMaskCommand)
        self.key(51)
        self.type_text(target, SEARCH)
        time.sleep(0.65)

        def exact_matches():
            field = self.focused(SEARCH)
            if field is None or clean(self.attr(field, "AXValue")).casefold() != target.casefold():
                return None
            matches = self.search_chat_matches(target)
            if len(matches) > 1:
                raise WhatsAppError(
                    "Multiple contacts have that exact name under WhatsApp Chats. "
                    "Ask the user which contact they mean before clicking any result."
                )
            return matches[0] if matches else None

        row = self.wait_for(exact_matches, "No exact contact found under WhatsApp Chats.")
        composer = self.chat_ready(target)
        if composer is not None:
            return composer
        self.click(row, exact_chat=target)
        return self.wait_for(
            lambda: self.chat_ready(target),
            "The search result was selected, but WhatsApp did not show the exact chat header and composer.",
        )

    def chat_rows(self):
        pane = self.by_id(CHAT_LIST)
        if pane is None:
            raise ForegroundRequired("WhatsApp does not expose its chat list in the current background window.")
        rows = []
        for node in self.walk(pane):
            if self.attr(node, "AXRole") not in {"AXButton", "AXStaticText"}:
                continue
            text = self.label(node)
            identifier = self.attr(node, "AXIdentifier") or ""
            if text and not identifier and text.casefold() not in {"archived", "archive"}:
                match = re.search(r",\s*(\d+)\s+unread messages?$", text, re.I)
                rows.append((chat_name(text), int(match[1]) if match else 0))
        return rows

    def selected_name(self):
        header = self.by_id(HEADER)
        return self.label(header) if header is not None else ""

    def messages(self):
        pane = self.by_id(HISTORY)
        if pane is None:
            raise WhatsAppError("WhatsApp is not exposing recent chat messages in this view.")
        rows = []
        for node in self.walk(pane):
            if self.attr(node, "AXIdentifier") != BUBBLE:
                continue
            text = clean(self.attr(node, "AXValue") or self.attr(node, "AXDescription") or self.attr(node, "AXTitle"))
            if text:
                rows.append(text)
        return rows

    def draft(self, composer):
        value = self.attr(composer, "AXValue")
        if value is not None:
            return str(value)
        if self.attr(composer, "AXNumberOfCharacters") == 0:
            return ""
        return None

    def open_starred(self):
        labels = {"starred", "starred messages"}
        controls = [
            node for node in self.walk()
            if self.attr(node, "AXRole") in {"AXButton", "AXRadioButton", "AXTab"}
            and self.label(node).casefold() in labels
        ]
        if len(controls) != 1:
            raise WhatsAppError("Could not identify a unique Starred control. Expand More in the WhatsApp sidebar if it is collapsed.")
        self.click(controls[0])

        def selected():
            return any(
                self.label(node).casefold() in labels
                and (self.attr(node, "AXSelected") is True
                     or self.attr(node, "AXRole") in {"AXHeading", "AXStaticText"}
                     and self.attr(self.attr(node, "AXParent"), "AXRole") in {"AXToolbar", "AXNavigationBar"})
                for node in self.walk()
            )

        self.wait_for(selected, "Clicked the Starred control, but WhatsApp did not expose the opened view for verification.")
        return "WhatsApp Starred is open."

    def prepare_message(self, target, text):
        composer = self.open_chat(target)
        draft = self.draft(composer)
        if draft == text:
            return
        if draft != "":
            raise WhatsAppError("The chat already has a draft, or its composer could not be verified. Review it in WhatsApp.")
        self.click(composer)
        self.wait_for(lambda: self.focused(COMPOSER), "The verified WhatsApp composer did not take focus.")
        self.type_text(text, COMPOSER)

        def prepared():
            composer = self.chat_ready(target)
            return composer if composer is not None and self.draft(composer) == text else None

        self.wait_for(prepared, "Sierra could not verify the text in WhatsApp. Review the chat before retrying.")

    def call_button(self, target, kind):
        identifier = {"voice_call": "NavigationBar_CallButton",
                      "video_call": "NavigationBar_VideoCallButton"}[kind]
        if self.chat_ready(target) is None:
            raise WhatsAppError("The selected WhatsApp contact changed. Request the call again.")
        buttons = [node for node in self.walk()
                   if self.attr(node, "AXRole") == "AXButton"
                   and self.attr(node, "AXIdentifier") == identifier
                   and self.attr(node, "AXEnabled") is not False]
        if len(buttons) != 1:
            raise WhatsAppError("The requested call button is unavailable in this WhatsApp chat.")
        return buttons[0]

    def start_call(self, target, kind):
        if not self.authorized_foreground or not self.foreground():
            raise WhatsAppError("WhatsApp is no longer in the foreground. Request the call again.")
        button = self.call_button(target, kind)
        status, actions = self.ax.AXUIElementCopyActionNames(button, None)
        if status != self.ax.kAXErrorSuccess or "AXPress" not in (actions or ()):
            raise WhatsAppError("WhatsApp did not expose a native action for this call button.")
        if not self.foreground() or self.chat_ready(target) is None:
            raise WhatsAppError("The selected WhatsApp contact changed before dialing.")
        checkpoint("Pressing the approved WhatsApp call button", final=True)
        status = self.ax.AXUIElementPerformAction(button, "AXPress")
        if status != self.ax.kAXErrorSuccess:
            raise WhatsAppError(f"WhatsApp did not confirm the call button action (Accessibility error {status}). Check the chat before retrying.")
        return "WhatsApp accepted the call button action. Check WhatsApp for ringing or connection status."

    def send_prepared(self, target, text):
        def prepared():
            composer = self.chat_ready(target)
            return composer if composer is not None and self.draft(composer) == text else None

        if not prepared():
            raise WhatsAppError("The recipient or text changed after preview. Request a new confirmation.")
        previous = sum(text in bubble for bubble in self.messages())
        sender = self.wait_for(
            lambda: next((
                node for node in self.walk()
                if self.attr(node, "AXRole") == "AXButton"
                and self.attr(node, "AXIdentifier") == "ChatBar_SendButton"
            ), None),
            "Sierra could not find WhatsApp's Send button. The draft was left in the chat for review.",
        )
        if not prepared():
            raise WhatsAppError("The recipient or draft changed before send.")
        checkpoint("Submitting one approved WhatsApp message", final=True)
        self.click(sender)

        def submitted():
            composer = self.chat_ready(target)
            return composer is not None and self.draft(composer) == "" and sum(
                text in bubble for bubble in self.messages()
            ) > previous

        self.wait_for(submitted, "WhatsApp did not verify the outgoing message. Check the chat before retrying.")
        return "WhatsApp accepted the message and showed a new outgoing bubble."
