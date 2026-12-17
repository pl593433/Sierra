"""Store the FYERS session in macOS Keychain, independent of the launcher."""

import json
import os
import subprocess
import sys

from core._test_isolation import bootstrap_if_testing

bootstrap_if_testing()
_SERVICE = "Sierra-FYERS-market-data"
_ACCOUNT = "fyers-session"
_SECURITY = "/usr/bin/security"


def _keychain_session():
    if sys.platform != "darwin" or os.environ.get("SIERRA_DISABLE_KEYCHAIN") == "1":
        return None
    try:
        result = subprocess.run(
            [_SECURITY, "find-generic-password", "-s", _SERVICE, "-a", _ACCOUNT, "-w"],
            capture_output=True, text=True, timeout=8,
        )
        if result.returncode == 0:
            app_id, token = json.loads(result.stdout)
            if isinstance(app_id, str) and isinstance(token, str) and app_id and token:
                return app_id, token
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        pass
    return None


def get_session():
    stored = _keychain_session()
    if stored is not None:
        return stored
    app_id = os.environ.get("SIERRA_FYERS_APP_ID")
    token = os.environ.get("SIERRA_FYERS_ACCESS_TOKEN")
    if app_id and token:
        return app_id, token
    return None


def save_session(app_id, token):
    if sys.platform != "darwin":
        return False
    # security's interactive command is supplied on stdin so the token is
    # absent from shell history and process arguments.
    encoded = json.dumps([app_id, token], separators=(",", ":")).encode().hex()
    command = f"add-generic-password -U -s {_SERVICE} -a {_ACCOUNT} -X {encoded}"
    try:
        subprocess.run(
            [_SECURITY, "-i"], input=command + "\n", text=True,
            capture_output=True, timeout=15,
        )
        return _keychain_session() == (app_id, token)
    except (OSError, subprocess.SubprocessError):
        return False
