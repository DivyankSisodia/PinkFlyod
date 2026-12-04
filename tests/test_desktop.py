"""Exports and saved thumbnails get a copy in the save folder (the Desktop), and "Show" reveals that copy."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from conftest import needs_ffmpeg, wait_for_job
from fastapi.testclient import TestClient

from shorts_studio import desktop
from shorts_studio.app import create_app

TOKEN = "test-desktop"


@pytest.fixture
def save_dir(tmp_path: Path) -> Path:
    return tmp_path / "Desktop"


@pytest.fixture
def revealed(monkeypatch) -> list[tuple[Path, bool]]:
    calls: list[tuple[Path, bool]] = []
    monkeypatch.setattr(desktop, "open_with_os", lambda path, *, reveal: calls.append((Path(path), reveal)))
    import shorts_studio.app as app_module
    monkeypatch.setattr(app_module, "_open_with_os", lambda path, *, reveal: calls.append((Path(path), reveal)))
    return calls


@pytest.fixture
def client(settings, save_dir, revealed, monkeypatch):
    monkeypatch.delenv("OPENCODE_GO_API_KEY", raising=False)
    app = create_app(dataclasses.replace(settings, save_dir=save_dir), extra_hosts={"testserver"}, token=TOKEN)
    with TestClient(app, headers={"X-Studio-Token": TOKEN}) as c:
        yield c


def wait(client, response):
    assert response.status_code == 200, response.text
    return wait_for_job(lambda jid: client.get(f"/api/jobs/{jid}").json(), response.json()["job_id"])


def test_save_copy_never_replaces_a_users_file_unless_told(settings, tmp_path, save_dir):
    s = dataclasses.replace(settings, save_dir=save_dir)
    src = tmp_path / "a.jpg"
    src.write_bytes(b"new")
    save_dir.mkdir()
    (save_dir / "bands-thumbnail.jpg").write_bytes(b"mine")
    first = desktop.save_copy(s, src, "bands-thumbnail.jpg")
    second = desktop.save_copy(s, src, "bands-thumbnail.jpg")
    assert [first.name, second.name] == ["bands-thumbnail (2).jpg", "bands-thumbnail (3).jpg"]
    assert (save_dir / "bands-thumbnail.jpg").read_bytes() == b"mine"
    assert desktop.save_copy(s, src, "bands-thumbnail.jpg", unique=False) == save_dir / "bands-thumbnail.jpg"
    assert (save_dir / "bands-thumbnail.jpg").read_bytes() == b"new"
    assert desktop.save_copy(settings, src, "x.jpg") is None          # no save folder: nothing is copied


@needs_ffmpeg
def test_export_is_copied_to_the_desktop_and_shown_there(client, save_dir, revealed, landscape_silent):
    doc = client.post("/api/projects", json={"paths": [str(landscape_silent)], "title": "Bands"}).json()["project"]
    job = wait(client, client.post(f"/api/projects/{doc['id']}/render", json={"revision": doc["revision"]}))
    assert job["status"] == "done", job
    copy = save_dir / Path(job["result"]["path"]).name
    assert job["result"]["desktop_path"] == str(copy)
    assert copy.read_bytes() == Path(job["result"]["path"]).read_bytes()
    render = client.get(f"/api/renders/{job['result']['render_id']}").json()
    assert render["desktop_path"] == str(copy)
    assert client.get(f"/api/projects/{doc['id']}/renders").json()["renders"][0]["desktop_path"] == str(copy)
    assert client.post(f"/api/renders/{render['id']}/reveal").status_code == 200
    assert revealed == [(copy, True)]
    copy.unlink()                                             # the user deleted it: fall back to the app's file
    assert client.get(f"/api/renders/{render['id']}").json()["desktop_path"] is None


@needs_ffmpeg
def test_thumbnail_is_saved_to_the_desktop_and_shown_there(client, save_dir, revealed, landscape_silent):
    project = client.post("/api/projects", json={"paths": [str(landscape_silent)], "title": "Bands"}).json()["project"]
    pid = project["id"]
    job = wait(client, client.post(f"/api/projects/{pid}/thumbnail/ideas", json={"revision": project["revision"]}))
    assert job["status"] == "done", job
    frame = job["result"]["frames"][0]["name"]
    made = client.post(f"/api/projects/{pid}/thumbnail", json={"frame": frame, "text": "BANDS"}).json()
    assert not save_dir.exists()                              # live previews don't touch the Desktop
    r = client.post(f"/api/thumbnails/{pid}/{made['name']}/save")
    assert r.status_code == 200, r.text
    saved = Path(r.json()["path"])
    assert saved == save_dir / "bands-thumbnail.jpg" and saved.read_bytes()[:2] == b"\xff\xd8"
    assert revealed == [(saved, True)]
    assert client.post(f"/api/thumbnails/{pid}/{frame}/save").status_code == 404           # a raw frame
    assert client.post(f"/api/thumbnails/{pid}/..%2Fproject.json/save").status_code == 404
