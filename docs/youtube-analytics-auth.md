# YouTube Analytics auth (PinkFlyod)

Personal, local-first OAuth for the channel owner's own Analytics data.
Public data for *any* channel (Data API v3) uses the API key in `.env` and
needs no sign-in; Analytics always requires OAuth.

## Google Cloud setup (one time, project "My First Project")

1. Enable **YouTube Data API v3** and **YouTube Analytics API**.
2. Create a **Desktop app** OAuth client (Credentials). A Web application
   client cannot be converted — create a separate Desktop one.
3. Google Auth Platform tabs:
   - **Branding:** app name, your email as support + developer contact.
   - **Data Access:** add scopes
     `https://www.googleapis.com/auth/youtube.readonly` and
     `https://www.googleapis.com/auth/yt-analytics.readonly`
     (add `yt-analytics-monetary.readonly` only for revenue).
   - **Audience:** External, then **Publish app**. Publishing avoids the
     7-day refresh-token expiry of Testing mode and needs no verification
     for personal use (click through the "unverified app" warning when
     signing in). If you stay in Testing, add your own email as a test user
     and re-run the mint command every 7 days.

## Local files (all under `data/`, never committed)

| File | What it is |
|---|---|
| `data/youtube_client_secret.json` | Downloaded Desktop client JSON (rename on save) |
| `data/youtube_token.json` | Minted token with refresh token, mode `0600` |

## Mint the token (one time)

```bash
cd ~/Desktop/PinkFlyod
.venv/bin/python -m pip install -e .          # once, for the Google client libraries
.venv/bin/python -m shorts_studio.youtube_auth
```

A browser opens: sign in as the channel owner, click through the unverified
warning (Advanced → Go to app), and allow. The command saves
`data/youtube_token.json` and smoke-tests `reports.query`
(`ids=channel==MINE`, last 28 days, `views`).

Re-run this command if scopes change (delete `data/youtube_token.json`
first) or if sign-in was revoked. Never paste either JSON file's contents
into chat, issues, or commits.

## In the app

Sidebar **Channel analytics** (`#/analytics`) is a Studio-style dashboard for
7/28/90 days, served by `GET /api/youtube/analytics?days=28` (5-minute
in-process cache): KPI totals (incl. avg. % viewed), a daily graph with
views/watch-time/avg-duration/subscriber toggle, traffic sources, playback
locations, top content, age/gender demographics (viewerPercentage shares),
top geographies, devices, subscribed split, and content types. Selecting a
top video loads `GET /api/youtube/video?video=<id>&days=28` with its audience
retention curve (`elapsedVideoTimeRatio` + `audienceWatchRatio` /
`relativeRetentionPerformance`), per-video traffic, and daily views.

Unique/returning viewer counts are Studio-only: the public API rejects
`uniqueViewers`/`viewerType` as unknown identifiers, so the screen says so
instead of showing invented numbers. If the saved sign-in expires (Testing
mode: 7 days), the screen shows the mint command above.

## Notes

- Service accounts cannot act as a YouTube channel — only the owner's
  OAuth consent works here.
- The backend loads the saved token with
  `shorts_studio.youtube_auth.load_credentials(settings)`, which refreshes
  it silently when expired.
