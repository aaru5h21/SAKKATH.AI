# SAKKATH — System Architecture

Python async backend + Three.js/WebGL frontend. Every subsystem is an isolated module
that talks only through a typed **event bus** and a **WebSocket protocol**. Any module can
be replaced (different STT engine, different DB, different renderer) without touching
the others.

---

## 1. Folder structure

```
Sakkath/
├── ARCHITECTURE.md                 # this document
├── README.md                       # how to run
├── backend/
│   ├── requirements.txt
│   ├── .env.example                # secrets template (never committed)
│   ├── config/
│   │   └── sakkath.yaml             # non-secret configuration
│   ├── sakkath/
│   │   ├── __main__.py             # python -m sakkath
│   │   ├── app.py                  # composition root: builds & wires everything
│   │   ├── config.py               # layered config (yaml < env < cli)
│   │   ├── logging_setup.py        # structured JSON logs
│   │   ├── errors.py               # exception hierarchy
│   │   ├── events/
│   │   │   ├── bus.py              # async pub/sub event bus
│   │   │   └── types.py            # Event envelope + topic constants
│   │   ├── transport/
│   │   │   ├── protocol.py         # WS message schema, encode/decode
│   │   │   └── server.py           # websockets server, client registry, auth
│   │   ├── tools/
│   │   │   ├── types.py            # ToolSpec, PermissionLevel, ToolResult
│   │   │   ├── registry.py         # registration, lookup, schema export
│   │   │   ├── executor.py         # validation, permission gate, confirmation, timeout
│   │   │   └── builtin/            # explicit, argument-validated tools
│   │   ├── llm/
│   │   │   ├── base.py             # LLMProvider ABC, ToolCall, ChatMessage
│   │   │   └── openai_compat.py    # OpenAI-compatible API (OpenAI/Ollama/LM Studio)
│   │   ├── memory/
│   │   │   ├── base.py             # MemoryStore ABC (replaceable backend)
│   │   │   ├── sqlite_store.py     # SQLite implementation
│   │   │   ├── policy.py           # what may be stored (redaction rules)
│   │   │   └── manager.py          # MemoryManager: context, search, save, delete
│   │   ├── voice/
│   │   │   ├── audio.py            # frame types, ring buffer, device I/O (optional deps)
│   │   │   ├── vad.py              # energy VAD (always) + webrtcvad (optional)
│   │   │   ├── wake.py             # wake-word detection
│   │   │   ├── stt.py              # STTProvider interface + implementations
│   │   │   ├── tts.py              # TTSProvider interface + implementations
│   │   │   └── pipeline.py         # microphone→VAD→STT→agent→TTS state machine
│   │   ├── vision/
│   │   │   └── gestures/
│   │   │       ├── landmarks.py    # geometry helpers over 21-point hands
│   │   │       ├── classifier.py   # landmarks → high-level gesture (pure, testable)
│   │   │       ├── smoothing.py    # EMA filters + debounce windows
│   │   │       └── controller.py   # capture loop → gesture events on the bus
│   │   └── agent/
│   │       └── orchestrator.py     # the reasoning loop (transcript→LLM→tool→reply)
│   └── tests/                      # unit tests (pytest)
└── frontend/
    ├── index.html
    ├── package.json                # three via npm, served statically
    └── src/
        ├── main.js                 # bootstrap
        ├── core/                   # ws client, event bus, state machine, protocol
        ├── scene/                  # SceneManager, CoreSphere, rings, particles, panels, bloom
        ├── shaders/                # GLSL as JS template strings
        ├── audio/                  # AudioReactiveController
        └── hand/                   # cursor smoothing + gesture→UI bridge
```

---

Computer-control additions: `system/` (Win32 `SendInput` desktop control,
workspace path confinement, shell-free process runner), `reminders/` (parser,
SQLite store, manager, scheduler, LLM tools), and `vision/ocr.py` with the
bundled `win_ocr.ps1` WinRT engine. The screen-reading tools live in
`tools/builtin/screen_vision.py`; file/control/shell tools are siblings.
Structured HUD explanations live in `visuals/` (payload normalization,
`show_visual`/`clear_visual`, `ui.visual` events).

