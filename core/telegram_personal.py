"""Local-only MTProto session and operation runtime for Sierra."""

import asyncio
from concurrent.futures import TimeoutError
import getpass
import json
import os
from pathlib import Path
import re
import tempfile
from threading import Event, Lock, Thread
import time

from core.local_data import DOWNLOADS_DIR
from core.telegram import credential_store

SERVICE = "Sierra-Telegram-Personal"
ACCOUNT = "mtproto-session"
DOWNLOADS = DOWNLOADS_DIR
PAGE_SIZE = 10


class PersonalError(Exception):
    pass


def new_client(api_id, api_hash, session=None, *, sign_in=False):
    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        raise PersonalError("Install Telethon in Sierra's virtual environment first.") from None
    return TelegramClient(
        StringSession(session), api_id, api_hash, device_model="Sierra",
        # Telegram may redirect the first login request to the account's home data center.
        flood_sleep_threshold=0, request_retries=3 if sign_in else 0,
        raise_last_call_error=True, connection_retries=2, retry_delay=2,
        receive_updates=False,
    )


def load_session():
    try:
        saved = credential_store().get_password(SERVICE, ACCOUNT)
        if saved:
            return tuple(json.loads(saved))
    except Exception:
        raise PersonalError("Could not read the Telegram Personal session from the system credential vault.") from None
    raise PersonalError("Connect Telegram Personal using Connect_Telegram_Personal.command first.")


def error_text(error):
    if isinstance(error, PersonalError):
        return str(error)
    if isinstance(error, TimeoutError):
        return "Telegram timed out. Check Telegram before retrying a change."
    name = type(error).__name__
    if name in {"FloodWaitError", "FloodPremiumWaitError", "SlowModeWaitError"}:
        return f"Telegram requires a wait of {error.seconds} seconds."
    login_errors = {
        "ApiIdInvalidError": "Telegram rejected the API ID and hash. Check that they are from the same app at my.telegram.org.",
        "PhoneNumberInvalidError": "Telegram rejected the phone number. Enter the account number with its country code.",
        "PhoneNumberBannedError": "Telegram rejected sign-in for this phone number.",
        "PhoneNumberFloodError": "Telegram is limiting sign-in attempts for this number. Wait before requesting another code.",
        "PasswordHashInvalidError": "Telegram rejected the two-step verification password.",
        "PhoneMigrateError": "Telegram redirected the phone sign-in to another data center. Run setup again.",
        "NetworkMigrateError": "Telegram redirected sign-in to another data center. Run setup again.",
    }
    if name in login_errors:
        return login_errors[name]
    if name in {"ChatForwardsRestrictedError", "ChatWriteForbiddenError", "ChatAdminRequiredError",
                "UserPrivacyRestrictedError", "ChannelPrivateError", "MessageAuthorRequiredError",
                "MessageEditTimeExpiredError", "MessageDeleteForbiddenError"}:
        return "Telegram denied this operation under the chat's privacy, permission or message rules."
    return f"Telegram Personal could not complete the operation ({name})."


