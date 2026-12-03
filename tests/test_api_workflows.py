from __future__ import annotations

import base64
import io
import json
import shutil
from pathlib import Path
from urllib.error import HTTPError

import pytest
from conftest import needs_ffmpeg, wait_for_job
from fastapi.testclient import TestClient

from shorts_studio import providers
from shorts_studio.app import create_app
from shorts_studio.media import download
from shorts_studio.render.ffmpeg import run


@pytest.fixture
def client(settings):
    app = create_app(settings, extra_hosts={"testserver"}, token="test-workflows")
    with TestClient(app, headers={"X-Studio-Token": "test-workflows"}) as conn:
        yield conn


def wait(client, response):
    assert response.status_code == 200, response.text
    job_id = response.json()["job_id"]
    job = wait_for_job(lambda jid: client.get(f"/api/jobs/{jid}").json(), job_id)
    stages = [row["stage"] for row in client.get(f"/api/jobs/{job_id}/checkpoints").json()["checkpoints"]]
    return job, stages


@needs_ffmpeg
def test_import_three_links_and_export(client, settings, monkeypatch, landscape_silent):
    def fetch(url, folder, cancel, progress):
        folder.mkdir()
        path = folder / "video.mp4"
        shutil.copyfile(landscape_silent, path)
        progress(1)
        return path, {"youtube": "Example clip", "instagram": "Example Reel", "direct": "Gameplay clip"}[download.checked_url(url)]

    monkeypatch.setattr(download, "fetch", fetch)
    assert client.post("/api/urls/import", json={"youtube": "https://example.com/gameplay.mp4"}).status_code == 422
    job, stages = wait(client, client.post("/api/urls/import", json={
        "youtube": "https://www.youtube.com/watch?v=abc", "instagram": "https://www.instagram.com/reel/abc/",
        "gameplay": "https://example.com/gameplay.mp4", "layout": "pip", "tags": ["Driving"],
    }))
    assert job["status"] == "done", job
    assert stages == ["Queued", "Starting", "Downloading YouTube video", "Checking YouTube video",
                      "Downloading Instagram Reel", "Checking Instagram Reel", "Downloading gameplay video",
                      "Checking gameplay video", "Saving gameplay to the library", "Creating the editable short", "Done"]
    clip, = client.get("/api/gameplay").json()["clips"]
    assert clip["downloaded"] and clip["tags"] == ["driving"] and clip["id"] == job["result"]["clip_id"]
    assert Path(clip["path"]).is_relative_to(settings.gameplay_dir) and Path(clip["path"]).is_file()
    project_url = f"/api/projects/{job['result']['project_id']}"
    doc = client.get(project_url).json()["project"]
    assert doc["origin"]["input"] == "url"
    assert [scene["layout"]["type"] for scene in doc["scenes"]] == ["pip", "pip"]
    assert [source["origin"] for source in doc["sources"].values()].count("url_download") == 2
    assert client.post("/api/resolve", json={"project": doc}).json()["needs_rights"] is True
    doc["compliance"]["rights"].update(confirmed=True, confirmed_at="2026-11-26T00:00:00Z")
    saved = client.put(project_url, json={"base_revision": doc["revision"], "project": doc})
    assert saved.status_code == 200, saved.text
    rendered, _ = wait(client, client.post(project_url + "/render", json={"revision": saved.json()["revision"]}))
    assert rendered["status"] == "done", rendered
    report = client.get(f"/api/renders/{rendered['result']['render_id']}").json()
    assert report["verify"]["ok"] and Path(report["path"]).is_file()


@needs_ffmpeg
def test_single_youtube_import_keeps_original_duration(client, monkeypatch, landscape):
    def fetch(url, folder, cancel, progress):
        folder.mkdir()
        video = folder / "source.mp4"
        shutil.copyfile(landscape, video)
        return video, "Original clip"

    monkeypatch.setattr(download, "fetch", fetch)
    job, _ = wait(client, client.post("/api/urls/import", json={"youtube": "https://www.youtube.com/watch?v=abc"}))
    doc = client.get(f"/api/projects/{job['result']['project_id']}").json()["project"]
    segment = doc["segments"][doc["scenes"][0]["layers"]["primary"]["segment_id"]]
    original = doc["sources"][segment["source_id"]]["fingerprint"]["duration_s"]
    assert original > 15
    assert (segment["in_s"], segment["out_s"], doc["output"]["max_duration_s"]) == (0, original, None)


