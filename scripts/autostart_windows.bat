@echo off
REM Start Internship Hub silently every time you log in, so the 7:30 am scrape always runs.
cd /d "%~dp0\.."
schtasks /Create /SC ONLOGON /TN "Internship Hub" /TR "\"%CD%\.venv\Scripts\pythonw.exe\" \"%CD%\run.py\" --no-browser" /RL LIMITED /F
echo.
echo Done. Internship Hub will start in the background when you log in. Open http://127.0.0.1:8765 to use it.
echo To undo: schtasks /Delete /TN "Internship Hub" /F
pause
