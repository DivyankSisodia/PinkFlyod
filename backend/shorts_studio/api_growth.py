"""Routes for competitor research, upload timing, voice auditions and thumbnails."""
from __future__ import annotations

from typing import Literal

import asyncio
import secrets

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from . import competitor_dashboard, desktop, growth, providers, thumbnail
from .config import Settings
from .db import Database
from .jobs import JobContext, JobError, JobManager
from .project.store import ProjectNotFound, ProjectStore
from .render.engine import slug
from .speech import engines, takes

MAX_AUDITION = 6


class CompetitorBody(BaseModel):
    channel: str = Field(min_length=1, max_length=400)
    limit: int = Field(default=growth.DEFAULT_LIMIT, ge=5, le=growth.MAX_LIMIT)


class ThumbIdeasBody(BaseModel):
    revision: int


class ThumbBody(BaseModel):
    frame: str = Field(min_length=1, max_length=80)
    text: str = Field(default="", max_length=60)
    position: Literal["top", "middle", "bottom"] = "top"
    size: float = Field(default=1.0, ge=0.5, le=1.6)


class Candidate(BaseModel):
    provider: Literal["edge", "system", "qwen", "elevenlabs"]
    voice_id: str = Field(default="", max_length=120)
    model_id: str | None = Field(default=None, max_length=100)
    rate_pct: int = Field(default=0, ge=-30, le=100)


class AuditionBody(BaseModel):
    text: str = Field(min_length=1, max_length=600)
    candidates: list[Candidate] = Field(min_length=1, max_length=MAX_AUDITION)


