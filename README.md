# Shorts Studio

A local-first YouTube Shorts studio for one creator: bring in footage, frame it vertically, preview it, and export
a 1080×1920 MP4. One versioned JSON project format, one FFmpeg render pipeline, no GPU or API keys needed.

The studio supports rankings, per-scene voice takes, looping gameplay, captions, music ducking, and mixed formats.
See `docs/phase-0/` for the design and `docs/phase-1/README.md` and `docs/phase-2/README.md` for earlier verification.

## Quick start

Needs **Python 3.11+**, **Node.js 18+**, and **FFmpeg** (`ffmpeg` and `ffprobe` on `PATH`).

### macOS / Linux

1. Install prerequisites (on macOS with Homebrew):
   ```bash
   brew install python@3.11 node ffmpeg
   ```
2. One-time setup (creates `.venv`, installs the backend, and builds the frontend):
   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pip install --upgrade pip
   .venv/bin/python -m pip install -e ".[dev]"

   cd frontend
   npm ci
   npm run build
   cd ..
   ```
3. Start the app:
   ```bash
   .venv/bin/python -m shorts_studio
   ```

### Windows

Needs FFmpeg (`winget install Gyan.FFmpeg`):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
.venv\Scripts\python -m shorts_studio
```

### Runtime options & development

- Opens automatically at `http://127.0.0.1:17860/` and stores everything in `data/` (set `SHORTS_STUDIO_DATA` to move it).
- Optional CLI flags:
  - `--no-browser` — start the server without opening a browser tab
  - `--port <PORT>` — listen on a custom port instead of `17860`
- **Frontend development (hot reload):** run `.venv/bin/python -m shorts_studio --no-browser` in one terminal and `cd frontend && npm run dev` in another. Remember to run `npm run build` in `frontend/` after UI changes so the backend serves the updated `frontend/dist/`.

## URL imports and optional AI

- **New short** imports public YouTube videos and Instagram Reels into editable scenes. Add a gameplay link to use a split-screen or picture-in-picture layout. Each foreground scene starts with the full source duration and can be trimmed in the editor.
- **Gameplay library** accepts a public YouTube, Reel, direct MP4, or direct WebM link and saves the video under `data/gameplay/`. The importer accepts individual videos up to 512 MiB. Sites may restrict downloads for some links.
- **AI settings** lets you save an OpenCode Go key and writing model, and an ElevenLabs key, voice model, and speaker. Keys are written to `data/.env` on this computer. Existing projects keep the voice choices saved in their documents.
- **Local files & scripts → From a topic** sends the topic to your chosen OpenCode Go model and returns an editable narration draft. In the editor, use **Voice** to choose ElevenLabs and generate takes with caption timings. Local editing and rendering remain available without either key.
- **Local voice (free, no key)** speaks narration with Qwen3-TTS on this computer and times each word with Whisper. Install it with `.venv/bin/python -m pip install -e '.[local-voice]'`, then pick **Local voice** in **AI intro voiceover** or a scene's **Agent** list. The first take downloads about 5 GB of models and loads them in roughly 30 seconds. After that, a line takes a few seconds on Apple silicon. Ryan and Aiden are the native English speakers.
- **Activity** shows recent jobs, their timestamped checkpoints, and any error messages. Open a completed draft, project, or downloaded gameplay from its job. The app asks you to confirm rights at export when the project uses downloaded footage.

## Tests

### macOS / Linux

```bash
.venv/bin/python -m pytest                 # backend, including real FFmpeg renders
cd frontend && npm test && npm run typecheck && cd ..
```

### Windows

```powershell
.venv\Scripts\python -m pytest                 # backend, including real FFmpeg renders
cd frontend; npm test; npm run typecheck       # frontend
.venv\Scripts\python scripts\ui_e2e.py         # Phase 1 browser walk-through (pip install -e ".[ui-test]", needs Edge)
.venv\Scripts\python scripts\ui_e2e_p2.py      # Phase 2 browser walk-through
.venv\Scripts\python scripts\phase1_samples.py # sample renders into test-output\phase-1\samples
.venv\Scripts\python scripts\phase2_samples.py # sample renders into test-output\phase-2\samples
```

## Inspect a Shorts narration run

The AI intro dialog requests a JSON beat plan. Each beat contains its role, a numbered source frame,
a visible cue, a spoken line and optional caption emphasis. The app resolves each frame number to
source seconds. See [an illustrative story plan](docs/examples/shorts-story-plan.json).

The local file `data/logs/opencode-api.jsonl` contains raw OpenCode requests and replies alongside
workflow events. To inspect the latest run from the project directory:

```sh
tail -f data/logs/opencode-api.jsonl | jq --unbuffered 'select(.event != null)'
```

Use `project_id` to follow a project and `draft_job_id` on a voice fit event to find its plan.
A `narration_plan` contains sampled source times and the validated script. A `narration_fit`
contains the measured window, word times relative to the take, and the timing method. Overlong
takes can include a suggested rewrite request. New structured drafts voice each line separately. Each later line starts at its visual cue adjusted for playback speed. A line that overruns its window gets one rewrite and synthesis retry. Search for `beat_fit` to inspect the attempted scripts and durations. A `render_verification` contains export checks and
scene-relative caption intervals. Add each scene's start time to locate a cue in the exported video.

## License

MIT. Portions adapted from PurffleShorts (MIT); bundled fonts Anton and Inter (SIL OFL 1.1); see
`THIRD_PARTY_NOTICES.md`.
