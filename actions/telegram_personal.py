"""User-requested Telegram Personal operations exposed through Sierra's router."""

import os
import webbrowser
from pathlib import Path

from core import confirm
from core import telegram_personal as personal

READS = {"contacts", "chats", "history", "monitor_status"}
MONITOR = {"monitor_start", "monitor_stop"}
NATIVE = {"open_chat"}
WRITES = {"send", "reply", "forward", "edit", "delete", "send_file", "download"}
NEEDS_MESSAGE = {"reply", "forward", "edit", "delete", "download"}


def confirm_open_chat(url, target):
    def open_native():
        if not webbrowser.open(url):
            raise personal.PersonalError("Could not open the Telegram app. Check that it is installed.")
        return "Opened the chat in the Telegram app."

    return confirm.request(
        "telegram-personal-open", "Telegram Personal · open chat", target, open_native,
    )


async def read(client, action, args, player):
    query = args.get("query", "").strip()
    offset = args.get("offset", 0)
    if action == "contacts":
        content = await personal.show_contacts(client, query, offset)
    elif action == "chats":
        content = await personal.show_chats(client, query, offset, args.get("chat_type"))
    else:
        peer = await personal.resolve_peer(client, args["chat"].strip())
        if personal.history_opens_in_telegram(peer):
            url = await personal.native_chat_url(client, peer)
            return confirm_open_chat(url, personal.peer_label(peer))
        content = await personal.show_history(client, peer, query, args.get("before_message_id", 0))
    player.show_content(f"Telegram Personal · {action}", content)
    return "Shown in the local Telegram Personal HUD."


async def prepare(client, action, args, player):
    from telethon.tl.types import Channel

    peer = await personal.resolve_peer(client, args["chat"].strip())
    peer_label = personal.peer_label(peer)
    text = args.get("text", "")
    message_id = args.get("message_id")
    destination = None
    path = None
    fingerprint = None
    revoke = args.get("for_everyone") is True
    detail = [f"Chat: {peer_label}"]
    if action in NEEDS_MESSAGE:
        message = await personal.message_at(client, peer, message_id)
        detail.append(f"Message ID: {message.id}")
        protected = getattr(peer, "noforwards", False) or getattr(message, "noforwards", False)
        if action in {"forward", "download"} and (protected or personal.is_ephemeral(message)):
            raise personal.PersonalError("Telegram restricts exporting this message.")
        if message.raw_text and not protected and not personal.is_ephemeral(message):
            detail.append(f"Original: {message.raw_text[:500]}")
    if action == "forward":
        destination = await personal.resolve_peer(client, args["to_chat"].strip())
        detail.append(f"Forward to: {personal.peer_label(destination)}")
    if action == "send_file":
        path = Path(args["file_path"]).expanduser().resolve(strict=True)
        fingerprint = personal.upload_snapshot(path)
        detail.append(f"File: {path} ({fingerprint[2]:,} bytes)")
    if action == "delete":
        if not isinstance(args.get("for_everyone"), bool):
            raise personal.PersonalError("Specify whether to delete for your account only or for everyone.")
        if isinstance(peer, Channel) and not revoke:
            raise personal.PersonalError("Telegram group and channel deletions apply to everyone. Request that scope explicitly.")
        detail.append("Scope: everyone" if revoke else "Scope: your account only")
    if text:
        detail.append(f"New text: {text}")

    async def execute(active_client):
        if active_client is not client:
            raise personal.PersonalError("The Telegram session changed. Request the operation again.")
        if action in NEEDS_MESSAGE:
            current = await personal.message_at(client, peer, message_id)
            if current.edit_date != message.edit_date or current.raw_text != message.raw_text:
                raise personal.PersonalError("The original message changed. Review it and request the operation again.")
        if action in {"send", "reply"}:
            await client.send_message(peer, text, reply_to=message_id if action == "reply" else None, parse_mode=None)
        elif action == "forward":
            await client.forward_messages(destination, current)
        elif action == "edit":
            await client.edit_message(peer, current.id, text, parse_mode=None)
        elif action == "delete":
            await client.delete_messages(peer, [current.id], revoke=revoke)
        elif action == "send_file":
            with path.open("rb") as source:
                stat = os.fstat(source.fileno())
                if (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns) != fingerprint:
                    raise personal.PersonalError("The selected file changed. Request another upload.")
                name = path.name
                uploaded = await client.upload_file(source, file_name=name)
                stat = os.fstat(source.fileno())
                if (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns) != fingerprint:
                    raise personal.PersonalError("The file changed during upload. Request another upload.")
                await client.send_file(
                    peer, uploaded, caption=text, parse_mode=None,
                    force_document=not args.get("as_media", False),
                )
        else:
            target = await personal.download(client, peer, current)
            player.show_content("Telegram Personal · download", f"Saved to {target}")
        return f"Telegram Personal {action.replace('_', ' ')} completed."

    return "\n\n".join(detail), execute