def test_direct_url_cannot_target_loopback(client):
    job, stages = wait(client, client.post("/api/urls/import", json={"gameplay": "http://127.0.0.1/video.mp4"}))
    assert job["status"] == "failed" and "public video URL" in job["error"]
    assert stages[-1] == "Failed"
    assert client.get("/api/gameplay").json() == {"clips": []}


def test_save_opencode_model_preserves_key_and_accepts_config_id(client):
    config = {"opencode_key": "fixture-console-key", "opencode_model": "glm-5.3-flash"}
    assert client.put("/api/providers", json=config).json()["opencode_model"] == "glm-5.3-flash"
    response = client.put("/api/providers", json={"opencode_model": "opencode-go/kimi-k3"})
    assert response.status_code == 200
    assert response.json()["opencode_model"] == "kimi-k3"
    assert response.json()["opencode_configured"] is True

    for value, expected in (({"opencode_model": "Kimi K3"}, "writing model"),
                            ({"opencode_key": "label fixture-console-key"}, "API key"),
                            ({"opencode_model": "z" * 200}, "writing model"),
                            ({"opencode_model": "opencode-go/"}, "writing model")):
        response = client.put("/api/providers", json=value)
        assert response.status_code == 422
        assert expected in response.json()["detail"] and "fixture-console-key" not in response.text
    assert client.get("/api/providers").json()["opencode_model"] == "kimi-k3"


@needs_ffmpeg
def test_timeline_intro_uses_video_frames_and_title_without_generating_audio(client, monkeypatch, landscape_silent):
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "test-go-key")
    monkeypatch.setenv("OPENCODE_GO_MODEL", "general-writer")
    monkeypatch.setenv("OPENCODE_GO_INTRO_MODEL", "test-vision-model")
    requests = []

    def fake_json(provider, url, headers, payload=None):
        assert provider == "OpenCode Go"
        if url.endswith("/v1/models"):
            return {"data": [{"id": "test-vision-model", "modalities": {"input": ["text", "image/jpeg"]}}]}
        requests.append(payload)
        return {"choices": [{"message": {"content": json.dumps({"beats": [{"role": "hook", "frame": 1, "visible_cue": "Color bars", "line": "Wait until the colors change.", "emphasis": "colors"}]})}}]}

    monkeypatch.setattr(providers, "_json", fake_json)
    project = client.post("/api/projects", json={"paths": [str(landscape_silent)], "title": "Changing colors"}).json()["project"]
    project["scenes"][0]["duration"] = {"driver": "fixed", "fixed_s": 3, "tail_pad_s": 0}
    url = f"/api/projects/{project['id']}"
    saved = client.put(url, json={"project": project, "base_revision": project["revision"]})
    assert saved.status_code == 200
    revision = saved.json()["revision"]
    assert client.post(url + "/intro-draft", json={"revision": 1}).status_code == 409
    job, stages = wait(client, client.post(url + "/intro-draft", json={"revision": revision, "notes": "A quick reveal"}))
    assert job["status"] == "done", job
    assert job["result"]["script"] == "Wait until the colors change."
    assert job["result"]["opening_seconds"] == 3
    assert "Sampling the opening clip" in stages and "Intro ready for your review" in stages
    # Three versions are requested (one per angle); identical replies collapse into one version.
    assert len(requests) == 3 and len(job["result"]["variants"]) == 1
    assert len({r["messages"][0]["content"] for r in requests}) == 3
    payload = requests[0]
    assert payload["model"] == "test-vision-model" and job["result"]["model"] == "test-vision-model"
    prompt = payload["messages"][1]["content"]
    assert "Project title: Changing colors" in prompt[0]["text"]
    assert "Source title: " in prompt[0]["text"] and "A quick reveal" in prompt[0]["text"]
    assert job["result"]["budget_s"] == min(4, job["result"]["max_seconds"])
    assert job["result"]["beats"][0]["source_time_s"] >= 0
    assert "Total speaking window" in prompt[0]["text"]
    images = [part["image_url"]["url"] for part in prompt if part["type"] == "image_url"]
    assert len(images) == 6 and all(base64.b64decode(image.split(",", 1)[1]).startswith(b"\xff\xd8") for image in images)
    latest = client.get(url).json()["project"]
    assert latest["scenes"][0]["narration"] is None and latest["revision"] == revision


