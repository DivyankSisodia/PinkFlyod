// Where the project watermark sits on the frame, shared by the preview (dragging) and the inspector (preset spots).
import * as ops from "./ops"
import type { Project, Timeline } from "./types"

export type Watermark = NonNullable<Project["overlays"]["watermark"]>
let measureCtx: CanvasRenderingContext2D | null = null

/** The area the watermark is laid out in: the whole frame once placed, the Shorts safe area before. */
export function watermarkArea(tl: Timeline, wm: Watermark) {
  return wm.anchor ? { x: 0, y: 0, w: tl.output.width, h: tl.output.height } : tl.safe_area
}

/** Where the watermark text sits, in output pixels. Mirrors resolve.py and raster._block: centred on the anchor in its
 * area, then pushed back inside it. The width is measured in the browser, so it is close to, not exactly, the export. */
export function watermarkBox(tl: Timeline, wm: Watermark) {
  const anchor = wm.anchor ?? ops.WATERMARK_DEFAULT_ANCHOR
  const size = wm.size_px ?? ops.WATERMARK_DEFAULT_SIZE
  measureCtx ??= document.createElement("canvas").getContext("2d")
  let w = wm.text.length * size * 0.6
  if (measureCtx) { measureCtx.font = `800 ${size}px Inter, sans-serif`; w = measureCtx.measureText(wm.text).width }
  const sa = watermarkArea(tl, wm)
  w = Math.min(w, sa.w * 0.9)
  const h = size * 1.25
  const cx = Math.min(Math.max(sa.x + anchor.x * sa.w, sa.x + w / 2), sa.x + sa.w - w / 2)
  const cy = Math.min(Math.max(sa.y + anchor.y * sa.h, sa.y + h / 2), sa.y + sa.h - h / 2)
  return { cx, cy, w, h }
}

/** A spot inside the Shorts safe area (fractions of it, 0 and 1 = against that edge) as a whole-frame anchor, with the
 * whole text inside the safe area. */
export function spotInFrame(tl: Timeline, wm: Watermark, spot: { x: number; y: number }) {
  const sa = tl.safe_area
  const { w, h } = watermarkBox(tl, { ...wm, anchor: { x: 0.5, y: 0.5 } })
  return {
    x: (sa.x + w / 2 + spot.x * Math.max(0, sa.w - w)) / tl.output.width,
    y: (sa.y + h / 2 + spot.y * Math.max(0, sa.h - h)) / tl.output.height,
  }
}
