"""Routes for competitor research, upload timing, the hook and title coach, and voice auditions."""
from __future__ import annotations

from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import coach, growth, providers
from .config import Settings
from .db import Database
from .jobs import JobContext, JobError, JobManager
from .project.store import ProjectNotFound, ProjectStore
from .speech import engines, takes

MAX_AUDITION = 6


class CompetitorBody(BaseModel):
    channel: str = Field(min_length=1, max_length=400)
    limit: int = Field(default=growth.DEFAULT_LIMIT, ge=5, le=growth.MAX_LIMIT)


class CoachBody(BaseModel):
    revision: int
    notes: str = Field(default="", max_length=2000)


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
        return {"competitors": [growth.summary(c) for c in channels], "insights": growth.insights(channels)}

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

    @app.delete("/api/competitors/{cid}")
    def delete_competitor(cid: str):
        try:
            growth.remove(settings, cid)
        except growth.GrowthError as error:
            raise HTTPException(404, str(error)) from None
        return {"ok": True}

    # ── hook and title coach ─────────────────────────────────────────────
    @app.post("/api/projects/{pid}/coach")
    def run_coach(pid: str, body: CoachBody):
        try:
            loaded = store.load(pid)
        except (ProjectNotFound, ValueError):
            raise HTTPException(404, "That project doesn't exist.") from None
        if loaded.doc["revision"] != body.revision:
            raise HTTPException(409, "Save or reload the latest project before asking for hooks.")
        if not any(s["enabled"] for s in loaded.doc["scenes"]):
            raise HTTPException(422, "Add a scene to the timeline first.")
        config = ai.read()
        if not config.get("OPENCODE_GO_API_KEY"):
            raise HTTPException(422, "Save an OpenCode Go API key in AI settings first.")
        return {"job_id": jobs.submit("coach", lambda ctx: coach.run(settings, config, loaded.doc, body.notes, ctx),
                                      project_id=pid, pool="media")}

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
