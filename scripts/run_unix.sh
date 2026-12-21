#!/usr/bin/env bash
# macOS / Linux: ./scripts/run_unix.sh
set -e
python3 -m venv .venv 2>/dev/null || true
. .venv/bin/activate
pip install -q -r requirements.txt
[ -f .env ] || { cp .env.example .env; echo "Edit .env (DATABASE_URL password) and re-run."; exit 0; }
python -m backend.manage init && python -m backend.manage seed
python -m backend.manage run
