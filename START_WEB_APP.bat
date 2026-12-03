@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"
REM Test mode shows a technical log and the saved-case opener. Remove this line for a customer-style view.
set "AI_LEGAL_WEBAPP_DEV=1"
if not defined AI_LEGAL_WEBAPP_PORT set "AI_LEGAL_WEBAPP_PORT=8765"

set "PY=python"
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"

echo Title Scrutiny local app: http://127.0.0.1:%AI_LEGAL_WEBAPP_PORT%/
echo Close this window to stop it.
start "" "http://127.0.0.1:%AI_LEGAL_WEBAPP_PORT%/"
"%PY%" -m webapp.server
if errorlevel 1 pause
