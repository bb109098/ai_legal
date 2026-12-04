@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

REM Prefer pythonw so a console window does not stay open. Fall back to python.
set "PYW="
if exist "%LocalAppData%\Programs\Python\Python311\pythonw.exe" set "PYW=%LocalAppData%\Programs\Python\Python311\pythonw.exe"
if not defined PYW if exist "%LocalAppData%\Programs\Python\Python312\pythonw.exe" set "PYW=%LocalAppData%\Programs\Python\Python312\pythonw.exe"
if not defined PYW if exist "%LocalAppData%\Programs\Python\Python313\pythonw.exe" set "PYW=%LocalAppData%\Programs\Python\Python313\pythonw.exe"
if not defined PYW (
  where pythonw >nul 2>&1
  if not errorlevel 1 set "PYW=pythonw"
)

if defined PYW (
  start "" "%PYW%" "%~dp0ai_legal_app.py"
  exit /b 0
)

where python >nul 2>&1
if errorlevel 1 (
  echo Python was not found on this PC.
  echo Install Python 3 and tick the "tcl/tk ^(tkinter^)" option.
  pause
  exit /b 1
)

python -c "import tkinter" 2>nul
if errorlevel 1 (
  echo tkinter is not available in this Python.
  echo Reinstall Python 3 and tick the "tcl/tk ^(tkinter^)" option.
  pause
  exit /b 1
)

python "%~dp0ai_legal_app.py"
if errorlevel 1 pause
