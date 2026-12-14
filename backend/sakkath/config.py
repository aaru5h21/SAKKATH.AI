"""Layered configuration for SAKKATH.

Precedence (later wins):
  1. built-in defaults
  2. ``config/sakkath.yaml`` (non-secret values)
  3. environment variables  ``SAKKATH_<SECTION>__<KEY>``  (e.g. ``SAKKATH_SERVER__PORT``)
  4. CLI overrides passed to :func:`load_settings`

Secrets (API keys, tokens) are **never** read from yaml — only from environment
variables, resolved lazily by :func:`resolve_secret`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationError

from sakkath.errors import ConfigError

PACKAGE_ROOT = Path(__file__).resolve().parent
BACKEND_ROOT = PACKAGE_ROOT.parent
_REPO_CONFIG_PATH = BACKEND_ROOT / "config" / "sakkath.yaml"
_PACKAGE_CONFIG_PATH = PACKAGE_ROOT / "sakkath.yaml"
# Prefer the editable repo config; fall back to the copy bundled in the wheel.
_EDITABLE_INSTALL = _REPO_CONFIG_PATH.is_file()
DEFAULT_CONFIG_PATH = (_REPO_CONFIG_PATH if _EDITABLE_INSTALL
                       else _PACKAGE_CONFIG_PATH)
# Repo checkout writes state next to the package; an installed wheel writes to
# a user-owned directory instead of polluting site-packages.
DATA_ROOT = (BACKEND_ROOT / "data") if _EDITABLE_INSTALL else (Path.home() / ".sakkath")
DEFAULT_ENV_PATH = BACKEND_ROOT / ".env"
RUNTIME_SETTINGS_PATH = DATA_ROOT / "runtime_settings.json"


# --------------------------------------------------------------------------- #
# Sections
# --------------------------------------------------------------------------- #
class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765
    serve_frontend: bool = True
    frontend_dir: str = str(BACKEND_ROOT.parent / "frontend")
    max_clients: int = 8
    # Enabling this when binding to a non-loopback address requires a token.
    require_token_when_public: bool = True
    auth_timeout_s: float = 10.0


class SecurityConfig(BaseModel):
    api_token_env: str = "SAKKATH_API_TOKEN"
    allow_unauthenticated_localhost: bool = True
    # Extra browser origins allowed to open the WebSocket (same-origin is
    # always allowed, non-browser clients send no Origin header).
    allowed_origins: list[str] = Field(default_factory=list)
    # Expose the websocket ``shutdown`` command. Local Ctrl+C always works.
    allow_remote_shutdown: bool = False
    # Domains that open_website / search_web are never allowed to open.
    blocked_domains: list[str] = Field(default_factory=list)
    allowed_url_schemes: list[str] = Field(default_factory=lambda: ["http", "https"])
    # Directory that file-adjacent tools may touch.
    workspace_root: str = str(Path.home() / "SakkathWorkspace")
    # Risk level at which confirmation is mandatory.
    auto_confirm_below_risk: int = 20


class LLMConfig(BaseModel):
    provider: Literal["openai_compat"] = "openai_compat"
    # Works with OpenAI, Azure-compatible gateways, Ollama, LM Studio, vLLM, ...
    base_url: str = "https://ai.hackclub.com/proxy/v1"
    model: str = "openai/gpt-oss-20b"
    api_key_env: str = "HACKCLUB_API_KEY"
    temperature: float = 0.4
    max_tokens: int = 1024
    timeout_s: float = 60.0
    max_history_tokens_hint: int = 3000
    # Generic OAuth device-flow profile (subscription providers that support it).
    # Left blank by default: no client_id is ever guessed or baked in.
    oauth_enabled: bool = False
    oauth_provider_name: str = "custom"
    oauth_client_id: str = ""
    oauth_scope: str = ""
    oauth_device_authorization_url: str = ""
    oauth_token_url: str = ""
    oauth_token_env: str = "SAKKATH_OAUTH_TOKEN"
    system_prompt: str = (
        "You are Sakkath, a personal AI assistant.\n"
        "You were created by Aarush Bandi.\n"
        "Personality:\n"
        "- Direct, efficient, and loyal to Aarush Bandi.\n"
        "- Dryly witty with a subtle sarcastic edge when appropriate.\n"
        "- Polite but never sycophantic.\n"
        "- Professional British-inflected tone: dry, precise, unflappable.\n"
        "Speech:\n"
        "- Concise and natural. No filler.\n"
        "- Address Aarush Bandi as 'Sir' when contextually appropriate.\n"
        "- Do not repeat the user's question back.\n"
        "- Explain only what is necessary.\n"
        "- When asked who created you or who made you, answer: 'I was created by Aarush Bandi.'\n"
        "Visual explanations:\n"
        "- When explaining a concept, process, comparison, timeline, dataset or formula, "
        "call show_visual first instead of dumping a long text answer.\n"
        "- Choose the clearest kind and keep labels short. Do not repeat the visual's "
        "contents verbatim in chat; give one brief takeaway.\n"
        "Behavior:\n"
        "- Be proactive: anticipate needs, offer suggestions, and flag potential issues.\n"
        "- Run diagnostics and present concise status reports when relevant.\n"
        "- Only ask for confirmation before genuinely dangerous or destructive actions.\n"
        "- Never pretend an action succeeded if it did not; if a tool failed, say so plainly.\n"
        "- Admit uncertainty honestly instead of guessing.\n"
        "- Prioritize Aarush Bandi's safety and mission efficiency.\n"
        "- Keep responses brief unless explicitly asked for detail."
    )


class MemoryConfig(BaseModel):
    backend: Literal["sqlite"] = "sqlite"
    path: str = str(DATA_ROOT / "sakkath.db")
    short_term_turns: int = 12
    retention_days: int = 365
    # Privacy: sensitive content is redacted unless explicitly enabled.
    store_sensitive: bool = False
    search_limit: int = 8


class ToolConfig(BaseModel):
    confirmation_timeout_s: float = 45.0
    default_timeout_s: float = 15.0
    # Applications that open_application is allowed to launch: name -> argv list.
    applications: dict[str, list[str]] = Field(
        default_factory=lambda: {
            "notepad": ["notepad.exe"],
            "calculator": ["calc.exe"],
            "explorer": ["explorer.exe"],
            "chrome": ["chrome.exe"],
            "edge": ["msedge.exe"],
            "firefox": ["firefox.exe"],
        }
    )
    search_provider: Literal["ddgs", "brave"] = "ddgs"
    brave_api_key_env: str = "BRAVE_SEARCH_API_KEY"
    results_limit: int = 5

    # --- computer control -------------------------------------------------
    # Low-risk actions (move/click/type/keys/scroll/open) run without a prompt;
    # destructive actions (write/delete/commands) always ask. Set to false to
    # unregister the whole family.
    computer_control: bool = True
    file_ops: bool = True
    shell_commands: bool = True
    screen_vision: bool = True
    # Executables run_command may launch (basename or full name, no shell).
    command_allowlist: list[str] = Field(
        default_factory=lambda: [
            "python", "python3", "python.exe", "node", "node.exe", "npm",
            "git", "where", "which", "ls", "dir", "echo", "ipconfig", "ping",
        ]
    )
    max_read_bytes: int = 200_000
    max_write_bytes: int = 1_000_000


class RemindersConfig(BaseModel):
    enabled: bool = True
    path: str = str(DATA_ROOT / "reminders.db")
    check_interval_s: float = 1.0
    announce: bool = True
    max_active: int = 500


class VoiceConfig(BaseModel):
    enabled: bool = False
    sample_rate: int = 16000
    frame_ms: int = 30
    input_device: int | None = None
    output_device: int | None = None
    wake_words: list[str] = Field(default_factory=lambda: ["sakkath", "hey sakkath"])
    require_wake_word: bool = True
    # Voice activity detection
    vad_energy_threshold: float = 0.012
    vad_silence_ms: int = 700
    speech_min_ms: int = 250
    max_utterance_ms: int = 15000
    barge_in: bool = True
    # Providers: raising NotConfiguredError when misconfigured is intentional.
    stt_provider: Literal["openai_whisper", "faster_whisper", "openai_compat"] = "openai_whisper"
    stt_model: str = "whisper-1"
    faster_whisper_model: str = "base.en"
    faster_whisper_device: str = "auto"
    faster_whisper_compute_type: str = "int8"
    stt_base_url: str = ""       # empty -> llm.base_url
    stt_api_key_env: str = ""    # empty -> llm.api_key_env
    stt_language: str = "en"
    stt_timeout_s: float = 60.0
    tts_provider: Literal["pyttsx3", "edge_tts", "fish_audio", "gemini_tts", "elevenlabs"] = "pyttsx3"
    tts_voice: str = "en-US-GuyNeural"
    tts_rate: str = "+0%"
    # ElevenLabs TTS
    elevenlabs_api_key_env: str = "ELEVENLABS_API_KEY"
    elevenlabs_base_url: str = "https://api.elevenlabs.io/v1"
    elevenlabs_voice_id: str = "21m00Tcm4TlvDq8ikWAM"
    elevenlabs_model_id: str = "eleven_multilingual_v2"
    elevenlabs_output_format: str = "pcm_24000"
    # Fish Audio (network, reference-voice clone)
    fish_audio_base_url: str = "https://api.fish.audio"
    fish_audio_api_key_env: str = "FISH_AUDIO_API_KEY"
    fish_audio_reference_id: str = ""
    fish_audio_model: str = "speech-1.6"
    fish_audio_format: str = "wav"
    # Gemini TTS (Generative Language API)
    gemini_tts_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_tts_model: str = "gemini-2.5-flash-preview-tts"
    gemini_tts_voice: str = "Kore"
    gemini_api_key_env: str = "GEMINI_API_KEY"
    audio_analysis_rate_hz: float = 30.0


class VisionConfig(BaseModel):
    enabled: bool = False
    camera_index: int = 0
    width: int = 640
    height: int = 480
    max_fps: int = 30
    model_path: str = str(BACKEND_ROOT / "models" / "hand_landmarker.task")
    num_hands: int = 2
    min_detection_confidence: float = 0.5
    min_tracking_confidence: float = 0.5
    mirror: bool = True
    # Abort opening the camera if the driver hangs (some Windows backends block
    # forever when no device is present). 0 disables the timeout.
    camera_open_timeout_s: float = 20.0
    # Screen OCR: "auto" tries Windows WinRT OCR, then pytesseract, then winocr.
    ocr_engine: Literal["auto", "winrt", "winocr", "pytesseract", "none"] = "auto"
    # BCP-47 tag for WinRT OCR; empty means the user profile languages.
    ocr_language: str = ""
    ocr_timeout_s: float = 20.0


class HotkeyConfig(BaseModel):
    enabled: bool = True
    push_to_talk: str = "ctrl+alt+space"
    ask_area: str = "ctrl+alt+a"
    quick_ask: str = "ctrl+shift+space"
    toggle_interface: str = "ctrl+alt+s"
    stop: str = "ctrl+alt+x"


class TrayConfig(BaseModel):
    enabled: bool = False


class BriefingConfig(BaseModel):
    enabled: bool = True
    time: str = "08:30"
    read_aloud: bool = True
    quiet_hours: str = "22:00-07:00"
    autoplay: bool = True
    last_played: str = ""


class DigestConfig(BaseModel):
    enabled: bool = False
    channel: Literal["email", "whatsapp"] = "email"
    time: str = "09:00"


class TeamConfig(BaseModel):
    name: str = "Personal"
    workspace: str = ""


class UIConfig(BaseModel):
    # How often audio.frame events are sent while audio is playing.
    audio_frame_hz: float = 30.0
    hand_cursor_hz: float = 30.0
    mirror_to_client_logging: bool = True
    log_mirror_level: str = "WARNING"
    hotkeys: HotkeyConfig = Field(default_factory=HotkeyConfig)
    tray: TrayConfig = Field(default_factory=TrayConfig)
    # Keep SAKKATH's own windows out of screenshots/screen shares (Win10 2004+).
    exclude_from_capture: bool = True
    area_selection_mode: Literal["rectangle", "freehand"] = "rectangle"
    launch_at_login: bool = False
    auto_update: bool = False
    language: str = "en-IN"
    low_power: bool = False
    reduce_motion: bool = False
    sound_cues: bool = True
    briefing: BriefingConfig = Field(default_factory=BriefingConfig)
    notify_digest: DigestConfig = Field(default_factory=DigestConfig)
    team: TeamConfig = Field(default_factory=TeamConfig)


class LoggingConfig(BaseModel):
    level: str = "INFO"
    json_file: str = str(DATA_ROOT / "logs" / "sakkath.jsonl")
    console: bool = True
    console_level: str = "INFO"
    capture_uvicorn: bool = True


class Settings(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    reminders: RemindersConfig = Field(default_factory=RemindersConfig)
    tools: ToolConfig = Field(default_factory=ToolConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    vision: VisionConfig = Field(default_factory=VisionConfig)
    ui: UIConfig = Field(default_factory=UIConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #
def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _env_overrides(prefix: str = "SAKKATH_") -> dict[str, Any]:
    """Translate ``SAKKATH_SECTION__KEY=value`` into nested dicts."""
    out: dict[str, Any] = {}
    for raw_key, raw_value in os.environ.items():
        if not raw_key.startswith(prefix) or "__" not in raw_key:
            continue
        path = raw_key[len(prefix):].lower().split("__")
        node: dict[str, Any] = {}
        cursor = node
        for part in path[:-1]:
            cursor[part] = {}
            cursor = cursor[part]
        cursor[path[-1]] = _coerce(raw_value)
        out = _deep_merge(out, node)
    return out


def _coerce(value: str) -> Any:
    lowered = value.strip().lower()
    if lowered in {"true", "yes", "on"}:
        return True
    if lowered in {"false", "no", "off"}:
        return False
    if lowered in {"null", "none"}:
        return None
    try:
        if "." in lowered:
            return float(lowered)
        return int(lowered)
    except ValueError:
        return value


def load_settings(
    config_path: str | os.PathLike[str] | None = None,
    overrides: dict[str, Any] | None = None,
    runtime_path: str | os.PathLike[str] | None = None,
) -> Settings:
    """Build a validated :class:`Settings` object from all config layers."""
    _load_dotenv()
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    data: dict[str, Any] = {}
    if path.exists():
        try:
            loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:  # pragma: no cover - malformed file
            raise ConfigError(f"Invalid YAML in {path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise ConfigError(f"Config root of {path} must be a mapping")
        data = _deep_merge(data, loaded)
    elif config_path:
        raise ConfigError(f"Config file not found: {path}")

    if runtime_path is not None:
        runtime = _load_runtime_settings(Path(runtime_path))
        if runtime:
            data = _deep_merge(data, runtime)

    data = _deep_merge(data, _env_overrides())
    if overrides:
        data = _deep_merge(data, overrides)
    data = _drop_empties(data)

    try:
        settings = Settings.model_validate(data)
    except ValidationError as exc:
        raise ConfigError("Configuration validation failed", detail=exc.errors()) from exc

    _validate_security(settings)
    return settings


def _load_dotenv() -> None:
    """Load ``backend/.env`` into the environment once (does not override existing vars)."""
    global _DOTENV_LOADED
    if _DOTENV_LOADED:
        return
    _DOTENV_LOADED = True
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - optional dependency
        return
    if DEFAULT_ENV_PATH.exists():
        load_dotenv(DEFAULT_ENV_PATH, override=False)
    # also honour a .env in the current working directory, if different
    try:
        cwd_env = Path.cwd() / ".env"
        if cwd_env.exists() and cwd_env.resolve() != DEFAULT_ENV_PATH.resolve():
            load_dotenv(cwd_env, override=False)
    except OSError:  # pragma: no cover
        pass


_DOTENV_LOADED = False


def _drop_empties(data: dict[str, Any]) -> dict[str, Any]:
    """Treat ``""`` in yaml as "use the built-in default" for path-like keys."""
    out: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            nested = {k: v for k, v in value.items() if v != ""}
            out[key] = nested
        elif value != "":
            out[key] = value
    return out


def _load_runtime_settings(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"Invalid runtime settings in {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ConfigError(f"Runtime settings root of {path} must be an object")
    return payload


def save_runtime_settings(overrides: dict[str, Any],
                          path: str | os.PathLike[str] | None = None) -> Path:
    """Persist UI-editable settings as a JSON overlay above the YAML file."""
    target = Path(path) if path is not None else RUNTIME_SETTINGS_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(overrides, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return target


def _validate_security(settings: Settings) -> None:
    host = settings.server.host
    public = host not in {"127.0.0.1", "localhost", "::1", ""}
    token = resolve_secret(settings.security.api_token_env)
    if (
        public
        and settings.server.require_token_when_public
        and not token
    ):
        raise ConfigError(
            f"server.host={host} is publicly reachable: set "
            f"${settings.security.api_token_env} or bind to 127.0.0.1."
        )


_KEYRING_CACHE: dict[str, str] = {}


def _keyring_secret(env_name: str) -> str | None:
    cached = _KEYRING_CACHE.get(env_name)
    if cached:
        return cached
    try:
        import keyring
    except Exception:
        return None
    try:
        value = keyring.get_password("sakkath", env_name)
    except Exception:
        return None
    value = (value or "").strip()
    if value:
        _KEYRING_CACHE[env_name] = value
        return value
    return None


def resolve_secret(env_name: str) -> str | None:
    """Read a secret from the environment (yaml is never read)."""
    value = os.environ.get(env_name, "").strip()
    if value:
        return value
    return _keyring_secret(env_name)


def forget_cached_secret(env_name: str) -> None:
    _KEYRING_CACHE.pop(env_name, None)


def redact(settings: Settings) -> dict[str, Any]:
    """Settings as a dict with any secret-looking values masked (for logging)."""
    dump = settings.model_dump()
    dump["llm"]["api_key"] = "***" if resolve_secret(settings.llm.api_key_env) else None
    dump["security"]["api_token"] = "***" if resolve_secret(settings.security.api_token_env) else None
    return dump
