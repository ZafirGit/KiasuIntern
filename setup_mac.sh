#!/bin/bash
# One-time setup for Internship Hub on macOS.  Run:  bash setup_mac.sh
set -e
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null; then
  echo "Python 3 not found. Install it from https://www.python.org/downloads/ (or: brew install python)"; exit 1
fi
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m playwright install chromium
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env. Opening it in TextEdit: paste your Gemini key after GEMINI_API_KEY= and save."
  open -e .env || true
fi
echo
echo "Setup finished. Start it with:  bash start_mac.sh"
