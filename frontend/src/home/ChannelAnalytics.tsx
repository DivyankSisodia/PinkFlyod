import { useEffect, useState } from "react"
import { api, type ChannelAnalyticsData, type ChannelVideoData } from "../api"
import { clock } from "../ui/format"
import { StudioShell } from "./StudioShell"
import { WorkspaceIcon } from "./WorkspaceIcon"

const PERIODS = [7, 28, 90] as const
const int = new Intl.NumberFormat()
const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 })
const regionNames = typeof Intl.DisplayNames === "function"
  ? new Intl.DisplayNames(["en"], { type: "region" }) : null

function fmt(value: number): string {
  return int.format(Math.round(value))
}

function fmtHours(minutes: number): string {
  return `${compact.format(minutes / 60)} hrs`
}

function fmtPct(value: number): string {
  return `${value.toFixed(1)}%`
}

function signed(value: number): string {
  return value > 0 ? `+${fmt(value)}` : fmt(value)
}

function countryName(code: string): string {
  if (code === "ZZ") return "Unknown"
  try {
    return regionNames?.of(code) ?? code
  } catch {
    return code
  }
}

function titleCase(value: string): string {
  return value.split("_").map((word) => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase()).join(" ")
}

const TRAFFIC_LABELS: Record<string, string> = {
  SHORTS: "Shorts feed", SHORTS_CONTENT_LINKS: "Shorts related links", YT_SEARCH: "YouTube search",
  YT_CHANNEL: "Channel page", SUBSCRIBER: "Subscriptions feed", RELATED_VIDEO: "Suggested videos",
  EXT_URL: "External", PLAYLIST: "Playlist", NOTIFICATION: "Notifications", END_SCREEN: "End screens",
  HASHTAGS: "Hashtags", SOUND_PAGE: "Sound page", NO_LINK_OTHER: "Direct / app (unidentified)",
  NO_LINK_EMBEDDED: "Embedded player", ANNOTATION: "Annotations", ADVERTISING: "Advertising",
  PROMOTED: "Promotions", VIDEO_REMIXES: "Remixes", WATCH_WITH: "Watch with", LIVE_REDIRECT: "Live redirects",
  PRODUCT_PAGE: "Product page", YT_OTHER_PAGE: "Other YouTube pages", CAMPAIGN_CARD: "Campaign cards",
}
const PLAYBACK_LABELS: Record<string, string> = {
  SHORTS_FEED: "Shorts feed", WATCH: "Watch page / app", BROWSE: "Browse / home", SEARCH: "Search",
  CHANNEL: "Channel page", EMBEDDED: "Embedded player", EXTERNAL_APP: "External app",
  MOBILE: "Mobile web", IMMERSIVE_LIVE_FEED: "Live feed", YT_OTHER: "Other",
}
const DEVICE_LABELS: Record<string, string> = {
  MOBILE: "Mobile phone", DESKTOP: "Computer", TABLET: "Tablet", TV: "TV",
  GAME_CONSOLE: "Game console", AUTOMOTIVE: "Car", WEARABLE: "Wearable", UNKNOWN_PLATFORM: "Unknown",
}
const CONTENT_LABELS: Record<string, string> = {
  SHORTS: "Shorts", VIDEO_ON_DEMAND: "Videos", LIVE_STREAM: "Live streams", STORY: "Stories", UNSPECIFIED: "Unspecified",
}
const SUBSCRIBED_LABELS: Record<string, string> = { SUBSCRIBED: "Subscribed", UNSUBSCRIBED: "Not subscribed" }

function labelFor(labels: Record<string, string>, value: string): string {
  return labels[value] ?? titleCase(value)
}

type BarRow = { label: string; value: number; display: string; detail?: string }

function Bars({ rows, emptyText = "No data in this period." }: { rows: BarRow[]; emptyText?: string }) {
  if (!rows.length) return <p className="studio-research-status">{emptyText}</p>
  const max = Math.max(1, ...rows.map((row) => row.value))
  const total = rows.reduce((sum, row) => sum + row.value, 0)
  return (
    <div className="analytics-bars">
      {rows.map((row, index) => (
        <div className="analytics-bar-row" key={`${row.label}-${index}`}>
          <span className="analytics-bar-label" title={row.label}>{row.label}</span>
          <span className="analytics-bar-track">
            <span className="analytics-bar-fill" style={{ width: `${Math.max(1.5, (row.value / max) * 100)}%` }} />
          </span>
          <span className="analytics-bar-value">{row.display}{row.detail ? ` · ${row.detail}` : ""}</span>
          <span className="analytics-bar-share">{total > 0 ? fmtPct((row.value / total) * 100) : ""}</span>
        </div>
      ))}
    </div>
  )
}

