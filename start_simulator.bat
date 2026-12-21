@echo off
REM Starts the KiasuIntern simulator (practice application sites) and opens it in your browser.
REM Keep this window open while you use it. KiasuIntern itself runs separately (start_windows.bat).
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Run setup_windows.bat first.
  pause
  exit /b 1
)
.venv\Scripts\python -m simulator.run
pause
