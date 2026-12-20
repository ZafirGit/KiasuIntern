"""Paths and constants. Everything the app stores lives under ./data next to the project."""
from pathlib import Path
import os

ROOT = Path(__file__).resolve().parent.parent

# Secrets such as ANTHROPIC_API_KEY live in a .env file next to run.py (never in the database).
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env", override=False)
except ImportError:  # pragma: no cover
    pass
ENV_FILE = ROOT / ".env"
DATA_DIR = Path(os.environ.get("IHUB_DATA_DIR", ROOT / "data"))
UPLOAD_DIR = DATA_DIR / "uploads"
OUTPUT_DIR = DATA_DIR / "outputs"
SCREENSHOT_DIR = DATA_DIR / "screenshots"
BROWSER_PROFILE_DIR = DATA_DIR / "browser-profile"
DB_PATH = DATA_DIR / "hub.db"

for d in (DATA_DIR, UPLOAD_DIR, OUTPUT_DIR, SCREENSHOT_DIR, BROWSER_PROFILE_DIR):
    d.mkdir(parents=True, exist_ok=True)

HOST = os.environ.get("IHUB_HOST", "127.0.0.1")
PORT = int(os.environ.get("IHUB_PORT", "8765"))

USER_AGENT = "InternshipHub/1.0 (personal job-search tool; low-volume)"
