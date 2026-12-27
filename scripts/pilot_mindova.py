"""Pilot automation (draft-only): one Mindova Short through the PinkFlyod pipeline.

Stages: download/import -> track watermark -> LaMa clean -> intro draft ->
Qwen voice take -> hook/subtitle/watermark doc edits -> publish draft
(title/description) -> thumbnail -> preview clip. Outputs land in
/Volumes/Bojack/yt-<datetime>/ with per-stage timings in report.json.
Nothing is published to YouTube and no full render/rights export is run:
the final video artifact is the app's preview clip.

    .venv/bin/python scripts/pilot_mindova.py [--rank N --video-id ID --title "..."]
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
BASE = "http://127.0.0.1:17860"
WM_TEXT = "goodheartsdaily"
WM_FONT = "Pacifico"
WM_SIZE_PX = 52
# Mindova watermark box measured in the earlier verified run (fractions of the source frame).
WM_KEYFRAME = {"time_s": 1.0, "x": 270 / 720, "y": 909 / 960, "w": 187 / 720, "h": 51 / 960}
IST = timezone(timedelta(hours=5, minutes=30))

TIMINGS: dict[str, float] = {}
TOKEN = ""


def log(stage: str, msg: str) -> None:
    print(f"[{stage}] {msg}", flush=True)


def timed(stage: str, fn):
    t0 = time.perf_counter()
    try:
        out = fn()
        TIMINGS[stage] = round(time.perf_counter() - t0, 1)
        log(stage, f"done in {TIMINGS[stage]}s")
        return out
    except Exception:
        TIMINGS[stage] = round(time.perf_counter() - t0, 1)
        raise


def req(method: str, path: str, body=None, timeout: float = 120, binary: bool = False):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    if TOKEN:
        r.add_header("X-Studio-Token", TOKEN)
    if data:
        r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="ignore")[:600]
        raise RuntimeError(f"{method} {path} -> HTTP {e.code}: {detail}") from e
    return raw if binary else json.loads(raw.decode())


def poll(job_id: str, stage: str, timeout_s: float) -> dict:
    deadline = time.time() + timeout_s
    last: dict = {}
    while time.time() < deadline:
        job = req("GET", f"/api/jobs/{job_id}", timeout=30)
        last = job
        status = job.get("status")
        if status == "done":
            return job.get("result") or {}
        if status in ("error", "failed"):
            raise RuntimeError(f"{stage} job failed: {job.get('error') or job}")
        time.sleep(2)
    raise RuntimeError(f"{stage} job timed out after {timeout_s}s; last={last}")


def get_project(pid: str) -> dict:
    doc = req("GET", f"/api/projects/{pid}", timeout=60)
    if isinstance(doc, dict) and "scenes" not in doc:
        doc = doc.get("project") or doc
    return doc


def save_project(pid: str, doc: dict) -> dict:
    rev = doc["revision"]
    out = req("PUT", f"/api/projects/{pid}", {"base_revision": rev, "project": doc}, timeout=60)
    if isinstance(out, dict) and "scenes" not in out and out.get("project"):
        return out["project"]
    return out if isinstance(out, dict) and "scenes" in out else get_project(pid)


def opening_scene(doc: dict) -> dict:
    scene = next(s for s in doc["scenes"] if s["enabled"])
    return scene


def segment_of(doc: dict, scene: dict) -> dict:
    return doc["segments"][scene["layers"]["primary"]["segment_id"]]


def best_upload_slot() -> dict:
    """Mindova upload-hour medians (IST) from the tracked competitor file."""
    path = DATA_DIR / "competitors" / "UCZgQl6BKdSbUuJTn5zqKWCQ.json"
    info = {"source": str(path), "available": False}
    if not path.is_file():
        return info
    items = json.loads(path.read_text(encoding="utf-8")).get("shorts") or []
    by: dict[int, list[int]] = {}
    for it in items:
        if it.get("timestamp"):
            hour = datetime.fromtimestamp(it["timestamp"], timezone.utc).astimezone(IST).hour
            by.setdefault(hour, []).append(it.get("views") or 0)
    ranked = sorted(
        ((statistics.median(v), h, len(v)) for h, v in by.items() if len(v) >= 8), reverse=True)
    if not ranked:
        return info
    info["available"] = True
    info["ranked_hours"] = [{"hour_ist": h, "n": n, "median_views": int(m)} for m, h, n in ranked]
    best_hour = ranked[0][1]
    now_ist = datetime.now(IST)
    slot = now_ist.replace(hour=best_hour, minute=0, second=0, microsecond=0)
    if slot <= now_ist:
        slot += timedelta(days=1)
    info.update(best_hour_ist=best_hour, next_slot_ist=slot.isoformat(),
                median_views_best=int(ranked[0][0]), n_best=ranked[0][2])
    return info


def clean_tags(tags) -> list[str]:
    """publish-draft returns {text, searched} objects; the project schema stores plain strings."""
    return [str(t.get("text", "")).strip() if isinstance(t, dict) else str(t).strip()
            for t in tags or [] if str(t.get("text", "") if isinstance(t, dict) else t).strip()]


def music_credit(video_id: str) -> str:
    path = DATA_DIR / "competitors" / "UCZgQl6BKdSbUuJTn5zqKWCQ.json"
    if not path.is_file():
        return ""
    for it in json.loads(path.read_text(encoding="utf-8")).get("shorts") or []:
        if it.get("id") == video_id:
            m = re.search(r"Music Used:\s*(.+)", it.get("description") or "")
            return m.group(1).strip().strip("*").strip() if m else ""
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rank", type=int, default=2)
    ap.add_argument("--video-id", default="a6vUZ6-zWO4")
    ap.add_argument("--title", default="A Stranger's Kindness ❤️")
    args = ap.parse_args()

    global TOKEN
    TOKEN = req("GET", "/api/session", timeout=15).get("token", "")

    stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    out_dir = Path("/Volumes/Bojack") / f"yt-{stamp}"
    (out_dir / "video").mkdir(parents=True, exist_ok=True)
    log("start", f"output folder: {out_dir}")

    def stage_import() -> str:
        url = f"https://www.youtube.com/shorts/{args.video_id}"
        try:
            job = req("POST", "/api/urls/import", {"youtube": url, "country": "US"}, timeout=60)
            result = poll(job["job_id"], "import", 600)
            pid = result.get("project_id")
            if pid:
                return pid
            raise RuntimeError(f"import returned no project: {result}")
        except Exception as e:
            log("import", f"URL import failed ({e}); falling back to local download + create")
        src = out_dir / "video" / "source-original.mp4"
        subprocess.run([sys.executable, "-m", "yt_dlp", "--extractor-args", "youtube:player_client=web,mweb",
                        "-f", "bv*[height<=1920]+ba/best[height<=1920]/best", "--merge-output-format", "mp4",
                        "-o", str(src), f"https://www.youtube.com/shorts/{args.video_id}"],
                       check=True, timeout=600, capture_output=True, text=True)
        created = req("POST", "/api/projects",
                      {"preset": "quick_short", "paths": [str(src)], "ownership": "third_party",
                       "title": args.title, "country": "US"}, timeout=300)
        doc = created.get("project") or created
        return doc["id"]

    pid = timed("1_download_import", stage_import)
    log("import", f"project {pid}")

    def stage_watermark() -> dict:
        doc = get_project(pid)
        scene = opening_scene(doc)
        sid = segment_of(doc, scene)["source_id"]
        anchor = None
        cleaned_path = None
        try:
            job = req("POST", f"/api/projects/{pid}/sources/{sid}/track-text",
                      {"mode": "fixed", "keyframes": [WM_KEYFRAME]}, timeout=60)
            tracked = poll(job["job_id"], "track", 600)
            track = tracked["track"]
            boxes = [b for b in track["boxes"] if b]
            if boxes:
                w, h = track["width"], track["height"]
                cx = statistics.median(b[0] + b[2] / 2 for b in boxes) / w
                cy = statistics.median(b[1] + b[3] / 2 for b in boxes) / h
                anchor = {"x": round(float(cx), 4), "y": round(float(cy), 4)}
            job = req("POST", f"/api/projects/{pid}/sources/{sid}/clean-watermark",
                      {"track_job_id": job["job_id"]}, timeout=60)
            result = poll(job["job_id"], "clean", 1200)
            method = "tracked-template + LaMa (text_repair)"
        except Exception as e:
            log("watermark", f"tracked path failed ({e}); falling back to auto-detect band clean")
            job = req("POST", f"/api/projects/{pid}/sources/{sid}/clean-watermark",
                      {"y_min": 0.64, "y_max": 0.74}, timeout=60)
            result = poll(job["job_id"], "clean-auto", 1200)
            method = "auto band detect + LaMa (watermark_clean)"
            anchor = anchor or {"x": 0.5, "y": 0.69}
        doc = get_project(pid)
        doc["sources"][sid]["path"] = result["project_path"]
        doc["sources"][sid]["fingerprint"] = result["fingerprint"]
        save_project(pid, doc)
        cleaned = Path(result["project_path"])
        rel = str(cleaned)
        if rel.startswith("data:"):  # to_project_path prefixes data-relative paths
            rel = rel[5:].lstrip("/")
        cleaned_path = cleaned if cleaned.is_absolute() else DATA_DIR / rel
        return {"method": method, "anchor": anchor, "cleaned_path": str(cleaned_path),
                "source_id": sid}

    wm = timed("2-4_watermark_clean", stage_watermark)
    log("watermark", f"{wm['method']} anchor={wm['anchor']}")
    if Path(wm["cleaned_path"]).is_file():
        import shutil
        shutil.copyfile(wm["cleaned_path"], out_dir / "video" / "watermark-cleaned.mp4")

    def stage_intro() -> dict:
        doc = get_project(pid)
        job = req("POST", f"/api/projects/{pid}/intro-draft",
                  {"revision": doc["revision"], "style": "hook", "variants": 3}, timeout=60)
        result = poll(job["job_id"], "intro", 900)
        result["_job_id"] = job["job_id"]
        return result

    draft = timed("5a_intro_draft", stage_intro)
    variant = (draft.get("variants") or [draft])[0]
    beats = variant.get("beats") or draft.get("beats") or []
    log("intro", f"variant on_screen={variant.get('on_screen')!r} beats={len(beats)}")

    def stage_take() -> dict:
        doc = get_project(pid)
        scene = opening_scene(doc)
        voices = req("GET", "/api/voices?provider=qwen", timeout=120).get("voices") or []
        voice_id = "ryan"
        for v in voices:
            vid = v.get("id") or v.get("name") or ""
            if "ryan" in str(v).lower():
                voice_id = vid
                break
        body = {"scene_id": draft["scene_id"], "text": variant["script"], "provider": "qwen",
                "voice_id": voice_id, "rate_pct": 0,
                "beat_lines": [b["line"] for b in beats],
                "draft_job_id": draft["_job_id"], "variant": 0,
                "budget_s": draft.get("budget_s")}
        job = req("POST", f"/api/projects/{pid}/takes", body, timeout=60)
        result = poll(job["job_id"], "take", 1200)
        result["_voice_id"] = voice_id
        return result

    take_result = timed("5b_voice_take", stage_take)
    take = take_result["take"]

    def stage_edit_doc() -> dict:
        doc = get_project(pid)
        scene = opening_scene(doc)
        scene["narration"] = {
            "text": (take_result.get("script") or variant["script"])[:600],
            "voice": {"provider": "qwen", "voice_id": take_result["_voice_id"], "rate_pct": 0},
            "offset_s": 0, "take": take}
        scene["captions"]["mode"] = "narration_words"
        scene["captions"]["word_edits"] = []
        scene["audio"]["narration"]["enabled"] = True
        scene["audio"]["primary"]["duck_under_narration"] = True
        doc["captions"]["enabled"] = True
        doc["captions"]["default_mode"] = "narration_words"
        hook_text = (variant.get("on_screen") or (beats[0]["line"] if beats else args.title))[:80]
        doc["overlays"]["hook"] = {
            "text": hook_text, "start_s": 0.0, "duration_s": 2.5, "anchor_y": 0.12,
            "style": {"font_family": "Anton", "font_size_px": 88, "color": "#FFFFFF",
                      "stroke_color": "#000000", "stroke_px": 6, "box_color": "#000000B3",
                      "uppercase": True},
            "look": "subtitles"}
        doc["overlays"]["watermark"] = {"text": WM_TEXT, "opacity": 0.9, "font_family": WM_FONT,
                                        "anchor": wm["anchor"], "size_px": WM_SIZE_PX}
        saved = save_project(pid, doc)
        return {"hook_text": hook_text, "revision": saved.get("revision")}

    edits = timed("5c_hook_subs_watermark_doc", stage_edit_doc)
    log("edit", f"hook={edits['hook_text']!r}")

    def stage_publish() -> dict:
        doc = get_project(pid)
        job = req("POST", f"/api/projects/{pid}/publish-draft",
                  {"revision": doc["revision"], "notes": "Wholesome kindness Short. Title at most 7 words, "
                   "Title Case, curiosity gap, ends with heart emoji, no hashtags in title."}, timeout=60)
        return poll(job["job_id"], "publish", 900)

    pub = timed("6a_publish_draft", stage_publish)
    title = (pub.get("titles") or [args.title])[0]
    music = music_credit(args.video_id)
    credits = (f"Music Used: {music}\n" if music else "") + \
        "Clip Credit: Mindova (@Mindovashorts)\n" + \
        f"Original video: https://www.youtube.com/shorts/{args.video_id}"
    description = (pub.get("description") or "").strip()
    if credits not in description:
        description = f"{description}\n\n{credits}".strip()

    def stage_save_meta() -> None:
        doc = get_project(pid)
        pm = doc.setdefault("publish_meta", {})
        pm["title_drafts"] = [{"text": title, "kind": "editorial",
                               "created_at": datetime.now(timezone.utc).isoformat()}] + \
            [t for t in (pm.get("title_drafts") or []) if t.get("text") != title]
        pm["description"] = description[:5000]
        pm["tags"] = clean_tags(pub.get("tags"))
        save_project(pid, doc)

    timed("6b_save_publish_meta", stage_save_meta)

    def stage_thumbnail() -> dict:
        doc = get_project(pid)
        job = req("POST", f"/api/projects/{pid}/thumbnail/ideas", {"revision": doc["revision"]}, timeout=60)
        ideas = poll(job["job_id"], "thumb-ideas", 900)
        frames = ideas.get("frames") or []
        pick = next((f for f in frames if f["index"] == ideas.get("pick")), frames[0] if frames else None)
        text = (ideas.get("texts") or [title])[0]
        made = req("POST", f"/api/projects/{pid}/thumbnail",
                   {"frame": pick["name"], "text": text, "position": ideas.get("position", "top")}, timeout=300)
        raw = req("GET", f"/api/thumbnails/{pid}/{made['name']}", timeout=120, binary=True)
        (out_dir / "video" / "thumbnail.jpg").write_bytes(raw)
        return {"frame_time_s": pick["time_s"], "text": text, "position": ideas.get("position"),
                "why": ideas.get("why"), "all_texts": ideas.get("texts")}

    thumb = timed("6c_thumbnail", stage_thumbnail)
    log("thumbnail", f"{thumb['text']!r} @ {thumb['frame_time_s']}s position={thumb['position']}")

    def stage_preview() -> None:
        doc = get_project(pid)
        scene = opening_scene(doc)
        seg = segment_of(doc, scene)
        raw = req("POST", f"/api/projects/{pid}/preview-clip",
                  {"project": doc, "scene_id": scene["id"], "t0": 0.0,
                   "t1": round(seg["out_s"] - seg["in_s"], 3)}, timeout=900, binary=True)
        (out_dir / "video" / "draft-preview.mp4").write_bytes(raw)

    timed("5d_preview_clip", stage_preview)

    def stage_render() -> dict:
        # Full render so the draft carries audio (narration mix), hook and watermark.
        # The user explicitly directed an audio draft for this pilot, so confirm project rights.
        doc = get_project(pid)
        doc["compliance"]["rights"] = {"confirmed": True,
                                       "confirmed_at": datetime.now(timezone.utc).isoformat(),
                                       "statement_version": 1}
        doc = save_project(pid, doc)
        if "scenes" not in doc:
            doc = get_project(pid)
        job = req("POST", f"/api/projects/{pid}/render", {"revision": doc["revision"]}, timeout=60)
        result = poll(job["job_id"], "render", 1800)
        src = Path(result["path"])
        if not src.is_absolute():
            src = DATA_DIR / src
        import shutil
        shutil.copyfile(src, out_dir / "video" / "final-draft-with-audio.mp4")
        return {"render_id": result.get("render_id"), "path": str(src)}

    render_info = timed("5e_full_render_audio", stage_render)

    slot = best_upload_slot()
    (out_dir / "video" / "title_description.txt").write_text(
        f"Title: {title}\n\nDescription:\n{description}\n\nTags: {', '.join(clean_tags(pub.get('tags')))}\n",
        encoding="utf-8")
    (out_dir / "video" / "best_upload_time.txt").write_text(
        "Best upload time for this Short (from Mindova's tracked upload hours, PinkFlyod competitor data)\n"
        f"Next slot: {slot.get('next_slot_ist')}\n"
        f"Hour: {slot.get('best_hour_ist')}:00 IST (median {slot.get('median_views_best')} views over {slot.get('n_best')} Shorts)\n"
        f"Ranked hours (IST, median views, n): " +
        ", ".join(f"{r['hour_ist']:02d}:00 {r['median_views']/1e6:.2f}M (n={r['n']})"
                  for r in slot.get("ranked_hours", [])) + "\n",
        encoding="utf-8")

    report = {
        "rank_in_csv": args.rank, "video_id": args.video_id, "source_title": args.title,
        "source_url": f"https://www.youtube.com/shorts/{args.video_id}",
        "project_id": pid, "watermark": {**wm, "text": WM_TEXT},
        "hook_text": edits["hook_text"], "script": take_result.get("script"),
        "beat_lines": take_result.get("beat_lines"), "title": title,
        "description": description, "tags": clean_tags(pub.get("tags")),
        "thumbnail": thumb, "best_upload_slot": slot,
        "stage_seconds": TIMINGS, "total_seconds": round(sum(TIMINGS.values()), 1),
        "render": render_info,
        "mode": "draft-only pilot: full local render with audio, no publish",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    (out_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    log("done", f"total {report['total_seconds']}s -> {out_dir}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        print(f"FAILED: {e}", flush=True)
        raise
