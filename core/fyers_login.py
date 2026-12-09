"""Authorize a FYERS individual app in the browser, then start Sierra."""

import hashlib
import os
import secrets
import sys
import webbrowser
from getpass import getpass
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from core.fyers_credentials import save_session
from core.trading_alerts import FyersMarketData

AUTH_BASE = "https://api-t1.fyers.in/api/v3"
REDIRECT = "https://trade.fyers.in/api-login/redirect-uri/index.html"


def authorization_code(redirect_url: str, state: str) -> str:
    url = urlsplit(redirect_url)
    if url._replace(query="", fragment="").geturl() != REDIRECT:
        raise ValueError("Paste the final FYERS redirect URL.")
    params = parse_qs(url.query)
    if params.get("state") != [state]:
        raise ValueError("Login state did not match. Start a new FYERS connection.")
    codes = params.get("auth_code", [])
    if len(codes) != 1 or not codes[0]:
        raise ValueError("FYERS did not return an authorization code.")
    return codes[0]


def main() -> int:
    app_id = input("FYERS App ID: ").strip()
    app_secret = getpass("FYERS App Secret (hidden): ").strip()
    if not app_id or not app_secret:
        print("Enter both credentials from your non-trading app.")
        return 1

    state = secrets.token_urlsafe(32)
    login_url = AUTH_BASE + "/generate-authcode?" + urlencode({
        "client_id": app_id, "redirect_uri": REDIRECT,
        "response_type": "code", "state": state,
    })
    if not webbrowser.open(login_url):
        print("Open the FYERS login page in your browser.")
        print(login_url)

    try:
        code = authorization_code(getpass("Paste the full redirect URL after login (hidden): ").strip(), state)
    except ValueError as exc:
        print(str(exc))
        return 1

    try:
        response = requests.post(
            AUTH_BASE + "/validate-authcode",
            json={
                "grant_type": "authorization_code",
                "appIdHash": hashlib.sha256(f"{app_id}:{app_secret}".encode()).hexdigest(),
                "code": code,
            },
            timeout=(5, 10), allow_redirects=False,
        )
        result = response.json()
    except ValueError:
        print("FYERS returned an unexpected authentication response.")
        return 1
    except requests.RequestException:
        print("Could not reach FYERS to exchange the code. Run the connector to try again.")
        return 1

    if not response.ok or not isinstance(result, dict) or result.get("s") != "ok":
        print("FYERS did not issue a token. Check your non-trading App ID and App Secret.")
        return 1
    token = result.get("access_token")
    if not isinstance(token, str) or not token:
        print("FYERS did not return an access token.")
        return 1

    os.environ["SIERRA_FYERS_APP_ID"] = app_id
    os.environ["SIERRA_FYERS_ACCESS_TOKEN"] = token
    try:
        quote = FyersMarketData((app_id, token)).quotes({"symbols": "NSE:NIFTY50-INDEX"})
        verified = quote.get("s") == "ok" and any(
            entry.get("n") == "NSE:NIFTY50-INDEX" and entry.get("s") == "ok"
            for entry in quote.get("d", [])
        )
    except (requests.RequestException, ValueError, AttributeError):
        verified = False
    print("FYERS authorized. Nifty 50 quote verified." if verified else
          "FYERS authorized. Nifty 50 quote could not be verified.")
    if save_session(app_id, token):
        print("FYERS session saved to macOS Keychain. An already-running Sierra can use it.")
    else:
        print("Starting Sierra with FYERS access for this session. Keychain was unavailable.")
    sys.stdout.flush()
    main_file = Path(__file__).resolve().parent.parent / "main.py"
    os.execv(sys.executable, [sys.executable, "-u", str(main_file)])


if __name__ == "__main__":
    raise SystemExit(main())
