#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x backend/.venv/bin/python ]; then
  echo "Run ./setup.sh first."
  exit 1
fi

source backend/.venv/bin/activate
exec python run_sakkath.py "$@"
