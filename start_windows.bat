@echo off
REM Starts Internship Hub and opens it in your browser. Keep this window open while you use it.
cd /d "%~dp0"
call .venv\Scripts\activate.bat
python run.py
pause