@needs_ffmpeg
def test_timeline_intro_story_mode_samples_more_frames_and_uses_story_prompt(client, monkeypatch, landscape_silent):
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "test-go-key")
    monkeypatch.setenv("OPENCODE_GO_INTRO_MODEL", "test-vision-model")
    requests = []

    def fake_json(provider, url, headers, payload=None):
        assert provider == "OpenCode Go"
        if url.endswith("/v1/models"):
            return {"data": [{"id": "test-vision-model", "modalities": {"input": ["text", "image/jpeg"]}}]}
        requests.append(payload)
        return {"choices": [{"message": {"content": json.dumps({"beats": [{"role": "hook", "frame": 1, "visible_cue": "Pole", "line": "Watch the pole.", "emphasis": "pole"}, {"role": "close", "frame": 3, "visible_cue": "Bar", "line": "He clears it.", "emphasis": "clears"}]})}}]}

    monkeypatch.setattr(providers, "_json", fake_json)
    project = client.post("/api/projects", json={"paths": [str(landscape_silent)], "title": "Never Underestimate a Mascot"}).json()["project"]
    url = f"/api/projects/{project['id']}"
    job, stages = wait(client, client.post(url + "/intro-draft", json={
        "revision": project["revision"],
        "notes": "Mascot surprises crowd with a pro pole vault",
        "style": "story",
    }))
    assert job["status"] == "done", job
    assert job["result"]["style"] == "story"
    assert "Writing 3 versions of the story with test-vision-model" in stages
    payload = requests[0]
    system = payload["messages"][0]["content"]
    assert "closing line" in system
    prompt = payload["messages"][1]["content"]
    assert "Mode: story" in prompt[0]["text"]
    images = [part["image_url"]["url"] for part in prompt if part["type"] == "image_url"]
    assert 4 <= len(images) <= 16 and all(base64.b64decode(image.split(",", 1)[1]).startswith(b"\xff\xd8") for image in images)


@pytest.mark.parametrize(("route", "credential", "status", "body", "message"), [
    ("elevenlabs/options", "elevenlabs_key", 401,
     {"detail": {"status": "missing_permissions", "message": "models_read private-response"}}, "Models → Read"),
    ("elevenlabs/options?kind=voices", "elevenlabs_key", 401,
     {"detail": {"status": "missing_permissions", "message": "voices_read private-response"}}, "Voices → Read"),
    ("opencode/access", "opencode_key", 403,
     {"error": {"type": "EntitlementError", "message": "OpenCode Go subscription required. private-response"}},
     "requires an active Go subscription"),
    ("opencode/options", "opencode_key", 403,
     {"detail": "Request blocked private-response"}, "The network blocked"),
])
def test_provider_denials_explain_the_cause_without_echoing_upstream(client, monkeypatch, route, credential, status,
                                                                   body, message):
    class FailedConnection:
        def open(self, request, timeout):
            assert request.get_header("User-agent").startswith("ShortsStudio/")
            raise HTTPError(request.full_url, status, "test", {}, io.BytesIO(json.dumps(body).encode()))

    client.put("/api/providers", json={credential: "fake-provider-key"})
    monkeypatch.setattr(providers, "build_opener", lambda *_: FailedConnection())
    response = client.get(f"/api/providers/{route}")
    assert response.status_code == 422
    assert message in response.json()["detail"]
    assert "private-response" not in response.text and "fake-provider-key" not in response.text


