"""Routes for creating from scratch, narration takes, the gameplay library, samples, overlays and previews."""
from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from .config import Settings
from .narration_plan import MAX_BEATS
from . import ai_log, providers
from .db import Database
from .jobs import JobError, JobManager
from .media import gameplay, importer, samples, text_repair, text_track, watermark_clean
from .media.probe import probe_file
from .project import presets
from .project.store import InvalidProject, ProjectNotFound, ProjectStore
from .render import ffmpeg as ff
from .render import sfx
from .render.engine import RenderError, preview_clip
from .render.raster import RasterStore
from .speech import engines, qwen, story, takes
from .timeline.resolve import resolve

AUDIO_UPLOAD = {".webm", ".ogg", ".wav", ".mp3", ".m4a", ".aac", ".flac", ".opus", ".mp4", ".mov"}


class ScriptBody(BaseModel):
    kind: str = "script"                      # script | reddit | ranking_list | blank
    text: str = Field(default="", max_length=20000)
    title: str | None = None
    country: str = "US"
    reddit: dict | None = None                # {community, title, source_url}
    gameplay_clip_id: str | None = None
    voice_provider: str | None = None
    from_topic: bool = False


class TakeBody(BaseModel):
    scene_id: str
    text: str = Field(max_length=600)
    provider: str
    voice_id: str = ""
    rate_pct: int = 0
    model_id: str | None = None
    budget_s: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    beat_lines: list[str] | None = Field(default=None, min_length=1, max_length=MAX_BEATS)
    draft_job_id: str | None = Field(default=None, max_length=80)
    variant: int = Field(default=0, ge=0, le=5)          # which of the draft's versions the lines come from


class SpeedTakeBody(BaseModel):
    scene_id: str
    text: str = Field(max_length=600)
    audio_name: str
    speed: float = Field(ge=0.5, le=2.5)
    words: list = []
    timing: str = "estimated"


class GameplayAddBody(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=50)
    tags: list[str] = []


class GameplayEditBody(BaseModel):
    display_name: str | None = None
    tags: list[str] | None = None


class PickBody(BaseModel):
    seconds: float = Field(gt=0, le=600)
    project_id: str | None = None
    scene_id: str | None = None
    seed: int | None = None


class GameplayProjectBody(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=50)
    gameplay_clip_id: str
    layout: str = "split"
    ownership: str = "own"
    country: str = "US"


class ClipBody(BaseModel):
    project: dict
    scene_id: str
    t0: float
    t1: float


class CleanWatermarkBody(BaseModel, extra="forbid"):
    y_min: float = Field(default=0.64, ge=0.0, le=0.95)
    y_max: float = Field(default=0.74, ge=0.05, le=1.0)


class TextKeyframe(BaseModel):
    time_s: float = Field(ge=0, allow_inf_nan=False)
    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)
    w: float = Field(gt=0, le=1)
    h: float = Field(gt=0, le=1)


class TrackTextBody(BaseModel):
    mode: Literal["fixed", "moving"]
    keyframes: list[TextKeyframe] = Field(min_length=1, max_length=32)


class ApplyTextBody(BaseModel):
    track_job_id: str = Field(min_length=1, max_length=80)


