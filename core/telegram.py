"""Pair one private Telegram chat and send through the Bot API."""

import getpass
import json
import os
import re
import secrets
import time

import requests

from core import confirm
from core._test_isolation import bootstrap_if_testing

bootstrap_if_testing()

SERVICE = "Sierra-Telegram"
ACCOUNT = "paired-chat"
TOKEN_PATTERN = re.compile(r"[0-9]+:[A-Za-z0-9_-]+")


class TelegramError(Exception):
    pass


_EPHEMERAL_TG: dict[tuple[str, str], str] = {}


class _EphemeralTelegramStore:
    def get_password(self, service, account):
        return _EPHEMERAL_TG.get((service, account))

    def set_password(self, service, account, value):
        _EPHEMERAL_TG[(service, account)] = value

    def delete_password(self, service, account):
        _EPHEMERAL_TG.pop((service, account), None)


def credential_store():
    if os.environ.get("SIERRA_DISABLE_KEYCHAIN") == "1":
        return _EphemeralTelegramStore()
    import keyring

    backend = keyring.get_keyring()
    if backend.__class__.__module__ not in {
        "keyring.backends.macOS", "keyring.backends.Windows",
        "keyring.backends.SecretService", "keyring.backends.kwallet",
    }:
        raise TelegramError("A system credential vault is required for Telegram.")
    return backend


def api_call(token, method, payload=None):
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/{method}",
            json=payload or {}, timeout=(5, 15), allow_redirects=False,
        )
        data = response.json()
    except (requests.RequestException, ValueError):
        raise TelegramError("No valid response from Telegram. Check the chat before retrying a send.") from None
    if response.ok and isinstance(data, dict) and data.get("ok") is True and "result" in data:
        return data["result"]
    details = {
        401: "The bot token was rejected. Reconnect Telegram.",
        403: "The bot cannot message the paired chat. Unblock it or reconnect Telegram.",
        409: "The bot is already connected to a webhook or polling client. Use a dedicated Sierra bot.",
        429: "Telegram rate-limited the bot. Try again later.",
    }
    raise TelegramError(details.get(response.status_code, "Telegram rejected the request."))


def request_send(receiver, message):
    if receiver.casefold() not in {"me", "myself", "self", "paired chat"}:
        return "The Telegram bot sends to your paired private chat. Use recipient 'me'."
    if len(message) > 4096:
        return "Telegram text messages can have up to 4096 characters."
    try:
        saved = credential_store().get_password(SERVICE, ACCOUNT)
        if not saved:
            return "Telegram is not paired. Run Connect_Telegram.command."
        token, chat_id, username = json.loads(saved)
        if not TOKEN_PATTERN.fullmatch(token) or type(chat_id) is not int or not isinstance(username, str):
            raise ValueError("Invalid pairing")
    except TelegramError as error:
        return str(error)
    except Exception:
        return "Could not read the Telegram pairing. Run Connect_Telegram.command again."

    def send():
        result = api_call(token, "sendMessage", {"chat_id": chat_id, "text": message})
        return f"Telegram accepted the message (ID {result['message_id']})."

    return confirm.request(
        "telegram-send", "Send Telegram message",
        f"To your private chat with @{username}\n\n{message}", send,
    )


def find_private_chat(token, code):
    deadline = time.monotonic() + 120
    payload = {"allowed_updates": ["message"], "timeout": 8}
    while time.monotonic() < deadline:
        for update in api_call(token, "getUpdates", payload):
            payload["offset"] = update["update_id"] + 1
            message = update.get("message", {})
            chat = message.get("chat", {})
            if chat.get("type") == "private" and message.get("text") == code:
                return chat["id"]
    raise TelegramError("Pairing timed out. Run setup again to get a new code.")


def main():
    try:
        store = credential_store()
        token = getpass.getpass("Paste your Telegram bot token: ").strip()
        if not TOKEN_PATTERN.fullmatch(token):
            raise TelegramError("Enter the bot token issued by @BotFather.")
        username = api_call(token, "getMe")["username"]
        code = f"sierra-{secrets.token_urlsafe(16)}"
        print(f"Open https://t.me/{username}, tap Start, then send this code within two minutes:\n{code}", flush=True)
        chat_id = find_private_chat(token, code)
        store.set_password(SERVICE, ACCOUNT, json.dumps([token, chat_id, username]))
        print(f"Telegram paired with @{username}. In Sierra, ask to send a Telegram message to yourself.")
        return 0
    except TelegramError as error:
        print(error)
    except (EOFError, KeyboardInterrupt):
        print("\nTelegram setup cancelled.")
    except Exception:
        print("Telegram setup failed. Check your system credential vault and try again.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
