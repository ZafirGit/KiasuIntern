"""Run one scrape without the web app (used by the OS scheduler):  python scrape_once.py"""
from app import db, settings
from app.scrapers import run_scrape

if __name__ == "__main__":
    import sys
    if sys.stdout is None:  # pythonw
        from app.config import DATA_DIR
        sys.stdout = sys.stderr = open(DATA_DIR / "scrape.log", "a", buffering=1, encoding="utf-8")
    db.init_db()
    settings.upgrade()
    print(run_scrape("os-scheduler"))
