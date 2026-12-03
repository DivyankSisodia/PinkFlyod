"""Permanent moving-watermark removal using OpenCV template tracking + LaMa AI inpainting."""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from ..render.ffmpeg import CancelToken, ffmpeg_bin

_MODEL_LOCK = threading.Lock()
_MODEL = None


class WatermarkCleanError(Exception):
    pass


def available() -> bool:
    try:
        import cv2  # noqa: F401
        import torch  # noqa: F401
        return True
    except ImportError:
        return False


def _load_lama():
    global _MODEL
    with _MODEL_LOCK:
        if _MODEL is not None:
            return _MODEL
        try:
            import torch
        except ImportError as e:
            raise WatermarkCleanError("PyTorch is required for AI watermark removal.") from e
        ckpt = Path.home() / ".cache" / "torch" / "hub" / "checkpoints" / "big-lama.pt"
        if not ckpt.is_file():
            # Let simple_lama_inpainting download the checkpoint if missing, then load with map_location="cpu".
            try:
                from simple_lama_inpainting.models.model import download_model, LAMA_MODEL_URL
                ckpt = Path(download_model(LAMA_MODEL_URL))
            except Exception as e:  # noqa: BLE001
                raise WatermarkCleanError(f"Could not download LaMa model: {e}") from e
        model = torch.jit.load(str(ckpt), map_location="cpu")
        model.eval()
        _MODEL = model
        return model


def _tophat_band(band):
    import cv2
    gray = cv2.cvtColor(band, cv2.COLOR_BGR2GRAY)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    return cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel)


