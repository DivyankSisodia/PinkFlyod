// Compare voices: speak this scene's line with several voices, listen to each alone or over the video, then keep
// one. Samples use the same generator and cache as the scene's own take, so keeping a voice is instant.
import { useEffect, useMemo, useRef, useState } from "react"
import { api, takeUrl, type AuditionCandidate, type AuditionResult, type VoiceProvider } from "../../api"
import { waitJob } from "../../events"
import * as ops from "../../model/ops"
import type { Scene, Take, VoiceOption } from "../../model/types"
import { useEditor } from "../../state/editor"
import { effectiveVoice, loadVoices, sortVoices } from "../../state/narration"

const MAX = 6
const PROVIDERS: { id: VoiceProvider; label: string }[] = [
  { id: "qwen", label: "Local (free)" }, { id: "edge", label: "Edge (free, online)" },
  { id: "elevenlabs", label: "ElevenLabs" }, { id: "system", label: "This computer" },
]
const keyOf = (c: AuditionCandidate) => `${c.provider}:${c.voice_id}:${c.model_id ?? ""}:${c.rate_pct}`

/** Ask the preview player to play from a time (handled in Player.tsx). */
export function playFrom(t: number) {
  window.dispatchEvent(new CustomEvent("studio:play-from", { detail: { t } }))
}

