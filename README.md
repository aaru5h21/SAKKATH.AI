# JARVIS

A locally-run personal AI assistant with a holographic WebGL interface. Talk or type
to it, and it reasons through an LLM, calls tools to act on your machine, speaks back,
and reacts on screen to your voice and hand gestures.

The backend is a Python asyncio service; the frontend is a Three.js scene served
straight from the backend. Every subsystem talks only through a typed event bus and a
WebSocket protocol, so any piece (STT engine, database, renderer) can be swapped
without touching the rest. See [`ARCHITECTURE.md`](ARCHITECTURE.md) for the full design.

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
| Frontend | Vanilla ES modules + Three.js (WebGL) |
| Protocol | JSON over WebSocket (versioned envelopes) |

## Project layout

```
Jarvis/
├── ARCHITECTURE.md        # full system design
├── backend/
│   ├── requirements.txt
│   ├── .env.example       # secrets template (copy to .env — never commit)
│   ├── config/jarvis.yaml # non-secret configuration
│   ├── jarvis/            # the package (see ARCHITECTURE.md for the module map)
│   └── tests/             # pytest unit + integration tests
└── frontend/
    ├── index.html
    ├── package.json       # three via npm; served statically by the backend
    └── src/               # ws client, event bus, scene/, shaders/, audio/, hand/
```

## Requirements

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
python -m jarvis
```

Then open **http://127.0.0.1:8765/** in your browser. The backend serves the frontend
and the WebSocket endpoint (`/ws`) on the same port. Three.js is installed by npm and
served from `frontend/node_modules`; re-run `npm install` after dependency changes.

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

## Configuration

Configuration is layered, later sources winning:

```
built-in defaults  →  backend/config/jarvis.yaml  →  JARVIS_* env vars  →  CLI flags
```

Secrets are **only** read from the environment (`.env` is loaded automatically and must
never be committed). Common settings:

| Variable | Purpose |
|---|---|
| `HACKCLUB_API_KEY` | LLM key (default provider is Hack Club AI, OpenAI-compatible) |
| `API_KEY_NVIDIA` | Alternate LLM key - set `llm.base_url` + `llm.api_key_env` to match |
| `OPENAI_API_KEY` / `GEMINI_API_KEY` / `OPENROUTER_API_KEY` | Alternate LLM keys — set `llm.base_url` + `llm.api_key_env` in `config/jarvis.yaml` to match |
| `JARVIS_API_TOKEN` | Required when binding to a non-loopback host |
| `BRAVE_SEARCH_API_KEY` | Optional — only if `tools.search_provider` is `brave` |
| `JARVIS_SERVER__PORT` | e.g. override the port (double underscore = nested key) |

Browser WebSockets are same-origin by default. Add extra origins with
`security.allowed_origins` in `config/jarvis.yaml`, for example
`["https://hud.example"]`. Remote `shutdown` commands stay disabled unless
`security.allow_remote_shutdown: true`; local Ctrl+C always works. Unauthenticated
sockets are closed after `server.auth_timeout_s` seconds.

CLI flags:

```
python -m jarvis --help
python -m jarvis --port 9000 --log-level DEBUG
python -m jarvis --no-voice --no-vision
python -m jarvis --print-config     # resolved config, secrets redacted
python -m jarvis --list-tools
```

## Tools

Tools are opt-in, hand-written functions — no `eval`, no `exec`, no arbitrary shell.
Execution is `schema validation → permission gate → confirmation gate → timeout-wrapped
run → structured result`.

Included: `open_application`, `open_website`, `search_web`, `take_screenshot`,
`get_system_information`, `control_media`. Adding one is a single file in
`backend/jarvis/tools/builtin/` plus a `register(registry)` call.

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
3. Loopback binding by default; a non-local host requires `JARVIS_API_TOKEN`.
   Browser origins are same-origin by default with an optional allowlist, and
   unauthenticated sockets are closed after the auth timeout.
4. Confirmation is required for `DANGEROUS` tools and for `SYSTEM` tools at or above
   the configured risk threshold; confirmations are bound to the requesting client
   and fail closed on timeout.
5. URL schemes restricted to `http`/`https`; optional domain blocklist.
6. File-adjacent tools are confined to a configured workspace root.
7. Memory policy filters secrets before persistence; internals never leak to the client.
8. Remote shutdown is disabled unless explicitly enabled in configuration.

## License

[MIT](LICENSE) © 2026 aaru5h21