## 2. Module responsibilities

| Module | Responsibility | Depends on |
|---|---|---|
| `config` | Load yaml + env + defaults into a validated `Settings` object. Secrets **only** from env. | — |
| `logging_setup` | JSON structured logs, per-module loggers, correlation ids. | config |
| `events.bus` | Async topic pub/sub, wildcards, sync+async handlers, error isolation. | — |
| `transport` | WebSocket server, client registry, token auth, encode/decode of protocol frames, broadcasts bus events to clients. | events, config |
| `tools` | Tool registration, JSON-schema arg validation, permission levels, confirmation flow, timeouts, sandboxed execution. | events, config |
| `llm` | Abstract provider. Chat + tool-calling. No memory access — memory is injected as context by the orchestrator. | config |
| `memory` | Persistence of conversations, preferences, explicit facts. Search + deletion. Privacy policy decides what is stored. | config |
| `reminders` | Natural-language parsing, SQLite persistence, scheduling, LLM tools (`create_reminder`, `list_reminders`, `cancel_reminder`, `snooze_reminder`, `complete_reminder`) and `reminder.*` bus events. | events, config |
| `visuals` | Normalizes structured `show_visual` calls (cards, steps, timelines, bars, tables, comparisons, formulas, node/edge diagrams, multiple-choice quizzes, restricted `http(s)` images) and publishes `ui.visual`; the HUD renders safe DOM, inline SVG and images. | events, tools |
| `system` | Desktop `SendInput` (mouse/keys/Unicode text), workspace-confined path resolution, and argv-only allow-listed process execution. | config, tools |
| `vision.ocr` | Screen OCR with provider fallback (WinRT on Windows, then pytesseract, then winocr) returning lines/words in image pixels. | config |
| `voice` | Capture, VAD, wake word, STT, TTS, playback, audio analysis, state transitions. | events, agent |
| `vision` | Camera frames → MediaPipe landmarks → smoothed gesture events. Never acts on system directly. | events |
| `agent.orchestrator` | Single reasoning loop: transcript → memory context → LLM → tool calls → confirmation → execution → response → TTS + frontend. | llm, memory, tools, events |
| `scene` (frontend) | Rendering only. Reads state/audio/hand inputs, never decides logic. | core |
| `audio/AudioReactiveController` | Normalized audio → smoothed visual parameters. | core |
| `hand/` | Backend landmarks → NDC cursor → smoothed screen cursor → drag/swipe/panel logic. | core |

**Loose coupling rule:** modules expose an ABC or a small façade and communicate via
`EventBus.publish(...)`. No module imports another module's internals; the composition
root (`app.py`) is the only place that knows everyone.

---

## 3. Frontend ↔ backend communication protocol

Transport: **JSON over WebSocket**, one connection per device, `ws://host:8765/ws`.

### Envelope

```json
{
  "v": 1,
  "type": "event | command | result | error | hello | ping | pong",
  "id": "uuid",              // correlates command → result/error
  "topic": "assistant.state", // for event/result
  "ts": 1726000000.123,
  "data": { }
}
```

### Server → client (event topics)

