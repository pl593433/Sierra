"""Authenticated, read-only access to the GitHub REST API."""

from getpass import getpass

import requests

from core.integration_tokens import get_token, remove_token, save_token

ACCOUNT = "github"
API = "https://api.github.com"


class GitHubError(RuntimeError):
    pass


def fetch(path, *, token=None, params=None):
    try:
        token = get_token(ACCOUNT) if token is None else token
    except Exception:
        raise GitHubError("Could not access the system credential vault.") from None
    if not token:
        raise GitHubError("GitHub is not connected. Run Connect_GitHub.command.")
    try:
        response = requests.get(
            API + path, params=params, timeout=(4, 12), allow_redirects=False,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2026-03-10",
            },
        )
    except requests.RequestException:
        raise GitHubError("Could not reach GitHub. Check the connection and retry.") from None
    if response.status_code == 429 or (
        response.status_code == 403 and (
            response.headers.get("X-RateLimit-Remaining") == "0" or "Retry-After" in response.headers
        )
    ):
        raise GitHubError("GitHub rate limited the request. Try again later.")
    if response.status_code == 401:
        raise GitHubError("GitHub rejected the token. Reconnect with a valid token.")
    if response.status_code in (403, 404):
        raise GitHubError("GitHub denied access or could not find this resource. Check the name and token permissions.")
    if response.status_code != 200:
        raise GitHubError(f"GitHub returned HTTP {response.status_code}.")
    try:
        return response.json()
    except ValueError:
        raise GitHubError("GitHub returned an unreadable response.") from None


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
