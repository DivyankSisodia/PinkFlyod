// Grow: what to post and when, from tracked competitors, plus a hook and title coach that reads viewers.
// Lives in the editor's left column so packaging sits next to the preview instead of inside a dialog.
import { useEffect, useState } from "react"
import { api, type CoachResult, type Competitor, type GrowthInsights, type ProviderOption } from "../../api"
import { waitJob } from "../../events"
import * as ops from "../../model/ops"
import { useEditor } from "../../state/editor"

const compact = (n: number) => n >= 1e9 ? `${(n / 1e9).toFixed(1)}B` : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M`
  : n >= 1e3 ? `${Math.round(n / 1e3)}K` : String(Math.round(n))
const now = () => new Date().toISOString().replace(/\.\d+Z$/, "Z")

function inHours(iso: string): string {
  const h = (new Date(iso).getTime() - Date.now()) / 36e5
  if (h < 1) return `in ${Math.max(1, Math.round(h * 60))} min`
  return `in ${h < 10 ? h.toFixed(1) : Math.round(h)} h`
}

function Copy({ text, testid }: { text: string; testid?: string }) {
  const [done, setDone] = useState(false)
  return <button className="mini" data-testid={testid} onClick={() => void navigator.clipboard.writeText(text)
    .then(() => { setDone(true); setTimeout(() => setDone(false), 1200) })}>{done ? "Copied" : "Copy"}</button>
}

function Card({ title, extra, children, testid }: { title: string; extra?: React.ReactNode; children: React.ReactNode; testid?: string }) {
  return (
    <section className="grow-card" data-testid={testid}>
      <header><h4>{title}</h4>{extra}</header>
      {children}
    </section>
  )
}

function PostTime({ insights, duration }: { insights: GrowthInsights | null; duration: number }) {
  if (!insights?.channels) {
    return <Card title="When to post" testid="grow-when">
      <p className="hint">Add a competitor below to see when their Shorts do best.</p></Card>
  }
  const best = insights.best_slots ?? []
  const len = insights.best_length
  const [lo, hi] = len ? (len.key === "60s+" ? [60, 999] : len.key.replace("s", "").split("–").map(Number)) : [0, 999]
  const fits = !len || (duration >= lo - 2 && duration <= hi + 2)
  return (
    <Card title="When to post" testid="grow-when"
      extra={<span className="sub">{insights.channels} channel{insights.channels > 1 ? "s" : ""} · {insights.shorts} Shorts</span>}>
      {insights.next_slot && (
        <div className="grow-next" data-testid="grow-next-slot">
          <span className="big">{insights.next_slot.label.split(" · ")[0]}</span>
          <span>{insights.next_slot.label.split(" · ")[1]} · {inHours(insights.next_slot.at)}</span>
        </div>
      )}
      {best.length > 0 && (
        <ol className="slot-list">
          {best.slice(0, 4).map((s) => (
            <li key={s.hour_ist}><span>{s.label}</span>
              <span className="lift" title="Median views compared with each channel's normal Short">{s.median_lift}×</span>
              <span className="n">{s.count} Shorts</span></li>
          ))}
        </ol>
      )}
      {len && (
        <p className={`hint ${fits ? "" : "warn-text"}`} data-testid="grow-length">
          Best length: {len.key} ({len.median_lift}× median). This Short is {duration.toFixed(0)}s{fits ? "." : ", outside that range."}
        </p>
      )}
    </Card>
  )
}

function Coach({ insights }: { insights: GrowthInsights | null }) {
  const doc = useEditor((s) => s.doc)!
  const selected = useEditor((s) => s.selectedSceneId)
  const { apply, flush } = useEditor.getState()
  const [result, setResult] = useState<CoachResult | null>(null)
  const [notes, setNotes] = useState("")
  const [progress, setProgress] = useState<string | null>(null)
  const [error, setError] = useState("")
  const [model, setModel] = useState("")
  const [models, setModels] = useState<ProviderOption[]>([])
  const [applied, setApplied] = useState<string | null>(null)
  const target = doc.scenes.find((s) => s.id === selected && s.enabled) ?? doc.scenes.find((s) => s.enabled)

  useEffect(() => {
    let live = true
    void api.providers().then((p) => live && setModel(p.coach_model)).catch(() => undefined)
    void api.jobs(doc.id).then(({ jobs }) => {
      const last = jobs.find((j) => j.kind === "coach" && j.status === "done" && j.result)
      if (live && last) setResult(last.result as unknown as CoachResult)
    }).catch(() => undefined)
    return () => { live = false }
  }, [doc.id])

  async function loadModels() {
    try { setModels((await api.providerOptions("opencode")).options) } catch (e) { setError((e as Error).message) }
  }

  async function chooseModel(id: string) {
    setModel(id)
    try { await api.updateProviders({ coach_model: id }) } catch (e) { setError((e as Error).message) }
  }

  async function run() {
    setError("")
    setProgress("Saving the project")
    try {
      if (!await flush()) throw new Error(useEditor.getState().saveError ?? "Save the project first.")
      const { job_id } = await api.coach(doc.id, useEditor.getState().baseRevision, notes)
      setResult(await waitJob<CoachResult>(job_id, (_p, stage) => setProgress(stage)))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setProgress(null)
    }
  }

  function flash(what: string) { setApplied(what); setTimeout(() => setApplied(null), 1500) }

  return (
    <Card title="Hooks & titles" testid="grow-coach"
      extra={<select className="mini-select" value={model} title="Model used for hooks and titles" data-testid="coach-model"
        onFocus={() => { if (!models.length) void loadModels() }} onChange={(e) => void chooseModel(e.target.value)}>
        {model && !models.some((m) => m.id === model) && <option value={model}>{model}</option>}
        {models.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
      </select>}>
      <div className="row tight">
        <input className="grow-notes" value={notes} maxLength={2000} placeholder="Optional: who it's for, what to stress"
          onChange={(e) => setNotes(e.target.value)} data-testid="coach-notes" />
        <button className="primary" disabled={!!progress} onClick={() => void run()} data-testid="coach-run">
          {result ? "Again" : "Write"}</button>
      </div>
      {!insights?.channels && <p className="hint">Works without competitors; adding one grounds the ideas in what's working.</p>}
      {progress && <p className="hint" data-testid="coach-progress">{progress}…</p>}
      {error && <p className="error-text" data-testid="coach-error">{error}</p>}
      {result && (
        <div className="coach-result" data-testid="coach-result">
          {result.payoff && <p className="payoff"><b>Payoff:</b> {result.payoff}</p>}
          <h5>Opening hook (first 2 seconds)</h5>
          {result.hooks.map((h, i) => (
            <div className="hook" key={i} data-testid="coach-hook">
              <div className="hook-head">
                {h.score !== null && <span className="score" title="The model's own score out of 10">{h.score}</span>}
                <span className="trigger">{h.trigger}</span>
              </div>
              {h.on_screen && <div className="onscreen">{h.on_screen}</div>}
              {h.spoken && <div className="spoken">“{h.spoken}”</div>}
              <div className="why">{h.why}</div>
              <div className="row tight">
                {h.on_screen && <button className="mini" data-testid="use-hook-text"
                  onClick={() => { apply((d) => ops.setHook(d, h.on_screen)); flash(`hook-${i}`) }}>Use text on screen</button>}
                {h.spoken && target && <button className="mini" data-testid="use-hook-voice"
                  title={`Puts this line at the start of “${target.name}”'s voice line`}
                  onClick={() => {
                    apply((d) => {
                      const cur = d.scenes.find((s) => s.id === target.id)?.narration?.text.trim() ?? ""
                      ops.setNarrationText(d, target.id, cur && !cur.startsWith(h.spoken) ? `${h.spoken} ${cur}` : h.spoken)
                    })
                    flash(`voice-${i}`)
                  }}>Start voice with it</button>}
                {(applied === `hook-${i}` || applied === `voice-${i}`) && <span className="ok-text">Added</span>}
              </div>
            </div>
          ))}
          <h5>Titles</h5>
          <ul className="title-list">
            {result.titles.map((t, i) => (
              <li key={i} data-testid="coach-title">
                <div><b>{t.text}</b>{t.why && <span className="why"> · {t.why}</span>}</div>
                <div className="row tight">
                  <button className="mini" data-testid="use-title" onClick={() => {
                    apply((d) => { ops.setTitle(d, t.text); ops.setPublishMeta(d, { title: t.text, titleKind: "editorial", at: now() }) })
                    flash(`title-${i}`)
                  }}>Use</button>
                  <Copy text={t.text} />
                  {applied === `title-${i}` && <span className="ok-text">Saved for upload</span>}
                </div>
              </li>
            ))}
          </ul>
          {result.first_second && <><h5>First second</h5><p className="hint">{result.first_second}</p></>}
          {result.avoid.length > 0 && <><h5>Avoid</h5><ul className="avoid">{result.avoid.map((a, i) => <li key={i}>{a}</li>)}</ul></>}
          <p className="cap">{result.model} · {result.frames_used} frames{result.competitors.length ? ` · compared with ${result.competitors.join(", ")}` : ""}</p>
        </div>
      )}
    </Card>
  )
}

