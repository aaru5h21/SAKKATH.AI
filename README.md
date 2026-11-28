# SAKKATH

Local AI assistant with a web UI. The Python backend serves the frontend and WebSocket on one port.

## Download

- ZIP: [Code > Download ZIP](https://github.com/aaru5h21/SAKKATH.AI/archive/refs/heads/main.zip), then extract.
- Git: `git clone https://github.com/aaru5h21/SAKKATH.AI.git`

## Requirements

- Python 3.11+
- Node.js 18+
- A microphone/webcam are optional

## Quick setup

### Windows

```bat
setup.bat
```

Add your API key to `backend\.env`, then:

```bat
start.bat
```

### macOS / Linux

```bash
chmod +x setup.sh start.sh
./setup.sh
```

Add your API key to `backend/.env`, then:

```bash
./start.sh
```

Open http://127.0.0.1:8765/

## Manual setup

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
cd ../frontend
npm install
cd ../backend
python -m sakkath
```

You can also run `python run_sakkath.py` from the repo root after dependencies are installed.

## Configuration

Config order: defaults, `backend/config/sakkath.yaml`, `SAKKATH_*` env vars, CLI flags. Put secrets in `backend/.env`.

| Variable | Purpose |
|---|---|
| `HACKCLUB_API_KEY` | Default Hack Club AI key |
| `OPENAI_API_KEY` / `GEMINI_API_KEY` / `OPENROUTER_API_KEY` | Alternate provider keys; set `llm.base_url` and `llm.api_key_env` in config |
| `SAKKATH_API_TOKEN` | Required when binding to a non-loopback host |
| `BRAVE_SEARCH_API_KEY` | Optional, for Brave web search |

Useful commands:

```bash
python -m sakkath --help
python -m sakkath --print-config
python -m sakkath --list-tools
```

## Tests

```bash
cd backend
python -m pytest -q

cd frontend
npm test
```

## Security

- No `eval`/`exec`; tools are validated and permission-gated.
- Keep secrets in `.env`; never commit them.
- Loopback by default; non-local hosts require `SAKKATH_API_TOKEN`.
- Dangerous/system tool actions can require confirmation and fail closed on timeout.

## License

[MIT](LICENSE)
