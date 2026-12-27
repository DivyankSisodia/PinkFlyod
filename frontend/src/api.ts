import type {
  Checkpoint, GameplayClip, Job, Project, ProjectSummary, RenderRecord, Segment, Source, Take, Timeline, VoiceOption,
} from "./model/types"

let token = ""

export class ApiError extends Error {
  constructor(message: string, public status: number, public body: Record<string, unknown> = {}) {
    super(message)
  }
}

export async function initSession(): Promise<void> {
  const r = await fetch("/api/session")
  token = (await r.json()).token
}

export const sessionToken = () => token

function apiErrorMessage(detail: unknown, fallback: string): string {
  if (typeof detail === "string" && detail.trim()) return detail
  const issues = Array.isArray(detail) ? detail : [detail]
  const messages = issues.flatMap((issue) => {
    if (!issue || typeof issue !== "object") return []
    const { msg, message: description, loc } = issue as { msg?: unknown; message?: unknown; loc?: unknown }
    const message = msg ?? description
    if (typeof message !== "string" || !message.trim()) return []
    const field = Array.isArray(loc) ? loc.slice(1).join(".") : ""
    return [field ? `${field}: ${message}` : message]
  })
  return messages.join(". ") || fallback
}

async function call<T>(method: string, path: string, body?: unknown, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { "X-Studio-Token": token }
  if (body !== undefined) headers["Content-Type"] = "application/json"
  const r = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), ...init })
  if (!r.ok) {
    const responseBody: unknown = await r.json().catch(() => null)
    const data = responseBody && typeof responseBody === "object" && !Array.isArray(responseBody)
      ? responseBody as Record<string, unknown> : {}
    throw new ApiError(apiErrorMessage(data.detail, `${r.status} ${r.statusText}`.trim()), r.status, data)
  }
  const type = r.headers.get("content-type") ?? ""
  return (type.includes("application/json") ? r.json() : r.blob()) as Promise<T>
}

export type Ownership = "own" | "licensed" | "third_party" | "unknown"
export type VoiceProvider = "edge" | "system" | "elevenlabs" | "qwen"
export type AIProvider = "opencode" | "elevenlabs"
export type ProviderOption = { id: string; name: string }
export type ProviderSettings = {
  opencode_configured: boolean; elevenlabs_configured: boolean; opencode_model: string; intro_model: string;
  elevenlabs_model: string; elevenlabs_voice: string
}

