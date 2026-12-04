from __future__ import annotations

import io
import json
import time
from datetime import datetime, timezone

import pytest
from conftest import needs_ffmpeg, wait_for_job
from fastapi.testclient import TestClient

from shorts_studio import growth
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
    assert growth.channel_url("https://www.youtube.com/@Najis_edits353") == "https://www.youtube.com/@Najis_edits353/shorts"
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
    assert r["dashboard_max_shorts"] == 300
    assert client.get(f"/api/competitors/{CID}").json()["analysis"]["count"] == 5
    assert client.post("/api/competitors", json={"channel": "https://example.com"}).status_code == 422
    assert client.get("/api/competitors/not-an-id").status_code == 404
    assert client.delete(f"/api/competitors/{CID}").json() == {"ok": True}
    assert client.get("/api/competitors").json()["competitors"] == []


def test_dashboard_reads_the_full_saved_snapshot_and_escapes_titles(client, settings):
    title = "Example </script><script>newChannel()</script> __NONCE__"
    rows = [short(i, i, ist(1 + i % 30, 18), title=title if i == 0 else None) for i in range(31)]
    saved = channel(rows, title=title)
    saved.update(subscribers=None, status="partial", note="Coverage is limited", total_shorts=78)
    growth.save(settings, saved)

    url = f"/api/competitors/{CID}/dashboard"
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    assert "sandbox allow-scripts" in response.headers["content-security-policy"]
    assert "<script>newChannel()" not in response.text
    payload = response.text.split("const snapshot = ", 1)[1].split(";\nconst rows", 1)[0]
    snapshot = json.loads(payload)
    assert snapshot["channel"] == title and snapshot["rows"][0]["title"] == title
    assert len(snapshot["rows"]) == 31 and snapshot["total"] == 78 and snapshot["subs"] is None
    assert snapshot["rows"][0]["hour"] == 18 and snapshot["rows"][0]["lr"] is None
    assert snapshot["note"] == "Coverage is limited"

    growth.remove(settings, CID)
    assert client.get(url).status_code == 404


def test_fetch_keeps_what_it_read_when_youtube_asks_for_a_sign_in(client, settings, monkeypatch):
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

    requested = []
    blocked_from = 3
    other_cid = "UCDlVQPOXG7bp4XRFIfDZ0hg"

    class FakeYDL:
        def __init__(self, opts): self.opts = opts
        def __enter__(self): return self
        def __exit__(self, *a): return False

        def extract_info(self, url, download=False):
            if url.endswith("/shorts") and "/shorts/" not in url:
                if "/@Najis_edits353/" in url:
                    return {"channel_id": other_cid, "channel": "Najis Parvin", "entries": entries[:5]}
                return {"channel_id": CID, "channel": "Mindova", "uploader_id": "@m", "entries": entries}
            vid = url.rsplit("/", 1)[1]
            requested.append(vid)
            if int(vid[1:]) >= blocked_from:
                raise DownloadError("Sign in to confirm you're not a bot")
            return {"id": vid, "title": "t", "view_count": 5, "timestamp": ist(5, 16), "duration": 18}

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    s = growth.fetch(settings, CID, Ctx(), limit=12, delay_s=0)
    assert s["status"] == "partial" and "sign-in" in s["note"]
    saved = growth.load(settings, CID)
    assert len(saved["shorts"]) == 3 and saved["total_shorts"] == 12

    requested.clear()
    blocked_from = 12
    s = growth.fetch(settings, "https://www.youtube.com/@Mindovashorts", Ctx(), limit=300, delay_s=0)
    assert requested[0] == entries[3]["id"]
    assert s["status"] == "complete" and s["analysis"]["count"] == 12

    fetch = growth.fetch
    monkeypatch.setattr(growth, "fetch", lambda settings, link, ctx, limit: fetch(settings, link, ctx, limit, delay_s=0))
    job = wait(client, client.post("/api/competitors", json={"channel": "https://www.youtube.com/@Najis_edits353", "limit": 300}))
    assert job["status"] == "done" and job["result"]["channel_id"] == other_cid
    dashboard = client.get(f"/api/competitors/{other_cid}/dashboard")
    assert dashboard.status_code == 200 and "<title>Najis Parvin · Shorts research</title>" in dashboard.text


def test_intro_model_is_a_saved_setting(client):
    assert client.get("/api/providers").json()["intro_model"] == "claude-haiku-5-5"
    assert client.put("/api/providers", json={"intro_model": "opencode-go/kimi-k3.1-pro"}).json()["intro_model"] == "kimi-k3.1-pro"
    assert client.put("/api/providers", json={"intro_model": "bad model!"}).status_code == 422


