"""Own-channel analytics from the saved YouTube OAuth token (see youtube_auth.py).

Channel payload: totals, daily series, top videos, and Studio-style breakdowns
(traffic sources, playback locations, content types, subscribed split, devices,
geographies, demographics). Optional breakdowns degrade to empty lists when
YouTube rejects or omits a query. Video payload adds the retention curve for
one video. Results are cached in-process for five minutes per token/period.
"""
from __future__ import annotations

import copy
import re
import time
from datetime import date, timedelta

from . import youtube_auth
from .config import Settings

ALLOWED_DAYS = (7, 28, 90)
CACHE_SECONDS = 300
TOTALS_METRICS = (
    "views", "estimatedMinutesWatched", "averageViewDuration",
    "likes", "comments", "shares", "subscribersGained", "subscribersLost",
)
DAILY_METRICS = "views,estimatedMinutesWatched,averageViewDuration,subscribersGained,subscribersLost"
TOP_METRICS = ("views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,"
               "likes,comments,shares,subscribersGained")
MINT_COMMAND = ".venv/bin/python -m shorts_studio.youtube_auth"
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_DURATION = re.compile(r"PT(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+)S)?")

_cache: dict[tuple, tuple[float, dict]] = {}


class ChannelAnalyticsError(RuntimeError):
    pass


class NotConnectedError(ChannelAnalyticsError):
    pass


def _default_build(name: str, version: str, credentials):
    _, _, _, build = youtube_auth._google_imports()
    return build(name, version, credentials=credentials, cache_discovery=False)


def _resolve_credentials(settings: Settings, credentials):
    if credentials is not None:
        return credentials
    try:
        loaded = youtube_auth.load_credentials(settings)
    except Exception as error:  # expired/revoked refresh token, missing libraries
        raise NotConnectedError(
            f"Your saved YouTube sign-in needs attention ({error}). Reconnect by running: {MINT_COMMAND}"
        ) from error
    if loaded is None:
        raise NotConnectedError(
            f"YouTube isn't connected yet. Run this once in the PinkFlyod folder, then reopen this page: {MINT_COMMAND}"
        )
    return loaded


