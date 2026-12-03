"""Shorts thumbnails: pick a frame from the edit, put a few bold words on it, save a 1080×1920 JPG.

Frames come from the export pipeline (same framing as the MP4) with captions, the hook and titles turned off, so
the thumbnail text doesn't sit on top of subtitle text. The AI intro model looks at the candidate frames and picks
the one with the clearest subject and strongest feeling, then suggests short texts. The text is drawn with the
caption renderer, so it matches the Short's subtitles.
"""
from __future__ import annotations

import base64
import copy
import io
import re
from pathlib import Path

from PIL import Image, ImageFilter, ImageStat

from . import providers, publish
from .config import Settings
from .ids import new_id
from .jobs import JobContext, JobError
from .render.engine import RenderError, render_frame
from .render.ffmpeg import FFmpegError
from .render.raster import draw
from .timeline.resolve import hook_words, resolve

CANDIDATES = 10
MAX_BYTES = 2 * 1024 * 1024          # YouTube's custom thumbnail limit
POSITIONS = {"top": 0.10, "middle": 0.45, "bottom": 0.80}
NAME = re.compile(r"(cand|thumb)-[0-9a-z]{8,40}\.(jpg|png)")

PICK = (
    "You choose the thumbnail for a YouTube Short. A thumbnail is seen at a small size in search, on the channel page "
    "and in suggestions. The best frame has a clear subject, a readable face or action, and shows the feeling of the "
    "video (warmth, surprise, pride) without giving the payoff away. Avoid blurry frames, frames mid-cut, and frames "
    "where the important part is tiny.\n"
    "Then write thumbnail text: 2 to 4 words, all caps style, that open a loop (\"HE DID WHAT?\", \"WAIT FOR HER\") or "
    "name the feeling (\"RAISED RIGHT\"). It must not repeat the title word for word. Wrap the single most important "
    "word in *asterisks* so it can be highlighted. Choose where the text goes so it doesn't cover the main face or "
    "action: top, middle or bottom.\n"
    "Reply with JSON only: {\"frame\": <number of the best frame>, \"position\": \"top|middle|bottom\", "
    "\"texts\": [3 options], \"why\": \"one sentence on why this frame works\"}"
)


def folder(settings: Settings, pid: str) -> Path:
    d = settings.data_dir / "thumbnails" / pid
    d.mkdir(parents=True, exist_ok=True)
    return d


def file_for(settings: Settings, pid: str, name: str) -> Path | None:
    if not NAME.fullmatch(name) or not re.fullmatch(r"prj_[0-9A-Za-z]+", pid):
        return None
    p = settings.data_dir / "thumbnails" / pid / name
    return p if p.is_file() else None


def clean_doc(doc: dict) -> dict:
    """The project without anything drawn on top: no captions, hook, title bar, watermark or scene texts."""
    d = copy.deepcopy(doc)
    d["captions"]["enabled"] = False
    d["overlays"]["hook"] = None
    d["overlays"]["title_bar"] = None
    d["overlays"]["watermark"] = None
    for s in d["scenes"]:
        s["captions"]["mode"] = "off"
        s["overlays"]["texts"] = []
        s["overlays"]["label"]["visible"] = False
        s["overlays"]["reddit_card"] = None
    return d


def sharpness(img: Image.Image) -> float:
    """Edge energy of a downscaled grey copy: low for blurry or flat frames."""
    small = img.convert("L").resize((270, 480))
    return ImageStat.Stat(small.filter(ImageFilter.FIND_EDGES)).mean[0]


def _times(doc: dict, n: int) -> list[float]:
    total = resolve(doc)["duration_s"]
    return [round(total * (i + 0.5) / n, 3) for i in range(n)]


def candidates(settings: Settings, doc: dict, ctx: JobContext, n: int = CANDIDATES) -> list[dict]:
    clean = clean_doc(doc)
    out_dir = folder(settings, doc["id"])
    found = []
    times = _times(clean, n)
    for i, t in enumerate(times):
        ctx.cancel.check("thumbnail")
        ctx.progress(5 + 55 * i / len(times), f"Rendering frame {i + 1} of {len(times)}")
        name = f"cand-{new_id('job')[4:].lower()}.png"
        path = out_dir / name
        try:
            render_frame(settings, clean, t, path, scale=1.0)
        except (RenderError, FFmpegError) as error:
            if not found and i == len(times) - 1:
                raise JobError(f"Couldn't render frames from this project: {error}") from None
            continue
        with Image.open(path) as img:
            found.append({"index": len(found) + 1, "time_s": t, "name": name, "sharpness": round(sharpness(img), 2)})
    if not found:
        raise JobError("Couldn't render any frames from this project.")
    return found