@needs_ffmpeg
def test_provider_secrets_drafts_and_timed_voice(client, settings, monkeypatch, tmp_path):
    eleven = "fake-elevenlabs-secret"
    opencode = "fake-opencode-secret"
    wav = tmp_path / "voice.mp3"
    run(["-f", "lavfi", "-i", "sine=frequency=440:duration=1", str(wav)], label="test voice")
    characters = list("Hi there.")
    starts = [i * 0.08 for i in range(len(characters))]

    def fake_json(provider, url, headers, payload=None):
        if provider == "OpenCode Go":
            assert headers["Authorization"] == "Bearer " + opencode
            if payload is None:
                return {"data": [{"id": "writer", "type": "chat"}, {"id": "image", "type": "image"}]}
            assert "x-opencode-session" in headers and payload["model"] == "writer"
            return {"choices": [{"message": {"content": "Hi there."}}]}
        assert headers["xi-api-key"] == eleven
        if url.endswith("/v1/models"):
            return [{"model_id": "speaker-model", "can_do_text_to_speech": True}]
        if "/v2/voices?" in url:
            return {"voices": [{"voice_id": "voice-id", "name": "Testing voice"}]}
        if url.endswith("/v1/user/subscription"):
            return {"tier": "free"}
        assert payload == {"text": "Hi there.", "model_id": "speaker-model"}
        return {"audio_base64": base64.b64encode(wav.read_bytes()).decode(), "alignment": {
            "characters": characters, "character_start_times_seconds": starts,
            "character_end_times_seconds": [value + 0.06 for value in starts],
        }}

    monkeypatch.setattr(providers, "_json", fake_json)
    assert client.put("/api/providers", json={"elevenlabs_key": {"key": eleven}}).status_code == 422
    saved = client.put("/api/providers", json={"opencode_key": opencode, "elevenlabs_key": eleven,
                       "opencode_model": "writer", "elevenlabs_model": "speaker-model", "elevenlabs_voice": "voice-id"})
    assert saved.status_code == 200, saved.text
    for response in (saved, client.get("/api/providers")):
        assert opencode not in response.text and eleven not in response.text
        assert response.json()["opencode_configured"] and response.json()["elevenlabs_configured"]
    assert eleven.encode() not in (settings.data_dir / "studio.db").read_bytes()
    assert client.get("/api/providers/opencode/options").json()["options"] == [{"id": "writer", "name": "writer"}]
    assert client.get("/api/providers/elevenlabs/options?kind=voices").json()["options"][0]["id"] == "voice-id"
    assert client.get("/api/providers/elevenlabs/options").json()["options"][0]["id"] == "speaker-model"

    draft, stages = wait(client, client.post("/api/drafts/topic", json={"topic": "Welcome", "country": "CA"}))
    assert draft["result"] == {"script": "Hi there.", "country": "CA"} and "Draft ready for review" in stages
    doc = client.post("/api/projects/script", json={"kind": "script", "text": draft["result"]["script"],
                      "voice_provider": "elevenlabs", "from_topic": True}).json()["project"]
    assert doc["origin"]["input"] == "topic" and doc["voice"]["model_id"] == "speaker-model"
    scene = doc["scenes"][0]
    job, stages = wait(client, client.post(f"/api/projects/{doc['id']}/takes", json={
        **doc["voice"], "text": scene["narration"]["text"], "scene_id": scene["id"],
    }))
    assert job["status"] == "done" and "Preparing audio and caption timings" in stages
    take = scene["narration"]["take"] = job["result"]["take"]
    assert take["timing"] == "native" and len(take["words"]) == 2
    assert client.post("/api/resolve", json={"project": doc}).json()["scenes"][0]["narration"]["state"] == "ready"
    failed, _ = wait(client, client.post(f"/api/projects/{doc['id']}/takes", json={
        **doc["voice"], "text": scene["narration"]["text"], "scene_id": scene["id"], "budget_s": 0.01,
    }))
    assert failed["status"] == "failed"
    records = [json.loads(line) for line in (settings.logs_dir / "opencode-api.jsonl").read_text().splitlines()]
    fit = next(row for row in records if row.get("event") == "narration_fit")
    assert fit["status"] == "over_budget" and fit["rewrite_request"]["target_s"] == 0.01
    doc["voice"]["model_id"] = "new-model"
    assert client.post("/api/resolve", json={"project": doc}).json()["scenes"][0]["narration"]["state"] == "stale"


def test_free_plan_library_voice_is_explained_not_called_a_credit_problem(client, monkeypatch):
    """ElevenLabs answers 402 paid_plan_required for Voice Library speakers on free plans, with credits left."""
    monkeypatch.setenv("ELEVENLABS_API_KEY", "fake-eleven-key")
    library = {"voice_id": "lib-voice", "name": "Titan", "category": "professional", "sharing": {"status": "copied"}}
    default = {"voice_id": "default-voice", "name": "Liam", "category": "premade", "sharing": None}

    def fake_json(provider, url, headers, payload=None):
        if "/v2/voices?" in url:
            return {"voices": [library, default]}
        if url.endswith("/v1/user/subscription"):
            return {"tier": "free", "character_count": 0, "character_limit": 10000}
        raise AssertionError(url)

    monkeypatch.setattr(providers, "_json", fake_json)
    names = {o["id"]: o["name"] for o in client.get("/api/providers/elevenlabs/options?kind=voices").json()["options"]}
    assert names == {"default-voice": "Liam"}                  # library voices can't be used on a free plan

    body = json.dumps({"detail": {"type": "payment_required", "code": "paid_plan_required", "status": "payment_required",
                                  "message": "Free users cannot use library voices via the API."}}).encode()
    error = HTTPError("https://api.elevenlabs.io/v1/text-to-speech/lib-voice/with-timestamps", 402, "Payment Required",
                      {}, io.BytesIO(body))
    message = providers._http_error("ElevenLabs", error.url, error)
    assert "free plans can’t use library voices" in message and "credits are fine" in message
    quota = HTTPError(error.url, 402, "Payment Required", {}, io.BytesIO(json.dumps(
        {"detail": {"status": "quota_exceeded", "message": "No credits."}}).encode()))
    assert "insufficient credits" in providers._http_error("ElevenLabs", error.url, quota)


