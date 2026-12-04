// Grow: when to post and what's working, from tracked competitors. Lives in the editor's left column next to the
// preview. Hooks and voiceover lines are written in AI intro, which also learns from these competitors.
import { useEffect, useState } from "react"
import { api, type Competitor, type GrowthInsights } from "../../api"
import { waitJob } from "../../events"
import { useEditor } from "../../state/editor"

const compact = (n: number) => n >= 1e9 ? `${(n / 1e9).toFixed(1)}B` : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M`
  : n >= 1e3 ? `${Math.round(n / 1e3)}K` : String(Math.round(n))

function inHours(iso: string): string {
  const h = (new Date(iso).getTime() - Date.now()) / 36e5
  if (h < 1) return `in ${Math.max(1, Math.round(h * 60))} min`
  return `in ${h < 10 ? h.toFixed(1) : Math.round(h)} h`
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

function Competitors({ list, onChange }: { list: Competitor[]; onChange: () => void }) {
  const [input, setInput] = useState("")
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState("")
  const [open, setOpen] = useState<string | null>(null)
  async function add(channel: string, clearInput = false) {
    setError("")
    setBusy("Starting")
    try {
      const { job_id } = await api.addCompetitor(channel)
      await waitJob(job_id, (_p, stage) => setBusy(stage))
      if (clearInput) setInput("")
      onChange()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  return (
    <Card title="Competitors" testid="grow-competitors">
      <form className="row tight" onSubmit={(e) => { e.preventDefault(); if (input.trim()) void add(input.trim(), true) }}>
        <input aria-label="YouTube channel" value={input} onChange={(e) => setInput(e.target.value)}
          placeholder="Channel URL or @handle" disabled={!!busy} data-testid="competitor-input" />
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
                <button className="mini" title="Stop tracking" disabled={!!busy} data-testid="competitor-remove"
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
              <div className="research-actions">
                <a className="link" href={`#/research/${c.channel_id}`} target="_blank" rel="noopener noreferrer">Open dashboard</a>
                <button className="link" onClick={() => setOpen(open === c.channel_id ? null : c.channel_id)}>
                  {open === c.channel_id ? "Hide" : "Show"} biggest hits</button>
              </div>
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
      <Competitors list={list} onChange={refresh} />
    </div>
  )
}