def _find_template(cap, total_frames: int, w: int, y1: int, y2: int):
    import cv2
    import numpy as np

    samples = min(20, max(4, total_frames))
    indices = [int(total_frames * (i + 0.5) / samples) for i in range(samples)]
    sample_ths: list[tuple[int, object]] = []
    candidates = []
    for idx in indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if not ok:
            continue
        band = frame[y1:y2, :]
        th = _tophat_band(band)
        sample_ths.append((idx, th))
        _, bw = cv2.threshold(th, 15, 255, cv2.THRESH_BINARY)
        horiz = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (33, 5)))
        num, _labels, stats, _ = cv2.connectedComponentsWithStats(horiz)
        for i in range(1, num):
            x, y, cw, ch, area = (int(v) for v in stats[i])
            if 50 <= cw <= min(w - 16, 280) and 8 <= ch <= 28 and area >= 140 and (cw / max(1, ch)) >= 3.5:
                if y <= 2 or y + ch >= band.shape[0] - 2:
                    continue
                tx1, ty1 = max(0, x - 2), max(0, y - 2)
                tx2, ty2 = min(w, x + cw + 2), min(band.shape[0], y + ch + 2)
                tmpl = th[ty1:ty2, tx1:tx2].copy()
                tmask = (tmpl > 14).astype(np.uint8) * 255
                candidates.append((tmpl, tmask, ty1, ty2 - ty1, cw))

    if not candidates or not sample_ths:
        return None

    candidates.sort(key=lambda c: c[4], reverse=True)
    # Score candidates by how consistently they appear at the same y-row across sampled frames.
    probe_ths = sample_ths[::max(1, len(sample_ths) // 8)]
    best = None
    best_score = -1.0
    for tmpl, tmask, ty1, th_h, cw in candidates[:40]:
        sy1 = max(0, ty1 - 6)
        sy2 = min(y2 - y1, ty1 + th_h + 6)
        if sy2 - sy1 < tmpl.shape[0]:
            continue
        hits = 0
        for _idx, th in probe_ths:
            res = cv2.matchTemplate(th[sy1:sy2, :], tmpl, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, _ = cv2.minMaxLoc(res)
            if max_val >= 0.45:
                hits += 1
        min_hits = max(2, len(probe_ths) // 2)
        score = (10000 + cw) if hits >= min_hits else (hits * 100 + cw)
        if score > best_score:
            best_score = score
            best = (tmpl, tmask, ty1, th_h)
    return best


def clean_video(src_path: Path, out_path: Path, *, y_min: float = 0.64, y_max: float = 0.73,
                cancel: CancelToken | None = None,
                progress: Callable[[float, str], None] | None = None) -> Path:
    """Detect a moving text watermark in ``[y_min, y_max]`` and inpaint it frame-by-frame with LaMa."""
    try:
        import cv2
        import numpy as np
        import torch
    except ImportError as e:
        raise WatermarkCleanError("Install opencv-python-headless and simple-lama-inpainting first.") from e

    def report(pct: float, stage: str) -> None:
        if progress:
            progress(pct, stage)

    model = _load_lama()
    cap = cv2.VideoCapture(str(src_path))
    if not cap.isOpened():
        raise WatermarkCleanError(f"Could not open video: {src_path}")
    try:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        total = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)))
        y1 = max(0, min(h - 16, int(h * y_min)))
        y2 = max(y1 + 16, min(h, int(h * y_max)))

        report(5, "Detecting watermark")
        found = _find_template(cap, total, w, y1, y2)
        if found is None:
            raise WatermarkCleanError("No moving watermark found in the selected vertical band.")
        tmpl, tmpl_mask, ty, th_h = found
        tw = tmpl.shape[1]

        # Pass 1: track template X across every frame (pad left/right so edge-entering watermarks match).
        report(12, "Tracking watermark across frames")
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        sy1 = max(0, ty - 8)
        sy2 = min(y2 - y1, ty + th_h + 10)
        pad_x = tw
        xs_raw: list[float | None] = []
        ys_raw: list[int] = []
        idx = 0
        while True:
            if cancel:
                cancel.check("clean watermark")
            ok, frame = cap.read()
            if not ok:
                break
            th = _tophat_band(frame[y1:y2, :])
            strip = cv2.copyMakeBorder(th[sy1:sy2, :], 0, 0, pad_x, pad_x, cv2.BORDER_CONSTANT, value=0)
            res = cv2.matchTemplate(strip, tmpl, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(res)
            mx = max_loc[0] - pad_x
            my = sy1 + max_loc[1]
            xs_raw.append(float(mx) if max_val >= 0.30 else None)
            ys_raw.append(my if max_val >= 0.30 else ty)
            idx += 1
            if idx % 60 == 0:
                report(12 + 13 * min(1.0, idx / total), "Tracking watermark across frames")

        n_frames = len(xs_raw)
        valid_idx = [i for i, v in enumerate(xs_raw) if v is not None]
        if not valid_idx:
            raise WatermarkCleanError("Could not track watermark consistently across frames.")
        # Fill occluded/low-confidence frames by linear interpolation (ignoring wrap-around jumps).
        xs_arr = np.interp(np.arange(n_frames), valid_idx, [xs_raw[i] for i in valid_idx])
        median_y = int(np.median([ys_raw[i] for i in valid_idx]))

        # Pass 2: inpaint each frame's tight crop and pipe to FFmpeg while copying original audio.
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=out_path.parent, suffix=".mp4")
        os.close(fd)
        tmp_out = Path(tmp_name)
        ff_cmd = [
            ffmpeg_bin(), "-y",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", f"{fps:.6f}", "-i", "pipe:0",
            "-i", str(src_path),
            "-map", "0:v:0", "-map", "1:a?",
            "-c:v", "libx264", "-crf", "16", "-preset", "fast", "-pix_fmt", "yuv420p",
            "-c:a", "copy", "-movflags", "+faststart",
            str(tmp_out),
        ]
        proc = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        dilate_k = np.ones((7, 7), np.uint8)
        f_idx = 0
        try:
            while f_idx < n_frames:
                if cancel:
                    cancel.check("clean watermark")
                ok, frame = cap.read()
                if not ok:
                    break
                mx = int(round(xs_arr[f_idx]))
                my = median_y
                # Overlap of [mx - 54, mx + tw + 6] with [0, w] so leading short tokens like "@GD" are also caught.
                ox1, ox2 = max(0, mx - 54), min(w, mx + tw + 6)
                if ox2 - ox1 > 4:
                    bx1, bx2 = max(0, ox1 - 20), min(w, ox2 + 20)
                    by1, by2 = max(0, my - 18), min(y2 - y1, my + th_h + 18)
                    band = frame[y1:y2, :]
                    patch = band[by1:by2, bx1:bx2]
                    pmask = np.zeros(patch.shape[:2], dtype=np.uint8)
                    py0 = my - by1
                    # Copy visible slice of tmpl_mask into pmask
                    tx1 = max(0, mx)
                    tx2 = min(w, mx + tw)
                    if tx2 > tx1:
                        pmask[py0:py0 + th_h, tx1 - bx1:tx2 - bx1] = tmpl_mask[:, tx1 - mx:tx2 - mx]
                    # Also mask any faint leading/trailing text strokes on the exact watermark row
                    band_th = _tophat_band(band)
                    pmask[py0:py0 + th_h, ox1 - bx1:ox2 - bx1] = np.maximum(
                        pmask[py0:py0 + th_h, ox1 - bx1:ox2 - bx1],
                        (band_th[my:my + th_h, ox1:ox2] > 15).astype(np.uint8) * 255,
                    )
                    pmask = cv2.dilate(pmask, dilate_k, iterations=1)
                    ph, pw = patch.shape[:2]
                    pad_h, pad_w = (8 - ph % 8) % 8, (8 - pw % 8) % 8
                    patch_p = cv2.copyMakeBorder(patch, 0, pad_h, 0, pad_w, cv2.BORDER_REPLICATE)
                    mask_p = cv2.copyMakeBorder(pmask, 0, pad_h, 0, pad_w, cv2.BORDER_CONSTANT, value=0)
                    img_t = torch.from_numpy(cv2.cvtColor(patch_p, cv2.COLOR_BGR2RGB)).permute(2, 0, 1).unsqueeze(0).float() / 255.0
                    mask_t = (torch.from_numpy(mask_p).unsqueeze(0).unsqueeze(0).float() > 0).float()
                    with torch.inference_mode():
                        out = model(img_t, mask_t)
                    out_np = (out[0].permute(1, 2, 0).clamp(0, 1).numpy() * 255).astype(np.uint8)
                    out_bgr = cv2.cvtColor(out_np, cv2.COLOR_RGB2BGR)[:ph, :pw]
                    alpha = (cv2.GaussianBlur(pmask.astype(np.float32) / 255.0, (5, 5), 0))[..., None]
                    frame[y1 + by1:y1 + by2, bx1:bx2] = (out_bgr * alpha + patch * (1 - alpha)).astype(np.uint8)
                assert proc.stdin is not None
                proc.stdin.write(frame.tobytes())
                f_idx += 1
                if f_idx % 15 == 0 or f_idx == n_frames:
                    report(25 + 72 * (f_idx / n_frames), f"AI removing watermark ({f_idx}/{n_frames} frames)")
            if proc.stdin:
                proc.stdin.close()
            _, stderr = proc.communicate(timeout=120)
            if proc.returncode != 0:
                raise WatermarkCleanError(f"FFmpeg encode failed: {stderr.decode(errors='replace')[-300:]}")
            tmp_out.replace(out_path)
            report(100, "Watermark removed")
            return out_path
        except Exception:
            proc.kill()
            tmp_out.unlink(missing_ok=True)
            raise
    finally:
        cap.release()
