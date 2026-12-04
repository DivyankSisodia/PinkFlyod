"""Render the Shorts research dashboard from a saved competitor snapshot."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from html import escape
from pathlib import Path

from . import growth

_TEMPLATE = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_PLACEHOLDERS = re.compile(r"__(?:TITLE|SNAPSHOT|NONCE)__")


def render(channel: dict, nonce: str) -> str:
    fetched_at = channel.get("fetched_at")
    snapshot_time = datetime.fromisoformat(fetched_at) if fetched_at else datetime.now(timezone.utc)
    shorts = [s for s in channel.get("shorts", []) if _VIDEO_ID.fullmatch(s["id"])]
    analysis = growth.analyze(shorts, now=snapshot_time.timestamp())
    title = channel.get("title") or channel["channel_id"]
    rows = []
    for short in shorts:
        timestamp = short["timestamp"]
        ist = datetime.fromtimestamp(timestamp, growth.IST)
        views = short["views"]
        age = max((snapshot_time.timestamp() - timestamp) / 86400, 0.5)
        rows.append({
            "id": short["id"], "title": short["title"], "views": views,
            "comments": short["comments"], "dur": short["duration_s"], "timestamp": timestamp,
            "ist": ist.strftime("%Y-%m-%d %H:%M"), "hour": ist.hour, "wd": growth.DAYS[ist.weekday()],
            "vpd": round(views / age), "lr": 100 * short["likes"] / views if views else None,
        })

    snapshot = {
        "rows": rows, "channel": title, "handle": channel.get("handle"), "subs": channel.get("subscribers"),
        "url": f"https://www.youtube.com/channel/{channel['channel_id']}",
        "total": channel.get("total_shorts"), "listing_capped": channel.get("listing_capped", False),
        "fetched_at": snapshot_time.astimezone(growth.IST).strftime("%Y-%m-%d %H:%M IST") if fetched_at else None,
        "note": channel.get("note"),
        "patterns": {key: analysis.get(key) for key in ("title_median_words", "title_endings", "title_words",
                                                       "tags_used", "top_tags", "hashtags")},
    }
    replacements = {
        "__TITLE__": escape(title),
        "__SNAPSHOT__": json.dumps(snapshot, ensure_ascii=True).replace("<", r"\u003c"),
        "__NONCE__": escape(nonce, quote=True),
    }
    return _PLACEHOLDERS.sub(lambda match: replacements[match[0]], _TEMPLATE)