@needs_ffmpeg
def test_upload_details_use_the_video_and_live_search_data(client, monkeypatch, landscape_silent):
    from shorts_studio import publish
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "test-go-key")
    monkeypatch.setenv("OPENCODE_GO_MODEL", "test-vision-model")
    calls = []

    def fake_json(provider, url, headers, payload=None):
        if url.endswith("/v1/models"):
            return {"data": [{"id": "test-vision-model", "modalities": {"input": ["text", "image/jpeg"]}}]}
        calls.append(payload)
        if len(calls) == 1:
            reply = 'Sure! ```json\n{"summary": "Colour bands sweep past a moving marker.", ' \
                    '"search_phrases": ["color bars test", "test pattern"]}\n```'
        else:
            reply = json.dumps({
                "titles": ["The Color Bars Test Nobody Expected 🌈", "Watch This Test Pattern Move #shorts"],
                "description": "Colour bands race past a marker.\nCould you watch this all day?",
                "hashtags": ["#colorbars", "test pattern", "shorts"],
                "tags": ["color bars test", "Color Bars Test", "test pattern", "made up tag", "rainbow, stripes"],
                "trends_used": ["color bars test pattern", "not a real trend"]})
        return {"choices": [{"message": {"content": reply}}]}

    monkeypatch.setattr(providers, "_json", fake_json)
    monkeypatch.setattr(publish, "youtube_suggestions", lambda phrase, geo: [f"{phrase}", f"{phrase} 4k"])
    monkeypatch.setattr(publish, "google_trends", lambda geo: [{"query": "color bars test pattern", "traffic": "200+",
                                                                "published": "Thu, 26 Nov 2026 22:00:00 -0800"}])
    project = client.post("/api/projects", json={"paths": [str(landscape_silent)], "title": "Bands"}).json()["project"]
    url = f"/api/projects/{project['id']}/publish-draft"
    assert client.post(url, json={"revision": 99}).status_code == 409
    job, stages = wait(client, client.post(url, json={"revision": project["revision"], "notes": "for kids"}))
    assert job["status"] == "done", job
    r = job["result"]

    # Call 1 sees the frames; call 2 is text only and carries the real suggestions and trends.
    first, second = calls
    parts = first["messages"][1]["content"]
    assert sum(p["type"] == "image_url" for p in parts) == r["frames_used"] >= 1
    assert "Project title: Bands" in parts[0]["text"] and "for kids" in parts[0]["text"]
    written = second["messages"][1]["content"]
    assert isinstance(written, str) and "color bars test 4k" in written and "color bars test pattern" in written
    assert "Colour bands sweep past a moving marker." in written

    assert r["titles"] == ["The Color Bars Test Nobody Expected 🌈 #shorts", "Watch This Test Pattern Move #shorts"]
    assert r["description"].startswith("Colour bands race past a marker.")
    assert "#colorbars #testpattern #shorts" in r["description"]
    assert [t["text"] for t in r["tags"]] == ["color bars test", "test pattern", "made up tag", "rainbow stripes"]
    assert [t["searched"] for t in r["tags"]] == [True, True, False, False]
    assert sum(len(t["text"]) for t in r["tags"]) + len(r["tags"]) - 1 <= 500
    assert [t["query"] for t in r["trends_used"]] == ["color bars test pattern"]    # invented trend dropped
    assert r["searches"][0]["geo"] == "US" and r["collected_at"].endswith("Z")
    assert "Looking up YouTube searches and trends" in stages


def test_upload_details_text_from_a_chatty_model_is_parsed():
    from shorts_studio.jobs import JobError
    from shorts_studio.publish import _json_object
    assert _json_object('Here you go: {"a": {"b": 1}} hope it helps {"x": 2}') == {"a": {"b": 1}}
    with pytest.raises(JobError):
        _json_object("no json here")


