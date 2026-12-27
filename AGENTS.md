# Shorts Studio: guide for coding agents

Local-first app that turns a YouTube Short (or local files) into an edited vertical Short: AI-written narration
timed to visual cues, a voiceover, word-timed captions and an FFmpeg export. Python (FastAPI) backend in
`backend/shorts_studio/`, React + TypeScript editor in `frontend/`, one project format in
`schema/project.v1.schema.json`.

## Run and test

```bash
.venv/bin/python -m pip install -e '.[dev,local-voice]'   # local-voice: Qwen3-TTS + Whisper (~5 GB models on first use)
.venv/bin/python -m shorts_studio --no-browser             # http://127.0.0.1:17860/
.venv/bin/python -m pytest -q tests                        # needs ffmpeg/ffprobe on PATH
cd frontend && npx tsc --noEmit -p . && npx vitest run && npm run build   # backend serves frontend/dist/
```

- After editing the schema run `cd frontend && npm run gen:types` (writes `src/model/project.gen.ts`).
- After any frontend change run `npm run build`, then restart the server and reload the page.
- Known failures on macOS, unrelated to the narration work: `test_cleanup.py::test_delete_old_exports_and_a_project`,
  `test_dialog.py::test_tk_initialises_in_this_environment`, `test_store.py::test_list_orders_by_last_edit`.

## Creator brain (packaging decisions)

Before any hook, audio, subtitle, or thumbnail/first-frame work, read
`.opencode/agents/shorts-brain.md` — the Shorts Brain agent spec (Mindova-system
packaging, highlighted-character thumbnail treatment, frame scoring /100, and
publish checklist). Its measured baseline is `docs/thumbnail-ratings-2026-12-10.md`;
own-channel results come from `/api/youtube/analytics` and `/api/youtube/video`.
Never re-upload another creator's edit as a shortcut; the spec's prime directive
is clone the system, not the files.

## The Shorts narration workflow

1. **Import** — `POST /api/urls/import` downloads the URL (yt-dlp) and creates a project whose scene covers the
   whole source video. Code: `media/importer.py`, `api_workflows.py`.
2. **Draft** — `POST /api/projects/{id}/intro-draft` with `style: "hook" | "story"`. `intro.py` samples up to
   16 frames (`narration_plan.MAX_FRAMES`) from the opening scene and sends them to the AI intro model
   (default `claude-haiku-5-5`), once per version. The prompt and validator are in `narration_plan.py`. The model returns
   JSON `beats`: `role` (hook/story/close), `frame`, `visible_cue`, `line`, `emphasis`. Each beat's frame becomes
   its start time (`source_time_s`).
3. **Voice** — `POST /api/projects/{id}/takes` with `beat_lines` and `draft_job_id`. `speech/story.py` voices each
   line separately and places it at its cue. The window for a line runs from its cue to the next cue; the hook is
   capped at 4 s.
   - A line that runs past its window gets one shortening rewrite from the model, then one retry. If it still
     doesn't fit, the job fails and names the line.
   - A line that leaves 2 s or more of silence and fills under 60% of its window gets one lengthening rewrite. The
     longer version is kept only if it still fits.
   - `speech/takes.assemble` joins the lines into one WAV on the scene clock and shifts the word timings with them.
4. **Captions and mix** — the editor attaches the take to the opening scene (`ops.addOpeningVoice`), sets the
   captions to `narration_words` and ducks the original audio under the voice.
5. **Export** — `POST /api/projects/{id}/render`, which `render/verify.py` checks with ffprobe. Downloaded
   footage requires the user to tick the rights box in the export dialog. Never tick it without the user's
   explicit instruction.

## Voice engines (`voice.provider`)

| Provider | Code | Word timing | Needs |
|---|---|---|---|
| `qwen` (default in AI intro) | `speech/qwen.py` | Whisper, recorded as `aligned` | `local-voice` extra, no key |
| `edge` | `speech/engines.py` | native | internet |
| `system` | `speech/engines.py` | estimated on macOS | nothing |
| `elevenlabs` | `providers.py` | native | ElevenLabs key in AI settings |

`qwen` uses the Qwen3-TTS **CustomVoice** model so every line keeps the same named speaker (English: `ryan`,
`aiden`). The model loads once per server process (about 30 s) and each line then takes a few seconds on Apple
silicon. Script words are kept in captions even when Whisper mishears them (`timeline/words.transfer_timings`).
Takes are cached by a hash of provider, voice, pace, model and text, so unchanged lines are never voiced twice.

## Logs for debugging a run

