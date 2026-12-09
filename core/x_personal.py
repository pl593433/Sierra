"""Manual X browser handoffs and local use of a user-selected X export."""

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from urllib.parse import urlencode, urlsplit, urlunsplit
from zipfile import ZipFile

PROFILE = Path.home() / "Library" / "Application Support" / "Sierra" / "X Personal" / "Browser"
BASE = "https://x.com"
PAGES = {
    "login": "/i/flow/login", "home": "/home", "explore": "/explore", "messages": "/messages",
    "notifications": "/notifications", "bookmarks": "/i/bookmarks",
    "lists": "/i/lists", "settings": "/settings/account",
    "logout": "/logout", "compose": "/compose/post", "archive": "/settings/download_your_data",
}
HANDLE = re.compile(r"[A-Za-z0-9_]{1,15}")
POST_PATH = re.compile(r"/(?:[A-Za-z0-9_]{1,15}/status|i/web/status)/[0-9]{1,25}/?")
ARCHIVE_LIMIT = 24 * 1024 * 1024
ACCOUNT_FILES = {"account", "profile", "tweet", "tweets", "direct-message", "direct-messages", "following", "follower"}


class XPersonalError(Exception):
    pass


def normalize_x_url(value):
    """Recognize a direct X destination without touching other URLs."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value:
        return None
    if value.casefold() in {"x", "twitter", "एक्स", "ट्विटर", "x (twitter)"}:
        return BASE + PAGES["home"]
    try:
        parsed = urlsplit(value if "://" in value else "https://" + value)
    except ValueError:
        return None
    if (parsed.scheme not in {"http", "https"}
            or parsed.netloc.casefold() not in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}):
        return None
    return urlunsplit(("https", "x.com", parsed.path or "/home", parsed.query, parsed.fragment))


def handoff_url(page, *, query="", target=""):
    if page in PAGES:
        return BASE + PAGES[page]
    if page == "search":
        query = query.strip()
        if not query or len(query) > 300 or any(ord(c) < 32 for c in query):
            raise XPersonalError("Give an X search query of up to 300 characters.")
        return BASE + "/search?" + urlencode({"q": query, "f": "live"})
    if page in {"profile", "followers", "following"}:
        username = target.strip().removeprefix("@")
        if not HANDLE.fullmatch(username):
            raise XPersonalError("Give an exact X username.")
        return f"{BASE}/{username}" + (f"/{page}" if page != "profile" else "")
    if page == "post":
        try:
            url = urlsplit(target.strip())
            valid = url.scheme == "https" and url.netloc in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}
        except ValueError:
            valid = False
        if not valid or not POST_PATH.fullmatch(url.path):
            raise XPersonalError("Give a specific HTTPS X post URL.")
        return BASE + url.path.rstrip("/")
    raise XPersonalError("Choose a supported page for manual X use.")


def chrome_app():
    if sys.platform != "darwin":
        raise XPersonalError("The isolated X launcher currently supports macOS.")
    from actions.browser_control import _resolve_browser

    spec = _resolve_browser("chrome") or {}
    executable = spec.get("exe")
    if not executable:
        raise XPersonalError("Install Google Chrome to use the isolated manual X profile.")
    app = next((p for p in Path(executable).parents if p.suffix == ".app"), None)
    if app is None or not app.is_dir():
        raise XPersonalError("Sierra could not find a Google Chrome application bundle.")
    return app


def prepare_profile():
    PROFILE.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if PROFILE.parent.is_symlink() or PROFILE.is_symlink():
        raise XPersonalError("The X profile must be a local directory owned by your Mac account.")
    PROFILE.mkdir(mode=0o700, exist_ok=True)
    for folder in (PROFILE.parent, PROFILE):
        if not folder.is_dir() or folder.stat().st_uid != os.getuid():
            raise XPersonalError("The X profile must be owned by your Mac account.")
        folder.chmod(stat.S_IRWXU)
    return PROFILE


def open_manual(url, *, browser="safari", background=False):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "x.com":
        raise XPersonalError("The isolated X profile can open only an approved X page.")
    if browser == "safari":
        if sys.platform != "darwin":
            raise XPersonalError("Safari handoff requires macOS.")
        try:
            command = ["/usr/bin/open"]
            if background:
                command.append("-g")
            command.extend(["-b", "com.apple.Safari", url])
            subprocess.run(command, capture_output=True, check=True, timeout=10)
        except subprocess.TimeoutExpired:
            raise XPersonalError("Safari launch timed out while macOS was opening the page.") from None
        except subprocess.CalledProcessError as error:
            raise XPersonalError(f"macOS rejected the Safari launch (exit {error.returncode}).") from None
        except OSError:
            raise XPersonalError("macOS could not start the Safari launcher.") from None
        if background:
            return "Safari accepted the request to open X in a background tab."
        return "macOS accepted the request to open X in Safari."
    if browser != "chrome":
        raise XPersonalError("Choose Safari or isolated Chrome.")
    if background:
        raise XPersonalError("Opening the isolated Chrome profile requires foreground access.")
    app = chrome_app()
    profile = prepare_profile()
    try:
        subprocess.run(
            ["/usr/bin/open", "-n", "-a", str(app), "--args", f"--user-data-dir={profile}",
             "--no-first-run", "--no-default-browser-check", "--disable-sync", url],
            capture_output=True, check=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        raise XPersonalError("macOS could not open the isolated X profile.") from None
    return "macOS accepted the browser launch. Complete the action manually in X."


def profile_status():
    return {"profile_created": PROFILE.is_dir() and not PROFILE.is_symlink(),
            "authentication": "Verify the signed-in account in the browser",
            "method": "Browser-based manual handoff"}


def archive_files(path, kinds):
    if not path.is_absolute() or path.is_symlink() or not path.is_file() or path.suffix.lower() != ".zip":
        raise XPersonalError("Select the original X archive ZIP using its full local path.")
    budget = ARCHIVE_LIMIT
    with ZipFile(path) as archive:
        for info in archive.infolist():
            match = re.fullmatch(r"(?:[^/]+/)?data/([a-z-]+)(?:-part\d+)?\.(?:js|json)", info.filename)
            if not match or match[1] not in kinds or match[1] not in ACCOUNT_FILES:
                continue
            if info.file_size > budget:
                raise XPersonalError("These archive sections exceed Sierra's 24 MiB local reading limit.")
            with archive.open(info) as file:
                payload = file.read(budget + 1)
            budget -= len(payload)
            if budget < 0:
                raise XPersonalError("These archive sections exceed Sierra's local reading limit.")
            text = payload.decode("utf-8-sig")
            if info.filename.endswith(".js"):
                text = re.sub(r"\A\s*window\.YTD\.[A-Za-z0-9_]+\.part[0-9]+\s*=\s*", "", text, count=1)
            data = json.loads(text.strip().removesuffix(";"))
            if not isinstance(data, list):
                raise XPersonalError("This X archive section uses an unsupported format.")
            yield match[1], data


def archive_view(path, section, *, query="", conversation="", limit=10):
    if section == "account":
        output = []
        for kind, rows in archive_files(path, {"account", "profile"}):
            for row in rows:
                item = row.get(kind) if isinstance(row, dict) else None
                if not isinstance(item, dict):
                    continue
                if kind == "account":
                    identity = str(item.get("username") or "")
                    if HANDLE.fullmatch(identity):
                        output.append(f"@{identity} · {item.get('accountDisplayName', '')}")
                else:
                    description = item.get("description")
                    if isinstance(description, dict):
                        for key, label in (("bio", "Bio"), ("website", "Website"), ("location", "Location")):
                            if description.get(key):
                                output.append(f"{label}: {description[key]}")
        return output[:limit]
    if section in {"followers", "following"}:
        kind = "follower" if section == "followers" else "following"
        identities = []
        for _, rows in archive_files(path, {kind}):
            for row in rows:
                record = row.get(kind, {}) if isinstance(row, dict) else {}
                account_id = str(record.get("accountId", "")) if isinstance(record, dict) else ""
                if account_id.isdigit():
                    identities.append(f"Account ID: {account_id} · {BASE}/i/user/{account_id}")
        return identities[:limit]
    if section == "posts":
        posts = []
        for _, rows in archive_files(path, {"tweet", "tweets"}):
            for row in rows:
                item = row.get("tweet", {}) if isinstance(row, dict) else {}
                if not isinstance(item, dict):
                    continue
                text = str(item.get("full_text") or "")
                post_id = str(item.get("id_str") or "")
                if text and query.casefold() in text.casefold():
                    posts.append(f"{item.get('created_at', '')}\n{text}"
                                 + (f"\n{BASE}/i/web/status/{post_id}" if post_id.isdigit() else ""))
        return posts[:limit]
    if section not in {"dm_list", "dm_read"}:
        raise XPersonalError("Choose account, posts, followers, following, dm_list, or dm_read.")
    if section == "dm_read" and not re.fullmatch(r"[0-9]{1,25}(?:-[0-9]{1,25})?", conversation):
        raise XPersonalError("Give the exact conversation ID shown in the local archive list.")
    output = []
    for _, rows in archive_files(path, {"direct-message", "direct-messages"}):
        for row in rows:
            chat = row.get("dmConversation", {}) if isinstance(row, dict) else {}
            identifier = str(chat.get("conversationId", "")) if isinstance(chat, dict) else ""
            if not identifier:
                continue
            if section == "dm_list":
                output.append(f"Conversation ID: {identifier}")
            elif identifier == conversation:
                for event in chat.get("messages") or []:
                    item = event.get("messageCreate", {}) if isinstance(event, dict) else {}
                    text = str(item.get("text") or "") if isinstance(item, dict) else ""
                    if text and query.casefold() in text.casefold():
                        output.append(f"{item.get('createdAt', '')} · Sender ID {item.get('senderId', '')}\n{text}")
    return output[:limit]