@pytest.mark.parametrize("patch", [{"frame": 2}, {"frame": 0}])
def test_narration_plan_rejects_unusable_beats(patch):
    from shorts_studio.jobs import JobError
    from shorts_studio.narration_plan import parse

    beat = {"role": "hook", "frame": 1, "visible_cue": "Gate", "line": "Watch the gate.", "emphasis": "gate"}
    with pytest.raises(JobError):
        parse(json.dumps({"beats": [{**beat, **patch}]}), "hook", [0.1])


@needs_ffmpeg
def test_story_voice_fits_and_aligns_each_line(client, settings, monkeypatch, landscape_silent, tmp_path):
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "test-key")
    monkeypatch.setenv("OPENCODE_GO_MODEL", "story-model")
    monkeypatch.setattr(providers, "go_image_format", lambda config: "image/jpeg")
    beats = [{"frame": 1, "role": "hook", "visible_cue": "Gate", "line": "Watch the gate swing.", "emphasis": "gate"},
             {"frame": 3, "role": "close", "visible_cue": "Open gate", "line": "Open.", "emphasis": ""}]
    def chat(config, instructions, content, session):
        if isinstance(content, list):
            return json.dumps({"beats": beats})
        # Declining to lengthen keeps the line; the fill step is covered in its own test.
        return json.dumps({"line": json.loads(content)["line"] if "dead air" in instructions else "Watch."})
    monkeypatch.setattr(providers, "go_chat", chat)
    short = tmp_path / "short.wav"
    long = tmp_path / "long.wav"
    for path, duration in [(short, 0.2), (long, 5)]:
        run(["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}", str(path)], label="test voice")
    calls = []
    def speech(config, text, voice, model, rate, work, *, previous_text, next_text):
        if text == "Open.":
            assert previous_text == "Watch." and not next_text
        else:
            assert not previous_text and next_text == "Open."
        calls.append(text)
        return (long if text == beats[0]["line"] else short), [], voice
    monkeypatch.setattr(providers, "speech", speech)
    doc = client.post("/api/projects", json={"paths": [str(landscape_silent)]}).json()["project"]
    url = f"/api/projects/{doc['id']}"
    job, _ = wait(client, client.post(url + "/intro-draft", json={"revision": doc["revision"], "style": "story"}))
    draft = job["result"]
    job, _ = wait(client, client.post(url + "/takes", json={
        "draft_job_id": draft["draft_job_id"], "scene_id": draft["scene_id"], "budget_s": draft["budget_s"],
        "beat_lines": [b["line"] for b in beats], "text": draft["script"], "provider": "elevenlabs",
        "voice_id": "speaker", "model_id": "voice-model",
    }))
    assert job["status"] == "done", job
    result = job["result"]
    assert calls == [beats[0]["line"], "Watch.", "Open."]
    assert result["script"] == "Watch. Open."
    cue = draft["beats"][1]["source_time_s"] - draft["in_s"]
    take = result["take"]
    assert take["words"][1][1] >= cue
    assert take["duration_s"] == pytest.approx(cue + 0.2, abs=0.002)
    import wave
    with wave.open(str(settings.resolve_media_path(take["audio_path"]))) as recording:
        recording.setpos(round(0.2 * recording.getframerate()))
        silence = recording.readframes(round((cue - 0.2) * recording.getframerate()))
        assert silence and not any(silence)
    scene = doc["scenes"][0]
    doc["output"]["fps"] = 120
    scene["duration"] = {"driver": "fixed", "fixed_s": 3, "tail_pad_s": 0}
    scene["narration"] = {"text": result["script"], "voice": {"provider": "elevenlabs", "voice_id": "speaker",
                          "model_id": "voice-model", "rate_pct": 0}, "offset_s": 0, "take": take}
    scene["audio"]["narration"]["enabled"] = True
    scene["captions"]["mode"] = "narration_words"
    doc["captions"]["enabled"] = True
    doc["captions"]["style"]["preset"] = "pop"
    doc["compliance"]["rights"].update(confirmed=True, confirmed_at="2026-11-26T00:00:00Z")
    timeline = client.post("/api/resolve", json={"project": doc}).json()
    captions = [overlay for overlay in timeline["scenes"][0]["overlays"] if overlay["kind"] == "caption"]
    assert len({overlay["raster"] for overlay in captions}) >= 4
    saved = client.put(url, json={"base_revision": doc["revision"], "project": doc})
    assert saved.status_code == 200, saved.text
    rendered, _ = wait(client, client.post(url + "/render", json={"revision": saved.json()["revision"]}))
    assert rendered["status"] == "done", rendered
    verify = rendered["result"]["verify"]
    assert verify["ok"] and verify["summary"]["frames"] == 360 and verify["summary"]["fps"] == 120


