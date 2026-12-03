@echo off
cd /d "%~dp0"
if not exist .venv (
  echo Criando ambiente Python...
  py -3 -m venv .venv || python -m venv .venv
)
.venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt
if not exist .env copy .env.example .env >nul
start "" http://localhost:8000
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
pause
