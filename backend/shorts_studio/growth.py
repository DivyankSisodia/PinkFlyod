"""Competitor Shorts research: fetch a channel's public Shorts with yt-dlp, then work out what performs for it.

Everything comes from public metadata (title, views, likes, comments, length, upload time). Upload times are exact;
"performance" is views compared with the channel's own median, so a big channel doesn't drown out a small one.
Shorts younger than ``MIN_AGE_DAYS`` are left out of the timing and length stats because they haven't had time to
collect views yet. Nothing here estimates audience geography: YouTube only shows that to the channel owner.
"""
from __future__ import annotations

import json
import re
import statistics as st
import tempfile
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from zoneinfo import ZoneInfo

from .config import Settings
from .jobs import JobContext, JobError

IST = ZoneInfo("Asia/Kolkata")
US_EAST = ZoneInfo("America/New_York")
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MIN_AGE_DAYS = 3
OUTLIER_LIFT = 3.0            # a Short with 3x the channel's median views or more
DEFAULT_LIMIT = 60
MAX_LIMIT = 300
LISTING_LIMIT = 450
DURATION_BUCKETS = [(0, 15), (15, 25), (25, 35), (35, 45), (45, 61), (61, 181)]
CHANNEL_ID = re.compile(r"UC[0-9A-Za-z_-]{22}")
STOP = set("the a an to of for and in on is this his her was with he she they it that be at by not so us than "
           "you your my me i we our him them their its".split())
_fetch_save_lock = Lock()


class GrowthError(Exception):
    pass


def _dir(settings: Settings) -> Path:
    d = settings.data_dir / "competitors"
    d.mkdir(parents=True, exist_ok=True)
    return d


def channel_url(text: str) -> str:
    """A channel's Shorts tab URL from a channel link, @handle or UC… id."""
    text = text.strip()
    if not text:
        raise GrowthError("Paste a channel link, @handle or channel ID.")
    if CHANNEL_ID.fullmatch(text):
        return f"https://www.youtube.com/channel/{text}/shorts"
    if re.fullmatch(r"@[\w.\-]{2,100}", text):
        return f"https://www.youtube.com/{text}/shorts"
    m = re.match(r"^(?:https?://)?(?:www\.|m\.)?youtube\.com/(@[\w.\-]{2,100}|channel/UC[0-9A-Za-z_-]{22}|c/[\w.\-]+|user/[\w.\-]+)(?=[/?#]|$)",
                 text)
    if not m:
        raise GrowthError("That isn't a YouTube channel link. Use a link like youtube.com/@name or a channel ID.")
    return f"https://www.youtube.com/{m.group(1)}/shorts"


# ── storage ─────────────────────────────────────────────────────────────────
def _path(settings: Settings, cid: str) -> Path:
    if not CHANNEL_ID.fullmatch(cid):
        raise GrowthError("Unknown competitor.")
    return _dir(settings) / f"{cid}.json"


def load(settings: Settings, cid: str) -> dict:
    p = _path(settings, cid)
    if not p.is_file():
        raise GrowthError("Unknown competitor.")
    return json.loads(p.read_text(encoding="utf-8"))


