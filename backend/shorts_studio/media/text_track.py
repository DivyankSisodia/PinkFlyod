"""Track a user-selected, screen-space text overlay on the source video."""
from __future__ import annotations

from bisect import bisect_right
from contextlib import contextmanager
from pathlib import Path

from .watermark_clean import WatermarkCleanError

Box = tuple[int, int, int, int]


@contextmanager
def open_video(path: Path):
    try:
        import cv2
    except ImportError as exc:
        raise WatermarkCleanError("Install the AI media dependencies to remove text.") from exc
    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            raise WatermarkCleanError("Could not open the source video.")
        yield cap
    finally:
        cap.release()


def _detail(frame):
    import cv2

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return cv2.subtract(gray, cv2.GaussianBlur(gray, (0, 0), 2), dtype=cv2.CV_32F)


def _find(detail, template, last: Box) -> Box | None:
    import cv2

    x, y, w, h = last
    height, width = detail.shape
    radius = max(20, min(120, w // 2))
    left, top = max(0, x - radius), max(0, y - radius)
    right, bottom = min(width, x + w + radius), min(height, y + h + radius)
    local = detail[top:bottom, left:right]
    _, score, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(local, template, cv2.TM_CCOEFF_NORMED))
    if score >= 0.58:
        return (left + dx, top + dy, w, h)
    # A jump or reappearance can be anywhere. Require a distinct match before moving the mask.
    scores = cv2.matchTemplate(detail, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, (mx, my) = cv2.minMaxLoc(scores)
    scores[max(0, my - h):my + h + 1, max(0, mx - w):mx + w + 1] = -1
    if score >= 0.63 and score - float(scores.max()) >= 0.055:
        return (mx, my, w, h)
    return None


def _frame_time(cap, previous: list[float], fps: float, origin: float) -> float:
    import cv2

    timestamp = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000 - origin
    return timestamp if not previous or timestamp > previous[-1] else previous[-1] + 1 / fps


def track_video(path: Path, mode: str, keyframes: list[dict], *, cancel=None, progress=None) -> dict:
    with open_video(path) as cap:
        import cv2

        fps = cap.get(cv2.CAP_PROP_FPS)
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        ok, frame = cap.read()
        if not ok or fps <= 0 or count <= 0:
            raise WatermarkCleanError("Could not read the video frames or frame rate.")
        height, width = frame.shape[:2]
        origin = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
        times: list[float] = [0.0]
        while cap.grab():
            if cancel:
                cancel.check("read frame timing")
            times.append(_frame_time(cap, times, fps, origin))
        count = len(times)
        anchors = {}
        for key in keyframes:
            index = min(count - 1, bisect_right(times, key["time_s"] + 0.001) - 1)
            x = round(key["x"] * width)
            y = round(key["y"] * height)
            w = min(width - x, round(key["w"] * width))
            h = min(height - y, round(key["h"] * height))
            if w < 4 or h < 4:
                raise WatermarkCleanError("Draw a box at least four source pixels wide and high.")
            anchors[index] = (x, y, w, h)

        if mode == "fixed":
            return {"mode": mode, "fps": fps, "width": width, "height": height, "times": times,
                    "boxes": [next(iter(anchors.values()))] * count}

        positions: list[Box | None] = []
        templates = {}
        for index, (x, y, w, h) in anchors.items():
            if cancel:
                cancel.check("track text")
            cap.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, example = cap.read()
            if not ok:
                raise WatermarkCleanError("Could not read a selected frame. Try an earlier frame.")
            template = _detail(example)[y:y + h, x:x + w]
            if template.std() < 1:
                raise WatermarkCleanError("The selection has too little detail to track. Draw around visible text.")
            templates[index] = template

        ordered = sorted(anchors)
        active = 0
        last = anchors[ordered[0]]
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        while True:
            if cancel:
                cancel.check("track text")
            ok, frame = cap.read()
            if not ok:
                break
            index = len(positions)
            while active + 1 < len(ordered) and index * 2 >= ordered[active] + ordered[active + 1]:
                active += 1
                last = anchors[ordered[active]]
            selected = ordered[active]
            if index in anchors:
                box = anchors[index]
            else:
                box = _find(_detail(frame), templates[selected], last)
            if box is not None:
                last = box
            positions.append(box)
            if progress and index % 12 == 0:
                progress(100 * min(0.99, (index + 1) / count), "Tracking text")

        if len(positions) != count:
            raise WatermarkCleanError("Could not match the source frames to their timestamps.")

    return {"mode": mode, "fps": fps, "width": width, "height": height, "times": times, "boxes": positions}
