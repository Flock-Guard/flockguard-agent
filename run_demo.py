"""Start the FlockGuard demo: the simulated broiler house, the real gateway with the AI agent,
the 3D view and the dashboard, all on this machine.

    python3 run_demo.py              the 3D house, 3 sections (recommended)
    python3 run_demo.py --mockup     the two-section mock-up as it is being built
    python3 run_demo.py --no-browser
    python3 run_demo.py --sim-weather   no internet for the weather (the agent still needs its API)

Run setup_demo.py once first. Ctrl+C stops everything.
Pages:  3D house   http://127.0.0.1:8901
        dashboard  http://127.0.0.1:8800/?farm=sim   (approvals, decision log, report)
"""
from __future__ import annotations

import argparse
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TWIN = ROOT / "sim" / "twin"
BIN = "Scripts" if sys.platform == "win32" else "bin"
EXE = ".exe" if sys.platform == "win32" else ""


def has_key() -> bool:
    env = ROOT / "gateway" / ".env"
    for line in (env.read_text(encoding="utf-8").splitlines() if env.exists() else []):
        if line.startswith("FG_LLM_API_KEY="):
            return bool(line.split("=", 1)[1].split("#")[0].strip())
    return False


def open_when_ready(urls: list[str], port: int) -> None:
    end = time.time() + 180
    while time.time() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
        except OSError:
            time.sleep(1)
    time.sleep(2)
    for u in urls:
        webbrowser.open(u)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mockup", action="store_true", help="the two-section mock-up instead of the 3D house")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--sim-weather", action="store_true", help="no Open-Meteo: the simulation's own weather (offline)")
    ap.add_argument("--no-camera", action="store_true",
                    help="no simulated top-view camera (on by default for the 3D house since 23 Dec)")
    a = ap.parse_args()
    missing = [p for p in (ROOT / "gateway" / ".venv", TWIN / ".venv") if not p.exists()]
    if missing:
        print("Run the setup first:  python3 setup_demo.py")
        return 2
    args = [str(TWIN / ".venv" / BIN / ("python" + EXE)), "run_local.py", "--worker", "--max-runs-per-hour", "20"]
    if has_key():
        args.append("--agent")
    else:
        print("No FG_LLM_API_KEY in gateway/.env: the AI agent stays off (everything else runs).\n")
    if a.mockup:
        args.append("--mockup")             # indoors: the room is its weather (gateway/profiles/mockup.env)
    elif not a.sim_weather:
        args.append("--real-weather")       # real Open-Meteo forecast; falls back to the simulation offline
    if not a.mockup and not a.no_camera:
        args.append("--camera-view")        # a simulated OAK-D Lite per section: numbers only, never an image
    if not a.no_browser:
        threading.Thread(target=open_when_ready, daemon=True,
                         args=(["http://127.0.0.1:8901", "http://127.0.0.1:8800/?farm=sim"], 8800)).start()
    try:
        return subprocess.call(args, cwd=TWIN)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