type ChartPoint = { label: string; value: number }

function LineChart({ points, formatValue, height = 180 }: {
  points: ChartPoint[]; formatValue: (value: number) => string; height?: number
}) {
  if (!points.length) return <p className="studio-research-status">No daily data in this period.</p>
  const W = 720, H = height, L = 10, R = 10, T = 12, B = 24
  const rawMin = Math.min(0, ...points.map((point) => point.value))
  const rawSpan = (Math.max(...points.map((point) => point.value)) - rawMin) || 1
  const yMax = rawMaxOf(points) + rawSpan * 0.08
  const yMin = rawMin - rawSpan * 0.08
  const X = (index: number) => (points.length === 1 ? W / 2 : L + (index * (W - L - R)) / (points.length - 1))
  const Y = (value: number) => T + (H - T - B) * (1 - (value - yMin) / ((yMax - yMin) || 1))
  const line = points.map((point, index) => `${index === 0 ? "M" : "L"}${X(index).toFixed(1)},${Y(point.value).toFixed(1)}`).join(" ")
  const ticks = [0.25, 0.5, 0.75, 1].map((fraction) => yMin + fraction * (yMax - yMin))
  return (
    <svg className="analytics-svg" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Daily values chart">
      {ticks.map((tick) => (
        <line key={tick} x1={L} x2={W - R} y1={Y(tick)} y2={Y(tick)} stroke="#30332e" strokeDasharray="3 5" />
      ))}
      <path d={`${line} L${X(points.length - 1).toFixed(1)},${Y(yMin).toFixed(1)} L${X(0).toFixed(1)},${Y(yMin).toFixed(1)} Z`}
        fill="#d0fa62" opacity="0.12" />
      <path d={line} fill="none" stroke="#d0fa62" strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round" />
      {points.map((point, index) => (
        <g key={`${point.label}-${index}`}>
          {points.length <= 31 && <circle cx={X(index)} cy={Y(point.value)} r="2.5" fill="#d0fa62" />}
          <circle cx={X(index)} cy={Y(point.value)} r="7" fill="transparent">
            <title>{point.label}: {formatValue(point.value)}</title>
          </circle>
        </g>
      ))}
      <text x={L} y={H - 6} fill="#a4a8a0" fontSize="11">{points[0].label}</text>
      <text x={W - R} y={H - 6} fill="#a4a8a0" fontSize="11" textAnchor="end">{points[points.length - 1].label}</text>
    </svg>
  )
}

function rawMaxOf(points: ChartPoint[]): number {
  return Math.max(...points.map((point) => point.value))
}

