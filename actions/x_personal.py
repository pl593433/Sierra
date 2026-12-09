"""Policy-aware manual X Personal, local archive tools and market research."""

from hashlib import sha256
from pathlib import Path
import re
from threading import RLock
from zipfile import BadZipFile
from json import JSONDecodeError

from core import confirm, x_personal as x, x_market_watchlists as market
from core.background_tasks import checkpoint
from memory.config_manager import get_plugin_config, save_plugin_config

BACKGROUND = "BACKGROUND_SUPPORTED"
FOREGROUND = "FOREGROUND_REQUIRED"
UNSUPPORTED = "UNSUPPORTED"
NAMESPACE = "x_personal"
MODES = {"hybrid", "background", "foreground"}
BROWSERS = {"safari": "Safari", "chrome": "isolated Chrome"}
ACTIONS = {"status", "capabilities", "set_mode", "set_browser", "open", "open_foreground", "draft", "preview_draft",
           "discard_draft", "archive", "research", "watchlist_save", "watchlist_list",
           "watchlist_delete", "watchlist_run", "tasks"}
CAPABILITIES = {
    **dict.fromkeys(ACTIONS - {"open", "open_foreground"}, BACKGROUND),
    "open": BACKGROUND,
    "open_foreground": FOREGROUND,
    **dict.fromkeys({
        "live_timeline_read", "live_search_extract", "auto_post", "send_dm", "live_dm_read",
        "media_upload", "engagement", "profile_changes", "relationship_changes", "list_changes",
        "bookmark_changes", "voice_notes", "calls", "background_x_monitoring", "scheduled_posts",
        "automated_login_check", "scraping", "external_dm_processing",
    }, UNSUPPORTED),
}
_DRAFT_LOCK = RLock()
_draft = ""
_last_open = None


def mode():
    selected = get_plugin_config(NAMESPACE).get("mode")
    return selected if selected in MODES else "hybrid"


def browser_choice():
    selected = get_plugin_config(NAMESPACE).get("browser")
    return selected if selected in BROWSERS else "safari"


def response(message, *, status="ok", capability=BACKGROUND, verified=False, **data):
    return {"message": message, "status": status, "capability": capability, "verified": verified, **data}


def _hud(player, title, text):
    if player:
        player.show_content("X Personal · " + title, text)


def _background(player, label, operation):
    manager = getattr(player, "x_tasks", None)
    if manager is None:
        return response("The local research worker is unavailable.", status="error")
    message = manager.submit(NAMESPACE, label, operation, lane=NAMESPACE, timeout=35)
    return response(message, status="queued" if message.startswith("Task ") else "error")


def direct_open_page(text):
    command = " ".join(text.casefold().strip(" .!?।").split())
    command = re.sub(r"^(?:hey\s+)?(?:sierra|सिएरा|सियरा)[\s,]+", "", command)
    command = re.sub(r"^safari(?: (?:uh|nahin|nahi))*[,]\s*", "", command)
    site = r"(?:x(?:\.com)?|twitter|एक्स|ट्विटर)"
    safari = r"(?:in safari|on safari|safari (?:me|mein|में)|सफारी में)"
    verb = r"(?:open(?: karo| kar do)?|kholo|खोलो|ओपन करो)"
    if (re.fullmatch(rf"open {site}(?: {safari})?", command)
            or re.fullmatch(rf"(?:{safari} )?{site}(?: {safari})? {verb}(?: {safari})?", command)):
        return "home"
    if re.fullmatch(rf"{site} (?:par |पर )?(?:latest news|लेटेस्ट न्यूज़|लेटेस्ट न्यूज) {verb}", command):
        return "explore"
    return None


def _safari_background_open(url):
    global _last_open
    try:
        message = x.open_manual(url, browser="safari", background=True)
    except x.XPersonalError as error:
        outcome = response(str(error), status="error")
    else:
        outcome = response(message, verified=True)
    _last_open = {"status": outcome["status"], "message": outcome["message"]}
    return outcome


