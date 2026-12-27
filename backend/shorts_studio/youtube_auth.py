"""One-time YouTube OAuth mint + saved-token loading for the Analytics/Data APIs.

Uses a Desktop-app OAuth client. Run once::

    .venv/bin/python -m shorts_studio.youtube_auth

with the downloaded client JSON saved at ``data/youtube_client_secret.json``.
A browser opens for the channel owner to consent; the resulting token is saved
to ``data/youtube_token.json`` (mode 0600, under ``data/`` which is never
committed). The backend later loads and refreshes that token silently via
:func:`load_credentials`. Token contents are never printed.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date, timedelta
from pathlib import Path

from .config import Settings, load_settings

SCOPES = (
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
)
CLIENT_SECRET_NAME = "youtube_client_secret.json"
TOKEN_NAME = "youtube_token.json"


class YouTubeAuthError(RuntimeError):
    pass


def _google_imports():
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise YouTubeAuthError(
            "Google client libraries are not installed. Run: .venv/bin/python -m pip install -e ."
        ) from exc
    return Request, Credentials, InstalledAppFlow, build


def client_secret_path(settings: Settings) -> Path:
    return settings.data_dir / CLIENT_SECRET_NAME


def token_path(settings: Settings) -> Path:
    return settings.data_dir / TOKEN_NAME


def save_token(credentials, path: Path) -> Path:
    """Write credentials.to_json() to path with owner-only permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(credentials.to_json())
    path.chmod(0o600)
    return path


def load_credentials(settings: Settings):
    """Saved token, refreshed if expired, or None when not signed in yet."""
    path = token_path(settings)
    if not path.is_file():
        return None
    Request, Credentials, _, _ = _google_imports()
    credentials = Credentials.from_authorized_user_file(str(path), list(SCOPES))
    if credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
        save_token(credentials, path)
    return credentials


def mint_credentials(settings: Settings):
    """Browser consent flow against the Desktop client; saves the token."""
    secret = client_secret_path(settings)
    if not secret.is_file():
        raise YouTubeAuthError(
            f"No OAuth client JSON found at {secret}. In Google Cloud Console > Credentials, "
            "open the Desktop app OAuth client, download its JSON, and save it at that path "
            "(named youtube_client_secret.json). It stays private: data/ is never committed."
        )
    _, _, InstalledAppFlow, _ = _google_imports()
    flow = InstalledAppFlow.from_client_secrets_file(str(secret), list(SCOPES))
    credentials = flow.run_local_server(port=0, prompt="consent")
    if not getattr(credentials, "refresh_token", None):
        raise YouTubeAuthError(
            "Google did not return a refresh token, so this sign-in would expire within an hour. "
            f"Delete {token_path(settings)} if it exists and run the command again."
        )
    save_token(credentials, token_path(settings))
    return credentials


def smoke_test(credentials) -> dict:
    """Last-28-days view count for the owned channel (Analytics, ids=channel==MINE)."""
    _, _, _, build = _google_imports()
    analytics = build("youtubeAnalytics", "v2", credentials=credentials, cache_discovery=False)
    end = date.today() - timedelta(days=1)  # Analytics data lags a day or two
    start = end - timedelta(days=27)
    response = (
        analytics.reports()
        .query(ids="channel==MINE", startDate=start.isoformat(), endDate=end.isoformat(), metrics="views")
        .execute()
    )
    rows = response.get("rows") or []
    total = sum(int(row[0]) for row in rows if row)
    return {"start": start.isoformat(), "end": end.isoformat(), "views": total, "days": len(rows)}


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(
        prog="shorts-studio-youtube-auth",
        description="One-time YouTube sign-in: mints data/youtube_token.json from "
        "data/youtube_client_secret.json and smoke-tests the Analytics API.",
    ).parse_args(argv)
    settings = load_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    try:
        credentials = mint_credentials(settings)
    except YouTubeAuthError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"Saved {token_path(settings)} — keep it private (under data/, never committed).")
    try:
        result = smoke_test(credentials)
    except Exception as exc:  # HttpError etc.; the token itself was saved above
        print(f"error: token saved, but the Analytics test call failed: {exc}", file=sys.stderr)
        return 1
    print(
        f"Analytics OK: {result['views']:,} views from {result['start']} to {result['end']} "
        f"({result['days']} days with data)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
