# SAKKATH

A locally-run personal AI assistant with a holographic WebGL interface. Talk or type
to it, and it reasons through an LLM, calls tools to act on your machine, speaks back,
and reacts on screen to your voice and hand gestures.

The backend is a Python asyncio service; the frontend is a Three.js scene served
straight from the backend. Every subsystem talks only through a typed event bus and a
WebSocket protocol, so any piece (STT engine, database, renderer) can be swapped
without touching the rest. See [`ARCHITECTURE.md`](ARCHITECTURE.md) for the full design.

**Repository:** [github.com/aaru5h21/SAKKATH.AI](https://github.com/aaru5h21/SAKKATH.AI) · **Install guide:** [github.com/aaru5h21/SAKKATH.AI#quick-start](https://github.com/aaru5h21/SAKKATH.AI#quick-start)

---

## Features

- **Chat reasoning loop** — transcript → memory context → LLM → tool calls →
  confirmation → execution → spoken + on-screen reply.
- **Tool calling with a safety gate** — a closed set of hand-written, argument-validated
  tools. Risk-based permission levels; dangerous actions always require explicit
  confirmation and fail closed on timeout.
- **Voice pipeline** — mic capture → energy/WebRTC VAD → wake word → local STT
  (`faster-whisper`) → reply → TTS (`pyttsx3` / `edge-tts`), with barge-in.
- **Hand tracking** — camera → MediaPipe landmarks → smoothed gesture classification
  (`pinch`, `swipe`, `fist`, …) that drives an on-screen cursor and the 3D panels.
- **Holographic UI** — WebGL core sphere, orbital rings, particle field, bloom, and an
  audio-reactive visualizer; HUD state is driven entirely by backend events.
- **Persistent memory** — SQLite store (with FTS search) for conversation history,
  facts, and preferences, filtered by a privacy policy before anything is saved.
- **Reminders** - natural-language one-off and repeating reminders in SQLite
  (`in 20 minutes`, `tomorrow at 09:30`, `weekdays at 9am`, `every 45 minutes`),
  announced in the HUD and spoken; a side panel lists, completes, snoozes and cancels
  them.
- **Computer control** - move/click/drag/scroll, type Unicode text, press key
  combinations, and open files or folders, all through validated tool calls.
- **Workspace file tools** - list/read/write/delete only inside a configured
  workspace root; path traversal and absolute escapes are rejected.
- **Shell commands** - argv-only execution (no `shell=True`) restricted to a
  configurable executable allow-list and the workspace directory.
- **Screen reading (OCR)** - read visible text or locate/click a phrase using the
  built-in Windows OCR engine (fallbacks: Tesseract, `winocr`). Always
  confirmation-gated.
- **Visual explanations** - the assistant can present structured cards, steps,
  timelines, bar charts, tables, side-by-side comparisons, flow diagrams,
  interactive multiple-choice quizzes and images in the HUD instead of long text.
  Content is normalized server-side and rendered as text, SVG or restricted
  `http(s)` images, never HTML.
- **Cursor quick ask** - `Ctrl+Shift+Space` opens a small prompt next to the mouse
  pointer from anywhere, so a question can be asked without bringing the HUD
  forward. Also available from the tray menu.
- **Tool activity HUD** - every tool call shows a category-specific animated
  indicator (input, screen, files, shell, search, memory, reminders, launch,
  visuals) with running/done/failed states.
- **Guided first run** - a three-step onboarding wizard helps store a provider key,
  discover local/remote models, pick a model and choose voice defaults.
- **Model discovery** - Settings can query any OpenAI-compatible `/models`
  endpoint (Ollama, LM Studio, vLLM, OpenAI) and populate a model picker.
- **Graceful degradation** — optional capabilities (voice, vision, search, neural TTS)
  are imported lazily; if a dependency or device is missing, the rest still runs.

## Tech stack

| Layer | Technology |
|---|---|
| Backend runtime | Python 3.12, asyncio, `websockets` |
| LLM | Any OpenAI-compatible API (Hack Club AI by default; also OpenAI, Gemini, OpenRouter, Ollama, LM Studio, …) |
| Memory | SQLite (`sqlite3`) with FTS5 |
| Voice | `sounddevice`, `faster-whisper`, `webrtcvad`, `pyttsx3` / `edge-tts` |
| Vision | OpenCV + MediaPipe Tasks (hand landmarks) |
| Screen OCR | WinRT (built-in on Windows) / `pytesseract` / `winocr` |
| OS integration | Win32 `SendInput` via `ctypes` (optional `pyautogui` fallback) |
| Frontend | Vanilla ES modules + Three.js (WebGL) |
| Protocol | JSON over WebSocket (versioned envelopes) |

## Project layout

```
Sakkath/
├── ARCHITECTURE.md        # full system design
├── backend/
│   ├── requirements.txt
│   ├── .env.example       # secrets template (copy to .env — never commit)
│   ├── config/sakkath.yaml # non-secret configuration
│   ├── sakkath/            # the package (see ARCHITECTURE.md for the module map)
│   └── tests/             # pytest unit + integration tests
└── frontend/
    ├── index.html
    ├── package.json       # three via npm; served statically by the backend
    └── src/               # ws client, event bus, scene/, shaders/, audio/, hand/
```

## Download

SAKKATH is currently distributed as source code (no prebuilt installer or app bundle yet).

**Install from GitHub:** follow the maintained [installation instructions](https://github.com/aaru5h21/SAKKATH.AI#quick-start), or use the short version below. Share `https://github.com/aaru5h21/SAKKATH.AI#quick-start` with anyone who needs setup steps.

- **Download ZIP (no Git required):** open the [repository](https://github.com/aaru5h21/SAKKATH.AI), click **Code → Download ZIP**, then extract the folder.
- **Clone with Git** (recommended if you want to pull updates):
  ```bash
  git clone https://github.com/aaru5h21/SAKKATH.AI.git
  cd SAKKATH.AI
  ```
- **Releases:** check [GitHub Releases](https://github.com/aaru5h21/SAKKATH.AI/releases) for any future packaged downloads.

After downloading, continue with [Requirements](#requirements-details) and [Quick start](#quick-start). `backend/models/hand_landmarker.task` is included for hand tracking. You can also run from the repo root with `python run_sakkath.py` after installing dependencies.

## Requirements
<a id="requirements-details"></a>

- **Python 3.11+** (developed on 3.12)
- **Node.js 18+** — only to install Three.js locally and to run the frontend tests
- A microphone and/or webcam are optional; the app runs without them

## Quick start

```bash
# 1. Backend: create a virtual environment and install dependencies
cd backend
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
# source .venv/bin/activate

pip install -r requirements.txt

# 2. Configure secrets
copy .env.example .env        # Windows  (cp on macOS/Linux)
#   then edit .env and set HACKCLUB_API_KEY (or point llm.base_url at another provider)

# 3. Install the frontend dependency (served from frontend/node_modules)
cd ../frontend
npm install
cd ../backend

# 4. Run
python -m sakkath
```

Alternatively, after steps 1–3, run from the repository root:

```bash
python run_sakkath.py
```

Then open **http://127.0.0.1:8765/** in your browser. The backend serves the frontend
and the WebSocket endpoint (`/ws`) on the same port. Three.js is installed by npm and
served from `frontend/node_modules`; re-run `npm install` after dependency changes. To update a Git clone later, run `git pull` and repeat dependency install steps if needed.

Frontend tests use the same local install:

```bash
cd frontend
npm test          # node --test
```

## Using the interface

- **Send** — type a message and press Enter (or click send). The core shows
  `Processing.` while thinking and the reply under the status line.
- **MIC** — toggles the voice pipeline (push-to-talk while armed). First activation may
  take a while as speech models load; the button shows `MIC …` until ready.
- **CAM** — toggles the camera and hand tracking. Show a hand to move the cursor;
  pinch to click, swipe to switch panels.
- **Confirmations** — high-risk tool calls pop a confirmation card; approve or deny.
- **First run** — the onboarding wizard opens automatically until completed or
  skipped. Clear the `sakkath.onboarded.v1` localStorage key to see it again.
- **Global hotkeys** — `Ctrl+Alt+Space` push-to-talk, `Ctrl+Shift+Space` quick ask
  at the cursor, `Ctrl+Alt+A` ask about a screen area, `Ctrl+Alt+X` stop,
  `Ctrl+Alt+S` show/hide the interface.
  Bindings are editable in `ui.hotkeys` and require a restart.

## Configuration

Configuration is layered, later sources winning:

```
built-in defaults  →  backend/config/sakkath.yaml  →  SAKKATH_* env vars  →  CLI flags
```

Secrets are **only** read from the environment (`.env` is loaded automatically and must
never be committed). Common settings:

| Variable | Purpose |
|---|---|
| `HACKCLUB_API_KEY` | LLM key (default provider is Hack Club AI, OpenAI-compatible) |
| `API_KEY_NVIDIA` | Alternate LLM key - set `llm.base_url` + `llm.api_key_env` to match |
| `OPENAI_API_KEY` / `GEMINI_API_KEY` / `OPENROUTER_API_KEY` | Alternate LLM keys — set `llm.base_url` + `llm.api_key_env` in `config/sakkath.yaml` to match |
| `SAKKATH_API_TOKEN` | Required when binding to a non-loopback host |
| `BRAVE_SEARCH_API_KEY` | Optional — only if `tools.search_provider` is `brave` |
| `SAKKATH_SERVER__PORT` | e.g. override the port (double underscore = nested key) |

Browser WebSockets are same-origin by default. Add extra origins with
`security.allowed_origins` in `config/sakkath.yaml`, for example
`["https://hud.example"]`. Remote `shutdown` commands stay disabled unless
`security.allow_remote_shutdown: true`; local Ctrl+C always works. Unauthenticated
sockets are closed after `server.auth_timeout_s` seconds.

CLI flags:

```
python -m sakkath --help
python -m sakkath --port 9000 --log-level DEBUG
python -m sakkath --no-voice --no-vision
python -m sakkath --print-config     # resolved config, secrets redacted
python -m sakkath --list-tools
```

Reminder, tool-family, workspace and OCR settings live in
`backend/config/sakkath.yaml`:

```yaml
reminders:
  enabled: true
  check_interval_s: 1.0
  announce: true
  path: ""                  # empty -> backend/data/reminders.db

tools:
  computer_control: true
  file_ops: true
  shell_commands: true
  screen_vision: true
  command_allowlist: [python, node, npm, git, where, echo]
  max_read_bytes: 200000
  max_write_bytes: 1000000

vision:
  ocr_engine: auto          # auto | winrt | winocr | pytesseract | none
  ocr_language: ""          # empty = Windows user profile languages
  ocr_timeout_s: 20

security:
  workspace_root: ""        # empty -> <home>/SakkathWorkspace
```

On Windows 10/11 the built-in OCR engine needs no extra packages. Install the
*optional* commented dependencies in `requirements.txt` (`pytesseract` +
Tesseract, or `winocr`) only if you want fallbacks.

## Tools

Tools are opt-in, hand-written functions — no `eval`, no `exec`, no arbitrary shell.
Execution is `schema validation → permission gate → confirmation gate → timeout-wrapped
run → structured result`.

Core: `open_application`, `open_website`, `search_web`, `take_screenshot`,
`get_system_information`, `control_media`, `move_mouse`, `click`, `scroll`,
`type_text`, `press_keys`, `drag`, `open_path`, `show_visual`, `clear_visual`.

File, shell and screen families: `list_files`, `read_file`, `write_file`,
`delete_file`, `make_directory`, `run_command`, `look_at_screen`,
`find_text_on_screen`, `click_text_on_screen`.

Each family can be disabled in `config/sakkath.yaml` with
`tools.computer_control`, `tools.file_ops`, `tools.shell_commands` and
`tools.screen_vision`. `run_command` additionally checks
`tools.command_allowlist`; file tools are confined to `security.workspace_root`.

Reminders are exposed both to the LLM (`create_reminder`, `list_reminders`,
`cancel_reminder`, `snooze_reminder`, `complete_reminder`) and to the HUD over
WebSocket (`reminder.create`, `reminders.list`, ...). Adding a tool is still a
single file in `backend/sakkath/tools/builtin/` plus a `register(registry)` call.

## Testing

```bash
# Backend (unit + integration)
cd backend
python -m pytest -q

# Frontend (pure logic: smoothing, protocol, audio-reactive math)
cd frontend
npm test
```

Hardware-dependent tests (mic/camera) are marked `@pytest.mark.device` and skipped by
default.

## Security model

1. No `eval`/`exec`/generated code — a fixed tool set with validated arguments only.
2. Secrets live in the environment and are redacted from logs and `--print-config`.
3. Loopback binding by default; a non-local host requires `SAKKATH_API_TOKEN`.
   Browser origins are same-origin by default with an optional allowlist, and
   unauthenticated sockets are closed after the auth timeout.
4. Confirmation is required for `DANGEROUS` tools and for `SYSTEM` tools at or above
   the configured risk threshold; confirmations are bound to the requesting client
   and fail closed on timeout.
5. URL schemes restricted to `http`/`https`; optional domain blocklist.
6. File tools are confined to a configured workspace root; `run_command` has no
   shell, uses an argv list, and only launches executables on
   `tools.command_allowlist` inside the workspace.
7. Memory policy filters secrets before persistence; internals never leak to the client.
8. Remote shutdown is disabled unless explicitly enabled in configuration.

## License

[MIT](LICENSE) © 2026 aaru5h21