def install(app: FastAPI, *, settings: Settings, db: Database, jobs: JobManager, store: ProjectStore,
            ai: providers.ProviderSettings) -> None:

    # ── competitors ──────────────────────────────────────────────────────
    @app.get("/api/competitors")
    def competitors():
        channels = growth.all_channels(settings)
        return {"competitors": [growth.summary(c) for c in channels], "insights": growth.insights(channels),
                "dashboard_max_shorts": growth.MAX_LIMIT}

    @app.post("/api/competitors")
    def add_competitor(body: CompetitorBody):
        try:
            growth.channel_url(body.channel)
        except growth.GrowthError as error:
            raise HTTPException(422, str(error)) from None

        def work(ctx: JobContext) -> dict:
            try:
                return growth.fetch(settings, body.channel, ctx, body.limit)
            except growth.GrowthError as error:
                raise JobError(str(error)) from None
        return {"job_id": jobs.submit("competitor_fetch", work, pool="media")}

    @app.get("/api/competitors/{cid}")
    def competitor(cid: str):
        try:
            return growth.summary(growth.load(settings, cid))
        except growth.GrowthError as error:
            raise HTTPException(404, str(error)) from None

    @app.get("/api/competitors/{cid}/dashboard", response_class=HTMLResponse)
    def dashboard(cid: str):
        """Open the interactive dashboard for a saved competitor snapshot."""
        try:
            channel = growth.load(settings, cid)
        except growth.GrowthError as error:
            raise HTTPException(404, str(error)) from None
        nonce = secrets.token_urlsafe(18)
        return HTMLResponse(competitor_dashboard.render(channel, nonce), headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": (
                "default-src 'none'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'; "
                f"script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; img-src https://i.ytimg.com; "
                "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox"
            ),
        })

    @app.delete("/api/competitors/{cid}")
    def delete_competitor(cid: str):
        try:
            growth.remove(settings, cid)
        except growth.GrowthError as error:
            raise HTTPException(404, str(error)) from None
        return {"ok": True}

    # ── voice auditions ──────────────────────────────────────────────────
    @app.post("/api/projects/{pid}/voice-audition")
    def voice_audition(pid: str, body: AuditionBody):
        try:
            store.load(pid)
        except (ProjectNotFound, ValueError):
            raise HTTPException(404, "That project doesn't exist.") from None
        config = ai.read() if any(c.provider == "elevenlabs" for c in body.candidates) else None

        def work(ctx: JobContext) -> dict:
            # Same generator and cache as a scene's own take, so "Use this voice" afterwards is instant.
            results = []
            for i, c in enumerate(body.candidates):
                ctx.cancel.check("voice audition")
                ctx.progress(5 + 90 * i / len(body.candidates),
                             f"Voice {i + 1} of {len(body.candidates)}: {c.voice_id or c.provider}"
                             + (" (the local voice loads first)" if c.provider == "qwen" and i == 0 else ""))
                try:
                    take = takes.generate(settings, body.text, c.provider, c.voice_id, c.rate_pct, ctx.cancel,
                                          model_id=c.model_id, config=config)
                    results.append({"candidate": c.model_dump(), "take": take, "error": None})
                except (takes.TakeError, engines.SpeechError, providers.ProviderError) as error:
                    results.append({"candidate": c.model_dump(), "take": None, "error": str(error)})
            if not any(r["take"] for r in results):
                raise JobError(results[0]["error"] or "None of the voices could speak this line.")
            return {"text": body.text, "results": results}
        return {"job_id": jobs.submit("voice_audition", work, project_id=pid, pool="media")}

    # ── thumbnails ───────────────────────────────────────────────────────
    @app.post("/api/projects/{pid}/thumbnail/ideas")
    def thumbnail_ideas(pid: str, body: ThumbIdeasBody):
        try:
            loaded = store.load(pid)
        except (ProjectNotFound, ValueError):
            raise HTTPException(404, "That project doesn't exist.") from None
        if loaded.doc["revision"] != body.revision:
            raise HTTPException(409, "Save or reload the latest project before making thumbnails.")
        if not any(s["enabled"] for s in loaded.doc["scenes"]):
            raise HTTPException(422, "Add a scene to the timeline first.")
        config = ai.read()
        return {"job_id": jobs.submit("thumbnail_ideas",
                                      lambda ctx: thumbnail.suggest(settings, config, loaded.doc, ctx),
                                      project_id=pid, pool="media")}

    @app.post("/api/projects/{pid}/thumbnail")
    async def make_thumbnail(pid: str, body: ThumbBody):
        try:
            doc = store.load(pid).doc
        except (ProjectNotFound, ValueError):
            raise HTTPException(404, "That project doesn't exist.") from None
        try:
            name = await asyncio.to_thread(thumbnail.compose, settings, doc, body.frame, body.text, body.position,
                                           body.size)
        except JobError as error:
            raise HTTPException(422, str(error)) from None
        size = (thumbnail.folder(settings, pid) / name).stat().st_size
        return {"name": name, "url": f"/api/thumbnails/{pid}/{name}", "bytes": size}

    @app.post("/api/thumbnails/{pid}/{name}/save")
    def save_thumbnail(pid: str, name: str):
        """Copy a finished thumbnail to the save folder (the Desktop) and show it in Finder / Explorer."""
        path = thumbnail.file_for(settings, pid, name)
        if path is None or not name.startswith("thumb-"):
            raise HTTPException(404, "Unknown thumbnail.")
        if settings.save_dir is None:
            raise HTTPException(409, "No save folder is set, so use the download link instead.")
        try:
            title = store.load(pid).doc["title"]
        except (ProjectNotFound, ValueError):
            raise HTTPException(404, "That project doesn't exist.") from None
        try:
            saved = desktop.save_copy(settings, path, f"{slug(title)}-thumbnail{path.suffix}")
        except OSError as error:
            raise HTTPException(500, f"Couldn't save the thumbnail to {settings.save_dir}: "
                                     f"{error.strerror or error}") from None
        desktop.open_with_os(saved, reveal=True)
        return {"path": str(saved)}

    @app.get("/api/thumbnails/{pid}/{name}")
    def thumbnail_file(pid: str, name: str, download: bool = False):
        path = thumbnail.file_for(settings, pid, name)
        if path is None:
            raise HTTPException(404, "Unknown thumbnail.")
        media = "image/jpeg" if name.endswith(".jpg") else "image/png"
        return FileResponse(path, media_type=media, filename=name if download else None,
                            headers={"Cache-Control": "public, max-age=31536000, immutable"})
