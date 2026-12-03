"""Regression coverage for fixed masks and vertical movement, jumps, and disappearance."""
from pathlib import Path

import pytest

from shorts_studio.media import text_repair, text_track

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")


def test_tracks_both_axes_and_skips_absent_text(tmp_path: Path):
    width, height = 320, 240
    path = tmp_path / "moving.avi"
    positions = [(18, 25), (24, 29), (35, 46), (54, 64), (210, 165),
                 (218, 171), None, (216, 152), (184, 120), (156, 105)]
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (width, height))
    assert writer.isOpened()
    for pos in positions:
        frame = np.full((height, width, 3), 84, np.uint8)
        if pos:
            cv2.putText(frame, "Studio", (pos[0] + 3, pos[1] + 18), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                        (245, 245, 245), 2, cv2.LINE_AA)
        writer.write(frame)
    writer.release()

    selection = {"time_s": 0.2, "x": 35 / width, "y": 46 / height, "w": 70 / width, "h": 22 / height}
    fixed = text_track.track_video(path, "fixed", [selection])
    assert fixed["boxes"] == [(35, 46, 70, 22)] * len(positions)

    moving = text_track.track_video(path, "moving", [selection])
    assert len(moving["boxes"]) == len(positions)
    for index, expected in enumerate(positions):
        match = moving["boxes"][index]
        if expected is None:
            assert match is None
        else:
            assert match is not None
            assert match[:2] == pytest.approx(expected, abs=1)


def test_full_mask_opacity_and_untouched_surroundings(monkeypatch):
    original = np.full((80, 120, 3), 160, np.uint8)
    def fill(patch, _mask):
        return np.full_like(patch, 40)
    monkeypatch.setattr(text_repair, "_lama_fill", fill)
    repaired = text_repair.repair_frame(original, (30, 30, 60, 16))

    assert np.all(repaired[30:46, 30:90] == 40)
    assert np.all(repaired[:26] == 160)
    assert np.all(repaired[50:] == 160)
    assert np.all(repaired[:, :26] == 160)
    assert np.all(repaired[:, 94:] == 160)
    assert np.all(original == 160)


def test_repair_preserves_variable_frame_timestamps(tmp_path, monkeypatch):
    import json
    import subprocess

    from conftest import HAS_FFMPEG
    from shorts_studio.render.ffmpeg import ffmpeg_bin, ffprobe_bin

    if not HAS_FFMPEG:
        pytest.skip("needs ffmpeg and ffprobe on PATH")
    source, output = tmp_path / "timing.mp4", tmp_path / "repaired.mp4"
    subprocess.run([ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=96x96:r=20:d=0.3",
                    "-vf", "setpts='N+floor(N/2)'", "-fps_mode", "vfr", str(source)], check=True)
    track = text_track.track_video(source, "fixed", [{"time_s": 0, "x": .2, "y": .2, "w": .3, "h": .15}])
    monkeypatch.setattr(text_repair, "repair_frame", lambda frame, *_: frame)
    text_repair.repair_video(source, output, track)

    def timestamps(path):
        data = subprocess.check_output([ffprobe_bin(), "-v", "error", "-select_streams", "v:0", "-show_entries",
                                        "frame=best_effort_timestamp_time", "-of", "json", str(path)])
        return [float(frame["best_effort_timestamp_time"]) for frame in json.loads(data)["frames"]]

    assert timestamps(source) == pytest.approx([0, .05, .15, .20, .30, .35])
    assert timestamps(output) == pytest.approx(timestamps(source), abs=1e-5)