function Competitors({ list, onChange }: { list: Competitor[]; onChange: () => void }) {
  const [input, setInput] = useState("")
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState("")
  const [open, setOpen] = useState<string | null>(null)

  async function add(channel: string) {
    setError("")
    setBusy("Starting")
    try {
      const { job_id } = await api.addCompetitor(channel)
      await waitJob(job_id, (_p, stage) => setBusy(stage))
      setInput("")
      onChange()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  return (
    <Card title="Competitors" testid="grow-competitors">
      <form className="row tight" onSubmit={(e) => { e.preventDefault(); if (input.trim()) void add(input.trim()) }}>
        <input value={input} onChange={(e) => setInput(e.target.value)} placeholder="Channel link or @handle"
          disabled={!!busy} data-testid="competitor-input" />
        <button type="submit" disabled={!!busy || !input.trim()} data-testid="competitor-add">Add</button>
      </form>
      {busy && <p className="hint" data-testid="competitor-progress">{busy}… (about a second per Short)</p>}
      {error && <p className="error-text">{error}</p>}
      <ul className="comp-list">
        {list.map((c) => {
          const a = c.analysis
          const minN = Math.max(3, Math.round(a.settled_count * 0.05))
          const bestHour = [...(a.hours_ist ?? [])].filter((h) => h.count >= minN).sort((x, y) => y.median_lift - x.median_lift)[0]
          const bestLen = [...(a.lengths ?? [])].filter((h) => h.count >= minN).sort((x, y) => y.median_lift - x.median_lift)[0]
          return (
            <li key={c.channel_id} data-testid="competitor">
              <div className="comp-head">
                <a href={c.url} target="_blank" rel="noopener"><b>{c.title}</b></a>
                <span className="sub">{c.handle}</span>
                <span className="grow" />
                <button className="mini" disabled={!!busy} title="Read the latest Shorts again" onClick={() => void add(c.channel_id)}>Refresh</button>
                <button className="mini" title="Stop tracking" data-testid="competitor-remove"
                  onClick={() => { if (confirm(`Stop tracking ${c.title}?`)) void api.deleteCompetitor(c.channel_id).then(onChange) }}>✕</button>
              </div>
              <div className="comp-stats">
                <span><b>{compact(a.median_views)}</b> median</span>
                <span><b>{a.posts_per_week}</b>/week</span>
                {bestHour && <span><b>{String(bestHour.key).padStart(2, "0")}:00</b> IST best</span>}
                {bestLen && <span><b>{bestLen.key}</b></span>}
                <span><b>{a.outlier_count}</b> hits</span>
              </div>
              {c.status === "partial" && <p className="hint warn-text">{c.note}</p>}
              <button className="link" onClick={() => setOpen(open === c.channel_id ? null : c.channel_id)}>
                {open === c.channel_id ? "Hide" : "Show"} biggest hits</button>
              {open === c.channel_id && (
                <ol className="hit-list">
                  {a.outliers.slice(0, 10).map((o) => (
                    <li key={o.id}>
                      <span className="lift">{o.lift.toFixed(1)}×</span>
                      <a href={`https://www.youtube.com/shorts/${o.id}`} target="_blank" rel="noopener">{o.title}</a>
                      <span className="n">{compact(o.views)} · {Math.round(o.duration_s)}s</span>
                    </li>
                  ))}
                  <li className="cap">Title habit: {a.title_median_words} words, ends with {a.title_endings.slice(0, 2).map(([e]) => e).join(" or ")}
                    {a.tags_used === 0 ? " · uses no tags" : ""}</li>
                </ol>
              )}
            </li>
          )
        })}
      </ul>
    </Card>
  )
}

export function GrowPanel() {
  const timeline = useEditor((s) => s.timeline)
  const [list, setList] = useState<Competitor[]>([])
  const [insights, setInsights] = useState<GrowthInsights | null>(null)
  const refresh = () => void api.competitors().then((r) => { setList(r.competitors); setInsights(r.insights) })
    .catch(() => undefined)
  useEffect(refresh, [])
  return (
    <div className="grow-panel" data-testid="grow-panel">
      <PostTime insights={insights} duration={timeline?.duration_s ?? 0} />
      <Coach insights={insights} />
      <Competitors list={list} onChange={refresh} />
    </div>
  )
}