| Topic | Payload |
|---|---|
| `hello` | `{server, protocol_version, client_id, authed, token_required, capabilities[]}` |
| `system.snapshot` | `{assistant_state, tools[] (name, description, permission, risk), voice, vision, llm, port}` |
| `system.startup` | `{tools: string[], voice: bool, vision: bool, llm, port}` |
| `system.error` | `{message, ...}` |
| `assistant.state` | `{state: IDLE\|LISTENING\|THINKING\|SPEAKING\|EXECUTING\|ERROR}` |
| `assistant.transcript` | `{role: user\|assistant, text, final: bool, error?}` |
| `chat.response` | `{text, source, duration_s, error?}` |
| `tool.pending` | `{call_id, tool, args, risk, permission, description, client_id}` ? needs confirmation |
| `tool.status` | `{call_id, status: running\|ok\|failed\|denied, result?, error?}` |
| `audio.frame` | `{rms, bands[8], beat, beat_detected, volume}` normalized 0..1 |
| `gesture.event` | `{name, data}` e.g. `PINCH_START`, `SWIPE_LEFT`, `FIST_END` |
| `hand.cursor` | `{x, y, raw_x, raw_y, confidence, pinching, handedness}` ? NDC coords -1..1, smoothed server-side |
| `voice.state` | `{state, available?, reason?}` |
| `camera.state` | `{state, available, reason?}` |
| `ui.visual` | `{action: show\|clear, id, kind, title, subtitle, ttl_s, ...kind fields}` |
| `ui.quick_ask` | `{source}` ? opens the cursor-adjacent desktop prompt; resulting text becomes `chat.request` with source `quick_ask` |
| `log` | `{ts, level, logger, msg, ...}` (WARNING+ dev mirror) |

Error replies to commands use a frame of `type: "error"`; there is no separate
broadcast `error` topic.

### Client → server (commands)

| Topic | Payload | Reply |
|---|---|---|
| `auth` | `{token}` | `{ok: true}` |
| `chat.submit` | `{text, source: text\|voice}` | `{accepted, correlation_id}`; results arrive as events |
| `reminders.list` | `{status?: pending\|done\|cancelled\|all, limit?}` | `{reminders[]}` |
| `reminder.create` | `{text, when?, due_ts?, repeat?, time_of_day?, interval_minutes?}` | `{reminder}` |
| `reminder.cancel` | `{id}` | `{id, cancelled: true}` |
| `reminder.complete` | `{id}` | `{id, completed: true}` |
| `reminder.snooze` | `{id, minutes?}` | `{reminder}` |
| `tool.confirm` | `{call_id, approved: bool}` | `{call_id, approved}`; only the owning client can decide |
| `tools.list` | `{}` | `{tools[]}` |
| `models.list` | `{base_url?}` | `{ok, models[], base_url, current?, error?}` from the provider's `/models` |
| `tool.invoke` | `{name, args}` | READ-only tool result; higher permissions are rejected |
| `voice.toggle` | `{on: bool}` | `{accepted: true}` |
| `vision.toggle` | `{on: bool}` | `{accepted: true}` |
| `ui.cursor` | `{x, y}` (fallback pointer) | `{}` |
| `audio.subscribe` | `{on: bool}` | `{on}`; controls `audio.frame` stream |
| `state.get` | `{}` | the current `system.snapshot` payload |
| `shutdown` | `{}` | graceful shutdown; disabled unless `security.allow_remote_shutdown` |

The frontend also sends `type: "ping"` frames every five seconds; the server replies
with `type: "pong"` carrying the same `id`, which drives the HUD latency readout.

### Auth
`SAKKATH_API_TOKEN` env var. If set, the first command must be `auth`. The same token
may be passed as `?token=` for browser convenience. Without a token configured the
server permits only loopback bindings (`127.0.0.1`, `localhost`, `::1`). Unauthenticated
sockets are closed after `server.auth_timeout_s`. Browser `Origin` headers must be
same-origin or listed in `security.allowed_origins`; non-browser clients without an
`Origin` header are allowed.

---

## 4. Data flow

### Text: "open Chrome"
```
browser ──chat.submit──▶ WS server ──event: chat.request──▶ Orchestrator
  Orchestrator: memory.recent_context()
  Orchestrator: state THINKING  ──assistant.state──▶ frontend (sphere = THINKING)
  Orchestrator: LLM.chat(messages, tools=schemas)
  LLM returns tool_call(open_application, {app:"chrome"})
  Orchestrator: registry.validate → executor.permission_gate
      risk HIGH → publish tool.pending → wait tool.confirm(approved)
  executor.run(timeout) → ToolResult
  Orchestrator: memory.append(user/assistant/tool turns)
  Orchestrator: state SPEAKING → TTS synth → playback
        └── audio.analysis frames ──audio.frame──▶ AudioReactiveController
  Orchestrator: state IDLE
```