def direct_safari_open(page):
    outcome = _safari_background_open(x.handoff_url(page))
    if outcome["status"] != "ok":
        return outcome["message"]
    label = "X Explore" if page == "explore" else "X Home"
    return f"Safari ne {label} kholne ki request accept ki. Safari mein tab dekhiye."


def manual_handoff(page, *, query="", target="", foreground=False):
    try:
        url = x.handoff_url(page, query=query, target=target)
    except x.XPersonalError as error:
        return response(str(error), capability=FOREGROUND, status="error")
    return manual_url_handoff(url, page=page, foreground=foreground)


def manual_url_handoff(url, *, page="X page", foreground=False):
    url = x.normalize_x_url(url)
    if url is None:
        return response("Give a direct X URL.", status="error")
    browser = browser_choice()
    if browser == "safari" and not foreground and mode() != "foreground":
        return _safari_background_open(url)
    if mode() == "background":
        return response("Opening this browser requires foreground access. Use Safari or switch execution mode.",
                        capability=FOREGROUND, status="unavailable")
    key = sha256(f"{browser}:{url}".encode("utf-8")).hexdigest()
    message = confirm.request(
        "x-personal-open", "X Personal · open browser",
        f"Open X in {BROWSERS[browser]}.\nPage: {page}\n{url}\n"
        "Review or complete the requested action yourself in X.",
        lambda: x.open_manual(url, browser=browser), queue=True, intent=key,
    )
    status = ("confirmation_pending" if message.startswith("[CONFIRMATION_PENDING]") else
              "confirmation_queued" if message.startswith("Confirmation queued") else "error")
    return response(message, capability=FOREGROUND, status=status)


def _archive(args, player):
    if not player:
        return response("An on-device HUD is required to read an X account archive.", status="unavailable")
    path = Path(args.get("archive_path") or getattr(player, "current_file", "") or "").expanduser()
    section = args.get("section", "posts")
    provided = args.get("limit", 10)
    limit = max(1, min(20, provided)) if type(provided) is int else 10

    def read():
        checkpoint("Reading the selected local X export")
        try:
            lines = x.archive_view(path, section, query=args.get("query", ""),
                                   conversation=args.get("conversation", ""), limit=limit)
        except (BadZipFile, JSONDecodeError, UnicodeError, OSError, x.XPersonalError):
            return "Processing failed: Could not read that section of the selected X archive. Check the file and format."
        checkpoint("Displaying local X archive excerpts")
        _hud(player, "archive", "\n\n".join(lines) if lines else "No matching entries in this archive section.")
        return "X archive check completed locally. See the HUD."

    return _background(player, "Read local X archive", read)


def _draft_action(action, text, player):
    global _draft
    with _DRAFT_LOCK:
        if action == "discard_draft":
            _draft = ""
            return response("Local X draft discarded.", verified=True)
        if action == "draft":
            if not text.strip() or len(text) > 2000:
                return response("Provide draft text of up to 2,000 characters.", status="error")
            _draft = text
        draft = _draft
    if not draft:
        return response("There is no local X draft.", status="not_found")
    _hud(player, "draft", f"{draft}\n\n{len(draft)} Unicode characters. Check X's weighted limit in its composer.")
    return response("Local X draft is shown in the HUD. Copy it into X's manual composer.", verified=True)


