"""Mint GOOGLE_OAUTH_REFRESH_TOKEN for the organizer Google account.

One-time, on a machine with a browser (see docs/integrations/GOOGLE_CALENDAR_SETUP.md):

    python3 -m venv .venv-oauth && source .venv-oauth/bin/activate
    pip install google-auth-oauthlib google-auth
    python scripts/google_oauth_refresh_token.py --client-secrets ~/Downloads/client_secret.json
    # or reuse the OAuth client already in .env:
    python scripts/google_oauth_refresh_token.py --env-file .env

Sign in as the account that owns the screening calendar (it creates the Meet
links, and sends the candidate feedback email when EMAIL_MODE=gmail).
"""

from __future__ import annotations

import argparse
from pathlib import Path

SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/meetings.space.created",
    "https://www.googleapis.com/auth/meetings.space.settings",
    # Post-interview thank-you / feedback email (EMAIL_MODE=gmail).
    "https://www.googleapis.com/auth/gmail.send",
]


def _read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip("'\"")
    missing = [k for k in ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET") if not values.get(k)]
    if missing:
        raise SystemExit(f"{path} is missing {', '.join(missing)}")
    return values


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--client-secrets",
        help="Path to the OAuth 'Desktop app' client JSON downloaded from Google Cloud",
    )
    source.add_argument(
        "--env-file",
        help="Read GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET from this .env",
    )
    parser.add_argument(
        "--login-hint",
        help="Google account to sign in as, e.g. the calendar owner's address",
    )
    args = parser.parse_args()

    from google_auth_oauthlib.flow import InstalledAppFlow

    if args.client_secrets:
        flow = InstalledAppFlow.from_client_secrets_file(args.client_secrets, scopes=SCOPES)
    else:
        env = _read_env(Path(args.env_file))
        client = {
            "installed": {
                "client_id": env["GOOGLE_OAUTH_CLIENT_ID"],
                "client_secret": env["GOOGLE_OAUTH_CLIENT_SECRET"],
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["http://localhost"],
            }
        }
        flow = InstalledAppFlow.from_client_config(client, scopes=SCOPES)
    # prompt=consent so Google returns a refresh token even if access was granted before.
    extra = {"login_hint": args.login_hint} if args.login_hint else {}
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent", **extra)
    if not creds.refresh_token:
        print(
            "No refresh token returned. Remove the app at "
            "https://myaccount.google.com/permissions and run this again."
        )
        return

    print("\nAdd these to apps/core-api/.env:\n")
    print(f"GOOGLE_OAUTH_CLIENT_ID={creds.client_id}")
    print(f"GOOGLE_OAUTH_CLIENT_SECRET={creds.client_secret}")
    print(f"GOOGLE_OAUTH_REFRESH_TOKEN={creds.refresh_token}")


if __name__ == "__main__":
    main()