class Runtime:
    def __init__(self):
        self._start_lock = Lock()
        self._ready = Event()
        self._loop = None
        self._client = None
        self._notify = None
        self._received = 0
        self._last_alert = 0
        self._blocked_until = 0

    def _run(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._operations = asyncio.Lock()
        self._ready.set()
        self._loop.run_forever()

    def call(self, operation, timeout=25, *, network=True):
        with self._start_lock:
            if not self._ready.is_set():
                Thread(target=self._run, name="telegram-personal", daemon=True).start()
                self._ready.wait()
        future = asyncio.run_coroutine_threadsafe(self._execute(operation, timeout, network), self._loop)
        try:
            return future.result(timeout + 2)
        except TimeoutError:
            future.cancel()
            raise

    async def _execute(self, operation, timeout, network):
        async with asyncio.timeout(timeout):
            if not network:
                return await operation(self._client)
            async with self._operations:
                seconds = self._blocked_until - time.monotonic()
                if seconds > 0:
                    raise PersonalError(f"Telegram requested a pause. Try again in {int(seconds) + 1} seconds.")
                try:
                    return await operation(await self._connected())
                except Exception as error:
                    if type(error).__name__ in {"FloodWaitError", "FloodPremiumWaitError"}:
                        self._blocked_until = time.monotonic() + error.seconds
                    raise

    async def _connected(self):
        if self._client is None:
            session = load_session()
            client = new_client(*session)
            try:
                await client.connect()
                user = await client.get_me()
                if user is None or user.bot:
                    raise PersonalError("The personal session is signed out. Run Telegram Personal setup again.")
            except (Exception, asyncio.CancelledError):
                await client.disconnect()
                raise
            self._client = client
        elif not self._client.is_connected():
            await self._client.connect()
        return self._client

    async def monitor(self, client, notify):
        from telethon import events

        if notify is None:
            self._notify = None
            if client is not None:
                client.remove_event_handler(self._incoming)
                await client.set_receive_updates(False)
            return "Telegram Personal monitoring stopped."
        if self._notify is not None:
            return "Telegram Personal monitoring is already active."
        self._received = 0
        self._last_alert = 0
        self._notify = notify
        client.add_event_handler(self._incoming, events.NewMessage(incoming=True))
        try:
            await client.set_receive_updates(True)
        except (Exception, asyncio.CancelledError):
            await self.monitor(client, None)
            raise
        if self._notify is None:
            return "Telegram Personal monitoring stopped."
        return "Telegram Personal monitoring started for this Sierra session."

    async def _incoming(self, event):
        if self._notify is None:
            return
        self._received += 1
        now = time.monotonic()
        if now - self._last_alert >= 15:
            self._last_alert = now
            self._notify("Telegram Personal", "New incoming message. Open Telegram Personal in Sierra to view chats.")

    async def monitor_status(self, _client):
        status = "on" if self._notify else "off"
        return f"Telegram Personal monitoring is {status}. Incoming messages observed since start: {self._received}."


runtime = Runtime()


def peer_label(entity):
    from telethon import utils

    name = utils.get_display_name(entity) or "Chat"
    username = getattr(entity, "username", None)
    handle = f" (@{username})" if username else ""
    return f"{name}{handle} [chat:{utils.get_peer_id(entity)}]"


async def contacts(client):
    from telethon.tl.functions.contacts import GetContactsRequest

    return (await client(GetContactsRequest(hash=0))).users


async def resolve_peer(client, value):
    from telethon import utils

    if value.casefold() in {"me", "self", "saved messages"}:
        return await client.get_me()
    if re.fullmatch(r"@[A-Za-z0-9_]+", value):
        return await client.get_entity(value)
    match_id = re.fullmatch(r"chat:(-?[0-9]+)", value)
    matches = {}

    def collect(entity):
        peer_id = utils.get_peer_id(entity)
        if match_id:
            match = peer_id == int(match_id[1])
        else:
            match = utils.get_display_name(entity).strip().casefold() == value.casefold()
        if match:
            matches[peer_id] = entity

    async for dialog in client.iter_dialogs():
        collect(dialog.entity)
        if match_id and matches:
            return next(iter(matches.values()))
    if not match_id or not matches:
        for contact in await contacts(client):
            collect(contact)
    if len(matches) != 1:
        raise PersonalError("Use a unique chat name, @username, or chat ID from the Telegram Personal HUD.")
    return next(iter(matches.values()))


async def show_contacts(client, query, offset):
    return "\n".join(
        peer_label(contact)
        for contact in [
            user for user in await contacts(client)
            if query.casefold() in peer_label(user).casefold()
        ][offset:offset + PAGE_SIZE]
    ) or "No matching contacts on this page."


async def show_chats(client, query, offset, kind):
    from telethon.tl.types import Channel

    rows = []
    async for dialog in client.iter_dialogs():
        entity = dialog.entity
        category = "channels" if isinstance(entity, Channel) and entity.broadcast else (
            "groups" if dialog.is_group else "private"
        )
        label = peer_label(entity)
        if (not kind or category == kind) and query.casefold() in label.casefold():
            rows.append(f"{label} · {category} · {dialog.unread_count} unread")
            if len(rows) >= offset + PAGE_SIZE:
                break
    return "\n".join(rows[offset:]) or "No matching chats on this page."


async def native_chat_url(client, peer):
    from telethon.tl.types import Channel

    username = getattr(peer, "username", None)
    if username and re.fullmatch(r"[A-Za-z0-9_]+", username):
        return f"tg://resolve?domain={username}"
    if isinstance(peer, Channel):
        async for message in client.iter_messages(peer, limit=1):
            return f"tg://privatepost?channel={peer.id}&post={message.id}"
    raise PersonalError("Open this chat by name in the official Telegram app.")


def history_opens_in_telegram(peer):
    from telethon.tl.types import Channel

    return bool(
        (isinstance(peer, Channel) and peer.broadcast)
        or getattr(peer, "bot", False)
    )


async def show_history(client, peer, query, before):
    rows = [peer_label(peer)]
    if getattr(peer, "noforwards", False):
        return f"{peer_label(peer)}\n\nView this protected history in the official Telegram app."
    async for message in client.iter_messages(peer, limit=PAGE_SIZE, offset_id=before, search=query or None):
        sender = "You" if message.out else f"Sender {message.sender_id or 'unknown'}"
        media = " [media]" if message.media else ""
        protected = " [protected]" if getattr(message, "noforwards", False) else ""
        text = message.raw_text or ""
        if is_ephemeral(message) or protected:
            text = "View this message in the official Telegram app."
        rows.append(f"#{message.id} · {message.date:%Y-%m-%d %H:%M %Z} · {sender}{media}{protected}\n{text}")
    return "\n\n".join(rows if len(rows) > 1 else rows + ["No messages on this page."])


def is_ephemeral(message):
    return bool(getattr(message, "ttl_period", None) or getattr(message.media, "ttl_seconds", None))


async def message_at(client, peer, message_id):
    from telethon import utils

    message = await client.get_messages(peer, ids=message_id)
    if not message or message.id != message_id or message.chat_id != utils.get_peer_id(peer):
        raise PersonalError("That message ID was not found in the selected chat.")
    return message


def upload_snapshot(path):
    if not path.is_absolute() or not path.is_file():
        raise PersonalError("Provide an existing absolute file path.")
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


async def download(client, peer, message):
    if (getattr(peer, "noforwards", False) or getattr(message, "noforwards", False) or is_ephemeral(message)
            or not (message.photo or message.document)):
        raise PersonalError("This message has no downloadable photo or document that Telegram allows you to save.")
    DOWNLOADS.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="Sierra-Telegram-", dir=DOWNLOADS))
    original_name = message.file.name or f"telegram-{message.id}{message.file.ext or ''}"
    name = Path(original_name.replace("\\", "/")).name
    name = "".join(character for character in name if character.isprintable())[:180]
    if name in {"", ".", ".."}:
        name = f"telegram-{message.id}"
    target = directory / name
    completed = False
    try:
        with target.open("xb") as output:
            os.chmod(target, 0o600)
            if not await client.download_media(message, file=output):
                raise PersonalError("Telegram returned no downloadable media.")
        completed = True
        return target
    finally:
        if not completed:
            target.unlink(missing_ok=True)
            directory.rmdir()


