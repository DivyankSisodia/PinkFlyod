"""Hook and title coach: a viewer-psychology pass over the current Short, grounded in competitor data.

It runs on its own model (``OPENCODE_GO_COACH_MODEL``, default Claude Haiku 5.5), picked for how well it reads
people rather than for coding. The model sees sampled frames, the voiceover, and what the tracked competitors' Shorts
did: their biggest outliers, their weakest Shorts, their title habits and the lengths that worked. It returns
opening hooks (spoken line plus on-screen text), titles, and what the first second should show.
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

from . import growth, providers, publish
from .config import Settings
from .jobs import JobContext, JobError
from .timeline.resolve import resolve

DEFAULT_MODEL = providers.DEFAULT_COACH_MODEL
TRIGGERS = {"curiosity", "anticipation", "surprise", "empathy", "awe", "humor", "tension", "identity", "outrage",
            "nostalgia", "relief", "pride"}

INSTRUCTIONS = (
    "You are a short-form video strategist with a background in behavioural psychology. You know why people stop "
    "scrolling: an open loop the brain wants closed, a face showing a strong feeling, stakes that are clear in one "
    "second, and a promised emotional payoff (warmth, laughter, awe, relief). You also know what makes them swipe: "
    "slow starts, vague setups, and hooks that promise more than the clip delivers.\n\n"
    "Study the frames and details of this Short, and the competitor evidence. Work out the single feeling a viewer "
    "gets at the payoff and when it lands, then write packaging that creates the urge to see it. Learn the "
    "competitors' patterns (title length, tone, emoji habit, what their outliers have in common and what their weak "
    "Shorts got wrong) and apply the pattern to THIS video; never copy their titles word for word. Stay truthful to "
    "what the frames show: tease, never invent people, numbers or events. Spoken hooks must sound like a friend "
    "talking, not an announcer, and must be speakable in about 2 seconds (12 words at most).\n\n"
    "Reply with JSON only, no other text:\n"
    '{"payoff": "the feeling at the payoff and roughly when it lands, one sentence", '
    '"hooks": [3 objects: {"spoken": "opening voice line, at most 12 words", "on_screen": "big caption for the '
    'first 2 seconds, at most 6 words", "trigger": "one of: ' + ", ".join(sorted(TRIGGERS)) + '", '
    '"why": "one sentence on why this stops the scroll for this video", "score": 1-10}], '
    '"titles": [5 objects: {"text": "title at most 60 characters, in the competitors\' style", '
    '"why": "one short sentence"}], '
    '"first_second": "what the first second should show (start on the strongest frame, a face, or the setup), and '
    'whether to cut a slow start", '
    '"avoid": ["2 to 3 short things that would make viewers swipe on this video"]}'
)


def model_for(config: dict) -> str:
    return (config.get("OPENCODE_GO_COACH_MODEL") or DEFAULT_MODEL).strip()


def _evidence(channels: list[dict], duration_s: float) -> str:
    if not channels:
        return "No competitor channels are tracked yet. Use general short-form patterns."
    lines = []
    joint = growth.insights(channels)
    for c in channels[:6]:
        a = growth.analyze(c.get("shorts", []))
        if not a.get("count"):
            continue
        lines.append(f"\nCompetitor: {c.get('title')} ({c.get('handle') or c['channel_id']}), "
                     f"{a['count']} Shorts read, median {a['median_views']:,.0f} views, median length "
                     f"{a['median_duration_s']:.0f}s, titles median {a['title_median_words']:.0f} words, "
                     "title endings " + ", ".join(f"{e} ×{n}" for e, n in a["title_endings"][:4]) + ".")
        lines.append("Biggest outliers (views ÷ channel median):")
        lines += [f"- {o['lift']:.1f}×  {o['title']}  ({o['duration_s']:.0f}s)" for o in a["outliers"][:10]]
        lines.append("Weakest Shorts:")
        lines += [f"- {o['lift']:.2f}×  {o['title']}" for o in a["weakest"][:5]]
    if joint.get("best_length"):
        b = joint["best_length"]
        lines.append(f"\nLength that worked best across competitors: {b['key']} ({b['median_lift']}× median). "
                     f"This Short is {duration_s:.0f}s.")
    return "\n".join(lines)


def _clean(reply: dict) -> dict:
    hooks = []
    for h in reply.get("hooks") or []:
        if not isinstance(h, dict):
            continue
        spoken = re.sub(r"\s+", " ", str(h.get("spoken") or "")).strip().strip('"')
        on_screen = re.sub(r"\s+", " ", str(h.get("on_screen") or "")).strip().strip('"')
        if not spoken and not on_screen:
            continue
        trigger = str(h.get("trigger") or "").strip().lower()
        try:
            score = max(1, min(10, int(round(float(h.get("score") or 0)))))
        except (TypeError, ValueError):
            score = None
        hooks.append({"spoken": " ".join(spoken.split()[:14]), "on_screen": " ".join(on_screen.split()[:8])[:80],
                      "trigger": trigger if trigger in TRIGGERS else "curiosity",
                      "why": str(h.get("why") or "").strip()[:300], "score": score})
    titles = []
    for t in reply.get("titles") or []:
        text = re.sub(r"\s+", " ", str(t.get("text") if isinstance(t, dict) else t or "")).strip().strip('"')
        if text and text.lower() not in {x["text"].lower() for x in titles}:
            titles.append({"text": text[:100], "why": str(t.get("why") or "").strip()[:200] if isinstance(t, dict) else ""})
    if not hooks or not titles:
        raise JobError("The coach model returned incomplete ideas. Try again.")
    hooks.sort(key=lambda h: -(h["score"] or 0))
    return {"payoff": str(reply.get("payoff") or "").strip()[:400], "hooks": hooks[:3], "titles": titles[:5],
            "first_second": str(reply.get("first_second") or "").strip()[:500],
            "avoid": [str(a).strip()[:160] for a in reply.get("avoid") or [] if str(a).strip()][:3]}


def run(settings: Settings, config: dict, doc: dict, notes: str, ctx: JobContext) -> dict:
    config = {**config, "OPENCODE_GO_MODEL": model_for(config)}
    tl = resolve(doc)
    channels = growth.all_channels(settings)
    content: list[dict] = [{"type": "text", "text": publish._context(doc, notes)}]
    frames_used = 0
    try:
        ctx.progress(5, "Checking the coach model")
        try:
            image_type = providers.go_image_format(config)
        except providers.ProviderError:
            image_type = None
        if image_type:
            with tempfile.TemporaryDirectory(dir=settings.scratch_dir, prefix="coach-") as temp:
                parts = publish._frames(settings, doc, ctx, image_type, Path(temp))
            content += parts
            frames_used = len(parts) // 2
        content.append({"type": "text", "text": _evidence(channels, tl["duration_s"])})
        ctx.cancel.check("coach")
        ctx.progress(50, f"Asking {config['OPENCODE_GO_MODEL']} how viewers will react")
        reply = publish._json_object(providers.go_chat(config, INSTRUCTIONS, content, ctx.job_id))
    except providers.ProviderError as error:
        raise JobError(str(error)) from None
    out = _clean(reply)
    joint = growth.insights(channels) if channels else {}
    ctx.progress(95, "Ideas ready")
    return {**out, "model": config["OPENCODE_GO_MODEL"], "frames_used": frames_used,
            "competitors": [c.get("title") for c in channels], "duration_s": tl["duration_s"],
            "best_slots": joint.get("best_slots", [])[:3], "best_length": joint.get("best_length"),
            "next_slot": joint.get("next_slot")}

