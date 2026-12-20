"""Start Internship Hub:  python run.py   (then open http://127.0.0.1:8765)"""
import threading
import time
import webbrowser

import uvicorn

from app.config import HOST, PORT

if __name__ == "__main__":
    import sys
    if sys.stdout is None or sys.stderr is None:  # started with pythonw (no console): log to a file
        from app.config import DATA_DIR
        log = open(DATA_DIR / "server.log", "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log
    if "--no-browser" not in sys.argv:
        threading.Thread(target=lambda: (time.sleep(2), webbrowser.open(f"http://{HOST}:{PORT}")), daemon=True).start()
    uvicorn.run("app.main:app", host=HOST, port=PORT, log_level="warning")