function RetentionChart({ points }: { points: ChannelVideoData["retention"] }) {
  const W = 720, H = 240, L = 42, R = 12, T = 14, B = 26
  const yMax = Math.max(1, ...points.map((point) => point.audience_watch_ratio)) * 1.05
  const X = (ratio: number) => L + ratio * (W - L - R)
  const Y = (value: number) => T + (H - T - B) * (1 - value / yMax)
  const series = (valueOf: (point: ChannelVideoData["retention"][number]) => number) =>
    points.map((point, index) => `${index === 0 ? "M" : "L"}${X(point.elapsed_ratio).toFixed(1)},${Y(valueOf(point)).toFixed(1)}`).join(" ")
  const audienceLine = series((point) => point.audience_watch_ratio)
  return (
    <svg className="analytics-svg" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Audience retention curve">
      {[0, 0.25, 0.5, 0.75, 1].map((fraction) => (
        <g key={fraction}>
          <line x1={L} x2={W - R} y1={Y(fraction * yMax)} y2={Y(fraction * yMax)} stroke="#30332e" strokeDasharray="3 5" />
          <text x={L - 7} y={Y(fraction * yMax) + 4} fill="#a4a8a0" fontSize="11" textAnchor="end">
            {Math.round(fraction * yMax * 100)}%
          </text>
        </g>
      ))}
      <path d={`${audienceLine} L${X(1).toFixed(1)},${Y(0).toFixed(1)} L${X(points[0].elapsed_ratio).toFixed(1)},${Y(0).toFixed(1)} Z`}
        fill="#d0fa62" opacity="0.12" />
      <path d={series((point) => point.relative_retention)} fill="none" stroke="#a4a8a0" strokeWidth="2" strokeDasharray="5 4" />
      <path d={audienceLine} fill="none" stroke="#d0fa62" strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round" />
      {points.map((point) => (
        <circle key={point.elapsed_ratio} cx={X(point.elapsed_ratio)} cy={Y(point.audience_watch_ratio)} r="6" fill="transparent">
          <title>
            {Math.round(point.elapsed_ratio * 100)}% through: {fmtPct(point.audience_watch_ratio * 100)} still watching
            {" "}· relative retention {point.relative_retention.toFixed(2)}
          </title>
        </circle>
      ))}
      {[0, 0.25, 0.5, 0.75, 1].map((fraction) => (
        <text key={fraction} x={X(fraction)} y={H - 6} fill="#a4a8a0" fontSize="11"
          textAnchor={fraction === 0 ? "start" : fraction === 1 ? "end" : "middle"}>
          {Math.round(fraction * 100)}%
        </text>
      ))}
    </svg>
  )
}

function Kpi({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="studio-card analytics-kpi">
      <span>{label}</span>
      <strong>{value}</strong>
      {detail && <small>{detail}</small>}
    </div>
  )
}

function BreakdownCard({ title, subtitle, rows, emptyText }: {
  title: string; subtitle?: string; rows: BarRow[]; emptyText?: string
}) {
  return (
    <section className="studio-card analytics-card" aria-label={title}>
      <h3>{title}</h3>
      {subtitle && <p className="analytics-card-sub">{subtitle}</p>}
      <Bars rows={rows} emptyText={emptyText} />
    </section>
  )
}

type MetricKey = "views" | "minutes" | "avgDuration" | "subsNet"
const METRICS: { key: MetricKey; label: string }[] = [
  { key: "views", label: "Views" },
  { key: "minutes", label: "Watch time" },
  { key: "avgDuration", label: "Avg. duration" },
  { key: "subsNet", label: "Subscribers" },
]