def _int(value) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _float(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _rows(response: dict) -> list[list]:
    return response.get("rows") or []


def _report(analytics, *, start: str, end: str, metrics: str, dimensions: str | None = None,
            sort: str | None = None, max_results: int | None = None, filters: str | None = None) -> dict:
    kwargs = {"ids": "channel==MINE", "startDate": start, "endDate": end, "metrics": metrics}
    if dimensions:
        kwargs["dimensions"] = dimensions
    if sort:
        kwargs["sort"] = sort
    if max_results:
        kwargs["maxResults"] = max_results
    if filters:
        kwargs["filters"] = filters
    return analytics.reports().query(**kwargs).execute()


def _safe_rows(analytics, **kwargs) -> list[list]:
    """Optional breakdowns: an unsupported query yields an empty section, not an error page."""
    try:
        return _rows(_report(analytics, **kwargs))
    except Exception:  # noqa: BLE001 - section-level degradation is the point
        return []


def _breakdown(rows: list[list], key_name: str) -> list[dict]:
    return [{key_name: str(row[0]), "views": _int(row[1] if len(row) > 1 else 0),
             "minutes_watched": _int(row[2] if len(row) > 2 else 0)}
            for row in rows if row]


def _cache_get(store: dict, key: tuple):
    hit = store.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return copy.deepcopy(hit[1])
    return None


def _cache_put(store: dict, key: tuple, payload: dict) -> None:
    store[key] = (time.monotonic(), copy.deepcopy(payload))


def _period(days: int) -> tuple[str, str]:
    end = date.today() - timedelta(days=1)  # Analytics data lags a day or two
    start = end - timedelta(days=days - 1)
    return start.isoformat(), end.isoformat()


def _daily_series(analytics, start_s: str, end_s: str, filters: str | None = None) -> list[dict]:
    try:
        rows = _rows(_report(analytics, start=start_s, end=end_s, metrics=DAILY_METRICS,
                             dimensions="day", sort="day", filters=filters))
        return [{"date": row[0], "views": _int(row[1]), "minutes_watched": _int(row[2]),
                 "average_view_duration_s": _float(row[3] if len(row) > 3 else 0),
                 "subscribers_gained": _int(row[4] if len(row) > 4 else 0),
                 "subscribers_lost": _int(row[5] if len(row) > 5 else 0)}
                for row in rows if row]
    except Exception:  # noqa: BLE001 - fall back to the basic daily pair
        rows = _rows(_report(analytics, start=start_s, end=end_s, metrics="views,estimatedMinutesWatched",
                             dimensions="day", sort="day", filters=filters))
        return [{"date": row[0], "views": _int(row[1]), "minutes_watched": _int(row[2]),
                 "average_view_duration_s": 0.0, "subscribers_gained": 0, "subscribers_lost": 0}
                for row in rows if row]


def fetch_channel_analytics(settings: Settings, days: int = 28, *, build_factory=None,
                            credentials=None, cache: dict | None = None) -> dict:
    if days not in ALLOWED_DAYS:
        raise ValueError(f"days must be one of {ALLOWED_DAYS}")
    store = _cache if cache is None else cache
    token_file = youtube_auth.token_path(settings)
    cache_key = (str(token_file), token_file.stat().st_mtime_ns if token_file.is_file() else 0, days)
    hit = _cache_get(store, cache_key)
    if hit is not None:
        return hit

    credentials = _resolve_credentials(settings, credentials)
    build = build_factory or _default_build
    start_s, end_s = _period(days)
    try:
        youtube = build("youtube", "v3", credentials)
        analytics = build("youtubeAnalytics", "v2", credentials)

        channel_items = youtube.channels().list(mine=True, part="snippet,statistics").execute().get("items") or []
        if not channel_items:
            raise ChannelAnalyticsError("YouTube returned no channel for the signed-in account.")
        channel_raw = channel_items[0]
        snippet = channel_raw.get("snippet") or {}
        statistics = channel_raw.get("statistics") or {}
        thumbs = snippet.get("thumbnails") or {}
        channel = {
            "id": channel_raw.get("id", ""),
            "title": snippet.get("title", ""),
            "handle": snippet.get("customUrl", ""),
            "avatar_url": (thumbs.get("medium") or thumbs.get("default") or {}).get("url"),
            "subscribers": None if statistics.get("hiddenSubscriberCount") else _int(statistics.get("subscriberCount")),
            "total_views": _int(statistics.get("viewCount")),
        }

        totals_row = _rows(_report(analytics, start=start_s, end=end_s, metrics=",".join(TOTALS_METRICS)))
        totals_values = (totals_row[0] if totals_row else []) + [0] * len(TOTALS_METRICS)
        totals = {name: totals_values[i] for i, name in enumerate(TOTALS_METRICS)}
        avg_pct_rows = _safe_rows(analytics, start=start_s, end=end_s, metrics="averageViewPercentage")

        daily = _daily_series(analytics, start_s, end_s)

        try:
            top_rows = _rows(_report(analytics, start=start_s, end=end_s, metrics=TOP_METRICS,
                                     dimensions="video", sort="-views", max_results=10))
            top_extended = True
        except Exception:  # noqa: BLE001 - fall back to the basic top-videos metrics
            top_rows = _rows(_report(analytics, start=start_s, end=end_s,
                                     metrics="views,estimatedMinutesWatched,averageViewDuration",
                                     dimensions="video", sort="-views", max_results=10))
            top_extended = False
        titles: dict[str, dict] = {}
        if top_rows:
            video_items = (youtube.videos()
                           .list(part="snippet", id=",".join(str(row[0]) for row in top_rows))
                           .execute().get("items") or [])
            for item in video_items:
                v_thumbs = (item.get("snippet") or {}).get("thumbnails") or {}
                titles[item.get("id", "")] = {
                    "title": (item.get("snippet") or {}).get("title"),
                    "thumbnail_url": (v_thumbs.get("medium") or v_thumbs.get("default") or {}).get("url"),
                }

        def _top(row):
            has = lambda i: _int(row[i]) if top_extended and len(row) > i else 0  # noqa: E731
            return {
                "id": str(row[0]),
                "title": titles.get(str(row[0]), {}).get("title") or "(video no longer available)",
                "thumbnail_url": titles.get(str(row[0]), {}).get("thumbnail_url"),
                "views": _int(row[1] if len(row) > 1 else 0),
                "minutes_watched": _int(row[2] if len(row) > 2 else 0),
                "average_view_duration_s": _float(row[3] if len(row) > 3 else 0),
                "average_view_percentage": _float(row[4] if top_extended and len(row) > 4 else 0),
                "likes": has(5), "comments": has(6), "shares": has(7), "subscribers_gained": has(8),
            }

        top_videos = [_top(row) for row in top_rows if row]
    except ChannelAnalyticsError:
        raise
    except Exception as error:
        raise ChannelAnalyticsError(f"YouTube Analytics request failed: {error}") from error

    # Optional Studio-style breakdowns; each degrades to [] on its own.
    views_minutes = "views,estimatedMinutesWatched"
    traffic_sources = _breakdown(_safe_rows(analytics, start=start_s, end=end_s, metrics=views_minutes,
                                            dimensions="insightTrafficSourceType", sort="-views"), "source")
    playback_locations = _breakdown(_safe_rows(analytics, start=start_s, end=end_s, metrics=views_minutes,
                                               dimensions="insightPlaybackLocationType", sort="-views"), "location")
    subscribed_status = _breakdown(_safe_rows(analytics, start=start_s, end=end_s, metrics=views_minutes,
                                              dimensions="subscribedStatus"), "status")
    devices = _breakdown(_safe_rows(analytics, start=start_s, end=end_s, metrics=views_minutes,
                                    dimensions="deviceType", sort="-views"), "device")
    content_types = _breakdown(_safe_rows(analytics, start=start_s, end=end_s, metrics=views_minutes,
                                          dimensions="creatorContentType", sort="-views"), "type")
    for entry in content_types:
        entry["type"] = entry["type"].upper()
    geographies = _breakdown(_safe_rows(analytics, start=start_s, end=end_s, metrics=views_minutes,
                                        dimensions="country"), "country")
    geographies.sort(key=lambda entry: entry["views"], reverse=True)
    demographics = [{
        "age_group": str(row[0]).removeprefix("age"),
        "gender": str(row[1]),
        "viewer_percentage": _float(row[2] if len(row) > 2 else 0),
    } for row in _safe_rows(analytics, start=start_s, end=end_s, metrics="viewerPercentage",
                            dimensions="ageGroup,gender", sort="gender,ageGroup") if len(row) > 2]

    gained, lost = _int(totals["subscribersGained"]), _int(totals["subscribersLost"])
    payload = {
        "channel": channel,
        "period": {"days": days, "start_date": start_s, "end_date": end_s},
        "totals": {
            "views": _int(totals["views"]),
            "minutes_watched": _int(totals["estimatedMinutesWatched"]),
            "average_view_duration_s": _float(totals["averageViewDuration"]),
            "average_view_percentage": _float(avg_pct_rows[0][0]) if avg_pct_rows and avg_pct_rows[0] else 0.0,
            "likes": _int(totals["likes"]),
            "comments": _int(totals["comments"]),
            "shares": _int(totals["shares"]),
            "subscribers_gained": gained,
            "subscribers_lost": lost,
            "subscribers_net": gained - lost,
        },
        "daily": daily,
        "top_videos": top_videos,
        "traffic_sources": traffic_sources,
        "playback_locations": playback_locations,
        "subscribed_status": subscribed_status,
        "devices": devices,
        "content_types": content_types,
        "geographies": geographies[:10],
        "demographics": demographics,
    }
    _cache_put(store, cache_key, payload)
    return payload


def _duration_seconds(iso8601: str | None) -> int:
    match = _DURATION.fullmatch(iso8601 or "")
    if not match:
        return 0
    parts = {key: int(value or 0) for key, value in match.groupdict().items()}
    return parts["h"] * 3600 + parts["m"] * 60 + parts["s"]


def fetch_video_analytics(settings: Settings, video_id: str, days: int = 28, *, build_factory=None,
                          credentials=None, cache: dict | None = None) -> dict:
    """One video's totals, daily series, traffic sources, and retention curve."""
    if days not in ALLOWED_DAYS:
        raise ValueError(f"days must be one of {ALLOWED_DAYS}")
    if not _VIDEO_ID.fullmatch(video_id or ""):
        raise ValueError("video must be an 11-character YouTube video ID")
    store = _cache if cache is None else cache
    token_file = youtube_auth.token_path(settings)
    cache_key = ("video", str(token_file), token_file.stat().st_mtime_ns if token_file.is_file() else 0,
                 video_id, days)
    hit = _cache_get(store, cache_key)
    if hit is not None:
        return hit

    credentials = _resolve_credentials(settings, credentials)
    build = build_factory or _default_build
    start_s, end_s = _period(days)
    filters = f"video=={video_id}"
    try:
        youtube = build("youtube", "v3", credentials)
        analytics = build("youtubeAnalytics", "v2", credentials)
        items = (youtube.videos()
                 .list(part="snippet,contentDetails,statistics", id=video_id)
                 .execute().get("items") or [])
        if not items:
            raise ChannelAnalyticsError("That video wasn't found for the signed-in channel.")
        item = items[0]
        snippet = item.get("snippet") or {}
        v_thumbs = snippet.get("thumbnails") or {}
        v_stats = item.get("statistics") or {}
        video = {
            "id": item.get("id", video_id),
            "title": snippet.get("title", ""),
            "thumbnail_url": (v_thumbs.get("medium") or v_thumbs.get("default") or {}).get("url"),
            "published_at": snippet.get("publishedAt"),
            "duration_s": _duration_seconds((item.get("contentDetails") or {}).get("duration")),
            "view_count": _int(v_stats.get("viewCount")),
            "like_count": _int(v_stats.get("likeCount")),
            "comment_count": _int(v_stats.get("commentCount")),
        }
    except ChannelAnalyticsError:
        raise
    except Exception as error:
        raise ChannelAnalyticsError(f"YouTube request failed: {error}") from error

    totals_rows = _safe_rows(analytics, start=start_s, end=end_s,
                             metrics=",".join(TOTALS_METRICS) + ",averageViewPercentage", filters=filters)
    if not totals_rows:
        totals_rows = _safe_rows(analytics, start=start_s, end=end_s,
                                 metrics=",".join(TOTALS_METRICS), filters=filters)
    totals_values = (totals_rows[0] if totals_rows else []) + [0] * (len(TOTALS_METRICS) + 1)
    totals = {name: totals_values[i] for i, name in enumerate(TOTALS_METRICS)}
    gained, lost = _int(totals["subscribersGained"]), _int(totals["subscribersLost"])

    retention = [{
        "elapsed_ratio": _float(row[0]),
        "audience_watch_ratio": _float(row[1] if len(row) > 1 else 0),
        "relative_retention": _float(row[2] if len(row) > 2 else 0),
    } for row in _safe_rows(analytics, start=start_s, end=end_s,
                            metrics="audienceWatchRatio,relativeRetentionPerformance",
                            dimensions="elapsedVideoTimeRatio", filters=filters)]
    retention.sort(key=lambda point: point["elapsed_ratio"])

    payload = {
        "video": video,
        "period": {"days": days, "start_date": start_s, "end_date": end_s},
        "totals": {
            "views": _int(totals["views"]),
            "minutes_watched": _int(totals["estimatedMinutesWatched"]),
            "average_view_duration_s": _float(totals["averageViewDuration"]),
            "average_view_percentage": _float(totals_values[len(TOTALS_METRICS)]),
            "likes": _int(totals["likes"]),
            "comments": _int(totals["comments"]),
            "shares": _int(totals["shares"]),
            "subscribers_gained": gained,
            "subscribers_lost": lost,
            "subscribers_net": gained - lost,
        },
        "daily": _daily_series_analytics(analytics, start_s, end_s, filters),
        "traffic_sources": _breakdown(_safe_rows(analytics, start=start_s, end=end_s,
                                                 metrics="views,estimatedMinutesWatched",
                                                 dimensions="insightTrafficSourceType",
                                                 sort="-views", filters=filters), "source"),
        "retention": retention,
    }
    _cache_put(store, cache_key, payload)
    return payload


def _daily_series_analytics(analytics, start_s: str, end_s: str, filters: str) -> list[dict]:
    rows = _safe_rows(analytics, start=start_s, end=end_s, metrics=DAILY_METRICS,
                      dimensions="day", sort="day", filters=filters)
    if rows:
        return [{"date": row[0], "views": _int(row[1]), "minutes_watched": _int(row[2]),
                 "average_view_duration_s": _float(row[3] if len(row) > 3 else 0),
                 "subscribers_gained": _int(row[4] if len(row) > 4 else 0),
                 "subscribers_lost": _int(row[5] if len(row) > 5 else 0)}
                for row in rows if row]
    rows = _safe_rows(analytics, start=start_s, end=end_s, metrics="views,estimatedMinutesWatched",
                      dimensions="day", sort="day", filters=filters)
    return [{"date": row[0], "views": _int(row[1]), "minutes_watched": _int(row[2]),
             "average_view_duration_s": 0.0, "subscribers_gained": 0, "subscribers_lost": 0}
            for row in rows if row]