def _small_jpeg(path: Path) -> str:
    with Image.open(path) as img:
        img = img.convert("RGB")
        img.thumbnail((360, 640))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def suggest(settings: Settings, config: dict, doc: dict, ctx: JobContext) -> dict:
    """Candidate frames plus the model's pick, position and text options. Without an OpenCode key, or when the model
    fails, the sharpest frame is picked and the hook text is offered, so the feature still works."""
    frames = candidates(settings, doc, ctx)
    out_dir = folder(settings, doc["id"])
    sharp = sorted(frames, key=lambda f: -f["sharpness"])
    # Very blurry frames (motion blur, fades) are left out of what the model sees.
    cutoff = sharp[0]["sharpness"] * 0.35
    shown = [f for f in frames if f["sharpness"] >= cutoff] or frames
    fallback_text = (doc["overlays"]["hook"] or {}).get("text") or doc["title"]
    result = {"frames": frames, "pick": sharp[0]["index"], "position": "top",
              "texts": [fallback_text.upper()[:40]], "why": "", "model": None}
    if not config.get("OPENCODE_GO_API_KEY"):
        return result
    config = providers.intro_config(config)
    content: list[dict] = [{"type": "text", "text": publish._context(doc, "")}]
    for f in shown:
        content.append({"type": "text", "text": f"Frame {f['index']} at {f['time_s']:.1f}s"})
        content.append({"type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64," + _small_jpeg(out_dir / f["name"])}})
    ctx.progress(70, f"Asking {config['OPENCODE_GO_MODEL']} for the best frame")
    try:
        reply = publish._json_object(providers.go_chat(config, PICK, content, ctx.job_id))
    except (providers.ProviderError, JobError):
        return result
    try:
        pick = int(reply.get("frame"))
    except (TypeError, ValueError):
        pick = 0
    if any(f["index"] == pick for f in shown):
        result["pick"] = pick
    if reply.get("position") in POSITIONS:
        result["position"] = reply["position"]
    texts = [re.sub(r"\s+", " ", str(t)).strip().strip('"')[:40] for t in reply.get("texts") or []]
    texts = [t for t in texts if t]
    if texts:
        result["texts"] = texts[:3]
    result["why"] = str(reply.get("why") or "").strip()[:300]
    result["model"] = config["OPENCODE_GO_MODEL"]
    ctx.progress(95, "Thumbnail ideas ready")
    return result


def compose(settings: Settings, doc: dict, frame_name: str, text: str, position: str, size: float = 1.0) -> str:
    """Draw ``text`` on a candidate frame in the captions' style and save a JPG under 2 MB. Returns its file name."""
    src = file_for(settings, doc["id"], frame_name)
    if src is None or not frame_name.startswith("cand-"):
        raise JobError("That frame isn't available any more. Make new thumbnail ideas.")
    if position not in POSITIONS:
        raise JobError("Choose top, middle or bottom for the text.")
    with Image.open(src) as img:
        base = img.convert("RGBA")
    if text.strip():
        style = doc["captions"]["style"]
        words, flags = hook_words(text.strip())
        W, H = base.size
        safe = {"x": round(W * 0.06), "y": round(H * 0.06), "w": round(W * 0.88), "h": round(H * 0.82)}
        spec = {"kind": "caption", "frame": [W, H], "safe": safe,
                "style": {**style["text"], "box_color": None, "uppercase": True,
                          "font_size_px": max(12, min(240, round(150 * size))),
                          "stroke_px": max(style["text"]["stroke_px"], round(12 * size))},
                "preset": "bold", "anchor_y": POSITIONS[position], "active_color": None,
                "emphasis_color": style["active_color"] or style["emphasis_color"] or "#FFE11A",
                "words": words, "active": None, "emphasis": flags}
        layer, _ = draw(spec)
        base.alpha_composite(layer.resize(base.size) if layer.size != base.size else layer)
    rgb = base.convert("RGB")
    name = f"thumb-{new_id('job')[4:].lower()}.jpg"
    out = folder(settings, doc["id"]) / name
    for quality in (92, 85, 78, 70, 60):
        rgb.save(out, "JPEG", quality=quality, optimize=True, progressive=True)
        if out.stat().st_size <= MAX_BYTES:
            break
    return name