async def connect_account():
    api_id_text = input("Telegram api_id: ").strip()
    if not re.fullmatch(r"[1-9][0-9]{0,9}", api_id_text) or int(api_id_text) >= 2**31:
        raise PersonalError("Enter the numeric api_id from my.telegram.org.")
    api_id = int(api_id_text)
    api_hash = getpass.getpass("Telegram api_hash: ").strip()
    if not re.fullmatch(r"[a-fA-F0-9]{32}", api_hash):
        raise PersonalError("Enter the 32-character api_hash from my.telegram.org.")
    phone = getpass.getpass("Telegram phone number with country code: ").strip()
    phone = re.sub(r"[ ()-]", "", phone)
    if not re.fullmatch(r"\+[1-9][0-9]{5,14}", phone):
        raise PersonalError("Enter the international phone number beginning with + and its country code.")
    store = credential_store()
    client = new_client(api_id, api_hash, sign_in=True)
    saved = False
    try:
        await client.start(
            phone=phone,
            code_callback=lambda: getpass.getpass("Telegram login code: "),
            password=lambda: getpass.getpass("Telegram two-step verification password: "),
            max_attempts=3,
        )
        user = await client.get_me()
        if not user or user.bot:
            raise PersonalError("Sign in with a personal Telegram account.")
        store.set_password(SERVICE, ACCOUNT, json.dumps([api_id, api_hash, client.session.save()]))
        saved = True
        print("Telegram Personal connected. Start or restart Sierra to use this account.")
    finally:
        if not saved and client.is_connected():
            try:
                await client.log_out()
            except Exception:
                pass
        await client.disconnect()


def main():
    try:
        asyncio.run(connect_account())
        return 0
    except (EOFError, KeyboardInterrupt):
        print("Telegram Personal setup cancelled.")
    except Exception as error:
        print(error_text(error))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
