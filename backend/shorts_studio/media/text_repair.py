"""Replace only pixels within a confirmed text mask, using nearby footage or LaMa."""
from __future__ import annotations

import os
import subprocess
import tempfile
from collections import deque
from contextlib import suppress
from pathlib import Path

from ..render.ffmpeg import ffmpeg_bin, version
from .text_track import Box, open_video
from .watermark_clean import WatermarkCleanError, _load_lama

_CONTEXT = 36
_FEATHER = 3
_LOOKAHEAD = 6


def _region(box: Box, shape: tuple[int, ...], margin: int) -> Box:
    height, width = shape[:2]
    x, y, w, h = box
    return max(0, x - margin), max(0, y - margin), min(width, x + w + margin), min(height, y + h + margin)


def _nearby_fill(patch, box: Box, region: Box, neighbors, mask):
    import cv2
    import numpy as np

    left, top, right, bottom = region
    height, width = mask.shape
    yy, xx = np.mgrid[:height, :width].astype(np.float32)
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    # Use the motion of the surrounding original pixels to align a donor frame. Require that
    # the donor's text is outside the sampled area and that its surroundings agree after warping.
    rim = cv2.dilate(mask, np.ones((13, 13), np.uint8)) & ~mask
    for donor, donor_box in neighbors:
        if donor_box is None:
            continue
        x, y, w, h = donor_box
        bx, by, bw, bh = box
        if x - 4 < bx + bw and bx < x + w + 4 and y - 4 < by + bh and by < y + h + 4:
            continue
        candidate = donor[top:bottom, left:right]
        other = cv2.cvtColor(candidate, cv2.COLOR_BGR2GRAY)
        flow = cv2.calcOpticalFlowFarneback(gray, other, None, 0.5, 3, 21, 3, 5, 1.2, 0)
        # The current text has no corresponding features. Extend motion from the clean rim.
        repair_region = cv2.dilate(mask, np.ones((7, 7), np.uint8))
        for component in range(2):
            flow[:, :, component] = cv2.inpaint(flow[:, :, component].copy(), repair_region, 3, cv2.INPAINT_NS)
        mx, my = xx + flow[:, :, 0], yy + flow[:, :, 1]
        masked = repair_region > 0
        valid = (mx >= 0) & (my >= 0) & (mx <= width - 1) & (my <= height - 1)
        donor_text = (mx + left >= x - 4) & (mx + left < x + w + 4) & (my + top >= y - 4) & (my + top < y + h + 4)
        if not valid[masked].all() or donor_text[masked].any():
            continue
        aligned = cv2.remap(candidate, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        residual = np.abs(aligned.astype(np.int16) - patch.astype(np.int16)).mean(axis=2)
        if rim.any() and np.quantile(residual[rim > 0], 0.9) <= 14:
            return aligned
    return None


def _lama_fill(patch, mask):
    import cv2
    import torch

    h, w = mask.shape
    patch = cv2.copyMakeBorder(patch, 0, -h % 8, 0, -w % 8, cv2.BORDER_REPLICATE)
    mask = cv2.copyMakeBorder(mask, 0, -h % 8, 0, -w % 8, cv2.BORDER_REPLICATE)
    image = torch.from_numpy(cv2.cvtColor(patch, cv2.COLOR_BGR2RGB)).permute(2, 0, 1)[None].float() / 255
    selected = (torch.from_numpy(mask)[None, None] > 0).float()
    with torch.inference_mode():
        filled = _load_lama()(image, selected)
    result = (filled[0].permute(1, 2, 0).clamp(0, 1).numpy() * 255).round().astype("uint8")
    return cv2.cvtColor(result[:h, :w], cv2.COLOR_RGB2BGR)


def repair_frame(frame, box: Box, neighbors=()):
    import cv2
    import numpy as np

    left, top, right, bottom = _region(box, frame.shape, _CONTEXT)
    x, y, w, h = box
    patch = frame[top:bottom, left:right]
    mask = np.zeros(patch.shape[:2], dtype=np.uint8)
    mask[y - top:y + h - top, x - left:x + w - left] = 255
    filled = _nearby_fill(patch, box, (left, top, right, bottom), neighbors, mask)
    if filled is None:
        kernel = np.ones((2 * _FEATHER + 1, 2 * _FEATHER + 1), np.uint8)
        filled = _lama_fill(patch, cv2.dilate(mask, kernel))
    # Replace all selected pixels. Taper only outside the box to avoid showing any original lettering.
    distance = cv2.distanceTransform(255 - mask, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    alpha = np.clip(1 - distance / (_FEATHER + 1), 0, 1)[..., None]
    result = frame.copy()
    result[top:bottom, left:right] = np.rint(filled * alpha + patch * (1 - alpha)).astype(np.uint8)
    return result


def _timestamp_filter(times: list[float], fps: float, directory: Path) -> list[str]:
    if all(abs(timestamp - index / fps) < 0.0005 for index, timestamp in enumerate(times)):
        return []

    def presentation_times(first: int, end: int) -> str:
        if end - first == 1:
            return str(round(times[first] * 1_000_000))
        middle = (first + end) // 2
        left = presentation_times(first, middle)
        right = presentation_times(middle, end)
        return f"if(lt(N,{middle}),{left},{right})"

    # Use the source frame timestamps instead of letting the raw-video input impose a constant rate.
    script = directory / "timestamps.txt"
    script.write_text(f"settb=AVTB,setpts='{presentation_times(0, len(times))}'", encoding="ascii")
    major = version().split(".", 1)[0]
    option = "-filter_script:v" if major.isdecimal() and int(major) < 7 else "-/filter:v"
    return [option, str(script), "-enc_time_base:v", "1:1000000", "-fps_mode:v", "vfr"]


def repair_video(source: Path, output: Path, track: dict, *, cancel=None, progress=None) -> Path:
    boxes = track["boxes"]
    fps, width, height = track["fps"], track["width"], track["height"]
    output.parent.mkdir(parents=True, exist_ok=True)
    with open_video(source) as cap, tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        temp = Path(scratch) / "cleaned.mp4"
        timing = _timestamp_filter(track["times"], fps, temp.parent)
        # File-backed stderr avoids blocking on a full pipe while frames are being written.
        with tempfile.TemporaryFile() as errors, subprocess.Popen([
            ffmpeg_bin(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{width}x{height}", "-r", str(fps), "-i", "pipe:0", "-i", str(source),
            "-map", "0:v:0", "-map", "1:a?", *timing, "-c:v", "libx264", "-crf", "16",
            "-preset", "fast", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(temp),
        ], stdin=subprocess.PIPE, stderr=errors) as encoder:
            if cancel:
                cancel._add(encoder)
            try:
                buffer = deque()
                history = deque(maxlen=_LOOKAHEAD)
                ahead = _LOOKAHEAD if track["mode"] == "moving" else 0
                for index, box in enumerate(boxes):
                    if cancel:
                        cancel.check("repair text")
                    while len(buffer) <= ahead and index + len(buffer) < len(boxes):
                        ok, next_frame = cap.read()
                        if not ok:
                            raise WatermarkCleanError("The source video changed after tracking. Preview the mask again.")
                        buffer.append((next_frame, boxes[index + len(buffer)]))
                    frame, entry = buffer.popleft()
                    repaired = frame
                    if box is not None:
                        neighbors = [entries[offset] for entries in (buffer, history) for offset in (2, 5)
                                     if ahead and len(entries) > offset]
                        repaired = repair_frame(frame, box, neighbors)
                    encoder.stdin.write(repaired.tobytes())
                    if ahead:
                        history.appendleft((frame, entry))
                    if progress and (index % 12 == 0 or index + 1 == len(boxes)):
                        progress(98 * (index + 1) / len(boxes), "Repairing selected text")
                if cap.read()[0]:
                    raise WatermarkCleanError("The source video changed after tracking. Preview the mask again.")
                encoder.stdin.close()
                if encoder.wait(timeout=60):
                    errors.seek(0)
                    raise WatermarkCleanError(f"Could not encode the repaired clip: {errors.read().decode(errors='replace')[-300:]}")
                if cancel:
                    cancel.check("repair text")
                os.replace(temp, output)
            except (BrokenPipeError, subprocess.TimeoutExpired) as exc:
                if cancel:
                    cancel.check("repair text")
                errors.seek(0)
                raise WatermarkCleanError(f"Could not encode the repaired clip: {errors.read().decode(errors='replace')[-300:]}") from exc
            finally:
                if encoder.poll() is None:
                    encoder.kill()
                with suppress(BrokenPipeError):
                    encoder.stdin.close()
                if cancel:
                    cancel._discard(encoder)
    return output
