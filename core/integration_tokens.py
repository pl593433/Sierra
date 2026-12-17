"""Store desktop integration tokens in the system credential vault."""

import json
import os
from threading import RLock

from core._test_isolation import bootstrap_if_testing

bootstrap_if_testing()

SERVICE = "SIERRA Integrations"
_RECORD_PREFIX = "sierra-verified-token:"
_LOCK = RLock()


_EPHEMERAL_SECRETS: dict[tuple[str, str], str] = {}


class _EphemeralStore:
    def get_password(self, service, account):
        return _EPHEMERAL_SECRETS.get((service, account))

    def set_password(self, service, account, value):
        _EPHEMERAL_SECRETS[(service, account)] = value

    def delete_password(self, service, account):
        _EPHEMERAL_SECRETS.pop((service, account), None)


def credential_store():
    if os.environ.get("SIERRA_DISABLE_KEYCHAIN") == "1":
        return _EphemeralStore()
    import keyring

    backend = keyring.get_keyring()
    if backend.__class__.__module__ not in {
        "keyring.backends.macOS", "keyring.backends.Windows",
        "keyring.backends.SecretService", "keyring.backends.kwallet",
    }:
        raise RuntimeError("A supported system credential vault is required.")
    return backend


def _read(store, account):
    saved = store.get_password(SERVICE, account)
    if saved and saved.startswith(_RECORD_PREFIX):
        record = json.loads(saved[len(_RECORD_PREFIX):])
        return record["token"], True
    return saved, False


def get_token(account):
    return _read(credential_store(), account)[0]


def token_status(account):
    token, verified = _read(credential_store(), account)
    return bool(token), verified


def record_verification(account, checked_token, verified):
    """Apply the result only if the checked key is still the one in Keychain."""
    with _LOCK:
        store = credential_store()
        token, was_verified = _read(store, account)
        if not token or token != checked_token:
            return False
        if was_verified != verified:
            value = _RECORD_PREFIX + json.dumps({"token": token}) if verified else token
            store.set_password(SERVICE, account, value)
        return True


def save_token(account, token):
    with _LOCK:
        credential_store().set_password(SERVICE, account, token)


def remove_token(account):
    with _LOCK:
        store = credential_store()
        if store.get_password(SERVICE, account) is not None:
            store.delete_password(SERVICE, account)