export function ChannelAnalyticsPage() {
  const [days, setDays] = useState<number>(28)
  const [data, setData] = useState<ChannelAnalyticsData | null>(null)
  const [error, setError] = useState("")
  const [metric, setMetric] = useState<MetricKey>("views")
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [videoData, setVideoData] = useState<ChannelVideoData | null>(null)
  const [videoError, setVideoError] = useState("")

  useEffect(() => {
    let current = true
    setData(null)
    setError("")
    api.channelAnalytics(days)
      .then((result) => { if (current) setData(result) })
      .catch((reason: Error) => { if (current) setError(reason.message) })
    return () => { current = false }
  }, [days])

  useEffect(() => {
    if (data && (selectedId === null || !data.top_videos.some((video) => video.id === selectedId))) {
      setSelectedId(data.top_videos[0]?.id ?? null)
    }
  }, [data, selectedId])

  useEffect(() => {
    if (!selectedId) {
      setVideoData(null)
      setVideoError("")
      return
    }
    let current = true
    setVideoData(null)
    setVideoError("")
    api.channelVideo(selectedId, days)
      .then((result) => { if (current) setVideoData(result) })
      .catch((reason: Error) => { if (current) setVideoError(reason.message) })
    return () => { current = false }
  }, [selectedId, days])

  const needsReconnect = error.includes("youtube_auth") || videoError.includes("youtube_auth")
  const chartPoints: ChartPoint[] = (data?.daily ?? []).map((entry) => ({
    label: entry.date,
    value: metric === "views" ? entry.views
      : metric === "minutes" ? entry.minutes_watched / 60
      : metric === "avgDuration" ? entry.average_view_duration_s
      : entry.subscribers_gained - entry.subscribers_lost,
  }))
  const chartFormat = (value: number) => metric === "avgDuration" ? clock(value, false)
    : metric === "minutes" ? `${fmt(value)} hrs`
    : metric === "subsNet" ? signed(value) : fmt(value)
  const midpoint = videoData?.retention.find((point) => point.elapsed_ratio >= 0.5)

  function selectVideo(id: string) {
    setSelectedId(id)
    requestAnimationFrame(() =>
      document.getElementById("analytics-retention")?.scrollIntoView({ behavior: "smooth", block: "start" }))
  }

  const trafficRows: BarRow[] = (data?.traffic_sources ?? []).map((entry) => ({
    label: labelFor(TRAFFIC_LABELS, entry.source), value: entry.views,
    display: fmt(entry.views), detail: fmtHours(entry.minutes_watched),
  }))
  const playbackRows: BarRow[] = (data?.playback_locations ?? []).map((entry) => ({
    label: labelFor(PLAYBACK_LABELS, entry.location), value: entry.views,
    display: fmt(entry.views), detail: fmtHours(entry.minutes_watched),
  }))
  const deviceRows: BarRow[] = (data?.devices ?? []).map((entry) => ({
    label: labelFor(DEVICE_LABELS, entry.device), value: entry.views,
    display: fmt(entry.views), detail: fmtHours(entry.minutes_watched),
  }))
  const subscribedRows: BarRow[] = (data?.subscribed_status ?? []).map((entry) => ({
    label: labelFor(SUBSCRIBED_LABELS, entry.status), value: entry.views,
    display: fmt(entry.views), detail: fmtHours(entry.minutes_watched),
  }))
  const contentRows: BarRow[] = (data?.content_types ?? []).map((entry) => ({
    label: labelFor(CONTENT_LABELS, entry.type), value: entry.views,
    display: fmt(entry.views), detail: fmtHours(entry.minutes_watched),
  }))
  const geographyRows: BarRow[] = (data?.geographies ?? []).map((entry) => ({
    label: countryName(entry.country), value: entry.views,
    display: fmt(entry.views), detail: fmtHours(entry.minutes_watched),
  }))
  const genderGroups = ["female", "male", "user_specified"]
    .map((gender) => ({
      gender,
      rows: (data?.demographics ?? []).filter((entry) => entry.gender === gender)
        .map((entry) => ({
          label: entry.age_group, value: entry.viewer_percentage,
          display: fmtPct(entry.viewer_percentage),
        })),
    }))
    .filter((group) => group.rows.length > 0)

  return (
    <StudioShell page="analytics">
      <header className="studio-intro">
        <h1>Channel analytics</h1>
        <p>Your own channel’s performance from YouTube Analytics. Channel research covers other channels’ public Shorts.</p>
      </header>

      <div className="analytics-toolbar">
        <div className="analytics-period" role="group" aria-label="Period">
          {PERIODS.map((period) => (
            <button key={period} type="button" aria-pressed={days === period} onClick={() => setDays(period)}>
              {period} days
            </button>
          ))}
        </div>
        {data && <p className="analytics-range">{data.period.start_date} → {data.period.end_date}</p>}
      </div>

      {!data && !error && <p className="studio-research-status" role="status">Loading your channel analytics…</p>}

      {error && (
        <section className="studio-card analytics-error" aria-label="Channel analytics isn’t available">
          <h2>Couldn’t load analytics</h2>
          <p>{error}</p>
          {needsReconnect && (
            <>
              <p>Run this in the PinkFlyod folder, finish the browser sign-in, then reload this page:</p>
              <code>.venv/bin/python -m shorts_studio.youtube_auth</code>
            </>
          )}
        </section>
      )}

      {data && (
        <>
          <section className="studio-card analytics-channel" aria-label="Your channel">
            {data.channel.avatar_url
              ? <img src={data.channel.avatar_url} alt="" />
              : <span className="analytics-avatar"><WorkspaceIcon name="analytics" size={26} /></span>}
            <div>
              <h2>{data.channel.title}</h2>
              <p>
                {[data.channel.handle,
                  data.channel.subscribers !== null ? `${fmt(data.channel.subscribers)} subscribers` : null,
                  `${fmt(data.channel.total_views)} lifetime views`].filter(Boolean).join(" · ")}
              </p>
            </div>
          </section>

          <section className="analytics-kpis" aria-label="Period totals">
            <Kpi label="Views" value={fmt(data.totals.views)} />
            <Kpi label="Watch time" value={fmtHours(data.totals.minutes_watched)} />
            <Kpi label="Avg. view duration" value={clock(data.totals.average_view_duration_s, false)} />
            <Kpi label="Avg. % viewed" value={fmtPct(data.totals.average_view_percentage)} detail="incl. replays" />
            <Kpi label="New subscribers" value={signed(data.totals.subscribers_net)}
              detail={`${fmt(data.totals.subscribers_gained)} gained · ${fmt(data.totals.subscribers_lost)} lost`} />
            <Kpi label="Likes" value={fmt(data.totals.likes)}
              detail={`${fmt(data.totals.comments)} comments · ${fmt(data.totals.shares)} shares`} />
          </section>

          <section className="studio-card analytics-chart-card" aria-label="Performance graph">
            <div className="analytics-chart-head">
              <div className="studio-card-head">
                <h2>Performance</h2>
                <p>Daily values for the selected period. Hover a point for its exact value.</p>
              </div>
              <div className="analytics-period analytics-metric-toggle" role="group" aria-label="Graph metric">
                {METRICS.map((option) => (
                  <button key={option.key} type="button" aria-pressed={metric === option.key}
                    onClick={() => setMetric(option.key)}>
                    {option.label}
                  </button>
                ))}
              </div>
            </div>
            <div className="analytics-chart-pad">
              <LineChart points={chartPoints} formatValue={chartFormat} />
            </div>
          </section>

          <div className="analytics-grid2">
            <BreakdownCard title="Traffic sources" subtitle="How viewers found your content (views · watch time)"
              rows={trafficRows} />
            <BreakdownCard title="Where they watched" subtitle="Playback location (views · watch time)"
              rows={playbackRows} />
          </div>

          <section className="studio-card analytics-top" aria-label="Top content">
            <div className="studio-card-head analytics-card-head">
              <h2>Top content</h2>
              <p>By views in this period. Select a video to see its retention curve below.</p>
            </div>
            {data.top_videos.length > 0 ? (
              <ol>
                {data.top_videos.map((video) => (
                  <li key={video.id}>
                    <button type="button"
                      className={`analytics-video-row${video.id === selectedId ? " analytics-video-selected" : ""}`}
                      aria-pressed={video.id === selectedId} onClick={() => selectVideo(video.id)}>
                      {video.thumbnail_url
                        ? <img src={video.thumbnail_url} alt="" loading="lazy" />
                        : <span className="analytics-thumb-placeholder" />}
                      <span className="analytics-video-main">
                        <span className="analytics-video-title">{video.title}</span>
                        <span className="analytics-video-stats">
                          {fmt(video.views)} views · {fmtHours(video.minutes_watched)} watched ·{" "}
                          {clock(video.average_view_duration_s, false)} avg. · {fmtPct(video.average_view_percentage)} viewed
                        </span>
                        <span className="analytics-video-stats">
                          {fmt(video.likes)} likes · {fmt(video.comments)} comments · {signed(video.subscribers_gained)} subscribers
                        </span>
                      </span>
                    </button>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="studio-research-status">No video views recorded in this period.</p>
            )}
          </section>

          <section className="studio-card analytics-retention" id="analytics-retention" aria-label="Audience retention">
            <div className="studio-card-head">
              <h2>Audience retention</h2>
              <p>Percentage of viewers still watching as the video progresses, compared with typical videos of the same length.</p>
            </div>
            {!selectedId && <p className="studio-research-status">Select a video above to see its retention curve.</p>}
            {selectedId && !videoData && !videoError && (
              <p className="studio-research-status" role="status">Loading retention for the selected video…</p>
            )}
            {videoError && (
              <p className="studio-research-status studio-field-error" role="alert">
                {videoError}
                {videoError.includes("youtube_auth") && (
                  <> Run <code>.venv/bin/python -m shorts_studio.youtube_auth</code> in the PinkFlyod folder, then reload.</>
                )}
              </p>
            )}
            {videoData && (
              <>
                <div className="analytics-retention-video">
                  {videoData.video.thumbnail_url && <img src={videoData.video.thumbnail_url} alt="" />}
                  <div>
                    <a href={`https://www.youtube.com/watch?v=${encodeURIComponent(videoData.video.id)}`}
                      target="_blank" rel="noopener noreferrer">{videoData.video.title}</a>
                    <p>
                      {[videoData.video.published_at?.slice(0, 10),
                        `${clock(videoData.video.duration_s, false)} long`,
                        `${fmt(videoData.video.view_count)} lifetime views`].filter(Boolean).join(" · ")}
                    </p>
                  </div>
                </div>
                <div className="analytics-chips">
                  <span><em>Views</em> {fmt(videoData.totals.views)}</span>
                  <span><em>Watch time</em> {fmtHours(videoData.totals.minutes_watched)}</span>
                  <span><em>Avg. % viewed</em> {fmtPct(videoData.totals.average_view_percentage)}</span>
                  <span><em>Avg. duration</em> {clock(videoData.totals.average_view_duration_s, false)}</span>
                  {midpoint && <span><em>Still watching at 50%</em> {fmtPct(midpoint.audience_watch_ratio * 100)}</span>}
                  <span><em>Subscribers</em> {signed(videoData.totals.subscribers_net)}</span>
                </div>
                {videoData.retention.length > 0 ? (
                  <>
                    <div className="analytics-legend">
                      <span><i />This video — % still watching</span>
                      <span><i className="analytics-legend-relative" />Typical videos of this length</span>
                    </div>
                    <RetentionChart points={videoData.retention} />
                    <div className="analytics-grid2 analytics-retention-grid">
                      <div>
                        <h3 className="analytics-subhead">Traffic sources for this video</h3>
                        <Bars rows={videoData.traffic_sources.map((entry) => ({
                          label: labelFor(TRAFFIC_LABELS, entry.source), value: entry.views,
                          display: fmt(entry.views), detail: fmtHours(entry.minutes_watched),
                        }))} />
                      </div>
                      <div>
                        <h3 className="analytics-subhead">Views per day for this video</h3>
                        <LineChart height={150} formatValue={fmt}
                          points={videoData.daily.map((entry) => ({ label: entry.date, value: entry.views }))} />
                      </div>
                    </div>
                  </>
                ) : (
                  <p className="studio-research-status">
                    Retention data isn’t available for this video yet — YouTube needs more watch history first.
                  </p>
                )}
              </>
            )}
          </section>

          <div className="analytics-section">
            <h2>Audience</h2>
            <p className="analytics-note">
              Unique and returning viewer counts are only shown inside YouTube Studio — Google’s public Analytics API
              doesn’t expose them. The breakdowns below use logged-in viewer and viewing data instead.
            </p>
            {genderGroups.length > 0 ? (
              <section className="studio-card analytics-card" aria-label="Age and gender">
                <h3>Age and gender</h3>
                <p className="analytics-card-sub">Share of logged-in viewers (YouTube estimate)</p>
                <div className="analytics-grid2 analytics-demographics">
                  {genderGroups.map((group) => (
                    <div key={group.gender}>
                      <h4 className="analytics-subhead">{labelFor({ female: "Female", male: "Male", user_specified: "User-specified" }, group.gender)}</h4>
                      <Bars rows={group.rows} />
                    </div>
                  ))}
                </div>
              </section>
            ) : (
              <section className="studio-card analytics-card" aria-label="Age and gender">
                <h3>Age and gender</h3>
                <p className="analytics-card-sub">Share of logged-in viewers (YouTube estimate)</p>
                <p className="studio-research-status">Demographics aren’t available for this period yet.</p>
              </section>
            )}
            <div className="analytics-grid2">
              <BreakdownCard title="Top geographies" subtitle="Countries (views · watch time)" rows={geographyRows}
                emptyText="Geography data isn’t available for this period." />
              <BreakdownCard title="Watch time by device" subtitle="Devices (views · watch time)" rows={deviceRows} />
            </div>
            <div className="analytics-grid2">
              <BreakdownCard title="Subscribed vs not subscribed" subtitle="Views · watch time" rows={subscribedRows} />
              <BreakdownCard title="Content types" subtitle="Shorts, videos and live (views · watch time)" rows={contentRows} />
            </div>
          </div>
        </>
      )}
    </StudioShell>
  )
}