def install(app: FastAPI, *, settings: Settings, db: Database, jobs: JobManager, store: ProjectStore,
            ai: providers.ProviderSettings) -> None:
    rasters = RasterStore(settings.raster_dir)

    def load(pid: str):
        try:
            return store.load(pid)
        except ProjectNotFound:
            raise HTTPException(404, "That project doesn't exist.") from None

    # ── create from scratch ──────────────────────────────────────────────
    @app.post("/api/projects/script")
    async def create_from_script(body: ScriptBody):
        if body.country not in ("US", "CA", "BOTH"):
            raise HTTPException(400, "Unknown audience.")
        if body.voice_provider not in (None, "edge", "system", "elevenlabs", "qwen"):
            raise HTTPException(400, "Unknown voice provider.")
        pick = None
        try:
            if body.gameplay_clip_id:
                pick = await asyncio.to_thread(gameplay.pick, settings, db, body.gameplay_clip_id, 120.0,
                                               project_id=None, scene_id=None)
            if body.kind == "blank":
                doc = presets.blank(title=body.title, country=body.country)
            elif body.kind == "ranking_list":
                doc = presets.ranking_from_lines(body.text, title=body.title, country=body.country)
            elif body.kind in ("script", "reddit"):
                doc = presets.story(body.text, title=body.title, country=body.country,
                                    reddit=body.reddit if body.kind == "reddit" else None, gameplay=pick)
            else:
                raise HTTPException(400, "Unknown starting point.")
            if body.voice_provider == "system":
                doc["voice"] = {"provider": "system", "voice_id": "", "rate_pct": 0}
            elif body.voice_provider == "elevenlabs":
                doc["voice"] = ai.narration_voice()
            elif body.voice_provider == "qwen":
                doc["voice"] = {"provider": "qwen", "voice_id": qwen.DEFAULT_SPEAKER, "rate_pct": 0}
            if body.from_topic and body.kind == "script":
                doc["origin"]["input"] = "topic"
            if pick:
                importer.ensure_registered(settings, db, jobs, doc)
            doc = store.create(doc)
        except (presets.PresetError, gameplay.GameplayError) as e:
            return JSONResponse({"detail": str(e)}, status_code=422)
        except InvalidProject as e:
            return JSONResponse({"detail": str(e), "issues": [i.to_dict() for i in e.issues]}, status_code=422)
        return {"project": doc, "usernames_replaced": doc["extensions"].get("import", {}).get("usernames_replaced", 0)}

    @app.post("/api/projects/gameplay")
    async def create_clips_over_gameplay(body: GameplayProjectBody):
        if body.layout not in ("split", "pip") or body.country not in ("US", "CA", "BOTH"):
            raise HTTPException(400, "Unknown layout or audience.")
        paths, gameplay_clip_id, layout, country = body.paths, body.gameplay_clip_id, body.layout, body.country
        sources, errors = await asyncio.to_thread(importer.probe_paths, settings, db, jobs, paths,
                                                  ownership=body.ownership)
        if not sources:
            return JSONResponse({"detail": errors[0]["error"] if errors else "No usable files.", "errors": errors},
                                status_code=422)
        total = sum(float(s["fingerprint"]["duration_s"] or 0) for _, s in sources if s["kind"] == "video")
        try:
            pick = await asyncio.to_thread(gameplay.pick, settings, db, gameplay_clip_id, max(1.0, total),
                                           project_id=None, scene_id=None)
            doc = presets.clips_over_gameplay(sources, pick, country=country, layout=layout)
            importer.ensure_registered(settings, db, jobs, doc)
            doc = store.create(doc)
        except (presets.PresetError, gameplay.GameplayError) as e:
            return JSONResponse({"detail": str(e)}, status_code=422)
        return {"project": doc, "import_errors": errors}

    # ── overlays drawn once for preview and export ───────────────────────
    @app.get("/api/raster/{rid}")
    def raster(rid: str):
        rid = rid.removesuffix(".png")
        if not rid.startswith("r") or len(rid) != 32 or not rasters.known(rid):
            raise HTTPException(404, "Unknown overlay.")
        return FileResponse(rasters.ensure(rid), media_type="image/png",
                            headers={"Cache-Control": "public, max-age=31536000, immutable"})

    # ── narration ────────────────────────────────────────────────────────
    @app.get("/api/voices")
    async def voices(provider: str = "edge"):
        if provider == "edge":
            items, online = await asyncio.to_thread(engines.edge_voices)
            return {"provider": "edge", "online": online, "voices": items}
        if provider == "system":
            return {"provider": "system", "online": True, "voices": await asyncio.to_thread(engines.system_voices)}
        if provider == "qwen":
            return {"provider": provider, "online": qwen.available(), "voices": qwen.voices()}
        if provider == "elevenlabs":
            try:
                entries = await asyncio.to_thread(ai.options, "elevenlabs", "voices")
            except providers.ProviderError as error:
                raise HTTPException(422, str(error)) from None
            return {"provider": provider, "online": True,
                    "voices": [{**entry, "locale": entry.get("accent", "")} for entry in entries]}
        raise HTTPException(400, "Unknown voice provider.")

    @app.get("/api/elevenlabs/account")
    async def elevenlabs_account():
        key = ai.read()["ELEVENLABS_API_KEY"]
        if not key:
            raise HTTPException(422, "Save an ElevenLabs API key in AI settings first.")
        try:
            info = await asyncio.to_thread(providers.account, key)
            models = await asyncio.to_thread(ai.options, "elevenlabs", "models")
        except providers.ProviderError as error:
            raise HTTPException(422, str(error)) from None
        return {**info, "models": [{**m, "credits_per_char": providers.credits_per_char(m["id"])} for m in models]}

    @app.post("/api/projects/{pid}/takes")
    def generate_take(pid: str, body: TakeBody):
        doc = load(pid).doc
        # Story drafts also need the OpenCode settings, which rewrite a line that runs past its cue.
        config = ai.read() if body.provider == "elevenlabs" or body.beat_lines is not None else None
        if body.beat_lines is not None and config:
            config = providers.intro_config(config)          # line rewrites use the same model as the draft
        draft = None
        speed = 1.0
        if body.beat_lines is not None:
            job = db.get_job(body.draft_job_id) if body.draft_job_id else None
            if (not job or job["kind"] != "intro_draft" or job["status"] != "done"
                    or job["project_id"] != pid or not config or body.budget_s is None):
                raise HTTPException(422, "Choose a completed narration draft for this project.")
            draft = job["result"]
            if body.variant:
                versions = draft.get("variants") or []
                if body.variant >= len(versions):
                    raise HTTPException(422, "That version isn't in this draft. Draft again.")
                draft = {**draft, "beats": versions[body.variant]["beats"], "script": versions[body.variant]["script"]}
            scene = next((s for s in doc["scenes"] if s["enabled"]), None)
            primary = scene["layers"]["primary"] if scene else {}
            segment = doc["segments"].get(primary.get("segment_id"), {})
            if (not draft.get("beats") or not scene or draft["scene_id"] != scene["id"]
                    or body.scene_id != scene["id"] or draft["segment_id"] != primary.get("segment_id")
                    or draft["source_id"] != segment.get("source_id") or draft["in_s"] != segment.get("in_s")
                    or draft["out_s"] != segment.get("out_s")):
                raise HTTPException(409, "The opening clip changed. Draft again for the current footage.")
            resolved = resolve(doc)["scenes"][0]
            speed = next(layer["speed"] for layer in resolved["layers"] if layer["slot"] == "primary")
            body.budget_s = min(body.budget_s, resolved["duration_s"])


        def work(ctx):
            ctx.progress(10, {"elevenlabs": "Generating narration", "qwen": "Speaking with the local voice (first use loads "
                              "the model)"}.get(body.provider, "Speaking the line"))
            script = body.text
            lines = None
            try:
                if draft:
                    take, lines = story.generate(settings, config, ctx, body, draft, speed, pid)
                    script = " ".join(lines)
                else:
                    take = takes.generate(settings, body.text, body.provider, body.voice_id, body.rate_pct, ctx.cancel,
                                          model_id=body.model_id, config=config,
                                          on_audio=lambda: ctx.progress(80, "Preparing audio and caption timings"))
            except (takes.TakeError, engines.SpeechError, providers.ProviderError) as e:
                raise JobError(str(e)) from e
            if body.budget_s is not None:
                duration = take["duration_s"]
                over = round(max(0, duration - body.budget_s), 3)
                event = {"event": "narration_fit", "job_id": ctx.job_id, "draft_job_id": body.draft_job_id,
                         "project_id": pid, "scene_id": body.scene_id, "budget_s": body.budget_s,
                         "duration_s": duration, "overrun_s": over, "status": "over_budget" if over else "fits",
                         "take_id": take["id"], "text_sha256": take["text_sha256"], "words": take["words"],
                         "timing": take["timing"]}
                if over:
                    event["rewrite_request"] = {
                        "instructions": "Shorten the supplied spoken script to fit the target window. "
                        "Preserve the visible action, the order of events and the closing payoff. "
                        "Remove filler first. Add no new facts. Use the measured take to estimate a shorter "
                        "word budget. Return a JSON object with a single string field named script.",
                        "script": body.text, "measured_s": duration, "target_s": body.budget_s,
                        "target_words": max(1, int(len(body.text.split()) * body.budget_s / duration)),
                    }
                ai_log.write(event, [v for k, v in (config or {}).items() if k.endswith("API_KEY")])
                if over:
                    raise JobError(f"The voice runs {over:.2f} seconds over its {body.budget_s:.2f}-second window. "
                                   "Shorten the script and generate the voice again.")
            return {"scene_id": body.scene_id, "take": take, "script": script, "beat_lines": lines}
        return {"job_id": jobs.submit("take", work, project_id=pid, pool="media")}

    @app.post("/api/projects/{pid}/takes/upload")
    async def upload_take(pid: str, file: UploadFile = File(...), scene_id: str = Form(...), text: str = Form(...),
                          method: str = Form("recorded")):
        load(pid)
        suffix = Path(file.filename or "take.webm").suffix.lower() or ".webm"
        if suffix not in AUDIO_UPLOAD:
            raise HTTPException(400, "That file type isn't a supported recording.")
        fd, tmp = tempfile.mkstemp(suffix=suffix, dir=settings.scratch_dir)
        try:
            with open(fd, "wb") as out:
                while chunk := await file.read(1 << 20):
                    out.write(chunk)
            take = await asyncio.to_thread(takes.from_audio, settings, Path(tmp), text, method)
        except (takes.TakeError, ff.FFmpegError) as e:
            raise HTTPException(422, str(e)) from None
        finally:
            Path(tmp).unlink(missing_ok=True)
        return {"scene_id": scene_id, "take": take}

    @app.post("/api/projects/{pid}/takes/speed")
    async def speed_take(pid: str, body: SpeedTakeBody):
        load(pid)
        try:
            take = await asyncio.to_thread(takes.retempo, settings, body.audio_name, body.text, body.speed,
                                           body.words, body.timing)
        except (takes.TakeError, ff.FFmpegError) as e:
            raise HTTPException(422, str(e)) from None
        return {"scene_id": body.scene_id, "take": take, "speed": body.speed}

    @app.get("/api/takes/{name}")
    def take_audio(name: str):
        p = takes.take_file(settings, name)
        if p is None:
            raise HTTPException(404, "Unknown take.")
        return FileResponse(p, media_type="audio/wav", headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @app.get("/api/sfx/{name}")
    def sound_effect(name: str):
        name = name.removesuffix(".wav")
        if name not in sfx.SOUNDS:
            raise HTTPException(404, "Unknown sound.")
        return FileResponse(sfx.ensure(settings.sfx_dir, name), media_type="audio/wav")

    # ── gameplay library ─────────────────────────────────────────────────
    @app.get("/api/gameplay")
    def list_gameplay():
        return {"clips": db.list_clips()}

    @app.post("/api/gameplay")
    async def add_gameplay(body: GameplayAddBody):
        added, errors = await asyncio.to_thread(gameplay.add, settings, db, jobs, body.paths, body.tags)
        return {"clips": added, "errors": errors}

    @app.post("/api/gameplay/sample")
    def add_sample_gameplay():
        def work(ctx):
            ctx.progress(5, "Generating a sample clip")
            try:
                return {"clip": gameplay.add_sample(settings, db, jobs, ctx.cancel)}
            except gameplay.GameplayError as e:
                raise JobError(str(e)) from e
        return {"job_id": jobs.submit("gameplay_sample", work, pool="media")}

    @app.patch("/api/gameplay/{clip_id}")
    def edit_gameplay(clip_id: str, body: GameplayEditBody):
        if db.get_clip(clip_id) is None:
            raise HTTPException(404, "Unknown clip.")
        tags = sorted({t.strip().lower()[:30] for t in body.tags if t.strip()}) if body.tags is not None else None
        db.update_clip(clip_id, display_name=(body.display_name or "").strip()[:80] or None, tags=tags)
        return db.get_clip(clip_id)

    @app.delete("/api/gameplay/{clip_id}")
    def delete_gameplay(clip_id: str):
        try:
            gameplay.remove(settings, db, clip_id)
        except gameplay.GameplayError as e:
            raise HTTPException(404, str(e)) from None
        return {"ok": True}

    @app.post("/api/gameplay/{clip_id}/pick")
    async def pick_gameplay(clip_id: str, body: PickBody):
        try:
            res = await asyncio.to_thread(gameplay.pick, settings, db, clip_id, body.seconds,
                                          project_id=body.project_id, scene_id=body.scene_id, seed=body.seed)
        except gameplay.GameplayError as e:
            raise HTTPException(404, str(e)) from None
        fp_path = settings.resolve_media_path(res["source"]["path"])
        _kind, _fp, extra = await asyncio.to_thread(importer.probe_file, fp_path)
        importer.register(settings, db, jobs, res["source_id"], res["source"], extra)
        return res

    # ── music ────────────────────────────────────────────────────────────
    @app.post("/api/projects/{pid}/music/sample")
    async def sample_music(pid: str):
        load(pid)
        dest = settings.music_dir / samples.MUSIC_NAME
        if not dest.is_file():
            await asyncio.to_thread(samples.music_loop, dest)
        sources, errors = await asyncio.to_thread(importer.probe_paths, settings, db, jobs, [str(dest)])
        if errors:
            raise HTTPException(500, errors[0]["error"])
        sid, record = sources[0]
        record["origin"] = "generated"
        record["display_name"] = "Generated sample music loop (royalty-free)"
        return {"sources": {sid: record}}

    # ── previews through the export pipeline ─────────────────────────────
    @app.post("/api/projects/{pid}/preview-clip")
    async def preview(pid: str, body: ClipBody):
        from .schema import schema_issues
        if schema_issues(body.project):
            raise HTTPException(422, "The project is not valid.")
        fd, tmp = tempfile.mkstemp(suffix=".mp4", dir=settings.scratch_dir)
        os.close(fd)
        try:
            await asyncio.to_thread(preview_clip, settings, body.project, body.scene_id, body.t0, body.t1, Path(tmp))
            return Response(Path(tmp).read_bytes(), media_type="video/mp4", headers={"Cache-Control": "no-store"})
        except (RenderError, ff.FFmpegError) as e:
            raise HTTPException(422, str(e)) from None
        finally:
            Path(tmp).unlink(missing_ok=True)

    def text_source(pid: str, sid: str):
        src = load(pid).doc["sources"].get(sid)
        if not src or src["kind"] != "video":
            raise HTTPException(404, "Video source not found.")
        src_path = settings.resolve_media_path(src["path"])
        if not src_path.is_file():
            raise HTTPException(422, "Relink the source video before removing its text.")
        return src, src_path

    def text_source_identity(src: dict, path: Path):
        info = path.stat()
        return [src["path"], src["fingerprint"]["sample_sha256"], info.st_size, info.st_mtime_ns]

    @app.post("/api/projects/{pid}/sources/{sid}/track-text")
    def track_source_text(pid: str, sid: str, body: TrackTextBody):
        src, path = text_source(pid, sid)
        if body.mode == "fixed" and len(body.keyframes) != 1:
            raise HTTPException(422, "Select one box for fixed text.")
        for key in body.keyframes:
            if key.x + key.w > 1.000001 or key.y + key.h > 1.000001:
                raise HTTPException(422, "Keep the selection inside the source picture.")
        identity = text_source_identity(src, path)

        def work(ctx):
            try:
                track = text_track.track_video(path, body.mode, [key.model_dump() for key in body.keyframes],
                                              cancel=ctx.cancel, progress=ctx.progress)
            except watermark_clean.WatermarkCleanError as e:
                raise JobError(str(e)) from e
            return {"source_id": sid, "source_identity": identity, "track": track}

        return {"job_id": jobs.submit("track_text", work, project_id=pid, pool="media")}

    @app.post("/api/projects/{pid}/sources/{sid}/clean-watermark")
    def clean_source_watermark(pid: str, sid: str, body: ApplyTextBody | CleanWatermarkBody):
        src, src_path = text_source(pid, sid)
        identity = text_source_identity(src, src_path)
        track = None
        if isinstance(body, ApplyTextBody):
            job = db.get_job(body.track_job_id)
            if not job or job["project_id"] != pid or job["kind"] != "track_text" or job["status"] != "done":
                raise HTTPException(422, "Preview the text mask before applying it.")
            result = job["result"]
            if result["source_id"] != sid or result["source_identity"] != identity:
                raise HTTPException(409, "The source changed. Preview the text mask again.")
            track = result["track"]
            cache_key = f"text-repair-v1:{body.track_job_id}"
        else:
            cache_key = f"{src['fingerprint']['sample_sha256']}:{body.y_min:.3f}:{body.y_max:.3f}"

        def work(ctx):
            digest = hashlib.sha256(cache_key.encode()).hexdigest()[:12]
            out_path = settings.data_dir / "media" / "cleaned" / f"{sid}-{digest}.mp4"
            if not out_path.is_file():
                try:
                    if track is not None:
                        text_repair.repair_video(src_path, out_path, track, cancel=ctx.cancel, progress=ctx.progress)
                    else:
                        watermark_clean.clean_video(
                            src_path, out_path, y_min=body.y_min, y_max=body.y_max,
                            cancel=ctx.cancel, progress=ctx.progress,
                        )
                except watermark_clean.WatermarkCleanError as e:
                    raise JobError(str(e)) from e
            kind, fp, extra = probe_file(out_path)
            if kind != "video":
                raise JobError("Cleaned file is not a valid video.")
            current, current_path = text_source(pid, sid)
            if text_source_identity(current, current_path) != identity:
                raise JobError("The source changed during removal. Preview the text mask again.")
            proj_path = settings.to_project_path(out_path)
            if track is None:
                updated = {**src, "path": proj_path, "fingerprint": fp}
                importer.register(settings, db, jobs, sid, updated, extra)
            return {"source_id": sid, "project_path": proj_path, "fingerprint": fp}

        return {"job_id": jobs.submit("clean_watermark", work, project_id=pid, pool="media")}
