@echo off
REM Alternative to autostart: only run the scrape at 7:30 every morning (Windows Task Scheduler).
cd /d "%~dp0\.."
schtasks /Create /SC DAILY /ST 07:30 /TN "Internship Hub scrape" /TR "\"%CD%\.venv\Scripts\pythonw.exe\" \"%CD%\scrape_once.py\"" /F
echo Done. To undo: schtasks /Delete /TN "Internship Hub scrape" /F
pause
