from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import pytest
from conftest import needs_ffmpeg, wait_for_job
from fastapi.testclient import TestClient

from shorts_studio import growth, providers
from shorts_studio.app import create_app
from shorts_studio.speech import takes

CID = "UCZgQl6BKdSbUuJTn5zqKWCQ"


@pytest.fixture
def client(settings):
    app = create_app(settings, extra_hosts={"testserver"}, token="test-growth")
    with TestClient(app, headers={"X-Studio-Token": "test-growth"}) as conn:
        yield conn


def wait(client, response):
    assert response.status_code == 200, response.text
    return wait_for_job(lambda jid: client.get(f"/api/jobs/{jid}").json(), response.json()["job_id"])


def ist(day: int, hour: int) -> int:
    """A Unix time for 2026-11-<day> at <hour>:00 IST."""
    return int(datetime(2026, 11, day, hour, 0, tzinfo=growth.IST).timestamp())


def short(i: int, views: int, ts: int, dur: float = 20, title: str | None = None) -> dict:
    return {"id": f"vid{i:08d}", "title": title or f"Short number {i} ❤️", "views": views, "likes": views // 100,
            "comments": 3, "duration_s": dur, "timestamp": ts, "description": "x #wholesome #short", "tags": []}


def channel(shorts: list[dict], cid: str = CID, title: str = "Mindova") -> dict:
    return {"channel_id": cid, "title": title, "handle": "@m", "subscribers": 10, "url": "u", "total_shorts": len(shorts),
            "fetched_at": "2026-12-01T00:00:00+00:00", "status": "complete", "note": "", "shorts": shorts}


def test_channel_links_become_shorts_tab_urls():
    assert growth.channel_url(CID) == f"https://www.youtube.com/channel/{CID}/shorts"
    assert growth.channel_url("@Mindovashorts") == "https://www.youtube.com/@Mindovashorts/shorts"
    assert growth.channel_url(f"https://www.youtube.com/channel/{CID}") == f"https://www.youtube.com/channel/{CID}/shorts"
    assert growth.channel_url("youtube.com/@abc.def/videos") == "https://www.youtube.com/@abc.def/shorts"
    for bad in ("", "https://example.com/@x", "https://www.youtube.com/watch?v=abc"):
        with pytest.raises(growth.GrowthError):
            growth.channel_url(bad)


def test_analysis_ranks_slots_and_lengths_by_lift_and_skips_fresh_shorts():
    now = ist(30, 12)
    rows = [short(i, 1_000, ist(1 + i, 16), dur=10) for i in range(6)]              # 16:00 IST, 10 s: median
    rows += [short(10 + i, 9_000, ist(1 + i, 18), dur=20) for i in range(4)]        # 18:00 IST, 20 s: 9x
    rows.append(short(99, 50, now - 3600, dur=50))                                  # an hour old: no timing stats
    a = growth.analyze(rows, now=now)
    assert a["count"] == 11 and a["settled_count"] == 10
    assert a["median_views"] == 1_000
    by_hour = {h["key"]: h for h in a["hours_ist"]}
    assert set(by_hour) == {16, 18} and by_hour[18]["median_lift"] == 9.0 and by_hour[16]["count"] == 6
    assert {x["key"]: x["median_lift"] for x in a["lengths"]} == {"0–14s": 1.0, "15–24s": 9.0}
    assert a["outlier_count"] == 4 and a["outliers"][0]["lift"] == 9.0
    assert a["outliers"][0]["uploaded_ist"].endswith("18:00")
    assert a["title_endings"][0] == ("❤", 11)
    assert a["hashtags"][0] == ("#wholesome", 11) and a["tags_used"] == 0


