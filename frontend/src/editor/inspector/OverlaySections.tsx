// A scene's captions (word-synced from its voice, or timed by hand) and overlays (rank badge, label, Reddit card,
// text). Everything here belongs to this scene, so it moves with it when scenes are reordered.
import { useState } from "react"
import * as ops from "../../model/ops"
import type { Scene } from "../../model/types"
import { useEditor } from "../../state/editor"
import { layerTime } from "../../player/timing"
import { TextRemovalDialog } from "./TextRemovalDialog"
import { Choice, Section, Slider, TextField, secFmt } from "./controls"

const MASK_MODES = [
  { value: "blur", label: "Blur" },
  { value: "delogo", label: "Delogo" },
  { value: "bar", label: "Dark bar" },
] as const

function MasksControls({ scene }: { scene: Scene }) {
  const doc = useEditor((s) => s.doc)!
  const { apply } = useEditor.getState()
  const masks = scene.overlays.masks ?? []
  const pctFmt = (v: number) => `${Math.round(v * 100)}%`
  const primarySeg = ops.primarySegment(doc, scene)
  const primarySrc = primarySeg ? doc.sources[primarySeg.seg.source_id] : null
  const [removalStart, setRemovalStart] = useState<number | null>(null)

  function openTextRemoval() {
    const { timeline, playhead } = useEditor.getState()
    const resolved = timeline?.scenes.find((item) => item.id === scene.id)
    const layer = resolved?.layers.find((item) => item.slot === "primary")
    const local = resolved ? playhead - resolved.start_s : -1
    setRemovalStart(resolved && layer && local >= 0 && local < resolved.duration_s
      ? layerTime(layer, local, doc.output.fps).mediaT : primarySeg?.seg.in_s ?? 0)
  }

  return (
    <>
      <div className="subhead">Hide original subtitles / text</div>
      <div className="hint">Covers or blurs burned-in text on the source video before your captions render on top.</div>
      {masks.map((m) => (
        <div key={m.id} className="subgroup" data-testid="mask-item">
          <div className="row between">
            <Choice label="Mask style" value={m.mode} testid="mask-mode" options={MASK_MODES}
              onChange={(v) => apply((d) => ops.setMask(d, scene.id, m.id, { mode: v }))} />
            <button onClick={() => apply((d) => ops.removeMask(d, scene.id, m.id))} title="Remove mask"
              data-testid="remove-mask">✕</button>
          </div>
          <Slider label="Left" value={m.x} min={0} max={0.95} step={0.01} fmt={pctFmt}
            onChange={(v) => apply((d) => ops.setMask(d, scene.id, m.id, { x: v }))} />
          <Slider label="Top" value={m.y} min={0} max={0.95} step={0.01} fmt={pctFmt}
            onChange={(v) => apply((d) => ops.setMask(d, scene.id, m.id, { y: v }))} />
          <Slider label="Width" value={m.w} min={0.05} max={1} step={0.01} fmt={pctFmt}
            onChange={(v) => apply((d) => ops.setMask(d, scene.id, m.id, { w: v }))} />
          <Slider label="Height" value={m.h} min={0.03} max={0.5} step={0.01} fmt={pctFmt}
            onChange={(v) => apply((d) => ops.setMask(d, scene.id, m.id, { h: v }))} />
          <div className="row">
            <label>from <input type="number" step={0.1} min={0} value={m.start_s ?? 0} aria-label="Mask start"
              onChange={(e) => apply((d) => ops.setMask(d, scene.id, m.id, { start_s: Number(e.target.value) }))} /></label>
            <label>to <input type="number" step={0.1} min={0} placeholder="end" value={m.end_s ?? ""} aria-label="Mask end"
              onChange={(e) => apply((d) => ops.setMask(d, scene.id, m.id, { end_s: e.target.value === "" ? null : Number(e.target.value) }))} /></label>
          </div>
        </div>
      ))}
      <button onClick={() => apply((d) => ops.addMask(d, scene.id, "blur"))} data-testid="add-mask">
        + Hide original text box
      </button>
      {primarySrc?.kind === "video" && (
        <div className="subgroup" data-testid="ai-clean-watermark">
          <button onClick={openTextRemoval} data-testid="run-ai-clean">Remove burned-in text…</button>
          {removalStart !== null && primarySeg && (
            <TextRemovalDialog sourceId={primarySeg.seg.source_id} initialTime={removalStart}
              onClose={() => setRemovalStart(null)} />
          )}
        </div>
      )}
    </>
  )
}

