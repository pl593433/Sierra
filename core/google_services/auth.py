"""Local Google desktop OAuth and service permissions."""
from __future__ import annotations

import hmac
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
import secrets
import time
from urllib.parse import parse_qs, urlsplit
import webbrowser
from pathlib import Path
from threading import RLock

from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from core._test_isolation import bootstrap_if_testing

bootstrap_if_testing()
IDENTITY = ("openid", "https://www.googleapis.com/auth/userinfo.email")
TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTH_URL = "https://accounts.google.com/o/oauth2/auth"
KEYCHAIN = "SIERRA Google integrations"
DEFAULT_CLIENT = Path(os.environ["SIERRA_GOOGLE_OAUTH_FILE"]) if os.environ.get("SIERRA_GOOGLE_OAUTH_FILE") else (Path.home() / ".sierra" / "credentials" / "google_oauth.json")


class _EphemeralVault:
    def __init__(self):
        self._data = {}

    def get_password(self, service, account):
        return self._data.get((service, account))

    def set_password(self, service, account, value):
        self._data[(service, account)] = value

    def delete_password(self, service, account):
        self._data.pop((service, account), None)


class GoogleIntegrationError(Exception):
    pass


def _authorize(flow, timeout=150):
    """Receive exactly one matching callback without logging request URLs."""
    state = secrets.token_urlsafe(32)
    callback = {}
    callback_path = "/"

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(3)
            super().setup()

        def log_message(self, *_):
            pass

        def do_GET(self):
            target = urlsplit(self.path)
            params = parse_qs(target.query)
            received = params.get("state", [])
            if (target.path != callback_path or len(received) != 1
                    or not received[0].isascii() or not hmac.compare_digest(received[0], state)):
                self._reply(400, b"Invalid Google authorization callback.")
                return
            code = params.get("code", [])
            if len(code) == 1 and "error" not in params:
                callback["code"] = code[0]
                self._reply(200, b"Google authorization received. Return to SIERRA.")
            else:
                callback["denied"] = True
                self._reply(400, b"Authorization was declined. Return to SIERRA.")

        def _reply(self, status, message):
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(message)

    class CallbackServer(HTTPServer):
        def handle_error(self, *_):
            # A disconnected callback must not put its URL into diagnostics.
            pass

    with CallbackServer(("127.0.0.1", 0), Handler) as server:
        flow.redirect_uri = f"http://127.0.0.1:{server.server_port}{callback_path}"
        url, _ = flow.authorization_url(state=state, prompt="consent")
        if not webbrowser.open(url, new=1, autoraise=True):
            raise GoogleIntegrationError("Could not open the browser for Google authorization.")
        deadline = time.monotonic() + timeout
        while not callback and time.monotonic() < deadline:
            server.timeout = min(1.0, max(0, deadline - time.monotonic()))
            server.handle_request()
    if "code" not in callback:
        raise GoogleIntegrationError("Google sign-in was denied or timed out.")
    flow.fetch_token(code=callback["code"], timeout=15)
    return flow.credentials