export type ShortBrief = {
  id: string; title: string; views: number; lift: number; duration_s: number; views_per_day: number
  uploaded_ist: string; likes: number; comments: number
}
export type StatRow = { key: string | number; count: number; median_views: number; median_lift: number }
export type ChannelAnalysis = {
  count: number; settled_count: number; median_views: number; max_views: number; median_duration_s: number
  median_like_rate: number; posts_per_week: number; posts_per_active_day: number; first_upload: string; last_upload: string
  hours_ist: StatRow[]; weekdays_ist: StatRow[]; lengths: StatRow[]; title_median_words: number
  title_endings: [string, number][]; title_words: [string, number][]; tags_used: number; top_tags: [string, number][]
  hashtags: [string, number][]; outlier_count: number; outliers: ShortBrief[]; weakest: ShortBrief[]; recent: ShortBrief[]
}
export type Competitor = {
  channel_id: string; title: string; handle: string; subscribers: number | null; url: string; total_shorts: number
  fetched_at: string; status: "complete" | "partial"; note: string; analysis: ChannelAnalysis
}
export type CompetitorList = { competitors: Competitor[]; insights: GrowthInsights; dashboard_max_shorts?: number }
export type Slot = { hour_ist: number; label: string; count: number; median_lift: number }
export type GrowthInsights = {
  channels: number; shorts?: number; best_slots?: Slot[]; busiest_slots?: Omit<Slot, "median_lift">[]
  posting_window_ist?: [number, number] | null; lengths?: { key: string; count: number; median_lift: number }[]
  best_length?: { key: string; count: number; median_lift: number } | null
  next_slot?: { at: string; label: string; median_lift: number } | null
  outliers?: { id: string; title: string; channel: string; views: number; lift: number; duration_s: number }[]
}
export type AnalyticsBreakdown = { views: number; minutes_watched: number }
export type ChannelAnalyticsData = {
  channel: { id: string; title: string; handle: string; avatar_url: string | null; subscribers: number | null; total_views: number }
  period: { days: number; start_date: string; end_date: string }
  totals: {
    views: number; minutes_watched: number; average_view_duration_s: number; average_view_percentage: number;
    likes: number; comments: number; shares: number; subscribers_gained: number; subscribers_lost: number; subscribers_net: number
  }
  daily: { date: string; views: number; minutes_watched: number; average_view_duration_s: number; subscribers_gained: number; subscribers_lost: number }[]
  top_videos: {
    id: string; title: string; thumbnail_url: string | null; views: number; minutes_watched: number;
    average_view_duration_s: number; average_view_percentage: number; likes: number; comments: number; shares: number; subscribers_gained: number
  }[]
  traffic_sources: ({ source: string } & AnalyticsBreakdown)[]
  playback_locations: ({ location: string } & AnalyticsBreakdown)[]
  subscribed_status: ({ status: string } & AnalyticsBreakdown)[]
  devices: ({ device: string } & AnalyticsBreakdown)[]
  content_types: ({ type: string } & AnalyticsBreakdown)[]
  geographies: ({ country: string } & AnalyticsBreakdown)[]
  demographics: { age_group: string; gender: string; viewer_percentage: number }[]
}
export type ChannelVideoData = {
  video: {
    id: string; title: string; thumbnail_url: string | null; published_at: string | null; duration_s: number;
    view_count: number; like_count: number; comment_count: number
  }
  period: { days: number; start_date: string; end_date: string }
  totals: ChannelAnalyticsData["totals"]
  daily: ChannelAnalyticsData["daily"]
  traffic_sources: ChannelAnalyticsData["traffic_sources"]
  retention: { elapsed_ratio: number; audience_watch_ratio: number; relative_retention: number }[]
}
export type ElevenAccount = {
  tier: string; used: number; limit: number; remaining: number; resets_at: number | null
  models: { id: string; name: string; credits_per_char: number }[]
}
export type ThumbFrame = { index: number; time_s: number; name: string; sharpness: number }
export type ThumbIdeas = { frames: ThumbFrame[]; pick: number; position: "top" | "middle" | "bottom"; texts: string[]; why: string; model: string | null }
export type AuditionCandidate = { provider: VoiceProvider; voice_id: string; model_id?: string | null; rate_pct: number }
export type AuditionResult = { text: string; results: { candidate: AuditionCandidate; take: Take | null; error: string | null }[] }

export type TextKeyframe = { time_s: number; x: number; y: number; w: number; h: number }
export type TextTrack = {
  mode: "fixed" | "moving"
  fps: number
  width: number
  height: number
  times: number[]
  boxes: ([number, number, number, number] | null)[]
}

