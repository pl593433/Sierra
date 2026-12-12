"""Store desktop integration tokens in the system credential vault."""

import json
from threading import RLock

SERVICE = "SIERRA Integrations"
_RECORD_PREFIX = "sierra-verified-token:"
_LOCK = RLock()


def credential_store():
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
