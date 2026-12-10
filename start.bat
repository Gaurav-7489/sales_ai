@echo off
REM One-click start (Windows). Opens on http://localhost:8000
cd /d "%~dp0"
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\pip install -q -r requirements.txt
)
echo VandLabs Sales Buddy is starting: open http://localhost:8000
start "" http://localhost:8000
.venv\Scripts\python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