### Voice
```
mic ─▶ VAD(speech segments) ─▶ wake-word gate ─▶ STT ─▶ [same as above]
                                        └ barge-in: user speech while SPEAKING → cancel TTS, state LISTENING
```

### Gestures
```
camera ─▶ MediaPipe ─▶ landmarks ─▶ classifier(pure) ─▶ smoothing/debounce
   ──gesture.event / hand.cursor──▶ WS ─▶ GestureUIBridge (cursor/pinch/drag/swipe/panels)
```

---

## 5. Event system

- `EventBus.publish(topic, data, source)` awaits matching handlers; use
  `publish_soon(...)` for fire-and-forget work.
- `subscribe("tool.*", handler)` uses glob wildcards; exact matches are ordered first.
- Handlers may be sync or async; exceptions are caught, logged, never break the bus.
- `request(topic, data, timeout)` is available for request/reply. Tool confirmations
  instead resolve a dedicated future when `tool.confirmed` arrives.
- Every module receives the bus at construction — it is the *only* cross-module channel
  besides the orchestrator's direct façade calls.

Topics are namespaced: `chat.*`, `assistant.*`, `tool.*`, `memory.*`, `voice.*`,
`gesture.*`, `hand.*`, `system.*`, `audio.*`, `ui.*`, `reminder.*`. Reminder
events are `reminder.created`, `reminder.fired`, `reminder.cancelled`,
`reminder.snoozed` and `reminder.list`; `reminder.fired` is consumed by the
orchestrator to announce the reminder in the HUD and through TTS.

---

## 6. Tool / plugin architecture

```python
ToolSpec(
  name="open_application",
  description="...",
  parameters={JSON Schema},          # strict, additionalProperties: false
  permission=PermissionLevel.SYSTEM, # READ | SYSTEM | DANGEROUS
  requires_confirmation=None,        # None = derive from permission/risk; bool overrides
  timeout_s=15.0,
  handler=async fn(args, ctx) -> ToolResult,
)
```

Execution pipeline: `schema validation → permission gate → confirmation gate →
timeout-wrapped run → structured ToolResult(ok/data/error) → event log`.

**Hard rules**
- No `eval`, no `exec`, no generated Python, no arbitrary shell. Every tool is a
  hand-written function with a closed argument set.
- `PermissionLevel.DANGEROUS` tools always require explicit confirmation. `SYSTEM`
  tools also require confirmation when their risk is at or above
  `security.auto_confirm_below_risk`.
- Confirmation is answered by the frontend (`tool.confirm`) and is bound to the
  client that initiated the request; it expires after N seconds (fail-closed -> denied).
- Adding a tool = one file in `tools/builtin/` + `register(registry)` call.

Included tools: `open_application`, `open_website`, `search_web`, `take_screenshot`,
`get_system_information`, `control_media`, `move_mouse`, `click`, `scroll`,
`type_text`, `press_keys`, `drag`, `open_path`, `list_files`, `read_file`,
`write_file`, `delete_file`, `make_directory`, `run_command`, `look_at_screen`,
`find_text_on_screen`, `click_text_on_screen`, `show_visual`, `clear_visual`,
plus the five reminder tools.

Tool families are gated by `tools.computer_control`, `tools.file_ops`,
`tools.shell_commands` and `tools.screen_vision`. File tools resolve through
`system/paths.py` and cannot escape `security.workspace_root`; `run_command`
uses an argv list (never a shell), requires confirmation, and only resolves
executables on `tools.command_allowlist`.

---

## 7. Security model