def test_story_can_use_all_ten_sampled_frames():
    from shorts_studio.api_creative import TakeBody
    from shorts_studio.narration_plan import parse

    beats = [{"role": "hook" if i == 1 else "close" if i == 10 else "story",
              "frame": i, "visible_cue": f"Marker {i}", "line": f"Look at {i}.", "emphasis": ""}
             for i in range(1, 11)]
    parsed, script = parse(json.dumps({"beats": beats}), "story", list(range(10)))
    request = TakeBody(scene_id="opening", text=script, provider="elevenlabs", beat_lines=[b["line"] for b in parsed])
    assert len(request.beat_lines) == 10


@needs_ffmpeg
def test_story_line_that_leaves_dead_air_is_lengthened_once(settings, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from shorts_studio.render.ffmpeg import CancelToken
    from shorts_studio.speech import story, takes

    lengths = {"Dunk.": 0.4, "Look at him hang on that rim after the dunk.": 2.6, "Bench laughs.": 1.0}
    def generate(settings, text, *args, **kwargs):
        path = tmp_path / f"{len(text)}.wav"
        run(["-f", "lavfi", "-i", f"sine=frequency=440:duration={lengths[text]}", "-ar", "48000", "-ac", "1",
             str(path)], label="test voice")
        return takes.from_audio(settings, path, text, "imported")
    monkeypatch.setattr(takes, "generate", generate)
    asked = []
    def chat(config, instructions, content, session):
        asked.append(json.loads(content))
        return json.dumps({"line": "Look at him hang on that rim after the dunk."})
    monkeypatch.setattr(providers, "go_chat", chat)
    draft = {"beats": [{"role": "hook", "source_time_s": 0.0, "visible_cue": "rim"},
                       {"role": "close", "source_time_s": 4.0, "visible_cue": "bench"}], "in_s": 0.0, "budget_s": 6.0}
    body = SimpleNamespace(beat_lines=["Dunk.", "Bench laughs."], text="Dunk. Bench laughs.", budget_s=6.0,
                           provider="qwen", voice_id="ryan", rate_pct=0, model_id=None, draft_job_id="job")
    ctx = SimpleNamespace(cancel=CancelToken(), job_id="job", progress=lambda pct, stage: None)
    take, lines = story.generate(settings, {}, ctx, body, draft, 1.0, "prj")
    assert lines == ["Look at him hang on that rim after the dunk.", "Bench laughs."]
    assert len(asked) == 1 and asked[0]["window_s"] == 4.0 and asked[0]["target_words"] > 1
    assert take["words"][-2][0] == "Bench" and take["words"][-2][1] >= 4.0


@needs_ffmpeg
def test_intro_offers_versions_with_notes_and_competitors_and_voices_the_chosen_one(client, settings, monkeypatch,
                                                                                    landscape_silent):
    from shorts_studio import growth
    from shorts_studio.speech import story
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "test-go-key")
    monkeypatch.setattr(providers, "go_image_format", lambda config: "image/jpeg")
    growth.save(settings, {"channel_id": "UC" + "b" * 22, "title": "Rival", "handle": "", "subscribers": 1, "url": "",
                           "total_shorts": 5, "fetched_at": "", "status": "complete", "note": "", "shorts": [
                               {"id": f"v{i}", "title": "Raised Right ❤️" if i == 0 else f"Meh {i}",
                                "views": 9000 if i == 0 else 1000, "likes": 0, "comments": 0, "duration_s": 20,
                                "timestamp": 1_790_000_000 + i, "description": "", "tags": []} for i in range(5)]})
    seen = []

    def chat(config, instructions, content, session):
        seen.append((config["OPENCODE_GO_MODEL"], instructions, content))
        if "Lead with the feeling" in instructions:
            return "not json"                                    # one version fails; the others still arrive
        line = "Wait, why is he kneeling?" if "Use curiosity" in instructions else "Look at this kid."
        return json.dumps({"beats": [{"role": "hook", "frame": 1, "visible_cue": "Boy", "line": line, "emphasis": ""},
                                     {"role": "close", "frame": 3, "visible_cue": "Bow", "line": "Gentleman.",
                                      "emphasis": ""}]})

    monkeypatch.setattr(providers, "go_chat", chat)
    project = client.post("/api/projects", json={"paths": [str(landscape_silent)], "title": "Band"}).json()["project"]
    url = f"/api/projects/{project['id']}"
    job, _ = wait(client, client.post(url + "/intro-draft", json={
        "revision": project["revision"], "style": "story", "notes": "Mention he is only eight"}))
    assert job["status"] == "done", job
    draft = job["result"]
    assert [v["angle"] for v in draft["variants"]] == ["Anticipation", "Curiosity"]
    assert draft["script"] == "Look at this kid. Gentleman." and draft["model"] == "claude-haiku-5-5"
    assert {m for m, _, _ in seen} == {"claude-haiku-5-5"}
    text = seen[0][2][0]["text"]
    assert "Mention he is only eight" in text and "hit 9.0×: Raised Right" in text

    voiced = {}

    def generate(settings_, config, ctx, body, chosen, speed, pid):
        voiced["lines"] = [b["line"] for b in chosen["beats"]]
        voiced["model"] = config["OPENCODE_GO_MODEL"]
        return {"id": "t", "duration_s": 1.0, "text_sha256": "x", "words": [], "timing": "native"}, body.beat_lines

    monkeypatch.setattr(story, "generate", generate)
    lines = ["Wait, why is he kneeling?", "Gentleman."]
    body = {"scene_id": draft["scene_id"], "text": " ".join(lines), "provider": "qwen", "voice_id": "ryan",
            "beat_lines": lines, "draft_job_id": draft["draft_job_id"], "budget_s": 5, "variant": 1}
    take_job, _ = wait(client, client.post(url + "/takes", json=body))
    assert take_job["status"] == "done", take_job
    assert voiced == {"lines": lines, "model": "claude-haiku-5-5"}
    assert client.post(url + "/takes", json={**body, "variant": 4}).status_code == 422


