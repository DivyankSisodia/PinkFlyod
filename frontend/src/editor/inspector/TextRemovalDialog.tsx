import { useEffect, useRef, useState, type PointerEvent } from "react"
import { api, mediaUrl, type TextKeyframe, type TextTrack } from "../../api"
import { waitJob } from "../../events"
import { relinkSource } from "../../model/ops"
import type { Source } from "../../model/types"
import { useEditor } from "../../state/editor"
import "./text-removal.css"

type Point = { x: number; y: number }
type Box = Omit<TextKeyframe, "time_s">
type Preview = { jobId: string; track: TextTrack; missing: number }

function boxFrom(a: Point, b: Point): Box {
  return { x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y) }
}

function frameAt(times: number[], time: number) {
  let low = 0
  let high = times.length
  while (low + 1 < high) {
    const mid = Math.floor((low + high) / 2)
    if (times[mid] <= time + 0.001) low = mid
    else high = mid
  }
  return low
}

export function TextRemovalDialog({ sourceId, initialTime, onClose }: {
  sourceId: string; initialTime: number; onClose: () => void
}) {
  const doc = useEditor((s) => s.doc)!
  const source = doc.sources[sourceId]
  const version = useEditor((s) => s.mediaVersion[sourceId] ?? 0)
  const dialog = useRef<HTMLDialogElement>(null)
  const video = useRef<HTMLVideoElement>(null)
  const anchor = useRef<Point | null>(null)
  const videoFrameTime = useRef<number | null>(null)
  const [time, setTime] = useState(initialTime)
  const [duration, setDuration] = useState(source.fingerprint.duration_s ?? 0)
  const [size, setSize] = useState({ w: 0, h: 0 })
  const [mode, setMode] = useState<TextTrack["mode"]>("fixed")
  const [keys, setKeys] = useState<TextKeyframe[]>([])
  const [drawing, setDrawing] = useState<Box | null>(null)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [progress, setProgress] = useState<string | null>(null)
  const [error, setError] = useState("")
  const [playing, setPlaying] = useState(false)
  const fps = preview?.track.fps ?? source.fingerprint.fps ?? 30
  const keyAt = (t: number) => Math.abs(t - time) < 0.5 / fps
  const found = preview?.track.boxes[frameAt(preview.track.times, time)]
  const outline = drawing ?? (found && preview ? {
    x: found[0] / preview.track.width, y: found[1] / preview.track.height,
    w: found[2] / preview.track.width, h: found[3] / preview.track.height,
  } : mode === "fixed" ? keys[0] : keys.find((key) => keyAt(key.time_s)))

  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => element?.close()
  }, [])

  useEffect(() => {
    const element = video.current
    if (!element || !element.requestVideoFrameCallback) return
    let callback = 0
    function update(_: number, metadata: VideoFrameCallbackMetadata) {
      videoFrameTime.current = metadata.mediaTime
      setTime(metadata.mediaTime)
      callback = element!.requestVideoFrameCallback(update)
    }
    callback = element.requestVideoFrameCallback(update)
    return () => element.cancelVideoFrameCallback(callback)
  }, [])

  function seek(at: number) {
    if (!video.current) return
    video.current.pause()
    videoFrameTime.current = null
    video.current.currentTime = Math.max(0, Math.min(at, duration - 0.5 / fps))
    setTime(video.current.currentTime)
  }

  function point(e: PointerEvent<HTMLDivElement>): Point {
    const bounds = e.currentTarget.getBoundingClientRect()
    const clamp = (n: number) => Math.max(0, Math.min(1, n))
    return { x: clamp((e.clientX - bounds.left) / bounds.width), y: clamp((e.clientY - bounds.top) / bounds.height) }
  }

  function begin(e: PointerEvent<HTMLDivElement>) {
    if (progress || playing || !size.w || video.current?.seeking || e.button !== 0) return
    const start = point(e)
    anchor.current = start
    setDrawing(boxFrom(start, start))
    e.currentTarget.setPointerCapture(e.pointerId)
  }

  function finish(e: PointerEvent<HTMLDivElement>) {
    if (!anchor.current) return
    const box = boxFrom(anchor.current, point(e))
    anchor.current = null
    setDrawing(null)
    if (box.w * size.w < 4 || box.h * size.h < 4) return
    const at = videoFrameTime.current ?? time
    const list = mode === "fixed" ? [] : keys.filter((k) => Math.abs(k.time_s - at) >= 0.5 / fps)
    if (list.length >= 32) {
      setError("Remove a keyframe before adding another.")
      return
    }
    setKeys([...list, { ...box, time_s: at }].sort((a, b) => a.time_s - b.time_s))
    setPreview(null)
    setError("")
  }

  async function runTrack() {
    video.current?.pause()
    setPreview(null)
    setProgress("Preparing mask…")
    setError("")
    try {
      const { job_id } = await api.trackText(doc.id, sourceId, mode, keys)
      const { track } = await waitJob<{ track: TextTrack }>(job_id, (pct, stage) => setProgress(`${Math.round(pct)}% · ${stage}`))
      setPreview({ jobId: job_id, track, missing: track.boxes.filter((box) => !box).length })
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setProgress(null)
    }
  }

  async function apply() {
    if (!preview) return
    video.current?.pause()
    setProgress("Starting repair…")
    setError("")
    try {
      const { job_id } = await api.cleanWatermark(doc.id, sourceId, preview.jobId)
      const result = await waitJob<{ project_path: string; fingerprint: Source["fingerprint"] }>(job_id,
        (pct, stage) => setProgress(`${Math.round(pct)}% · ${stage}`))
      const editor = useEditor.getState()
      if (editor.doc?.id !== doc.id || editor.doc?.sources[sourceId]?.path !== source.path) {
        throw new Error("The project source changed while the repair was running.")
      }
      editor.apply((draft) => relinkSource(draft, sourceId, result.project_path, result.fingerprint))
      if (!await editor.flush()) throw new Error("The repair is ready, but the editor could not save the project.")
      editor.setStatuses({ ...useEditor.getState().statuses, [sourceId]: "ok" })
      editor.bumpMedia(sourceId)
      onClose()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setProgress(null)
    }
  }

  return (
    <dialog ref={dialog} className="modal-box text-removal" aria-labelledby="text-removal-title"
      onCancel={(event) => { event.preventDefault(); if (!progress) onClose() }}>
      <div className="modal-head">
        <h2 id="text-removal-title">Remove burned-in text</h2>
        <button type="button" onClick={onClose} disabled={!!progress}>Close</button>
      </div>
      <label className="row text-removal-mode">Text movement
        <select value={mode} disabled={!!progress} onChange={(e) => {
          const next = e.target.value as TextTrack["mode"]
          if (next === "fixed") setKeys(keys.length ? [keys.find((key) => keyAt(key.time_s)) ?? keys[0]] : [])
          setMode(next)
          setPreview(null)
          setError("")
        }}>
          <option value="fixed">Stays in one spot</option>
          <option value="moving">Moves around</option>
        </select>
      </label>
      <p className="hint">{preview ? "Play or scrub to check the mask. Draw a correction and preview again if it drifts."
        : "Pause on a clear frame and draw a tight box around the letters and their shadow."}</p>
      <div className="text-removal-preview" style={size.h ? { width: `min(100%, ${54 * size.w / size.h}vh)` } : undefined}>
        <video ref={video} muted playsInline preload="auto" src={mediaUrl(sourceId, "preview", String(version))}
          onLoadedMetadata={(e) => {
            const v = e.currentTarget
            setSize({ w: v.videoWidth, h: v.videoHeight })
            if (Number.isFinite(v.duration)) setDuration(v.duration)
            v.currentTime = initialTime
          }} onTimeUpdate={(e) => { if (!e.currentTarget.requestVideoFrameCallback) setTime(e.currentTarget.currentTime) }}
          onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)}
          onError={() => setError("Could not play the source preview. Check that the source is linked.")} />
        <div className="text-removal-draw" data-playing={playing}
          onPointerDown={begin}
          onPointerMove={(e) => { if (anchor.current) setDrawing(boxFrom(anchor.current, point(e))) }}
          onPointerUp={finish}
          onPointerCancel={() => { anchor.current = null; setDrawing(null) }}>
          {outline && <div className="text-removal-box"
            style={{ left: `${outline.x * 100}%`, top: `${outline.y * 100}%`,
              width: `${outline.w * 100}%`, height: `${outline.h * 100}%` }} />}
        </div>
      </div>
      <div className="row text-removal-transport">
        <button type="button" disabled={!size.w || !!progress} onClick={() => {
          const element = video.current
          if (!element) return
          if (element.paused) void element.play().catch((e: Error) => setError(e.message))
          else element.pause()
        }}>{playing ? "Pause" : "Play"}</button>
        <input type="range" aria-label="Source time" min={0} max={duration} step={0.001} value={time}
          onChange={(e) => seek(Number(e.target.value))} disabled={!size.w || !!progress} />
        <output>{time.toFixed(2)} s</output>
      </div>
      {mode === "moving" && keys.length > 0 && (
        <div className="row text-removal-keys">
          <span className="hint">Keyframes</span>
          {keys.map((key) => <button key={key.time_s} type="button" disabled={!!progress}
            onClick={() => seek(key.time_s + 0.002)}>{key.time_s.toFixed(2)} s</button>)}
          <button type="button" disabled={!!progress || !keys.some((key) => keyAt(key.time_s))}
            onClick={() => { setKeys(keys.filter((key) => !keyAt(key.time_s))); setPreview(null) }}>Remove current keyframe</button>
        </div>
      )}
      {preview && preview.missing > 0 && <p className="hint" role="status">
        {preview.missing} frames have no confident match and will be skipped.
        {found === null && " The current frame is skipped."} Draw another keyframe to help the tracker.
      </p>}
      {progress && <p role="status">{progress}</p>}
      {error && <p role="alert" className="error-text">{error}</p>}
      <div className="row text-removal-actions">
        <button type="button" onClick={() => { setKeys([]); setPreview(null); setError("") }}
          disabled={!keys.length || !!progress}>Clear selection</button>
        <button type="button" onClick={() => void runTrack()} disabled={!keys.length || !!progress}>Preview mask</button>
        <button className="primary" type="button" onClick={() => void apply()} disabled={!preview || !!progress}>Apply removal</button>
      </div>
    </dialog>
  )
}