def test_insights_weigh_each_channel_equally_and_need_three_shorts_per_slot():
    big = channel([short(i, 1_000_000 * (5 if i < 3 else 1), ist(1 + i, 18 if i < 3 else 16)) for i in range(8)])
    small = channel([short(50 + i, 100 * (4 if i < 3 else 1), ist(1 + i, 18 if i < 3 else 20)) for i in range(8)],
                    cid="UC" + "a" * 22, title="Small")
    j = growth.insights([big, small])
    assert j["channels"] == 2 and j["shorts"] == 16
    assert j["best_slots"][0]["hour_ist"] == 18 and j["best_slots"][0]["count"] == 6
    assert j["best_slots"][0]["label"].startswith("18:00 IST · ") and "ET" in j["best_slots"][0]["label"]
    assert {o["channel"] for o in j["outliers"]} == {"Mindova", "Small"}
    nxt = datetime.fromisoformat(j["next_slot"]["at"])
    assert nxt > datetime.now(timezone.utc) and nxt.astimezone(growth.IST).hour in {s["hour_ist"] for s in j["best_slots"]}


def test_competitor_routes_list_and_remove_saved_channels(client, settings):
    growth.save(settings, channel([short(i, 1_000 + i, ist(1 + i, 16)) for i in range(5)]))
    r = client.get("/api/competitors").json()
    assert [c["channel_id"] for c in r["competitors"]] == [CID] and r["insights"]["channels"] == 1
    assert client.get(f"/api/competitors/{CID}").json()["analysis"]["count"] == 5
    assert client.post("/api/competitors", json={"channel": "https://example.com"}).status_code == 422
    assert client.get("/api/competitors/not-an-id").status_code == 404
    assert client.delete(f"/api/competitors/{CID}").json() == {"ok": True}
    assert client.get("/api/competitors").json()["competitors"] == []


def test_fetch_keeps_what_it_read_when_youtube_asks_for_a_sign_in(settings, monkeypatch):
    import yt_dlp
    from yt_dlp.utils import DownloadError

    class Ctx:
        job_id = "job_x"

        class cancel:
            @staticmethod
            def check(_label): pass

        @staticmethod
        def progress(_pct, _stage): pass

    entries = [{"id": f"v{i:010d}", "view_count": 100 * (i + 1)} for i in range(12)]

    class FakeYDL:
        def __init__(self, opts): self.opts = opts
        def __enter__(self): return self
        def __exit__(self, *a): return False

        def extract_info(self, url, download=False):
            if url.endswith("/shorts") and "/shorts/" not in url:
                return {"channel_id": CID, "channel": "Mindova", "uploader_id": "@m", "entries": entries}
            vid = url.rsplit("/", 1)[1]
            if int(vid[1:]) >= 3:
                raise DownloadError("Sign in to confirm you're not a bot")
            return {"id": vid, "title": "t", "view_count": 5, "timestamp": ist(5, 16), "duration": 18}

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    s = growth.fetch(settings, CID, Ctx(), limit=12, delay_s=0)
    assert s["status"] == "partial" and "sign-in" in s["note"]
    saved = growth.load(settings, CID)
    assert len(saved["shorts"]) == 3 and saved["total_shorts"] == 12