def after_approval(operation, timeout=25):
    try:
        return personal.runtime.call(operation, timeout)
    except Exception as error:
        raise personal.PersonalError(personal.error_text(error)) from None


def handle(parameters, player=None):
    args = dict(parameters or {})
    action = args.get("action")
    if action not in READS | WRITES | MONITOR | NATIVE:
        return "Choose a supported Telegram Personal operation."
    if player is None or not hasattr(player, "show_content"):
        return "Telegram Personal requires the local Sierra HUD."
    try:
        if action == "monitor_status":
            return personal.runtime.call(personal.runtime.monitor_status, network=False)
        if action in READS:
            return personal.runtime.call(lambda client: read(client, action, args, player))
        if action == "monitor_stop":
            return personal.runtime.call(lambda client: personal.runtime.monitor(client, None), network=False)
        if action == "monitor_start":
            return confirm.request(
                "telegram-personal-monitor", "Telegram Personal · monitor incoming",
                "Show local alerts while Sierra runs. Alerts contain no sender or message text.",
                lambda: after_approval(lambda client: personal.runtime.monitor(client, player.notify_local)),
            )
        if action == "open_chat":
            async def get_url(client):
                peer = await personal.resolve_peer(client, args["chat"].strip())
                return await personal.native_chat_url(client, peer), personal.peer_label(peer)

            url, target = personal.runtime.call(get_url)

            return confirm_open_chat(url, target)
        if action in NEEDS_MESSAGE and (type(args.get("message_id")) is not int or args["message_id"] < 1):
            return "Specify the positive message ID from the selected chat."
        if action in {"send", "reply", "edit"} and not args.get("text", "").strip():
            return "Specify the exact message text."
        if action in {"send", "reply", "edit", "send_file"} and len(args.get("text", "")) > (1024 if action == "send_file" else 4096):
            return "The message or caption exceeds Telegram's allowed length."
        detail, operation = personal.runtime.call(lambda client: prepare(client, action, args, player))
        timeout = 600 if action in {"send_file", "download"} else 25
        return confirm.request(
            f"telegram-personal-{action}", f"Telegram Personal · {action.replace('_', ' ')}",
            detail, lambda: after_approval(operation, timeout),
        )
    except KeyError as error:
        return f"Specify the required {error.args[0]} for Telegram Personal."
    except Exception as error:
        return personal.error_text(error)


TOOL = {
    "name": "telegram_personal",
    "description": (
        "Use only for explicit Telegram personal account requests. View/search contacts, chats, groups, channels "
        "and history locally in the HUD. A history request for a broadcast channel or bot prompts to open its history in the official Telegram app. Do not ask the user to paste Telegram content into conversation. "
        "Use exact contact/chat names, @usernames, or chat:ID shown in the HUD; 'me' is Saved Messages. "
        "For reply, forward, edit, delete and download require the chat and its exact message ID. "
        "Use send_file for a local file and only forward to an explicitly named destination. "
        "Writes, downloads and monitor start require HUD confirmation. A pending operation has not run. "
        "The existing send_message tool handles the paired Telegram bot."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": sorted(READS | WRITES | MONITOR | NATIVE)},
            "chat": {"type": "STRING", "description": "Exact chat/contact name, @username, chat:ID or me."},
            "to_chat": {"type": "STRING", "description": "Explicit destination chat for forwarding."},
            "chat_type": {"type": "STRING", "enum": ["private", "groups", "channels"]},
            "query": {"type": "STRING", "description": "Optional search query for contacts, chats or history."},
            "offset": {"type": "INTEGER", "minimum": 0, "description": "Skip this many matches when listing chats or contacts."},
            "before_message_id": {"type": "INTEGER", "minimum": 0, "description": "History pagination, fetch messages older than this ID."},
            "message_id": {"type": "INTEGER", "minimum": 1},
            "text": {"type": "STRING", "description": "Exact text to send, replacement text, or optional file caption."},
            "file_path": {"type": "STRING", "description": "User-selected absolute path to a file to send."},
            "as_media": {"type": "BOOLEAN", "description": "Send a supported photo/video as media when true; defaults to document."},
            "for_everyone": {"type": "BOOLEAN", "description": "Required for delete. False means your account only; true means everyone."},
        },
        "required": ["action"],
    },
    "handler": handle,
}