export const api = {
  health: () => call<{ ok: boolean; version: string; ffmpeg: string; data_dir: string }>("GET", "/api/health"),
  dialog: (mode: "open_files" | "open_file" | "open_folder", title: string) =>
    call<{ paths: string[] }>("POST", "/api/dialog", { mode, title }),
  listProjects: () => call<{ projects: ProjectSummary[] }>("GET", "/api/projects"),
  createProject: (paths: string[], preset: "quick_short" | "blank", ownership: Ownership, country: string) =>
    call<{ project: Project; import_errors: { path: string; error: string }[] }>("POST", "/api/projects",
      { paths, preset, ownership, country }),
  getProject: (id: string) =>
    call<{ project: Project; read_only: boolean; statuses: Record<string, string>; renders: RenderRecord[] }>(
      "GET", `/api/projects/${id}`),
  saveProject: (id: string, project: Project, baseRevision: number, keepalive = false) =>
    call<{ revision: number; updated_at: string }>("PUT", `/api/projects/${id}`,
      { base_revision: baseRevision, project }, keepalive ? { keepalive: true } : {}),
  addSources: (id: string, paths: string[], ownership: Ownership) =>
    call<{ sources: Record<string, Source>; errors: { path: string; error: string }[] }>(
      "POST", `/api/projects/${id}/sources`, { paths, ownership }),
  resolve: (project: Project, signal?: AbortSignal) =>
    call<Timeline>("POST", "/api/resolve", { project }, { signal }),
  exactFrame: (id: string, project: Project, t: number) =>
    call<Blob>("POST", `/api/projects/${id}/frame`, { project, t }),
  render: (id: string, revision: number) => call<{ job_id: string }>("POST", `/api/projects/${id}/render`, { revision }),
  renders: (id: string) => call<{ renders: RenderRecord[] }>("GET", `/api/projects/${id}/renders`),
  job: (id: string) => call<Job>("GET", `/api/jobs/${id}`),
  jobs: (projectId?: string) => call<{ jobs: Job[] }>("GET", projectId ? `/api/jobs?project_id=${encodeURIComponent(projectId)}` : "/api/jobs"),
  checkpoints: (id: string) => call<{ checkpoints: Checkpoint[] }>("GET", `/api/jobs/${id}/checkpoints`),
  cancelJob: (id: string) => call<{ cancelled: boolean }>("POST", `/api/jobs/${id}/cancel`),
  render_: (id: string) => call<RenderRecord>("GET", `/api/renders/${id}`),
  openRender: (id: string) => call("POST", `/api/renders/${id}/open`),
  revealRender: (id: string) => call("POST", `/api/renders/${id}/reveal`),
  deleteRender: (id: string) =>
    call<{ ok: boolean; freed_bytes: number; recycle_bin: boolean }>("DELETE", `/api/renders/${id}`),
  pruneRenders: (pid: string, keep: number) =>
    call<{ ok: boolean; deleted: number; freed_bytes: number; recycle_bin: boolean }>(
      "POST", `/api/projects/${pid}/renders/prune`, { keep }),
  deletePreview: (pid: string) =>
    call<{
      title: string; exports: number; exports_bytes: number; media_files: string[]; media_bytes: number;
      total_bytes: number
    }>("GET", `/api/projects/${pid}/delete-preview`),
  deleteProject: (pid: string) =>
    call<{ ok: boolean; freed_bytes: number; recycle_bin: boolean }>("DELETE", `/api/projects/${pid}`),
  mediaInfo: (sid: string) => call<{ proxy_state: string; has_poster: boolean; has_filmstrip: boolean; exists: boolean }>(
    "GET", `/api/media/${sid}/info`),
  relinkCheck: (path: string, source: Source) =>
    call<{
      ok: boolean; error?: string; identical?: boolean; compatible?: boolean; reasons?: string[];
      fingerprint?: Source["fingerprint"]; project_path?: string
    }>("POST", "/api/relink/check", { path, source }),
  relinkSearch: (folder: string, sources: Record<string, Source>) =>
    call<{ found: Record<string, { path: string; project_path: string; fingerprint: Source["fingerprint"] }> }>(
      "POST", "/api/relink/search", { folder, sources }),

  // ── Phase 2 ──────────────────────────────────────────────────────────
  createRanking: (paths: string[], ownership: Ownership, country: string, direction: "descending" | "ascending") =>
    call<{ project: Project; import_errors: { path: string; error: string }[] }>("POST", "/api/projects",
      { paths, preset: "ranking", ownership, country, direction }),
  createFromScript: (body: {
    kind: "script" | "reddit" | "ranking_list" | "blank"; text: string; title?: string | null; country: string
    reddit?: { community: string; title: string; source_url: string | null } | null; gameplay_clip_id?: string | null
    voice_provider?: VoiceProvider; from_topic?: boolean
  }) => call<{ project: Project; usernames_replaced: number }>("POST", "/api/projects/script", body),
  createOverGameplay: (paths: string[], gameplayClipId: string, layout: "split" | "pip", ownership: Ownership,
    country: string) =>
    call<{ project: Project; import_errors: { path: string; error: string }[] }>("POST", "/api/projects/gameplay",
      { paths, gameplay_clip_id: gameplayClipId, layout, ownership, country }),
  voices: (provider: VoiceProvider) =>
    call<{ provider: string; online: boolean; voices: VoiceOption[] }>("GET", `/api/voices?provider=${provider}`),
  generateTake: (pid: string, body: {
    scene_id: string; text: string; provider: string; voice_id: string; rate_pct: number; model_id?: string; budget_s?: number; draft_job_id?: string; beat_lines?: string[]
    variant?: number
  }) =>
    call<{ job_id: string }>("POST", `/api/projects/${pid}/takes`, body),
  uploadTake: (pid: string, sceneId: string, text: string, file: Blob, filename: string, method: "recorded" | "imported") => {
    const form = new FormData()
    form.append("file", file, filename)
    form.append("scene_id", sceneId)
    form.append("text", text)
    form.append("method", method)
    return call<{ scene_id: string; take: Take }>("POST", `/api/projects/${pid}/takes/upload`, undefined,
      { body: form })
  },
  speedTake: (pid: string, body: {
    scene_id: string; text: string; audio_name: string; speed: number; words: Take["words"]; timing: Take["timing"]
  }) => call<{ scene_id: string; take: Take; speed: number }>("POST", `/api/projects/${pid}/takes/speed`, body),
  gameplay: () => call<{ clips: GameplayClip[] }>("GET", "/api/gameplay"),
  importUrls: (body: {
    youtube?: string; instagram?: string; gameplay?: string; tags?: string[];
    layout?: "split" | "pip"; country?: string
  }) => call<{ job_id: string }>("POST", "/api/urls/import", body),
  providers: () => call<ProviderSettings>("GET", "/api/providers"),
  updateProviders: (patch: Partial<Omit<ProviderSettings, "opencode_configured" | "elevenlabs_configured">> &
  { opencode_key?: string; elevenlabs_key?: string }) => call<ProviderSettings>("PUT", "/api/providers", patch),
  providerOptions: (provider: AIProvider, kind: "models" | "voices" = "models") =>
    call<{ options: ProviderOption[] }>("GET", `/api/providers/${provider}/options?kind=${kind}`),
  checkOpenCodeAccess: () => call<{ ok: boolean }>("GET", "/api/providers/opencode/access"),
  draftScript: (topic: string, country: string) => call<{ job_id: string }>("POST", "/api/drafts/topic", { topic, country }),
  draftPublish: (projectId: string, revision: number, notes: string) =>
    call<{ job_id: string }>("POST", `/api/projects/${projectId}/publish-draft`, { revision, notes }),
  draftIntro: (projectId: string, revision: number, notes: string, style: "hook" | "story" = "story") =>
    call<{ job_id: string }>("POST", `/api/projects/${projectId}/intro-draft`, { revision, notes, style }),
  addGameplay: (paths: string[], tags: string[]) =>
    call<{ clips: GameplayClip[]; errors: { path: string; error: string }[] }>("POST", "/api/gameplay", { paths, tags }),
  sampleGameplay: () => call<{ job_id: string }>("POST", "/api/gameplay/sample"),
  editGameplay: (id: string, patch: { display_name?: string; tags?: string[] }) =>
    call<GameplayClip>("PATCH", `/api/gameplay/${id}`, patch),
  deleteGameplay: (id: string) => call<{ ok: boolean }>("DELETE", `/api/gameplay/${id}`),
  pickGameplay: (id: string, seconds: number, projectId: string | null, sceneId: string | null) =>
    call<GameplayPick>("POST", `/api/gameplay/${id}/pick`, { seconds, project_id: projectId, scene_id: sceneId }),
  sampleMusic: (pid: string) => call<{ sources: Record<string, Source> }>("POST", `/api/projects/${pid}/music/sample`),
  previewClip: (pid: string, project: Project, sceneId: string, t0: number, t1: number) =>
    call<Blob>("POST", `/api/projects/${pid}/preview-clip`, { project, scene_id: sceneId, t0, t1 }),
  trackText: (pid: string, sourceId: string, mode: TextTrack["mode"], keyframes: TextKeyframe[]) =>
    call<{ job_id: string }>("POST", `/api/projects/${pid}/sources/${sourceId}/track-text`, { mode, keyframes }),
  thumbnailIdeas: (pid: string, revision: number) =>
    call<{ job_id: string }>("POST", `/api/projects/${pid}/thumbnail/ideas`, { revision }),
  makeThumbnail: (pid: string, body: { frame: string; text: string; position: string; size: number }) =>
    call<{ name: string; url: string; bytes: number }>("POST", `/api/projects/${pid}/thumbnail`, body),
  saveThumbnail: (pid: string, name: string) => call<{ path: string }>("POST", `/api/thumbnails/${pid}/${name}/save`),
  elevenAccount: () => call<ElevenAccount>("GET", "/api/elevenlabs/account"),
  channelAnalytics: (days: number) => call<ChannelAnalyticsData>("GET", `/api/youtube/analytics?days=${days}`),
  channelVideo: (video: string, days: number) =>
    call<ChannelVideoData>("GET", `/api/youtube/video?video=${encodeURIComponent(video)}&days=${days}`),
  competitors: () => call<CompetitorList>("GET", "/api/competitors"),
  addCompetitor: (channel: string, limit = 60) => call<{ job_id: string }>("POST", "/api/competitors", { channel, limit }),
  deleteCompetitor: (cid: string) => call<{ ok: boolean }>("DELETE", `/api/competitors/${cid}`),
  voiceAudition: (pid: string, text: string, candidates: AuditionCandidate[]) =>
    call<{ job_id: string }>("POST", `/api/projects/${pid}/voice-audition`, { text, candidates }),
  cleanWatermark: (pid: string, sourceId: string, trackJobId: string) =>
    call<{ job_id: string }>("POST", `/api/projects/${pid}/sources/${sourceId}/clean-watermark`, { track_job_id: trackJobId }),
}