`data/logs/opencode-api.jsonl` has one JSON event per step: `narration_plan` (frames, beats), `beat_fit` (each
line's window, measured duration, fit or overrun), `beat_fill` (lengthening attempts), `narration_fit`,
`render_verification`. Examples are in `docs/examples/`. API keys are redacted before writing.

## Rules for changes

- Keep the project schema backward compatible. Add enum values and optional fields; don't rename or remove.
- Preview and export must use the same resolved timeline (`timeline/resolve.py`). Don't add a timing path that only
  one of them uses.
- Respect `output.max_duration_s`. Narration must never extend the Short past the video.
- `speech/qwen.py` follows the approach of MaddoxRVS's YouTube-Short-Generator (AGPL). Don't copy code from that
  project. Keep the attribution in `THIRD_PARTY_NOTICES.md`.
- Don't commit anything under `data/` (projects, takes, renders, keys in `data/.env`).

## Grow panel and voice comparison

- **Competitors** (`growth.py`, routes in `api_growth.py`): `POST /api/competitors` reads a channel's Shorts with
  yt-dlp, about one per second, and saves them to `data/competitors/<UC id>.json`. YouTube starts asking for a
  sign-in after roughly 100–180 requests; the fetch then stops, keeps what it read and marks the channel `partial`.
  Performance is `lift` = views ÷ that channel's median, so channels of any size weigh the same. Shorts younger than
  3 days are left out of the timing and length stats. A slot or length needs `min_sample` Shorts to rank.
- **When to post**: `growth.insights` ranks IST upload hours (with US Eastern time) and lengths across all tracked
  channels. No tool can see another channel's viewer countries.
- **AI intro model and versions**: AI intro drafts run on `OPENCODE_GO_INTRO_MODEL` (default `claude-haiku-5-5`,
  `providers.intro_config`), and the story voice job's line rewrites use the same model. The prompt
  (`narration_plan.PSYCHOLOGY` + `prompt`) is written for viewer psychology: open a loop, tease the payoff, never
  describe what the viewer can already see. `intro.draft` asks for one version per angle in `intro.ANGLES`
  (anticipation, curiosity, the feeling) in parallel and returns them in `variants`, each with `on_screen` hook text
  and `why`. The voice job takes `variant` to pick one. `narration_plan.parse` repairs role labels and emphasis
  case instead of rejecting a draft. The creator's "What to add" note is an instruction, and
  `growth.prompt_evidence` adds tracked competitors' hits and flops as a tone reference.
- **ElevenLabs on a free plan**: Voice Library voices are left out of voice lists on free plans (the API refuses
  them). `GET /api/elevenlabs/account` returns the plan, remaining credits and each model's credits per character
  (Flash/Turbo 0.5, others 1; an estimate). The AI intro picker shows the cost before generating and blocks a
  script that costs more than what's left. Voice previews play ElevenLabs' own `preview_url` samples, which cost no
  credits.
- **Compare voices** (`POST /api/projects/{id}/voice-audition`, `VoiceAudition.tsx`): up to 6 voices speak the
  scene's line through `takes.generate`, so keeping one reuses the cached take. "On video" applies the voice and
  take (one undo step) and asks the player to play from the scene start with the `studio:play-from` window event.

- **Thumbnails** (`thumbnail.py`, routes in `api_growth.py`, `ThumbnailDialog.tsx`): 10 frames are rendered with
  `render_frame` from a copy of the project with captions, hook, titles and scene texts turned off, saved under
  `data/thumbnails/<project>/`. Very blurry frames are dropped, then the AI intro model picks a frame, a text
  position and 3 short texts (without a key, the sharpest frame and the hook text are used). `compose` draws the
  text with the caption renderer (*word* = highlight) and saves a 1080×1920 JPG under YouTube's 2 MB limit.
- **Hook look**: `overlays.hook.look` is `subtitles` (drawn by the caption renderer, no box, key word highlighted)
  or `box`. Missing means `box`, so older projects render as before; new hooks get `subtitles`.

## Known gaps

- Narration covers only the first enabled video scene.
- Cue frames come from evenly spaced stills, so a line can land just before a cut (for example a "driving" line
  over a celebration shot). Detecting shot changes before sampling would fix this.
- The model doesn't see a transcript of the original audio.
- Emoji in overlay text are drawn with the bundled colour emoji font (`render/raster.py`), scaled
  from its bitmap strike and baseline-aligned. Pillow here has no Raqm shaping, so ZWJ sequences
  render as their component emoji (skin-tone and VS16 modifiers are dropped) and flags as
  regional-indicator letter tiles instead of one flag glyph.
- There is no LangGraph-style resume. A failed voice job reruns, but cached takes make the rerun cheap.