1. **No shell/eval.** Fixed tool set with validated args only.
2. **Secrets in env** (`.env`), never in yaml, never logged (config redacts keys).
3. **Network binding**: localhost by default; non-loopback requires `SAKKATH_API_TOKEN`.
   Browser origins are same-origin plus `security.allowed_origins`; unauthenticated
   sockets are closed after `server.auth_timeout_s`; remote shutdown is off by default.
4. **Confirmation**: `DANGEROUS` tools always need confirmation; `SYSTEM` tools need
   it when their risk reaches the configured threshold. Decisions are bound to the
   initiating client.
5. **URL allow/deny** for `open_website` (scheme `http/https` only, optional blocklist).
6. **Path confinement** for file tools under a configured workspace root. Shell
   execution is argv-only (no `shell=True`), allow-listed, confirmation-gated and
   runs with the workspace as its working directory. Screen OCR is always
   confirmation-gated because the screen may contain private data.
7. **Memory privacy**: `policy.py` filters secrets (cards, keys, emails patterns)
   before persistence; sensitive turns are stored only if `memory.store_sensitive`
   is explicitly enabled.
8. **Graceful failure**: tool errors return structured messages; internals never leak
   stack traces to the frontend (full detail goes to logs).

---

## 8. Memory architecture

`MemoryManager` (façade) → `MemoryStore` (ABC) → `SQLiteMemoryStore` today.

Tables: `messages` (role, content, session, ts), `facts` (explicitly saved,
with tags), and `preferences` (key/value). FTS5 indexes message content.

- **Short-term**: last N turns fetched for prompt context (`recent_context()`).
- **Long-term**: explicit facts/preferences only — nothing is auto-promoted.
- **Retention**: `memory.retention_days`; `purge_older_than()` and
  `delete_conversation()`.
- Retrieval is a plain function returning text blocks; the LLM module never touches
  the database — the orchestrator injects retrieved context into the prompt.

---

## 9. Configuration system

Layered (later overrides earlier): built-in defaults → `config/sakkath.yaml` →
environment variables (`SAKKATH_*`, secrets like `OPENAI_API_KEY`) → CLI flags.
Validated by pydantic; startup fails fast on invalid config.

Sections: `server`, `llm`, `memory`, `reminders`, `tools`, `voice`, `vision`,
`ui`, `logging`, `security`. The new `reminders` block controls enablement,
SQLite path, tick interval and announcement; `tools` adds the four family flags,
command allow-list and read/write caps; `vision` adds `ocr_engine`,
`ocr_language` and `ocr_timeout_s`.

---

## 10. Logging system

- `logging_setup.configure()` → JSON lines to `logs/sakkath.jsonl` + colored console.
- Fields: `ts, level, logger, msg, module, correlation_id, extra`.
- Correlation id per user request (`chat.submit` id) propagated through the whole flow
  so one utterance can be traced end to end.
- `log` events mirror WARNING+ records to the frontend HUD when
  `ui.mirror_to_client_logging` is enabled.
- Never log secrets or raw audio.

---

## 11. Testing strategy

- **Unit** (fast, no network/device): event bus, protocol encode/decode, schema
  validation, permission/confirmation gates, gesture classifier + debounce, memory
  store (tmp SQLite), audio smoothing, config layering.
- **Fakes in tests only**: `FakeLLM` returning scripted tool calls; in-memory `MemoryStore`.
- **Integration**: orchestrator end-to-end with FakeLLM + temp store + recording tools
  asserting the whole "open Chrome" sequence of events, reminder announcement and
  reminder context injection.
- **New subsystems**: reminder parser/store/scheduler, path confinement, argv
  validation and process execution, file tools (including traversal rejection),
  OCR box math, and per-family tool registration.
- **Frontend**: pure-logic modules (smoothing, protocol, AudioReactiveController math)
  are dependency-light and testable in Node (`node --test`); rendering verified manually.
- **Optional hardware tests** (mic/camera) are marked `@pytest.mark.device` and skipped
  by default.
- Run: `python -m pytest backend/tests -q`.