def test_prompt_evidence_lists_hits_and_flops():
    rows = [short(i, 1_000 * (9 if i == 0 else 1), ist(1 + i, 18), title="Raised Right ❤️" if i == 0 else None)
            for i in range(6)]
    text = growth.prompt_evidence([channel(rows)])
    assert "Mindova: 6 Shorts" in text and "hit 9.0×: Raised Right ❤️" in text and "flop 1.00×" in text
    assert growth.prompt_evidence([]) == ""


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


@needs_ffmpeg
def test_thumbnail_ideas_pick_a_frame_and_compose_a_jpg_under_two_megabytes(client, settings, monkeypatch,
                                                                          landscape_silent):
    from PIL import Image
    from shorts_studio import providers
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "test-go-key")
    seen = []

    def chat(config, instructions, content, session):
        seen.append((config["OPENCODE_GO_MODEL"], [p for p in content if p["type"] == "image_url"]))
        return 'Sure: {"frame": 3, "position": "bottom", "texts": ["HE DID *WHAT*?", "WAIT FOR IT"], "why": "clear"}'

    monkeypatch.setattr(providers, "go_chat", chat)
    project = client.post("/api/projects", json={"paths": [str(landscape_silent)], "title": "Bands"}).json()["project"]
    project["overlays"]["hook"] = {"text": "HOOK", "start_s": 0, "duration_s": 2, "anchor_y": 0.1, "look": "box",
                                   "style": {"font_family": "Anton", "font_size_px": 88, "color": "#FFFFFF",
                                             "stroke_color": "#000000", "stroke_px": 6, "box_color": "#000000B3",
                                             "uppercase": True}}
    url = f"/api/projects/{project['id']}"
    rev = client.put(url, json={"project": project, "base_revision": project["revision"]}).json()["revision"]
    assert client.post(url + "/thumbnail/ideas", json={"revision": 99}).status_code == 409
    job = wait(client, client.post(url + "/thumbnail/ideas", json={"revision": rev}))
    assert job["status"] == "done", job
    r = job["result"]
    assert len(r["frames"]) == 10 and r["pick"] == 3 and r["position"] == "bottom"
    assert r["texts"] == ["HE DID *WHAT*?", "WAIT FOR IT"] and r["model"] == "claude-haiku-5-5"
    (model, images), = seen
    assert model == "claude-haiku-5-5" and 1 <= len(images) <= 10
    frame = client.get(f"/api/thumbnails/{project['id']}/{r['frames'][2]['name']}")
    assert frame.status_code == 200
    with Image.open(io.BytesIO(frame.content)) as clean:
        assert clean.size == (1080, 1920)
        # The hook (a dark box at the top) is left off the candidate frames.
        top = clean.convert("RGB").crop((300, 150, 780, 300)).resize((1, 1)).getpixel((0, 0))
        assert sum(top) > 120

    made = client.post(url + "/thumbnail", json={"frame": r["frames"][2]["name"], "text": "HE DID *WHAT*?",
                                                "position": "bottom"}).json()
    assert made["bytes"] <= 2 * 1024 * 1024 and made["url"].endswith(".jpg")
    jpg = client.get(made["url"] + "?download=true")
    assert "attachment" in jpg.headers["content-disposition"]
    with Image.open(io.BytesIO(jpg.content)) as img:
        assert img.format == "JPEG" and img.size == (1080, 1920)
        rgb = img.convert("RGB")
        yellow = sum(1 for p in rgb.crop((0, 1300, 1080, 1800)).getdata() if p[0] > 200 and p[1] > 190 and p[2] < 90)
        assert yellow > 500                                    # the highlighted word, in the captions' colour
    assert client.post(url + "/thumbnail", json={"frame": "../../etc/passwd", "text": "x"}).status_code == 422
    assert client.get(f"/api/thumbnails/{project['id']}/..%2Fproject.json").status_code == 404


@needs_ffmpeg
def test_thumbnail_ideas_work_without_an_opencode_key(client, monkeypatch, landscape_silent):
    monkeypatch.delenv("OPENCODE_GO_API_KEY", raising=False)
    project = client.post("/api/projects", json={"paths": [str(landscape_silent)], "title": "Bands"}).json()["project"]
    job = wait(client, client.post(f"/api/projects/{project['id']}/thumbnail/ideas", json={"revision": project["revision"]}))
    assert job["status"] == "done", job
    r = job["result"]
    assert r["model"] is None and r["texts"] == ["BANDS"]
    assert max(r["frames"], key=lambda f: f["sharpness"])["index"] == r["pick"]