def save(settings: Settings, data: dict) -> None:
    p = _path(settings, data["channel_id"])
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".comp-")
    with open(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    Path(tmp).replace(p)


def remove(settings: Settings, cid: str) -> None:
    _path(settings, cid).unlink(missing_ok=True)


def all_channels(settings: Settings) -> list[dict]:
    out = []
    for p in sorted(_dir(settings).glob("UC*.json")):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


# ── fetching ────────────────────────────────────────────────────────────────
class _Quiet:
    def debug(self, _m: str) -> None: pass
    def warning(self, _m: str) -> None: pass
    def error(self, _m: str) -> None: pass


def _short_row(info: dict) -> dict | None:
    ts = info.get("timestamp")
    if not ts or not info.get("id"):
        return None
    return {"id": info["id"], "title": info.get("title") or "", "views": int(info.get("view_count") or 0),
            "likes": int(info.get("like_count") or 0), "comments": int(info.get("comment_count") or 0),
            "duration_s": float(info.get("duration") or 0), "timestamp": int(ts),
            "description": (info.get("description") or "")[:600], "tags": list(info.get("tags") or [])[:40]}


def _saved_shorts(settings: Settings, cid: str) -> dict[str, dict]:
    try:
        return {short["id"]: short for short in load(settings, cid).get("shorts", [])}
    except GrowthError:
        return {}


def fetch(settings: Settings, link: str, ctx: JobContext, limit: int = DEFAULT_LIMIT, delay_s: float = 1.2) -> dict:
    """List a channel's Shorts, then read full metadata for the newest ``limit`` of them (one at a time, politely).

    YouTube sometimes asks for a sign-in after many requests. After a few refusals in a row the fetch stops and keeps
    what it has, marking the result ``partial``; already-saved Shorts are kept and refreshed on the next run."""
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    url = channel_url(link)
    limit = max(5, min(MAX_LIMIT, limit))
    ctx.progress(3, "Listing the channel's Shorts")
    base = {"quiet": True, "no_warnings": True, "logger": _Quiet(), "skip_download": True}
    try:
        with YoutubeDL({**base, "extract_flat": "in_playlist", "playlistend": LISTING_LIMIT}) as y:
            listing = y.extract_info(url, download=False)
    except DownloadError as e:
        raise JobError(f"Couldn't read that channel's Shorts: {str(e).removeprefix('ERROR: ')[:200]}") from None
    entries = [e for e in (listing.get("entries") or []) if e and e.get("id")]
    cid = listing.get("channel_id") or listing.get("id") or ""
    if not CHANNEL_ID.fullmatch(cid):
        raise JobError("YouTube didn't return a channel ID for that link.")
    if not entries:
        raise JobError("That channel has no public Shorts.")
    old = _saved_shorts(settings, cid)
    flat_views = {e["id"]: int(e["view_count"]) for e in entries if e.get("view_count") is not None}
    listed = list(dict.fromkeys(e["id"] for e in entries))
    wanted = sorted(listed[:limit], key=lambda vid: vid in old)  # fill gaps before re-reading saved Shorts
    shorts: dict[str, dict] = {}
    refused = 0
    note = ""
    with YoutubeDL(base) as y:
        for i, vid in enumerate(wanted):
            ctx.cancel.check("competitor fetch")
            ctx.progress(5 + 90 * i / len(wanted), f"Reading Short {i + 1} of {len(wanted)}")
            try:
                info = y.extract_info(f"https://www.youtube.com/shorts/{vid}", download=False)
                if info and info.get("view_count") is None and vid in flat_views:
                    info["view_count"] = flat_views[vid]
                row = _short_row(info) if info else None
                refused = 0
            except DownloadError as e:
                row = None
                blocked = "not a bot" in str(e).lower() or "sign in" in str(e).lower()
                refused = refused + 1 if blocked else 0
                if refused >= 4:
                    note = "YouTube asked for a sign-in. A later refresh will try missing Shorts first."
                    break
            if row:
                shorts[vid] = row
            if delay_s:
                time.sleep(delay_s)

    ctx.cancel.check("competitor fetch")
    with _fetch_save_lock:
        # Merge with the latest saved snapshot so concurrent fetches keep all newly collected rows.
        for vid, row in _saved_shorts(settings, cid).items():
            shorts.setdefault(vid, {**row, "views": flat_views.get(vid, row["views"])})
        if not shorts:
            raise JobError(note or "YouTube didn't return details for any of this channel's Shorts. Try again later.")
        missing = sum(vid not in shorts for vid in wanted)
        if missing:
            note = f"Full details are missing for {missing} of {len(wanted)} requested Shorts. {note}".strip()
        data = {"channel_id": cid, "title": listing.get("channel") or listing.get("title") or cid,
                "handle": listing.get("uploader_id") or "", "subscribers": listing.get("channel_follower_count"),
                "url": f"https://www.youtube.com/channel/{cid}", "total_shorts": len(listed),
                "listing_capped": len(entries) >= LISTING_LIMIT,
                "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "status": "partial" if note else "complete", "note": note,
                "shorts": sorted(shorts.values(), key=lambda s: -s["timestamp"])}
        save(settings, data)
    ctx.progress(98, "Working out what performs")
    return summary(data)


# ── analysis ────────────────────────────────────────────────────────────────
def _median(values: list[float]) -> float:
    return float(st.median(values)) if values else 0.0


def _bucket_label(lo: int, hi: int) -> str:
    return f"{lo}–{hi - 1}s" if hi <= 61 else "60s+"


def _title_ending(title: str) -> str:
    tail = re.findall(r"[^\w\s,.'’!?\-:\"()]+", title)
    return "".join(tail).replace("\ufe0f", "").strip() or "(none)"


def analyze(shorts: list[dict], now: float | None = None) -> dict:
    """Stats for one channel's Shorts. ``lift`` = views ÷ the channel's median views."""
    now = now or time.time()
    if not shorts:
        return {"count": 0}
    views = [s["views"] for s in shorts]
    med = _median(views) or 1.0
    rows = []
    for s in shorts:
        t = datetime.fromtimestamp(s["timestamp"], timezone.utc)
        age = max((now - s["timestamp"]) / 86400, 0.25)
        rows.append({**s, "lift": s["views"] / med, "age_days": age, "views_per_day": s["views"] / age,
                     "ist": t.astimezone(IST), "east": t.astimezone(US_EAST)})
    settled = [r for r in rows if r["age_days"] >= MIN_AGE_DAYS] or rows

    def grouped(key) -> list[dict]:
        g: dict = {}
        for r in settled:
            g.setdefault(key(r), []).append(r)
        return [{"key": k, "count": len(v), "median_views": _median([x["views"] for x in v]),
                 "median_lift": round(_median([x["lift"] for x in v]), 2)} for k, v in g.items()]

    hours = sorted(grouped(lambda r: r["ist"].hour), key=lambda x: x["key"])
    weekdays = sorted(grouped(lambda r: r["ist"].weekday()), key=lambda x: x["key"])
    for w in weekdays:
        w["key"] = DAYS[w["key"]]
    lengths = []
    for lo, hi in DURATION_BUCKETS:
        v = [r for r in settled if lo <= r["duration_s"] < hi]
        if v:
            lengths.append({"key": _bucket_label(lo, hi), "count": len(v),
                            "median_views": _median([x["views"] for x in v]),
                            "median_lift": round(_median([x["lift"] for x in v]), 2)})
    times = sorted(r["timestamp"] for r in rows)
    span_days = max((times[-1] - times[0]) / 86400, 1)
    per_day = Counter(r["ist"].date() for r in rows)
    words = Counter(w.lower() for r in rows for w in re.findall(r"[A-Za-z']+", r["title"]) if w.lower() not in STOP)
    endings = Counter(_title_ending(r["title"]) for r in rows)
    tags = Counter(t.lower() for r in rows for t in r.get("tags") or [])
    hashtags = Counter(h.lower() for r in rows for h in re.findall(r"#\w+", r.get("description") or ""))
    outliers = sorted((r for r in rows if r["lift"] >= OUTLIER_LIFT), key=lambda r: -r["lift"])
    weakest = sorted(settled, key=lambda r: r["lift"])[:8]

    def brief(r: dict) -> dict:
        return {"id": r["id"], "title": r["title"], "views": r["views"], "lift": round(r["lift"], 2),
                "duration_s": r["duration_s"], "views_per_day": round(r["views_per_day"]),
                "uploaded_ist": r["ist"].strftime("%Y-%m-%d %H:%M"), "likes": r["likes"], "comments": r["comments"]}

    return {
        "count": len(rows), "settled_count": len(settled), "median_views": med,
        "mean_views": float(st.mean(views)), "max_views": max(views),
        "median_duration_s": _median([r["duration_s"] for r in rows]),
        "median_like_rate": round(_median([100 * r["likes"] / r["views"] for r in rows if r["views"]]), 2),
        "posts_per_week": round(len(rows) / span_days * 7, 1),
        "posts_per_active_day": round(_median(list(per_day.values())), 1),
        "first_upload": datetime.fromtimestamp(times[0], timezone.utc).isoformat(timespec="minutes"),
        "last_upload": datetime.fromtimestamp(times[-1], timezone.utc).isoformat(timespec="minutes"),
        "hours_ist": hours, "weekdays_ist": weekdays, "lengths": lengths,
        "title_median_words": _median([len(r["title"].split()) for r in rows]),
        "title_endings": endings.most_common(6), "title_words": words.most_common(25),
        "tags_used": sum(1 for r in rows if r.get("tags")), "top_tags": tags.most_common(20),
        "hashtags": hashtags.most_common(8),
        "outlier_count": len(outliers), "outliers": [brief(r) for r in outliers[:25]],
        "weakest": [brief(r) for r in weakest],
        "recent": [brief(r) for r in sorted(rows, key=lambda r: -r["timestamp"])[:30]],
    }


def summary(data: dict) -> dict:
    meta = {k: data.get(k) for k in ("channel_id", "title", "handle", "subscribers", "url", "total_shorts",
                                       "fetched_at", "status", "note")}
    return {**meta, "analysis": analyze(data.get("shorts", []))}


def min_sample(total: int) -> int:
    """Fewest Shorts a time slot or length needs before it can rank: 3, or 5% of the Shorts on big samples."""
    return max(3, round(total * 0.05))


def _slot_label(hour: int) -> str:
    """An IST hour with the matching US Eastern time (today's offset)."""
    today = datetime.now(IST).replace(hour=hour, minute=0, second=0, microsecond=0)
    return f"{hour:02d}:00 IST · {today.astimezone(US_EAST).strftime('%-I %p')} ET"


def insights(channels: list[dict]) -> dict:
    """What all tracked competitors have in common: posting slots and lengths ranked by lift (views ÷ channel median,
    so each channel counts the same), plus their biggest outliers. Slots and lengths need ``min_sample`` Shorts."""
    now = time.time()
    rows = []
    for c in channels:
        a_shorts = c.get("shorts", [])
        med = _median([s["views"] for s in a_shorts]) or 1.0
        for s in a_shorts:
            age = (now - s["timestamp"]) / 86400
            rows.append({**s, "channel": c.get("title"), "lift": s["views"] / med, "age_days": age,
                         "ist": datetime.fromtimestamp(s["timestamp"], timezone.utc).astimezone(IST)})
    if not rows:
        return {"channels": 0}
    settled = [r for r in rows if r["age_days"] >= MIN_AGE_DAYS] or rows
    min_n = min_sample(len(settled))
    by_hour: dict[int, list[dict]] = {}
    for r in settled:
        by_hour.setdefault(r["ist"].hour, []).append(r)
    slots = [{"hour_ist": h, "label": _slot_label(h), "count": len(v),
              "median_lift": round(_median([x["lift"] for x in v]), 2)}
             for h, v in by_hour.items() if len(v) >= min_n]
    slots.sort(key=lambda s: -s["median_lift"])
    busiest = sorted(({"hour_ist": h, "label": _slot_label(h), "count": len(v)} for h, v in by_hour.items()),
                     key=lambda s: -s["count"])[:3]
    lengths = []
    for lo, hi in DURATION_BUCKETS:
        v = [r for r in settled if lo <= r["duration_s"] < hi]
        if len(v) >= min_n:
            lengths.append({"key": _bucket_label(lo, hi), "count": len(v),
                            "median_lift": round(_median([x["lift"] for x in v]), 2)})
    best_len = max(lengths, key=lambda x: x["median_lift"]) if lengths else None
    window = sorted(by_hour, key=lambda h: (h - 4) % 24)
    nxt = None
    if slots:
        now_ist = datetime.now(IST)
        for s in slots[:3]:
            cand = now_ist.replace(hour=s["hour_ist"], minute=0, second=0, microsecond=0)
            if cand <= now_ist:
                cand += timedelta(days=1)
            if nxt is None or cand < nxt["at"]:
                nxt = {"at": cand, "label": s["label"], "median_lift": s["median_lift"]}
    outliers = sorted((r for r in rows if r["lift"] >= OUTLIER_LIFT), key=lambda r: -r["lift"])[:20]
    return {
        "channels": len(channels), "shorts": len(rows),
        "best_slots": slots[:5], "busiest_slots": busiest,
        "posting_window_ist": [window[0], window[-1]] if window else None,
        "lengths": lengths, "best_length": best_len,
        "next_slot": {**nxt, "at": nxt["at"].isoformat(timespec="minutes")} if nxt else None,
        "outliers": [{"id": r["id"], "title": r["title"], "channel": r["channel"], "views": r["views"],
                      "lift": round(r["lift"], 2), "duration_s": r["duration_s"]} for r in outliers],
    }


def prompt_evidence(channels: list[dict], limit: int = 8) -> str:
    """A compact text summary of what the tracked competitors' Shorts did, for a writing model to learn tone from:
    each channel's biggest outliers and weakest Shorts by lift, and their title habits. '' when nothing is tracked."""
    lines = []
    for c in channels[:4]:
        a = analyze(c.get("shorts", []))
        if not a.get("count"):
            continue
        lines.append(f"{c.get('title')}: {a['count']} Shorts, median {a['median_views']:,.0f} views, titles about "
                     f"{a['title_median_words']:.0f} words.")
        lines += [f"  hit {o['lift']:.1f}×: {o['title']}" for o in a["outliers"][:limit]]
        lines += [f"  flop {o['lift']:.2f}×: {o['title']}" for o in a["weakest"][:3]]
    return "\n".join(lines)
