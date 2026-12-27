"""Routes for the signed-in channel's own YouTube Analytics (sidebar screen)."""
from __future__ import annotations

import asyncio
import re

from fastapi import FastAPI, HTTPException

from . import channel_analytics, youtube_auth
from .config import Settings


def install(app: FastAPI, *, settings: Settings) -> None:
    @app.get("/api/youtube/status")
    def youtube_status():
        return {"connected": youtube_auth.token_path(settings).is_file()}

    @app.get("/api/youtube/analytics")
    async def youtube_analytics(days: int = 28):
        if days not in channel_analytics.ALLOWED_DAYS:
            raise HTTPException(422, f"Choose one of {', '.join(str(d) for d in channel_analytics.ALLOWED_DAYS)} days.")
        try:
            return await asyncio.to_thread(channel_analytics.fetch_channel_analytics, settings, days)
        except channel_analytics.NotConnectedError as error:
            raise HTTPException(409, str(error)) from None
        except channel_analytics.ChannelAnalyticsError as error:
            raise HTTPException(502, str(error)) from None

    @app.get("/api/youtube/video")
    async def youtube_video(video: str, days: int = 28):
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
            raise HTTPException(422, "video must be an 11-character YouTube video ID.")
        if days not in channel_analytics.ALLOWED_DAYS:
            raise HTTPException(422, f"Choose one of {', '.join(str(d) for d in channel_analytics.ALLOWED_DAYS)} days.")
        try:
            return await asyncio.to_thread(channel_analytics.fetch_video_analytics, settings, video, days)
        except channel_analytics.NotConnectedError as error:
            raise HTTPException(409, str(error)) from None
        except channel_analytics.ChannelAnalyticsError as error:
            raise HTTPException(502, str(error)) from None