def handle(args, player=None):
    action = args.get("action")
    try:
        if action not in ACTIONS:
            return response("This X account operation is unavailable under the browser-only policy.",
                            status="unavailable", capability=UNSUPPORTED)
        if action == "status":
            return response("Local X profile status checked.", verified=True, info=x.profile_status(), mode=mode(), browser=browser_choice(), last_open=_last_open)
        if action == "capabilities":
            return response("X Personal capability classifications.", verified=True, capabilities=CAPABILITIES)
        if action == "set_mode":
            selected = args.get("mode")
            if selected not in MODES:
                return response("Choose background, hybrid or foreground.", status="error")
            save_plugin_config(NAMESPACE, {"mode": selected})
            return response("X execution preference saved.", verified=True, mode=selected)
        if action == "set_browser":
            selected = args.get("browser")
            if selected not in BROWSERS:
                return response("Choose Safari or isolated Chrome.", status="error")
            save_plugin_config(NAMESPACE, {"browser": selected})
            return response(f"X will open in {BROWSERS[selected]}.", verified=True, browser=selected)
        if action in {"open", "open_foreground"}:
            return manual_handoff(args.get("page", "home"), query=args.get("query", ""), target=args.get("target", ""),
                                  foreground=action == "open_foreground")
        if action in {"draft", "preview_draft", "discard_draft"}:
            return _draft_action(action, args.get("text", ""), player)
        if action == "archive":
            return _archive(args, player)
        if action == "tasks":
            manager = getattr(player, "x_tasks", None)
            if manager is None:
                return response("The local research worker is unavailable.", status="error")
            return response(manager.command(args.get("task_action", "list"), args.get("task_id"), lane=NAMESPACE),
                            verified=True)
        name = args.get("name", "").strip()
        topic = " ".join(args.get("query", "").split())
        region = args.get("region", "India")
        if action == "watchlist_save":
            return response(market.watchlist("save", name, topic, region), verified=True)
        if action == "watchlist_delete":
            return response("Watchlist deleted." if market.watchlist("delete", name) else "Watchlist not found.",
                            verified=True)
        if action == "watchlist_list":
            rows = market.watchlist("list")
            _hud(player, "watchlists", "\n".join(f"{name} · {topic} · {region}" for name, topic, region in rows)
                 or "No market research watchlists.")
            return response("Local watchlists checked.", verified=True, count=len(rows))
        if action == "watchlist_run":
            row = market.watchlist("get", name)
            if not row:
                return response("Watchlist not found.", status="not_found")
            topic, region = row
        if not topic:
            return response("Give a public market research topic.", status="error")

        def run():
            report = market.research(topic, region, save=args.get("save_report") is True)
            _hud(player, "market research", report)
            if report.startswith("No results"):
                return report
            return (report.splitlines()[0] if report.startswith("Saved to:") else
                    "Official-source research results shown in the HUD.")

        return _background(player, "Run official market research", run)
    except (x.XPersonalError, ValueError) as error:
        return response(str(error), status="error")
    except Exception as error:
        return response(f"X Personal could not complete the local operation ({type(error).__name__}).", status="error")


TOOL = {
    "name": NAMESPACE,
    "description": (
        "Use for X/Twitter Personal. Launch manual X pages after foreground permission, show local drafts or "
        "explicitly selected account archive data privately in the HUD, and run on-demand research on official market "
        "sources. Live site scripting, extraction, sends and publishing are unavailable. Do not bypass via other tools."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": sorted(ACTIONS)},
            "mode": {"type": "STRING", "enum": sorted(MODES)},
            "browser": {"type": "STRING", "enum": sorted(BROWSERS)},
            "page": {"type": "STRING", "enum": sorted(set(x.PAGES) | {"search", "profile", "post", "followers", "following"})},
            "target": {"type": "STRING", "description": "Exact username or X post URL for a manual browser handoff."},
            "text": {"type": "STRING", "description": "Local-only draft text."},
            "archive_path": {"type": "STRING", "description": "Full path of a user-selected original X data ZIP."},
            "section": {"type": "STRING", "enum": ["account", "posts", "followers", "following", "dm_list", "dm_read"]},
            "conversation": {"type": "STRING", "description": "Exact local archive conversation ID."},
            "query": {"type": "STRING", "description": "Public search topic or local text filter."},
            "name": {"type": "STRING", "description": "Local market watchlist name."},
            "region": {"type": "STRING", "enum": ["India", "Global"]},
            "save_report": {"type": "BOOLEAN"},
            "limit": {"type": "INTEGER", "minimum": 1, "maximum": 20},
            "task_action": {"type": "STRING", "enum": ["list", "status", "cancel", "pause", "resume"]},
            "task_id": {"type": "INTEGER"},
        },
        "required": ["action"],
    },
    "handler": handle,
}