export interface GameplayPick {
  source_id: string
  source: Source
  segment_id: string
  segment: Segment
  loop_needed: boolean
  overlap_s: number
}

export const rasterUrl = (rid: string) => `/api/raster/${rid}.png`
export const takeUrl = (audioPath: string) => `/api/takes/${audioPath.split("/").pop() ?? ""}`
export const sfxUrl = (name: string) => name.startsWith("src_") ? mediaUrl(name, "original") : `/api/sfx/${name}`

export const mediaUrl = (sid: string, variant: "preview" | "original" = "preview", bust = "") =>
  `/api/media/${sid}/file?variant=${variant}${bust ? `&v=${bust}` : ""}`
export const posterUrl = (sid: string, bust = "") => `/api/media/${sid}/poster${bust ? `?v=${bust}` : ""}`
export const filmstripUrl = (sid: string, bust = "") => `/api/media/${sid}/filmstrip${bust ? `?v=${bust}` : ""}`

/** Upload one browser file into the app's imports folder, reporting progress. Returns its path on disk. */
export function uploadFile(file: File, onProgress: (fraction: number) => void): Promise<string> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open("POST", "/api/uploads")
    xhr.setRequestHeader("X-Studio-Token", token)
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total)
    xhr.onload = () => {
      const data = JSON.parse(xhr.responseText || "{}")
      if (xhr.status >= 200 && xhr.status < 300) resolve(data.path)
      else reject(new ApiError(data.detail ?? `Upload failed (${xhr.status})`, xhr.status, data))
    }
    xhr.onerror = () => reject(new ApiError("Upload failed.", 0))
    const form = new FormData()
    form.append("file", file)
    xhr.send(form)
  })
}
