// Thumbnail: frames from the edit (captions and titles off), the AI intro model's pick and text ideas, then a
// 1080×1920 JPG with the text drawn in the captions' style. The preview updates as you change the text or position.
import { useEffect, useRef, useState } from "react"
import { api, type ThumbIdeas } from "../api"
import { waitJob } from "../events"
import { useEditor } from "../state/editor"

type Position = "top" | "middle" | "bottom"
const imgUrl = (pid: string, name: string) => `/api/thumbnails/${pid}/${name}`

export function ThumbnailDialog({ onClose }: { onClose: () => void }) {
  const doc = useEditor((s) => s.doc)!
  const { flush } = useEditor.getState()
  const ref = useRef<HTMLDialogElement>(null)
  const [ideas, setIdeas] = useState<ThumbIdeas | null>(null)
  const [frame, setFrame] = useState<string | null>(null)
  const [text, setText] = useState("")
  const [position, setPosition] = useState<Position>("top")
  const [size, setSize] = useState(1)
  const [made, setMade] = useState<{ name: string; url: string; bytes: number } | null>(null)
  const [saved, setSaved] = useState("")
  const [progress, setProgress] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")

  useEffect(() => {
    const d = ref.current
    d?.showModal()
    return () => d?.close()
  }, [])

  function adopt(r: ThumbIdeas) {
    setIdeas(r)
    setFrame(r.frames.find((f) => f.index === r.pick)?.name ?? r.frames[0]?.name ?? null)
    setText(r.texts[0] ?? "")
    setPosition(r.position)
  }

  // Show the last ideas for this project again (frames are kept on disk).
  useEffect(() => {
    let live = true
    void api.jobs(doc.id).then(({ jobs }) => {
      const last = jobs.find((j) => j.kind === "thumbnail_ideas" && j.status === "done" && j.result)
      if (live && last) adopt(last.result as unknown as ThumbIdeas)
    }).catch(() => undefined)
    return () => { live = false }
  }, [doc.id])

  // Re-draw the thumbnail shortly after any change.
  useEffect(() => {
    if (!frame) return
    let live = true
    const t = setTimeout(() => {
      setBusy(true)
      void api.makeThumbnail(doc.id, { frame, text, position, size })
        .then((r) => { if (live) { setMade(r); setError("") } })
        .catch((e) => { if (live) setError((e as Error).message) })
        .finally(() => { if (live) setBusy(false) })
    }, 350)
    return () => { live = false; clearTimeout(t) }
  }, [doc.id, frame, text, position, size])

  async function saveToDesktop() {
    if (!made) return
    setError("")
    try {
      setSaved((await api.saveThumbnail(doc.id, made.name)).path)
    } catch (e) {
      setError((e as Error).message)
    }
  }

  async function findFrames() {
    setError("")
    setProgress("Saving the project")
    try {
      if (!await flush()) throw new Error(useEditor.getState().saveError ?? "Save the project first.")
      const { job_id } = await api.thumbnailIdeas(doc.id, useEditor.getState().baseRevision)
      adopt(await waitJob<ThumbIdeas>(job_id, (_p, stage) => setProgress(stage)))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setProgress(null)
    }
  }

  return (
    <dialog ref={ref} className="modal-box thumb-dialog" aria-labelledby="thumb-title" data-testid="thumb-dialog"
      onCancel={(e) => { e.preventDefault(); if (!progress) onClose() }}>
      <div className="modal-head"><h2 id="thumb-title">Thumbnail</h2><button onClick={onClose} disabled={!!progress}>Close</button></div>
      <div className="thumb-layout">
        <div className="thumb-controls">
          <p className="hint">Frames come from your edit without captions or titles. {ideas?.model
            ? `${ideas.model} picked the frame and wrote the text ideas.` : "With an OpenCode key, the AI intro model also picks a frame and writes text ideas."}</p>
          <button className={ideas ? "" : "primary"} disabled={!!progress} onClick={() => void findFrames()} data-testid="thumb-ideas">
            {ideas ? "Find frames again" : "Find the best frames"}</button>
          {progress && <p className="hint" data-testid="thumb-progress">{progress}…</p>}
          {ideas && <>
            <h4>Frame</h4>
            <div className="thumb-frames" role="radiogroup" aria-label="Frame" data-testid="thumb-frames">
              {ideas.frames.map((f) => (
                <button key={f.name} type="button" role="radio" aria-checked={frame === f.name}
                  className={frame === f.name ? "on" : ""} onClick={() => setFrame(f.name)} title={`${f.time_s.toFixed(1)} s`}>
                  <img src={imgUrl(doc.id, f.name)} alt={`Frame at ${f.time_s.toFixed(1)} seconds`} loading="lazy" />
                  {f.index === ideas.pick && <span className="pick">AI pick</span>}
                </button>
              ))}
            </div>
            {ideas.why && <p className="hint"><b>Why this frame:</b> {ideas.why}</p>}
            <h4>Text</h4>
            <div className="voice-chips">
              {ideas.texts.map((t) => <button key={t} type="button" className={`chip ${text === t ? "on" : ""}`}
                onClick={() => setText(t)}>{t.replace(/\*/g, "")}</button>)}
              <button type="button" className={`chip ${text === "" ? "on" : ""}`} onClick={() => setText("")}>No text</button>
            </div>
            <input className="thumb-text" value={text} maxLength={60} onChange={(e) => setText(e.target.value)}
              placeholder="2 to 4 words" data-testid="thumb-text" />
            <p className="cap">Wrap a word in *asterisks* to make it yellow. Short text reads best at small sizes.</p>
            <h4>Position and size</h4>
            <div className="row tight">
              <div className="seg-buttons">
                {(["top", "middle", "bottom"] as const).map((p) => <button key={p} type="button" className={position === p ? "on" : ""}
                  onClick={() => setPosition(p)} data-testid={`thumb-pos-${p}`}>{p[0].toUpperCase() + p.slice(1)}</button>)}
              </div>
              <input type="range" min={0.6} max={1.5} step={0.05} value={size} aria-label="Text size"
                onChange={(e) => setSize(Number(e.target.value))} />
            </div>
          </>}
          {error && <p className="error-text" role="alert">{error}</p>}
        </div>
        <div className="thumb-preview">
          {made ? <img src={made.url} alt="Thumbnail preview" className={busy ? "busy" : ""} data-testid="thumb-preview" />
            : <div className="thumb-empty">{ideas ? "Drawing…" : "Find frames to start"}</div>}
          {made && <div className="row tight">
            <button className="primary" onClick={() => void saveToDesktop()} disabled={busy} data-testid="thumb-download">
              Save to Desktop</button>
            <a href={`${made.url}?download=true`} download className="hint">Download instead</a>
            <span className="hint">1080×1920 · {(made.bytes / 1024).toFixed(0)} KB</span>
          </div>}
          {saved && <p className="hint" role="status" data-testid="thumb-saved">Saved to {saved}</p>}
          {made && <p className="cap">In the YouTube app, tap the thumbnail while posting the Short and upload this image.</p>}
        </div>
      </div>
    </dialog>
  )
}
