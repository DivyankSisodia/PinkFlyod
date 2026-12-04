import { useEffect, useRef, useState } from "react"
import { api, type Competitor } from "../api"
import { navigate } from "../App"
import { waitJob } from "../events"
import { StudioShell } from "./StudioShell"
import { WorkspaceIcon } from "./WorkspaceIcon"

const LEGACY_RESEARCH_LIMIT = 150
const RESEARCH_DEPTHS = [60, 150, 300]

export function ChannelResearchPage({ channelId }: { channelId?: string }) {
  const [channels, setChannels] = useState<Competitor[] | null>(null)
  const [input, setInput] = useState("")
  const [limit, setLimit] = useState(150)
  const [dashboardMaxShorts, setDashboardMaxShorts] = useState<number>()
  const [progress, setProgress] = useState("")
  const [error, setError] = useState("")
  const active = useRef(false)

  useEffect(() => {
    active.current = true
    let current = true
    void api.competitors().then(({ competitors, dashboard_max_shorts }) => {
      if (current) {
        setChannels(competitors)
        setDashboardMaxShorts(dashboard_max_shorts)
      }
    }).catch((reason: Error) => {
      if (current) {
        setError(`Couldn’t load saved dashboards. ${reason.message}`)
        setChannels([])
      }
    })
    return () => { current = false; active.current = false }
  }, [])

  const selected = channelId ? channels?.find((channel) => channel.channel_id === channelId) : channels?.[0]
  const maxDepth = dashboardMaxShorts ?? LEGACY_RESEARCH_LIMIT
  const selectedDepth = Math.min(limit, maxDepth)
  const depthOptions = [...RESEARCH_DEPTHS.filter((depth) => depth < maxDepth), maxDepth]
  const dashboardUrl = selected && dashboardMaxShorts
    ? `/api/competitors/${encodeURIComponent(selected.channel_id)}/dashboard` : null

  async function research(channel: string, clearInput: boolean) {
    setError("")
    setProgress("Queuing channel research…")
    try {
      const { job_id } = await api.addCompetitor(channel, selectedDepth)
      const result = await waitJob<Competitor>(job_id, (percent, stage) => {
        if (active.current) setProgress(`${stage} · ${Math.round(percent)}%`)
      })
      if (!active.current) return
      setChannels((saved) => [result, ...(saved ?? []).filter((item) => item.channel_id !== result.channel_id)])
      if (clearInput) setInput("")
      navigate(`#/research/${result.channel_id}`)
    } catch (reason) {
      if (active.current) setError((reason as Error).message)
    } finally {
      if (active.current) setProgress("")
    }
  }

  return (
    <StudioShell page="research">
      <header className="studio-intro">
        <h1>Channel research</h1>
        <p>Analyze a YouTube channel’s public Shorts and revisit its saved dashboard.</p>
      </header>
      <form className="studio-card studio-research-form" onSubmit={(event) => {
        event.preventDefault()
        if (input.trim()) void research(input.trim(), true)
      }}>
        <div className="studio-research-fields">
          <label className="studio-research-field">
            YouTube channel
            <span className="studio-url">
              <WorkspaceIcon name="link" size={17} />
              <input value={input} placeholder="https://www.youtube.com/@channel" disabled={!!progress}
                autoComplete="off" spellCheck={false} onChange={(event) => setInput(event.target.value)} />
            </span>
          </label>
          <label className="studio-research-field">
            Research depth
            <select value={selectedDepth} onChange={(event) => setLimit(Number(event.target.value))} disabled={!!progress}>
              {depthOptions.map((depth) => <option key={depth} value={depth}>Up to {depth} Shorts</option>)}
            </select>
          </label>
          <button type="submit" className="studio-save" disabled={!!progress || channels === null || !input.trim()}>
            Research channel <WorkspaceIcon name="arrow" size={17} />
          </button>
        </div>
        {progress && <p className="studio-research-status" role="status">{progress}</p>}
        {error && <p className="studio-research-status studio-field-error" role="alert">{error}</p>}
      </form>
      {channels === null && <p className="studio-research-status" role="status">Loading saved dashboards…</p>}
      {channels && !dashboardMaxShorts && !error && <p className="studio-research-status" role="status">
        Restart Shorts Studio to enable interactive dashboards and deeper research. This server can still collect Shorts data.
      </p>}
      {channels && channels.length > 0 && (
        <section className="studio-card studio-research-dashboard" aria-label="Saved channel dashboards">
          <div className="studio-research-toolbar">
            <label className="studio-research-field">
              Saved dashboard
              <select value={selected?.channel_id ?? ""} onChange={(event) => navigate(`#/research/${event.target.value}`)}
                disabled={!!progress}>
                {!selected && <option value="" disabled>Select a saved channel</option>}
                {channels.map((channel) => <option key={channel.channel_id} value={channel.channel_id}>
                  {channel.title}{channel.handle ? ` · ${channel.handle}` : ""}
                </option>)}
              </select>
            </label>
            {selected && <div className="studio-research-actions">
              {dashboardUrl && <a href={dashboardUrl} target="_blank" rel="noopener noreferrer">Open in new tab</a>}
              <button type="button" disabled={!!progress} onClick={() => void research(selected.channel_id, false)}>Refresh data</button>
            </div>}
          </div>
          {selected && dashboardUrl ? <iframe title={`${selected.title} Shorts dashboard`} src={dashboardUrl}
            key={`${selected.channel_id}:${selected.fetched_at}`}
            sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox" /> : selected ? (
            <p className="studio-research-status">{selected.analysis.count} Shorts analyzed for {selected.title}.</p>
          ) : (
            <p className="studio-research-status">That channel’s dashboard isn’t saved in this workspace.</p>
          )}
        </section>
      )}
      {channels?.length === 0 && !error && <p className="studio-research-status">Research a channel to create your first dashboard.</p>}
    </StudioShell>
  )
}
