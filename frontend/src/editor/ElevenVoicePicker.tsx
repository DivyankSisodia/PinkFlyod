// Pick an ElevenLabs voice and model the account can actually use, hear each voice's free preview sample, and see
// what the script will cost against this month's credits before spending any.
import { useEffect, useRef, useState } from "react"
import { api, type ElevenAccount } from "../api"
import type { VoiceOption } from "../model/types"

export type ElevenChoice = { voice_id: string; model_id: string }

/** Estimated credits for speaking ``text``. ``retries`` adds room for one rewrite of every line. */
export function elevenCost(text: string, perChar: number, retries = false): number {
  const chars = text.replace(/\s+/g, " ").trim().length
  return Math.ceil(chars * perChar * (retries ? 2 : 1))
}

export function ElevenVoicePicker({ text, value, onChange, retries, onCost, disabled }: {
  text: string; value: ElevenChoice; onChange: (v: ElevenChoice) => void; retries: boolean
  onCost: (c: { cost: number; remaining: number } | null) => void; disabled?: boolean
}) {
  const [account, setAccount] = useState<ElevenAccount | null>(null)
  const [voices, setVoices] = useState<VoiceOption[]>([])
  const [error, setError] = useState("")
  const [playing, setPlaying] = useState<string | null>(null)
  const [gender, setGender] = useState<"" | "male" | "female">("")
  const audio = useRef<HTMLAudioElement | null>(null)

  useEffect(() => {
    let live = true
    void Promise.all([api.elevenAccount(), api.voices("elevenlabs")]).then(([a, v]) => {
      if (!live) return
      setAccount(a)
      setVoices(v.voices)
    }).catch((e) => { if (live) setError((e as Error).message) })
    return () => { live = false; audio.current?.pause() }
  }, [])

  const model = account?.models.find((m) => m.id === value.model_id)
  const rate = model?.credits_per_char ?? 1
  const cost = elevenCost(text, rate, retries)
  useEffect(() => { onCost(account ? { cost, remaining: account.remaining } : null) }, [cost, account]) // eslint-disable-line react-hooks/exhaustive-deps

  function sample(v: VoiceOption) {
    audio.current?.pause()
    if (playing === v.id || !v.preview_url) { setPlaying(null); return }
    const a = new Audio(v.preview_url)
    a.onended = () => setPlaying(null)
    audio.current = a
    setPlaying(v.id)
    void a.play()
  }

  if (error) return <p className="error-text">{error} <a href="#/settings" target="_blank" rel="noopener">AI settings</a></p>
  if (!account) return <p className="hint">Loading your ElevenLabs voices and credits…</p>
  const shown = voices.filter((v) => !gender || v.gender === gender)
  const resets = account.resets_at ? new Date(account.resets_at * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : null
  const short = cost > account.remaining
  return (
    <div className="eleven-picker" data-testid="eleven-picker">
      <div className="eleven-credits">
        <b>{account.remaining.toLocaleString()}</b> of {account.limit.toLocaleString()} credits left
        {account.tier && ` · ${account.tier} plan`}{resets && ` · resets ${resets}`}
      </div>
      <div className="row tight">
        <label className="intro-model">Model
          <select value={value.model_id} disabled={disabled} data-testid="eleven-model"
            onChange={(e) => onChange({ ...value, model_id: e.target.value })}>
            {account.models.map((m) => (
              <option key={m.id} value={m.id}>{m.name} · {m.credits_per_char === 1 ? "1 credit" : `${m.credits_per_char} credit`}/character</option>
            ))}
          </select>
        </label>
        <div className="seg-buttons">
          {(["", "male", "female"] as const).map((g) => (
            <button key={g || "all"} type="button" className={gender === g ? "on" : ""} onClick={() => setGender(g)}>
              {g ? g[0].toUpperCase() + g.slice(1) : "All"}</button>
          ))}
        </div>
      </div>
      <ul className="eleven-voices" role="radiogroup" aria-label="ElevenLabs voice" data-testid="eleven-voices">
        {shown.map((v) => (
          <li key={v.id} className={value.voice_id === v.id ? "on" : ""}>
            <button type="button" className="mini" disabled={!v.preview_url} onClick={() => sample(v)}
              title="ElevenLabs' own sample of this voice. Free: uses no credits.">{playing === v.id ? "■" : "▶"}</button>
            <button type="button" role="radio" aria-checked={value.voice_id === v.id} className="pick" disabled={disabled}
              onClick={() => onChange({ ...value, voice_id: v.id })}>
              <b>{v.name.split(" - ")[0]}</b>
              <span>{[v.gender, v.accent, v.description || v.name.split(" - ")[1]].filter(Boolean).join(" · ")}</span>
            </button>
          </li>
        ))}
      </ul>
      <p className={`hint ${short ? "error-text" : ""}`} data-testid="eleven-cost">
        This script costs about <b>{cost.toLocaleString()}</b> credits{retries ? " (counting one rewrite per line, which only happens when a line runs long)" : ""}.
        {short ? " That's more than you have left: pick a cheaper model or shorten the script." : ""}
      </p>
      <p className="cap">Only voices your plan can use are listed. ▶ plays ElevenLabs' sample for free.</p>
    </div>
  )
}
