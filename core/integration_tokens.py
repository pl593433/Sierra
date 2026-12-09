"""Store desktop integration tokens in the system credential vault."""

SERVICE = "SIERRA Integrations"


def credential_store():
    import keyring

    backend = keyring.get_keyring()
    if backend.__class__.__module__ not in {
        "keyring.backends.macOS", "keyring.backends.Windows",
        "keyring.backends.SecretService", "keyring.backends.kwallet",
    }:
        raise RuntimeError("A supported system credential vault is required.")
    return backend


def get_token(account):
    return credential_store().get_password(SERVICE, account)


def save_token(account, token):
    credential_store().set_password(SERVICE, account, token)


def remove_token(account):
    store = credential_store()
    if store.get_password(SERVICE, account) is not None:
        store.delete_password(SERVICE, account)