export function VoiceAudition({ scene }: { scene: Scene }) {
  const doc = useEditor((s) => s.doc)!
  const timeline = useEditor((s) => s.timeline)
  const { apply } = useEditor.getState()
  const current = effectiveVoice(doc, scene.id)
  const [provider, setProvider] = useState<VoiceProvider>(
    current.provider === "edge" || current.provider === "system" || current.provider === "elevenlabs" ? current.provider : "qwen")
  const [voices, setVoices] = useState<VoiceOption[]>([])
  const [filter, setFilter] = useState("")
  const [picked, setPicked] = useState<(AuditionCandidate & { name: string })[]>([])
  const [result, setResult] = useState<AuditionResult | null>(null)
  const [progress, setProgress] = useState<string | null>(null)
  const [error, setError] = useState("")
  const [playing, setPlaying] = useState<string | null>(null)
  const audio = useRef<HTMLAudioElement | null>(null)
  const text = scene.narration?.text.trim() ?? ""
  const resolved = timeline?.scenes.find((s) => s.id === scene.id)
  const windowS = resolved ? Math.max(0, resolved.duration_s - (scene.narration?.offset_s ?? 0)) : null

  useEffect(() => {
    let live = true
    setVoices([])
    setError("")
    void loadVoices(provider).then((v) => { if (live) setVoices(sortVoices(v.voices, doc.audience.language)) })
      .catch((e) => { if (live) setError((e as Error).message) })
    return () => { live = false }
  }, [provider, doc.audience.language])
  useEffect(() => () => audio.current?.pause(), [])

  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase()
    const list = q ? voices.filter((v) => `${v.name} ${v.locale} ${v.gender}`.toLowerCase().includes(q)) : voices
    return list.slice(0, 40)
  }, [voices, filter])

  function toggle(v: VoiceOption) {
    const c = { provider, voice_id: v.id, rate_pct: current.rate_pct,
      model_id: provider === "elevenlabs" ? (current.provider === "elevenlabs" ? current.model_id : null) : null }
    const k = keyOf(c)
    setPicked((p) => p.some((x) => keyOf(x) === k) ? p.filter((x) => keyOf(x) !== k)
      : p.length >= MAX ? p : [...p, { ...c, name: v.name }])
  }

  async function run() {
    setError("")
    setResult(null)
    setProgress("Queued")
    try {
      const { job_id } = await api.voiceAudition(doc.id, text, picked.map(({ name: _n, ...c }) => c))
      setResult(await waitJob<AuditionResult>(job_id, (_p, stage) => setProgress(stage)))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setProgress(null)
    }
  }

  function listen(take: Take, k: string) {
    audio.current?.pause()
    if (playing === k) { setPlaying(null); return }
    const a = new Audio(takeUrl(take.audio_path))
    a.onended = () => setPlaying(null)
    audio.current = a
    setPlaying(k)
    void a.play()
  }

  function keep(c: AuditionCandidate, take: Take, andPlay: boolean) {
    audio.current?.pause()
    setPlaying(null)
    apply((d) => {
      ops.setSceneVoice(d, scene.id, { provider: c.provider, voice_id: c.voice_id, rate_pct: c.rate_pct,
        ...(c.provider === "elevenlabs" ? { model_id: c.model_id ?? undefined } : {}) })
      ops.attachTake(d, scene.id, take)
    })
    if (andPlay && resolved) playFrom(resolved.start_s)
  }

  const nameOf = (c: AuditionCandidate) => picked.find((p) => keyOf(p) === keyOf(c))?.name ?? c.voice_id ?? c.provider
  const inUse = (c: AuditionCandidate) => current.provider === c.provider && current.voice_id === c.voice_id

  if (!text) return <p className="hint">Write the voice line first, then compare voices on it.</p>
  return (
    <div className="audition" data-testid="voice-audition">
      <div className="seg-buttons wrap">
        {PROVIDERS.map((p) => <button key={p.id} className={provider === p.id ? "on" : ""}
          data-testid={`audition-provider-${p.id}`} onClick={() => setProvider(p.id)}>{p.label}</button>)}
      </div>
      {voices.length > 12 && <input className="audition-filter" placeholder="Filter voices (name, accent, gender)"
        value={filter} onChange={(e) => setFilter(e.target.value)} />}
      <div className="voice-chips" data-testid="audition-voices">
        {shown.map((v) => {
          const on = picked.some((p) => p.provider === provider && p.voice_id === v.id)
          return <button key={v.id} className={`chip ${on ? "on" : ""}`} disabled={!on && picked.length >= MAX}
            title={[v.locale, v.gender].filter(Boolean).join(", ")} onClick={() => toggle(v)}>{v.name}</button>
        })}
        {!shown.length && !error && <span className="hint">Loading voices…</span>}
      </div>
      <div className="row tight">
        <button className="primary" disabled={!picked.length || !!progress} onClick={() => void run()} data-testid="audition-run">
          Make {picked.length || ""} sample{picked.length === 1 ? "" : "s"}</button>
        {picked.length > 0 && <button className="link" onClick={() => setPicked([])}>Clear</button>}
        <span className="hint">{picked.length}/{MAX} picked</span>
      </div>
      {progress && <p className="hint" data-testid="audition-progress">{progress}…</p>}
      {error && <p className="error-text">{error}</p>}
      {result && (
        <ul className="audition-results" data-testid="audition-results">
          {result.results.map((r) => {
            const k = keyOf(r.candidate)
            const over = r.take && windowS !== null && r.take.duration_s > windowS + 0.05
            return (
              <li key={k} className={inUse(r.candidate) ? "in-use" : ""} data-testid="audition-row">
                <div className="who"><b>{nameOf(r.candidate)}</b><span className="sub">{r.candidate.provider}</span></div>
                {r.take ? (
                  <>
                    <span className={`len ${over ? "warn-text" : ""}`} title={windowS !== null ? `This scene has ${windowS.toFixed(1)} s for the voice` : ""}>
                      {r.take.duration_s.toFixed(1)}s{over ? " · too long" : ""}</span>
                    <div className="row tight">
                      <button className="mini" onClick={() => listen(r.take!, k)} data-testid="audition-listen">
                        {playing === k ? "■ Stop" : "▶ Voice"}</button>
                      <button className="mini" onClick={() => keep(r.candidate, r.take!, true)} data-testid="audition-try"
                        title="Use this voice on the scene and play it over the video">▶ On video</button>
                      <button className="mini" disabled={inUse(r.candidate) && scene.narration?.take?.id === r.take.id}
                        onClick={() => keep(r.candidate, r.take!, false)} data-testid="audition-keep">
                        {inUse(r.candidate) && scene.narration?.take?.id === r.take.id ? "In use" : "Keep"}</button>
                    </div>
                  </>
                ) : <span className="error-text">{r.error}</span>}
              </li>
            )
          })}
        </ul>
      )}
      <p className="cap">"On video" switches the scene to that voice (Undo goes back). Samples use the scene's pace.</p>
    </div>
  )
}
