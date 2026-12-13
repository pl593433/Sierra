"""Authenticated, read-only access to the GitHub REST API."""

from getpass import getpass
import json

import requests

from core.integration_tokens import get_token, remove_token, save_token

ACCOUNT = "github"
API = "https://api.github.com"


class GitHubError(RuntimeError):
    def __init__(self, message, *, status=None):
        super().__init__(message)
        self.status = status


def fetch(path, *, token=None, params=None, anonymous=False, max_bytes=None):
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10"}
    if not anonymous:
        try:
            token = get_token(ACCOUNT) if token is None else token
        except Exception:
            raise GitHubError("Could not access the system credential vault.") from None
        if not token:
            raise GitHubError("GitHub is not connected. Run Connect_GitHub.command.")
        headers["Authorization"] = f"Bearer {token}"
    options = {"stream": True} if max_bytes is not None else {}
    try:
        response = requests.get(
            API + path, params=params, timeout=(4, 12), allow_redirects=False,
            headers=headers, **options,
        )
    except requests.RequestException:
        raise GitHubError("Could not reach GitHub. Check the connection and retry.") from None
    try:
        return _response_json(response, max_bytes)
    finally:
        if max_bytes is not None:
            response.close()


def _response_json(response, max_bytes):
    if response.status_code == 429 or (
        response.status_code == 403 and (
            response.headers.get("X-RateLimit-Remaining") == "0" or "Retry-After" in response.headers
        )
    ):
        raise GitHubError("GitHub rate limited the request. Try again later.", status=429)
    if response.status_code == 401:
        raise GitHubError("GitHub rejected the token. Reconnect with a valid token.")
    if response.status_code in (403, 404):
        raise GitHubError("GitHub denied access or could not find this resource. Check the name and token permissions.",
                          status=response.status_code)
    if response.status_code != 200:
        raise GitHubError(f"GitHub returned HTTP {response.status_code}.", status=response.status_code)
    try:
        if max_bytes is not None:
            buffer = bytearray()
            for chunk in response.iter_content(chunk_size=32_768):
                buffer.extend(chunk)
                if len(buffer) > max_bytes:
                    raise GitHubError("GitHub response exceeds the download limit.")
            return json.loads(buffer)
        return response.json()
    except ValueError:
        raise GitHubError("GitHub returned an unreadable response.") from None
    except requests.RequestException:
        raise GitHubError("Could not reach GitHub. Check the connection and retry.") from None


def main():
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Connect Sierra to your GitHub account.")
    parser.add_argument("--disconnect", action="store_true", help="Remove Sierra's saved token")
    args = parser.parse_args()
    try:
        if args.disconnect:
            remove_token(ACCOUNT)
            print("GitHub disconnected from Sierra.")
            return
        if not sys.stdin.isatty():
            raise GitHubError("Run this setup in Terminal to enter the token securely.")
        token = getpass("GitHub personal access token: ").strip()
        if not token or not token.isascii() or any(char.isspace() for char in token):
            raise GitHubError("Enter a valid GitHub personal access token.")
        profile = fetch("/user", token=token)
        save_token(ACCOUNT, token)
        print(f"GitHub connected as @{profile['login']}.")
    except GitHubError as exc:
        raise SystemExit(str(exc)) from None
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("GitHub setup cancelled.") from None
    except Exception:
        raise SystemExit("GitHub setup could not access the credential vault or verify the account.") from None


if __name__ == "__main__":
    main()
