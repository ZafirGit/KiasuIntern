@echo off
REM One-time setup for Internship Hub on Windows. Double-click this file.
cd /d "%~dp0"
echo === Internship Hub setup ===
set PY=
where py >nul 2>nul && set PY=py -3
if "%PY%"=="" (where python >nul 2>nul && set PY=python)
if "%PY%"=="" (
  echo Python was not found. Install Python 3.11+ from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
%PY% -m venv .venv || (echo Could not create the virtual environment & pause & exit /b 1)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt || (echo Installing packages failed & pause & exit /b 1)
python -m playwright install chromium
if not exist .env (
  copy .env.example .env >nul
  echo.
  echo A file called .env was created. Notepad will open it now:
  echo paste your Gemini API key after GEMINI_API_KEY= then save and close Notepad.
  notepad .env
)
echo.
echo Setup finished. Double-click start_windows.bat to open Internship Hub.
pause