def test_narration_plan_accepts_json_wrapped_in_fences_or_prose():
    from shorts_studio.narration_plan import parse
    plan = json.dumps({"beats": [{"role": "hook", "frame": 1, "visible_cue": "Boy", "line": "Look.", "emphasis": ""}]})
    for raw in (f"```json\n{plan}\n```", f"Here you go:\n{plan}"):
        assert parse(raw, "hook", [0.2])[1] == "Look."


def test_elevenlabs_account_reports_credits_and_model_rates(client, monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "fake-eleven-key")

    def fake_json(provider, url, headers, payload=None):
        if url.endswith("/v1/user/subscription"):
            return {"tier": "free", "character_count": 2325, "character_limit": 10000,
                    "next_character_count_reset_unix": 1798304283}
        if url.endswith("/v1/models"):
            return [{"model_id": "eleven_multilingual_v2", "name": "Multilingual v2", "can_do_text_to_speech": True},
                    {"model_id": "eleven_flash_v2_5", "name": "Flash v2.5", "can_do_text_to_speech": True}]
        raise AssertionError(url)

    monkeypatch.setattr(providers, "_json", fake_json)
    r = client.get("/api/elevenlabs/account").json()
    assert (r["tier"], r["remaining"], r["limit"]) == ("free", 7675, 10000)
    assert {m["id"]: m["credits_per_char"] for m in r["models"]} == {"eleven_multilingual_v2": 1.0, "eleven_flash_v2_5": 0.5}


def test_narration_plan_repairs_roles_and_emphasis_instead_of_rejecting():
    from shorts_studio.narration_plan import parse
    beats = [{"role": "hook", "frame": 1, "visible_cue": "a", "line": "Why is he lying down mid-show?", "emphasis": "Mid-Show"},
             {"role": "story", "frame": 2, "visible_cue": "b", "line": "He spots a problem.", "emphasis": "nothing"},
             {"role": "close", "frame": 3, "visible_cue": "c", "line": "So she can perform.", "emphasis": "perform"},
             {"role": "close", "frame": 4, "visible_cue": "d", "line": "Real gentleman.", "emphasis": "gentleman"}]
    out, script = parse(json.dumps({"beats": beats}), "story", [0, 1, 2, 3])
    assert [b["role"] for b in out] == ["hook", "story", "story", "close"]
    assert [b["emphasis"] for b in out] == ["mid-show", "", "perform", "gentleman"]
    hook, _ = parse(json.dumps({"beats": beats}), "hook", [0, 1, 2, 3])
    assert len(hook) == 1 and hook[0]["role"] == "hook"
