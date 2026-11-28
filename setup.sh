#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

command -v python3 >/dev/null || { echo "Python 3.11+ required"; exit 1; }
command -v npm >/dev/null || { echo "Node.js 18+ required"; exit 1; }

if [ ! -d backend/.venv ]; then
  python3 -m venv backend/.venv
fi

source backend/.venv/bin/activate
python -m pip install --upgrade pip
pip install -r backend/requirements.txt

(cd frontend && npm install)

if [ ! -f backend/.env ]; then
  cp backend/.env.example backend/.env
  echo "Created backend/.env - add your API key there."
fi

echo "Setup done. Run ./start.sh, then open http://127.0.0.1:8765/"
