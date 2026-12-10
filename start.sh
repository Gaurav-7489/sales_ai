#!/usr/bin/env bash
# One-click start (Mac / Linux). Opens on http://localhost:8000
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  ./.venv/bin/pip install -q -r requirements.txt
fi
echo "VandLabs Sales Buddy is starting: open http://localhost:8000"
./.venv/bin/python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