@needs_ffmpeg
def test_coach_uses_its_own_model_and_competitor_evidence(client, settings, monkeypatch, landscape_silent):
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "test-go-key")
    monkeypatch.setenv("OPENCODE_GO_MODEL", "writer-model")
    growth.save(settings, channel([short(i, 1_000 * (9 if i == 0 else 1), ist(1 + i, 18),
                                         title="This Boy Was Raised Right ❤️" if i == 0 else None) for i in range(6)]))
    seen = []

    def fake_json(provider, url, headers, payload=None):
        if url.endswith("/v1/models"):
            return {"data": [{"id": "claude-haiku-5-5", "modalities": {"input": ["text", "image/jpeg"]}}]}
        seen.append(payload)
        return {"choices": [{"message": {"content": "```json\n" + json.dumps({
            "payoff": "Warmth when the bands line up.",
            "hooks": [{"spoken": "Watch the stripes", "on_screen": "WAIT FOR IT", "trigger": "anticipation",
                       "why": "open loop", "score": 6},
                      {"spoken": "Nobody expected this line to move", "on_screen": "IT MOVES", "trigger": "made-up",
                       "why": "surprise", "score": "9"}],
            "titles": [{"text": "These Stripes Were Raised Right ❤️", "why": "matches outlier"}, "Wait For The Line ❤️",
                       {"text": "these stripes were raised right ❤️"}],
            "first_second": "Start on the marker.", "avoid": ["slow start"]}) + "\n```"}}]}

    monkeypatch.setattr(providers, "_json", fake_json)
    project = client.post("/api/projects", json={"paths": [str(landscape_silent)], "title": "Bands"}).json()["project"]
    url = f"/api/projects/{project['id']}/coach"
    assert client.post(url, json={"revision": 99}).status_code == 409
    job = wait(client, client.post(url, json={"revision": project["revision"], "notes": "kids love it"}))
    assert job["status"] == "done", job
    r = job["result"]
    (payload,) = seen
    assert payload["model"] == "claude-haiku-5-5"                     # not the narration model
    parts = payload["messages"][1]["content"]
    evidence = parts[-1]["text"]
    assert "9.0×  This Boy Was Raised Right" in evidence and "Competitor: Mindova" in evidence
    assert sum(p["type"] == "image_url" for p in parts) == r["frames_used"] >= 1
    assert [h["score"] for h in r["hooks"]] == [9, 6] and r["hooks"][0]["trigger"] == "curiosity"
    assert [t["text"] for t in r["titles"]] == ["These Stripes Were Raised Right ❤️", "Wait For The Line ❤️"]
    assert r["competitors"] == ["Mindova"] and r["model"] == "claude-haiku-5-5"


def test_coach_model_is_a_saved_setting(client):
    assert client.get("/api/providers").json()["coach_model"] == "claude-haiku-5-5"
    assert client.put("/api/providers", json={"coach_model": "opencode-go/kimi-k3.1-pro"}).json()["coach_model"] == "kimi-k3.1-pro"
    assert client.put("/api/providers", json={"coach_model": "bad model!"}).status_code == 422


@needs_ffmpeg
def test_voice_audition_reports_each_voice_and_reuses_the_take_cache(client, monkeypatch, landscape_silent):
    calls = []

    def generate(settings, text, provider, voice_id, rate_pct=0, cancel=None, **kw):
        calls.append((provider, voice_id))
        if voice_id == "broken":
            raise takes.TakeError("That speaker isn't available.")
        return {"id": f"take-{voice_id}", "audio_path": f"takes/{voice_id}.wav", "duration_s": 1.5, "text": text}

    monkeypatch.setattr(takes, "generate", generate)
    project = client.post("/api/projects", json={"paths": [str(landscape_silent)], "title": "Bands"}).json()["project"]
    url = f"/api/projects/{project['id']}/voice-audition"
    body = {"text": "Watch this.", "candidates": [{"provider": "qwen", "voice_id": "ryan"},
                                                  {"provider": "qwen", "voice_id": "broken"},
                                                  {"provider": "edge", "voice_id": "en-US-AndrewNeural", "rate_pct": 10}]}
    job = wait(client, client.post(url, json=body))
    assert job["status"] == "done", job
    res = job["result"]["results"]
    assert [r["take"]["id"] if r["take"] else r["error"] for r in res] == [
        "take-ryan", "That speaker isn't available.", "take-en-US-AndrewNeural"]
    assert res[2]["candidate"]["rate_pct"] == 10 and calls[0] == ("qwen", "ryan")
    assert client.post(url, json={"text": "x", "candidates": [{"provider": "nope"}]}).status_code == 422
    too_many = {"text": "x", "candidates": [{"provider": "edge"}] * 7}
    assert client.post(url, json=too_many).status_code == 422
    failing = {"text": "x", "candidates": [{"provider": "qwen", "voice_id": "broken"}]}
    assert wait(client, client.post(url, json=failing))["status"] == "failed"