class GoogleAuth:
    def __init__(self, store=None):
        self._store = store
        self.lock = RLock()
        self._generation = 0

    @property
    def store(self):
        if self._store is None:
            if os.environ.get("SIERRA_DISABLE_KEYCHAIN") == "1":
                self._store = _EphemeralVault()
                return self._store
            import keyring
            backend = keyring.get_keyring()
            if backend.__class__.__module__ not in {
                "keyring.backends.macOS", "keyring.backends.Windows", "keyring.backends.SecretService",
                "keyring.backends.kwallet",
            }:
                raise GoogleIntegrationError("A supported system credential vault is required.")
            self._store = backend
        return self._store

    def _get(self, name):
        value = self.store.get_password(KEYCHAIN, name)
        return json.loads(value) if value else {}

    def _set(self, name, value):
        self.store.set_password(KEYCHAIN, name, json.dumps(value))

    def import_client(self, path):
        with Path(path).open(encoding="utf-8") as file:
            config = json.loads(file.read(65537))
        installed = config.get("installed") if isinstance(config, dict) else None
        if (not isinstance(installed, dict)
                or not str(installed.get("client_id", "")).endswith(".apps.googleusercontent.com")
                or not isinstance(installed.get("client_secret"), str)
                or not installed["client_secret"]
                or installed.get("token_uri") != TOKEN_URL
                or installed.get("auth_uri") != AUTH_URL):
            raise GoogleIntegrationError("Import a Google Desktop app OAuth client JSON.")
        normalized = {"installed": {
            "client_id": installed["client_id"], "client_secret": installed["client_secret"],
            "auth_uri": AUTH_URL, "token_uri": TOKEN_URL, "redirect_uris": ["http://localhost"],
        }}
        with self.lock:
            old = self._get("client")
            if old == normalized:
                return
            if old and self._get("account"):
                raise GoogleIntegrationError("Disconnect the current account before replacing its OAuth client.")
            self._set("client", normalized)

    @staticmethod
    def default_client_available():
        return DEFAULT_CLIENT.is_file()

    def connect(self, scopes):
        with self.lock:
            config = self._get("client")
            if not config:
                if not self.default_client_available():
                    raise GoogleIntegrationError("OAuth JSON not found at ~/.sierra/credentials/google_oauth.json. Import the downloaded Desktop OAuth JSON.")
                self.import_client(DEFAULT_CLIENT)
                config = self._get("client")
            generation = self._generation
        requested = sorted(set(IDENTITY) | set(scopes))
        flow = InstalledAppFlow.from_client_config(
            config, requested, autogenerate_code_verifier=True,
        )
        # Google may grant fewer scopes than requested.
        from oauthlib.oauth2 import OAuth2Error
        try:
            credentials = _authorize(flow)
        except Warning as exc:
            if not hasattr(exc, "token") or not hasattr(exc, "new_scope"):
                raise GoogleIntegrationError("Google did not return usable permissions.") from None
            token = exc.token
            from datetime import datetime, timezone
            credentials = Credentials(
                token["access_token"], refresh_token=token.get("refresh_token"),
                token_uri=TOKEN_URL, client_id=config["installed"]["client_id"],
                client_secret=config["installed"]["client_secret"],
                scopes=list(exc.new_scope), granted_scopes=list(exc.new_scope),
                expiry=datetime.fromtimestamp(token["expires_at"], timezone.utc).replace(tzinfo=None),
            )
        except (OAuth2Error, TimeoutError):
            raise GoogleIntegrationError("Google sign-in was cancelled, denied or timed out.") from None
        if not credentials.refresh_token:
            raise GoogleIntegrationError("Google did not return an offline token. Reconnect and approve access.")
        with AuthorizedSession(credentials) as session:
            response = session.get("https://openidconnect.googleapis.com/v1/userinfo", timeout=12)
            response.raise_for_status()
            profile = response.json()
        if not profile.get("sub") or not profile.get("email"):
            raise GoogleIntegrationError("Google account identity could not be verified.")
        with self.lock:
            if config != self._get("client") or generation != self._generation:
                raise GoogleIntegrationError("Google settings changed during sign-in. Reconnect.")
            self._set("account", {
                "email": profile["email"], "subject": profile["sub"],
                "granted": list(credentials.granted_scopes or credentials.scopes or ()),
                "credentials": json.loads(credentials.to_json()),
            })
            self._generation += 1

    def credentials(self, scope, *, expected_subject=None):
        with self.lock:
            account = self._get("account")
            if not account:
                raise GoogleIntegrationError("Connect Google in Settings → Integrations.")
            if expected_subject is not None and account["subject"] != expected_subject:
                raise GoogleIntegrationError("The Google account changed. Request this action again.")
            if scope and scope not in account["granted"]:
                raise GoogleIntegrationError("Google permission missing. Reconnect with the required access.")
            credentials = Credentials.from_authorized_user_info(account["credentials"])
            if not credentials.valid:
                from google.auth.exceptions import RefreshError, TransportError
                try:
                    credentials.refresh(Request())
                except TransportError:
                    raise GoogleIntegrationError("Google token refresh failed because the network is unavailable.") from None
                except RefreshError:
                    raise GoogleIntegrationError("Google authorization expired or was revoked. Reconnect your account.") from None
                if credentials.granted_scopes is not None:
                    account["granted"] = list(credentials.granted_scopes)
                account["credentials"] = json.loads(credentials.to_json())
                self._set("account", account)
                if scope and scope not in account["granted"]:
                    raise GoogleIntegrationError("Google no longer grants the required permission.")
            return credentials

    def status(self):
        with self.lock:
            account = self._get("account")
            return {
                "imported": bool(self._get("client")), "default_client": self.default_client_available(),
                "email": account.get("email"),
                "subject": account.get("subject"), "granted": account.get("granted", []),
            }

    def disconnect(self):
        with self.lock:
            self._generation += 1
            if self._get("account"):
                self.store.delete_password(KEYCHAIN, "account")


auth = GoogleAuth()