const CAPTION_MODES = [
  { value: "inherit", label: "Project default" },
  { value: "narration_words", label: "From the voice, word by word" },
  { value: "manual", label: "Typed, with times" },
  { value: "off", label: "Off" },
] as const

export function CaptionsSection({ scene }: { scene: Scene }) {
  const doc = useEditor((s) => s.doc)!
  const timeline = useEditor((s) => s.timeline)
  const playhead = useEditor((s) => s.playhead)
  const { apply } = useEditor.getState()
  const [editing, setEditing] = useState<number | null>(null)
  const resolved = timeline?.scenes.find((s) => s.id === scene.id)
  const words = resolved?.narration?.words ?? []
  const local = resolved ? Math.max(0, playhead - resolved.start_s) : 0
  const mode = scene.captions.mode
  const effective = !doc.captions.enabled ? "off" : mode === "inherit" ? doc.captions.default_mode : mode
  return (
    <Section title="Captions" testid="captions-section" open={effective !== "off" || mode !== "inherit"}>
      <label className="slider"><span>Captions</span>
        <select value={mode} data-testid="caption-mode"
          onChange={(e) => apply((d) => ops.setCaptionMode(d, scene.id, e.target.value as Scene["captions"]["mode"]))}>
          {CAPTION_MODES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
        </select>
      </label>
      {!doc.captions.enabled && <p className="hint">Captions are off for the project (Project → Captions).</p>}
      {effective === "narration_words" && (
        words.length ? (
          <>
            <div className="hint">Click a word to fix how it's shown (the timing stays).</div>
            <div className="words" data-testid="caption-words">
              {words.map(([w, a], i) => editing === i ? (
                <input key={i} autoFocus defaultValue={w} className="word-edit" data-testid="word-edit"
                  onBlur={(e) => { apply((d) => ops.setWordEdit(d, scene.id, i, e.target.value)); setEditing(null) }}
                  onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); if (e.key === "Escape") setEditing(null) }} />
              ) : (
                <button key={i} className={`word ${scene.captions.word_edits.some((x) => x.index === i) ? "edited" : ""}`}
                  title={`${a.toFixed(2)} s`} onClick={() => setEditing(i)}>{w}</button>
              ))}
            </div>
          </>
        ) : <p className="hint">Captions appear once this scene has a voice.</p>
      )}
      {mode === "manual" && (
        <>
          {scene.captions.manual_cues.map((c, i) => (
            <div key={i} className="cue" data-testid="cue">
              <TextField value={c.text} label="Caption text" onCommit={(v) => apply((d) => ops.setCue(d, scene.id, i, { text: v }))} />
              <div className="row">
                <label>from <input type="number" step={0.1} min={0} value={c.start_s} aria-label="Start"
                  onChange={(e) => apply((d) => ops.setCue(d, scene.id, i, { start_s: Number(e.target.value) }))} /></label>
                <label>to <input type="number" step={0.1} min={0} value={c.end_s} aria-label="End"
                  onChange={(e) => apply((d) => ops.setCue(d, scene.id, i, { end_s: Number(e.target.value) }))} /></label>
                <button onClick={() => apply((d) => ops.removeCue(d, scene.id, i))} title="Remove">✕</button>
              </div>
            </div>
          ))}
          <button data-testid="add-cue" onClick={() => apply((d) => ops.addCue(d, scene.id, local, local + 1.5))}>
            + Caption at the playhead</button>
        </>
      )}
      <MasksControls scene={scene} />
    </Section>
  )
}

