"""Draft a short opening voice line from local video frames. Voice generation is a separate action."""
from __future__ import annotations

import base64
import math
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import ai_log, growth, narration_plan, providers
from .config import Settings
from .jobs import JobContext, JobError
from .render.ffmpeg import FFmpegError, run
from .timeline.resolve import resolve



def opening_clip(doc: dict) -> tuple[dict, dict, dict]:
    scene = next((scene for scene in doc["scenes"] if scene["enabled"]), None)
    if scene is None:
        raise JobError("Enable a video scene at the start of the timeline first.")
    primary = scene["layers"]["primary"]
    segment = doc["segments"].get(primary.get("segment_id"))
    source = doc["sources"].get(segment["source_id"]) if segment else None
    if not source or source["kind"] != "video":
        raise JobError("Put a video clip at the start of the timeline to draft an intro.")
    return scene, segment, source


# Each draft offers several takes on the same footage, so the creator can pick the voice that fits the clip.
ANGLES = [
    ("Anticipation", "Use anticipation: tell the viewer there's a moment coming that's worth waiting for, and make "
     "them wait for it."),
    ("Curiosity", "Use curiosity: open with the question this clip answers (why is he doing that?) and hold the "
     "answer until the payoff frame."),
    ("The feeling", "Lead with the feeling or the trait the payoff shows (respect, kindness, pride, being raised "
     "right) and let the clip prove it."),
]
MAX_VARIANTS = len(ANGLES)


