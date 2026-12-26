"""Run the whole twin on one machine with one command, linked to the dashboard.

    cd sim/twin
    python run_local.py                 # house + gateway (no AI agent) + 3D viewer + dashboard
    python run_local.py --agent         # with the AI agent (costs DeepSeek tokens; key in gateway/.env)
    python run_local.py --agent --camera --worker   # plus the camera and the worker
    python run_local.py --speed 10      # simulated time 10x faster
    python run_local.py --mockup        # the two-section mock-up instead of the 3D house (fans, mist, tank)
    python run_local.py --mockup --worker   # plus the simulated worker who does the agent's tasks

It starts, in order:
  broker     amqtt on 127.0.0.1:1884 (broker_house.yaml)       twin .venv
  house      house_node.py: 3 sections, 480 chicks             twin .venv
             (--mockup: mockup_node.py, the proposal's two sections with fans, curtain, heater,
              mist, alarm, water tank and the ESP32 safety layer)
  gateway    gateway_link.py --house (or --mockup): the real gateway, API on 127.0.0.1:8002   gateway/.venv
  viewer     viewer3d/server.py on http://127.0.0.1:8901, with a link to the dashboard
             (--mockup: viewer/server.py, section 1 seen from above)
  dashboard  ../../dashboard/dev_server.py on http://127.0.0.1:8800, farm "sim" = this twin,
             with a link to the 3D viewer
  camera, worker   observer.py and worker.py (camera: 3D house with --agent; worker: also --mockup)

The gateway code is not changed: the twin speaks the same MQTT contract as the ESP32 node.
If gateway/.env has FG_API_TOKEN, the gateway asks for it on every write, and the dashboard
and the viewer send it (it is passed to them in their environment, never to the browser).
Logs go to out/logs/<name>.log. Ctrl+C stops everything.

Needs two virtual environments: sim/twin/.venv (pip install -r requirements.txt) and
gateway/.venv (pip install -r gateway/requirements.txt). See README.md.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BIN = "Scripts" if sys.platform == "win32" else "bin"
EXE = ".exe" if sys.platform == "win32" else ""


def venv(root: Path, name: str) -> Path:
    return root / ".venv" / BIN / (name + EXE)


def wait_port(port: int, seconds: float, name: str, proc: subprocess.Popen) -> None:
    end = time.time() + seconds
    while time.time() < end:
        if proc.poll() is not None:
            raise SystemExit(f"{name} stopped (exit {proc.returncode}); see out/logs/{name}.log")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.3)
    raise SystemExit(f"{name} is not listening on port {port} after {seconds:.0f} s; see out/logs/{name}.log")


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def env_value(path: Path, key: str) -> str:
    """One value from a .env file, or "" (the gateway reads the same file)."""
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith(key + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", action="store_true", help="run the AI agent (DeepSeek key in gateway/.env)")
    ap.add_argument("--camera", action="store_true", help="observer.py: sends what it sees to the agent")
    ap.add_argument("--camera-view", action="store_true",
                    help="camera.py: a simulated OAK-D Lite top view per section (frames on flockguard/<s>/camera)")
    ap.add_argument("--worker", action="store_true", help="worker.py: carries out the agent's worker tasks")
    ap.add_argument("--telegram", action="store_true",
                    help="send approvals and alerts to Telegram (FG_TELEGRAM_TOKEN and FG_OWNER_CHAT_ID in gateway/.env)")
    ap.add_argument("--speed", type=float, default=1, help="simulated time per real time (default 1)")
    ap.add_argument("--real-weather", action="store_true",
                    help="the agent's forecast from Open-Meteo for the farm; the 3D house starts with the real outside air")
    ap.add_argument("--monitor-s", type=int, default=60, help="gateway check period in real seconds")
    ap.add_argument("--followup-min", type=int, default=15, help="minutes before the gateway asks again")
    ap.add_argument("--max-runs-per-hour", type=int, default=6, help="cap on agent runs (tokens)")
    ap.add_argument("--always-agent", action="store_true",
                    help="the monitor calls the agent even when no page is open (default: only while "
                         "the dashboard or the 3D page is open, so an unwatched demo spends no tokens)")
    ap.add_argument("--viewer-port", type=int, default=8901)
    ap.add_argument("--dashboard-port", type=int, default=8800)
    ap.add_argument("--api-port", type=int, default=8002, help="the twin's gateway API")
    ap.add_argument("--mqtt-port", type=int, default=1884)
    ap.add_argument("--mockup", action="store_true",
                    help="the two-section mock-up (mockup_node.py) instead of the 3D house")
    a = ap.parse_args()

    twin_py, gw_py, amqtt = venv(HERE, "python"), venv(REPO / "gateway", "python"), venv(HERE, "amqtt")
    for p, how in ((twin_py, "cd sim/twin && python -m venv .venv && .venv/%s/pip install -r requirements.txt" % BIN),
                   (gw_py, "cd gateway && python -m venv .venv && .venv/%s/pip install -r requirements.txt" % BIN)):
        if not p.exists():
            raise SystemExit(f"missing {p}\n  create it: {how}")
    busy = [p for p in (a.mqtt_port, a.api_port, a.viewer_port, a.dashboard_port) if not port_free(p)]
    if busy:
        raise SystemExit(f"ports already in use: {busy} (another copy running?)")
    if a.camera and not a.agent:
        raise SystemExit("--camera talks to the agent: add --agent")
    if a.camera and a.mockup:
        raise SystemExit("--camera is written for the 3D house (it watches the chicks), not for --mockup")

    logs = HERE / "out" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    # The gateway reads FG_API_TOKEN from gateway/.env; the dashboard and the viewer need the same
    # value to approve (X-FG-Token), so pass it to them in their environment.
    token = env.get("FG_API_TOKEN") or env_value(REPO / "gateway" / ".env", "FG_API_TOKEN")
    if token:
        env["FG_API_TOKEN"] = token
    if not a.always_agent:
        env.setdefault("FG_AGENT_NEEDS_VIEWER", "1")
    procs: list[tuple[str, subprocess.Popen]] = []

    def start(name: str, cmd: list, cwd: Path = HERE) -> subprocess.Popen:
        log = open(logs / f"{name}.log", "w", encoding="utf-8")
        p = subprocess.Popen([str(c) for c in cmd], cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT)
        procs.append((name, p))
        print(f"  started {name:<9} (log out/logs/{name}.log)", flush=True)
        return p

    # the dashboard sees this twin as the farm "sim", with the 3D viewer link
    farms = HERE / "out" / "farms.local.json"
    farms.write_text(json.dumps([{
        "id": "sim", "name": "مزرعتي", "house": "العنبر 1", "kind": "sim",
        "note": "مجسّم المحاكاة (قسمان)" if a.mockup else "التوأم الرقمي",   # for the team; the dashboard shows name · house
        "gateway": f"http://127.0.0.1:{a.api_port}", "viewer_port": a.viewer_port}], ensure_ascii=False, indent=2),
        encoding="utf-8")
    dev_server = REPO / "dashboard" / "dev_server.py"
    dev_src = dev_server.read_text(encoding="utf-8") if dev_server.exists() else ""

    try:
        print("Starting the twin:")
        conf_file = "broker_house.yaml"
        if a.mqtt_port != 1884:              # the config file says 1884: write a copy with the chosen port
            (HERE / "out").mkdir(exist_ok=True)
            conf_file = str(HERE / "out" / f"broker_{a.mqtt_port}.yaml")
            Path(conf_file).write_text((HERE / "broker_house.yaml").read_text().replace("1884", str(a.mqtt_port)))
        broker = start("broker", [amqtt, "-c", conf_file])
        wait_port(a.mqtt_port, 20, "broker", broker)
        if a.mockup:
            start("house", [twin_py, "mockup_node.py", "--port", a.mqtt_port, "--speed", a.speed])
        else:
            start("house", [twin_py, "house_node.py", "--port", a.mqtt_port, "--speed", a.speed]
                  + (["--camera"] if a.camera_view else []))
        time.sleep(3)
        gw = start("gateway", [gw_py, "gateway_link.py", "--mockup" if a.mockup else "--house", "--fresh", "--port", a.mqtt_port,
                               "--api-port", a.api_port, "--gateway", REPO / "gateway",
                               "--monitor-s", a.monitor_s, "--followup-min", a.followup_min,
                               "--max-runs-per-hour", a.max_runs_per_hour, *([] if a.agent else ["--no-llm"]),
                               *(["--telegram"] if a.telegram else []),
                               *(["--real-weather"] if a.real_weather else [])])
        # the gateway waits up to 60 s for a first reading from every section before it opens
        # its API, and at speed 1 a node sends one reading a minute: give it time for both
        wait_port(a.api_port, 150, "gateway", gw)
        if a.mockup:
            viewer = start("viewer", [twin_py, "viewer/server.py", "--port", a.viewer_port,
                                      "--mqtt-port", a.mqtt_port, "--section", "1",
                                      "--gateway", f"http://127.0.0.1:{a.api_port}"])
        else:
            viewer = start("viewer", [twin_py, "viewer3d/server.py", "--port", a.viewer_port,
                                      "--mqtt-port", a.mqtt_port, "--gateway", f"http://127.0.0.1:{a.api_port}",
                                      "--dashboard-port", a.dashboard_port if dev_src else 0,
                                      "--dashboard-farm", "sim"])
        wait_port(a.viewer_port, 20, "viewer", viewer)
        if dev_src:
            # a dashboard with several farms (#54) gets the farm list; an older one just the gateway.
            # Local and private, so approvals from the dashboard are allowed; the dashboard sends
            # X-FG-Token from FG_API_TOKEN in its environment when the gateway has one.
            extra = (["--farms", farms] + (["--no-read-only"] if "read-only" in dev_src else [])
                     if "--farms" in dev_src else ["--gateway", f"http://127.0.0.1:{a.api_port}"])
            dash = start("dashboard", [twin_py, dev_server, "--port", a.dashboard_port, *extra], cwd=REPO / "dashboard")
            wait_port(a.dashboard_port, 20, "dashboard", dash)
        else:
            print("  (no dashboard/dev_server.py in this checkout: dashboard not started)")
        if a.camera:
            start("camera", [twin_py, "observer.py"])
        if a.worker:
            # on the mock-up the worker also runs without the agent (tasks from the gateway's own
            # rules, e.g. the emergency rule); then it does not report back (POST /goals needs the agent)
            start("worker", [twin_py, "worker.py", "--port", a.mqtt_port, "--api", f"http://127.0.0.1:{a.api_port}",
                             *(["--mockup"] if a.mockup else []), *([] if a.agent else ["--no-report"])])

        print()
        print(f"{'viewer:    ' if a.mockup else '3D viewer: '} http://127.0.0.1:{a.viewer_port}"
              + ("  (section 1 from above)" if a.mockup else ""))
        print(f"API token:  {'on (dashboard and viewer send it)' if token else 'off (no FG_API_TOKEN in gateway/.env)'}")
        if dev_src:
            print(f"dashboard:  http://127.0.0.1:{a.dashboard_port}/?farm=sim")
        print(f"gateway:    http://127.0.0.1:{a.api_port}/docs")
        print("AI agent:   " + ("ON (every run costs DeepSeek tokens; capped at "
                                f"{a.max_runs_per_hour}/hour" + ("" if a.always_agent else
                                "; the monitor calls it only while the dashboard or 3D page is open") + ")"
                                if a.agent else "off (add --agent)"))
        print("Ctrl+C stops everything.", flush=True)
        while True:
            time.sleep(1)
            for name, p in procs:
                if p.poll() is not None:
                    raise SystemExit(f"{name} stopped (exit {p.returncode}); see out/logs/{name}.log")
    except KeyboardInterrupt:
        pass
    finally:
        for _, p in reversed(procs):
            if p.poll() is None:
                p.terminate()
        for _, p in procs:
            try:
                p.wait(timeout=8)
            except subprocess.TimeoutExpired:
                p.kill()
        print("stopped")


if __name__ == "__main__":
    main()