export function OverlaysSection({ scene }: { scene: Scene }) {
  const doc = useEditor((s) => s.doc)!
  const { apply } = useEditor.getState()
  const rank = ops.ranks(doc)[scene.id]
  const ov = scene.overlays
  const card = ov.reddit_card
  const num = (v: string) => (v.trim() === "" ? null : Math.max(0, Math.round(Number(v))))
  return (
    <Section title="On screen" testid="overlays-section">
      {doc.ranking.enabled && (
        <label className="check">
          <input type="checkbox" checked={scene.rank.include} data-testid="rank-include"
            onChange={(e) => apply((d) => ops.setRankInclude(d, scene.id, e.target.checked))} />
          Counts in the ranking {rank !== undefined && <strong data-testid="rank-value">#{rank}</strong>}
        </label>
      )}
      <label className="check">
        <input type="checkbox" checked={ov.label.visible} data-testid="label-toggle"
          onChange={(e) => apply((d) => ops.setLabel(d, scene.id, { visible: e.target.checked }))} />
        Label
      </label>
      {ov.label.visible && (
        <TextField value={ov.label.text ?? ""} placeholder={scene.name} label="Label text" testid="label-text" maxLength={80}
          onCommit={(v) => apply((d) => ops.setLabel(d, scene.id, { text: v }))} />
      )}
      <label className="check">
        <input type="checkbox" checked={!!card} data-testid="reddit-toggle"
          onChange={(e) => apply((d) => ops.setRedditCard(d, scene.id, e.target.checked ? {} : null))} />
        Reddit-style post card
      </label>
      {card && (
        <div className="subgroup" data-testid="reddit-card">
          <TextField value={card.community} label="Community" placeholder="r/community" maxLength={60}
            onCommit={(v) => apply((d) => ops.setRedditCard(d, scene.id, { community: v.trim() || "r/stories" }))} />
          <TextField multiline value={card.title} label="Post title" placeholder="Post title" maxLength={300}
            onCommit={(v) => apply((d) => ops.setRedditCard(d, scene.id, { title: v }))} />
          <label className="slider"><span>Author</span>
            <select value={card.author.mode} data-testid="reddit-author"
              onChange={(e) => apply((d) => ops.setRedditCard(d, scene.id, { author: { mode: e.target.value as "hidden", name: card.author.name } }))}>
              <option value="hidden">hidden</option><option value="anonymized">shown as u/anonymous</option>
              <option value="shown">shown (their consent needed)</option>
            </select>
          </label>
          {card.author.mode === "shown" && (
            <TextField value={card.author.name ?? ""} label="Username" placeholder="u/name" maxLength={40}
              onCommit={(v) => apply((d) => ops.setRedditCard(d, scene.id, { author: { mode: "shown", name: v.trim() || null } }))} />
          )}
          <TextField value={card.source_url ?? ""} label="Link to the original post" placeholder="https://www.reddit.com/r/…"
            maxLength={300} onCommit={(v) => apply((d) => ops.setRedditCard(d, scene.id, { source_url: v.trim() || null }))} />
          <label className="check">
            <input type="checkbox" checked={card.show_metrics}
              onChange={(e) => apply((d) => ops.setRedditCard(d, scene.id, { show_metrics: e.target.checked }))} />
            Show votes and comments (only the numbers you type)
          </label>
          {card.show_metrics && (
            <div className="row">
              <label>Votes <input type="number" min={0} value={card.metrics.upvotes ?? ""} aria-label="Upvotes"
                onChange={(e) => apply((d) => ops.setRedditCard(d, scene.id, { metrics: { upvotes: num(e.target.value), comments: card.metrics.comments } }))} /></label>
              <label>Comments <input type="number" min={0} value={card.metrics.comments ?? ""} aria-label="Comments"
                onChange={(e) => apply((d) => ops.setRedditCard(d, scene.id, { metrics: { upvotes: card.metrics.upvotes, comments: num(e.target.value) } }))} /></label>
            </div>
          )}
          <div className="hint">The card shows until the voice finishes reading the title.</div>
        </div>
      )}
      {ov.texts.map((t) => (
        <div key={t.id} className="subgroup" data-testid="text-overlay">
          <div className="row between">
            <TextField value={t.text} label="Text" maxLength={200} onCommit={(v) => apply((d) => ops.setText(d, scene.id, t.id, { text: v }))} />
            <button onClick={() => apply((d) => ops.removeText(d, scene.id, t.id))} title="Remove text">✕</button>
          </div>
          <Slider label="Across" value={t.anchor.x} min={0} max={1} step={0.01} onChange={(v) => apply((d) => ops.setText(d, scene.id, t.id, { x: v }))} />
          <Slider label="Down" value={t.anchor.y} min={0} max={1} step={0.01} onChange={(v) => apply((d) => ops.setText(d, scene.id, t.id, { y: v }))} />
          <Slider label="From" value={t.start_s} min={0} max={30} step={0.1} fmt={secFmt}
            onChange={(v) => apply((d) => ops.setText(d, scene.id, t.id, { start_s: v }))} />
        </div>
      ))}
      <button onClick={() => apply((d) => ops.addText(d, scene.id))} data-testid="add-text">+ Text</button>
      <MasksControls scene={scene} />
    </Section>
  )
}
