"""Start the simulator:  python -m simulator.run   (then open http://127.0.0.1:8770)

Options:  --no-browser   don't open the browser
Settings: SIM_PORT (default 8770), SIM_HOST (default 127.0.0.1), SIM_DATA_DIR (default simulator/data)
"""
import sys
import threading
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn  # noqa: E402

from simulator.app import HOST, PORT  # noqa: E402

if __name__ == "__main__":
    url = f"http://{HOST}:{PORT}"
    print(f"KiasuIntern simulator: {url}  (Ctrl+C to stop)")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run("simulator.app:app", host=HOST, port=PORT, log_level="warning")