def draft(settings: Settings, config: dict, doc: dict, notes: str, ctx: JobContext, *, style: str = "hook",
          variants: int = MAX_VARIANTS) -> dict:
    scene, segment, source = opening_clip(doc)
    path = settings.resolve_media_path(source["path"])
    if not path.is_file():
        raise JobError("Relink the opening video before drafting an intro.")
    timeline = resolve(doc)
    opening_seconds = timeline["scenes"][0]["duration_s"]
    max_seconds = room_for_voice(doc, scene, segment, timeline)
    start, end = segment["in_s"], segment["out_s"]
    is_story = style == "story"
    layer = next(layer for layer in timeline["scenes"][0]["layers"] if layer["slot"] == "primary")
    speed = layer["speed"]
    max_seconds = min(max_seconds, opening_seconds, (end - start) / speed)
    visible_end = min(end, start + max_seconds * speed)
    count = min(narration_plan.MAX_FRAMES, max(4, math.ceil((end - start) * 1.5))) if is_story else min(6, max(1, math.ceil((end - start) * 2)))
    timestamps = [round(start + (visible_end - start) * (i + 0.25) / count, 3) for i in range(count)]
    market = {"US": "United States", "CA": "Canada", "BOTH": "United States and Canada"}[doc["audience"]["country"]]
    budget = max_seconds if is_story else min(4.0, max_seconds)
    summary = (f"Project title: {doc['title']}\nSource title: {source['display_name']}\nAudience: {market}\n"
               f"Mode: {style}. Total speaking window: {budget:.2f} seconds, including pauses.")
    frames = []
    if notes.strip():
        summary += (f"\nWhat the creator wants in the voiceover (include it unless the frames contradict it): "
                    f"{notes.strip()}")
    evidence = growth.prompt_evidence(growth.all_channels(settings))
    if evidence:
        summary += ("\nTitles of similar Shorts and how they did against their channel's median views (tone "
                    "reference only, never copy them):\n" + evidence)
    content = [{"type": "text", "text": summary}]
    try:
        ctx.progress(7, "Checking OpenCode model capabilities")
        image_type = providers.go_image_format(config)
        suffix = ".jpg" if image_type == "image/jpeg" else ".png"
        with tempfile.TemporaryDirectory(dir=settings.scratch_dir, prefix="intro-") as temp:
            for index, timestamp in enumerate(timestamps):
                ctx.progress(15 + 45 * index / count, "Sampling the opening clip")
                frame = Path(temp) / f"frame-{index}{suffix}"
                run(["-ss", str(timestamp), "-i", str(path), "-map", "0:v:0", "-an", "-frames:v", "1",
                     "-vf", "scale=640:640:force_original_aspect_ratio=decrease", str(frame)],
                    label="sample frame", cancel=ctx.cancel, timeout=30)
                if not frame.is_file():
                    continue
                encoded = base64.b64encode(frame.read_bytes()).decode("ascii")
                frames.append(timestamp)
                content.append({"type": "text", "text": f"Frame {len(frames)} at source time {timestamp:.2f}s, scene time {(timestamp - start) / speed:.2f}s"})
                content.append({"type": "image_url", "image_url": {"url": f"data:{image_type};base64,{encoded}"}})
        if len(content) == 1:
            raise JobError("Couldn’t read frames from the opening clip.")
        ctx.cancel.check("draft intro")
        angles = ANGLES[:max(1, min(MAX_VARIANTS, variants))]
        ctx.progress(75, (f"Writing {len(angles)} versions" if len(angles) > 1 else "Drafting")
                     + (" of the story" if is_story else " of the intro") + f" with {config['OPENCODE_GO_MODEL']}")

        def ask(angle: tuple[str, str]) -> str:
            instructions = narration_plan.prompt(style)
            if len(angles) > 1:
                instructions += f" Angle for this version: {angle[1]}"
            return providers.go_chat(config, instructions, content, ctx.job_id)

        with ThreadPoolExecutor(max_workers=len(angles)) as pool:
            replies = list(pool.map(lambda a: _attempt(ask, a), angles))
    except FFmpegError:
        raise JobError("Couldn’t read frames from the opening clip.") from None
    except providers.ProviderError as error:
        raise JobError(str(error)) from None
    ctx.cancel.check("draft intro")
    event = {"event": "narration_plan", "version": 1, "job_id": ctx.job_id, "project_id": doc["id"],
             "revision": doc["revision"], "scene_id": scene["id"], "mode": style, "budget_s": budget,
             "model": config["OPENCODE_GO_MODEL"], "sampled_source_seconds": frames}
    secrets = [config.get("OPENCODE_GO_API_KEY", ""), config.get("ELEVENLABS_API_KEY", "")]
    found, errors = [], []
    for (name, _), (raw, failure) in zip(angles, replies):
        try:
            if failure:
                raise failure
            beats, script, extra = narration_plan.parse_plan(raw, style, frames)
        except (JobError, providers.ProviderError) as error:
            errors.append(str(error))
            ai_log.write({**event, "angle": name, "status": "invalid", "error": str(error)}, secrets)
            continue
        ai_log.write({**event, "angle": name, "status": "ready", "beats": beats, "script": script}, secrets)
        if script not in {v["script"] for v in found}:
            found.append({"angle": name, "beats": beats, "script": script, **extra})
    if not found:
        raise JobError(errors[0] if errors else "The model didn't return a narration plan. Redraft to try again.")
    beats, script = found[0]["beats"], found[0]["script"]
    ctx.progress(95, "Intro ready for your review")
    return {"script": script, "beats": beats, "variants": found, "budget_s": budget, "draft_job_id": ctx.job_id, "style": "story" if is_story else "hook",
            "scene_id": scene["id"], "segment_id": scene["layers"]["primary"]["segment_id"],
            "source_id": segment["source_id"], "in_s": start, "out_s": end, "opening_seconds": opening_seconds,
            "max_seconds": max_seconds, "model": config["OPENCODE_GO_MODEL"]}


def _attempt(fn, angle):
    """(reply, None) or (None, error), so one failed version doesn't sink the others."""
    try:
        return fn(angle), None
    except providers.ProviderError as error:
        return None, error


def room_for_voice(doc: dict, scene: dict, segment: dict, timeline: dict) -> float:
    """How long the opening voice can run: the whole opening clip, and no more than the project's length cap
    leaves once the other scenes are counted. Mirrors ops.openingVoiceRoom in the frontend."""
    speed = scene["layers"]["primary"].get("playback", {}).get("speed", 1) or 1
    clip = (segment["out_s"] - segment["in_s"]) / speed
    cap = doc["output"].get("max_duration_s")
    if cap:
        others = timeline["duration_s"] - timeline["scenes"][0]["duration_s"]
        clip = min(clip, cap - others)
    return round(max(0.5, clip), 2)
