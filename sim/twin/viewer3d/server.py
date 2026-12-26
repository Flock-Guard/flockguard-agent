"""3D viewer server (v2 house): serves the page, bridges MQTT <-> browser, proxies the gateway API.

    cd sim/twin                (in the flockguard repo)
    .venv\\Scripts\\python viewer3d\\server.py          # http://127.0.0.1:8901

lab.html            «تجربة السيناريوهات»: a private house in the visitor's browser (lab/, ../lab.py)
GET  /api/lab       the numbers that house needs (house.toml, Aviagen)
GET  /api/stream    Server-Sent Events: house state, readings, commands, acks
POST /api/control   JSON -> flockguard/house/control
POST /api/cmd       {"section": 1, "device": "curtain", "value": 40} -> waits for the ack
                    (ids start with "manual-")
/gw/<path>          passed to the gateway API (default http://127.0.0.1:8000): the agent's
                    actions, approvals, and approve/reject
Everything else: files from this folder.
"""
from __future__ import annotations

import argparse
import base64
import hmac
import json
import os
import queue
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import paho.mqtt.client as mqtt

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
LAB_AGENT = "/gw/lab/agent"         # the scenario page's agent: a house in memory, never the main one


class Hub:
    def __init__(self, host, port):
        self.clients: list[queue.Queue] = []
        self.lock = threading.Lock()
        self.last_state: str | None = None
        self.speed = 1.0                     # the house's time speed, from its state messages
        self.last_client = time.time()       # when a 3D page was last connected to the stream
        self.acks: dict[str, dict] = {}
        self.cv = threading.Condition()
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"flockguard-viewer3d-{uuid.uuid4().hex[:6]}")
        c.on_connect = lambda cl, *a: (cl.subscribe("flockguard/house/state"), cl.subscribe("flockguard/+/readings"),
                                       cl.subscribe("flockguard/+/cmd"), cl.subscribe("flockguard/+/ack"))
        c.on_message = self._on_message
        c.connect(host, port)
        c.loop_start()
        self.c = c

    def _on_message(self, _c, _u, msg):
        try:
            data = json.loads(msg.payload)
        except ValueError:
            return
        parts = msg.topic.split("/")
        if parts[1] == "house":
            kind, section = "state", None
        else:
            kind, section = parts[2], parts[1]
            if section == "sim":
                return
        if kind == "ack":
            with self.cv:
                self.acks[data.get("id", "")] = data
                self.cv.notify_all()
        ev = json.dumps({"kind": kind, "section": section, "at": time.time(), "data": data}, separators=(",", ":"))
        if kind == "state":
            self.last_state = ev
            if isinstance(data.get("speed"), (int, float)):
                self.speed = float(data["speed"])
        with self.lock:
            for q in self.clients:
                if q.full():
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        pass
                q.put_nowait(ev)

    def subscribe(self):
        q: queue.Queue = queue.Queue(maxsize=40)
        if self.last_state:
            q.put_nowait(self.last_state)
        with self.lock:
            self.clients.append(q)
            self.last_client = time.time()
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.clients:
                self.clients.remove(q)
            self.last_client = time.time()

    def watched_ago(self) -> float:
        """Seconds since a 3D page was last connected (0 while one is)."""
        with self.lock:
            return 0.0 if self.clients else time.time() - self.last_client

    def command(self, section, device, value, timeout=5.0):
        cid = f"manual-{uuid.uuid4().hex[:10]}"
        self.c.publish(f"flockguard/{section}/cmd", json.dumps({"id": cid, "device": device, "value": value}), qos=1)
        end = time.time() + timeout
        with self.cv:
            while cid not in self.acks and time.time() < end:
                self.cv.wait(timeout=end - time.time())
            return self.acks.pop(cid, {"id": cid, "status": "no_ack", "reason": f"no confirmation within {timeout:g} s"})


class Handler(SimpleHTTPRequestHandler):
    hub: Hub
    gateway: str
    auth: str | None = None     # expected "Basic ..." header, when a password is set
    watch_only = False          # --open: anyone may watch, nobody may control (no POST, no /gw/docs)
    open_control = False        # --open-control: a watch-only viewer also takes approvals and device controls
                                # (owner's choice, 16 Dec: the public viewer is a demo of simulated houses)
    open_goals = False          # --open-goals: a watch-only viewer still sends goals to the agent (owner's choice,
                                # 16 Dec); approvals and device controls stay closed. The gateway's run caps apply.
    token = ""                  # FG_API_TOKEN: sent to the gateway as X-FG-Token, never to the browser
    dashboard_port = 0          # FlockGuard dashboard on the same host (0 = no link)
    dashboard_farm = ""
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map,
                      ".js": "text/javascript", ".mjs": "text/javascript", ".glb": "model/gltf-binary",
                      ".css": "text/css", ".html": "text/html; charset=utf-8"}

    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _json(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _proxy(self, method, body=None):
        url = self.gateway + self.path[3:]
        headers = {"Content-Type": "application/json"} if body is not None else {}
        headers["X-FG-Viewer"] = "1"               # the 3D page is open (FG_AGENT_NEEDS_VIEWER)
        if self.token:
            headers["X-FG-Token"] = self.token
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        # an agent run takes many seconds (DeepSeek calls); 8 s cut it off and the page said the gateway was
        # down while the run went on (16 Dec)
        slow = method == "POST" and self.path.split("?")[0] in ("/gw/goals", "/gw/goal", LAB_AGENT)
        try:
            with urllib.request.urlopen(req, timeout=300 if slow else 8) as r:
                data, code = r.read(), r.status
        except urllib.error.HTTPError as e:
            data, code = e.read(), e.code
        except TimeoutError:
            return self._json(504, {"error": "timeout", "running": True})
        except (urllib.error.URLError, OSError) as e:
            if isinstance(getattr(e, "reason", None), TimeoutError):
                return self._json(504, {"error": "timeout", "running": True})
            return self._json(502, {"error": "gateway not running"})
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _allowed(self) -> bool:
        if not self.auth or hmac.compare_digest(self.headers.get("Authorization", ""), self.auth):
            return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="FlockGuard twin", charset="UTF-8"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def do_GET(self):
        if not self._allowed():
            return
        if self.path.startswith("/gw/"):
            if self.watch_only and self.path.split("?")[0] in ("/gw/docs", "/gw/openapi.json", "/gw/redoc"):
                return self._json(403, {"error": "watch-only viewer: the gateway API docs need a password"})
            return self._proxy("GET")
        if self.path == "/api/lab":
            from lab import house_numbers
            return self._json(200, house_numbers())
        if self.path == "/api/info":   # where the FlockGuard dashboard is, for the header link
            return self._json(200, {"dashboard_port": self.dashboard_port, "dashboard_farm": self.dashboard_farm,
                                    "watch_only": self.watch_only and not self.open_control,
                                    "open_goals": self.open_goals or self.open_control})
        if self.path != "/api/stream":
            return super().do_GET()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        q = self.hub.subscribe()
        try:
            while True:
                try:
                    self.wfile.write(f"data: {q.get(timeout=15)}\n\n".encode())
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            self.hub.unsubscribe(q)

    def do_POST(self):
        if not self._allowed():
            return
        if self.watch_only and not self.open_control and self.path != LAB_AGENT and \
                not (self.open_goals and self.path.split("?")[0] == "/gw/goals"):
            return self._json(403, {"error": "watch-only viewer (--open): approvals, goals and controls need a password"})
        n = int(self.headers.get("Content-Length", "0"))
        if not 0 <= n <= (200_000 if self.watch_only else 20_000_000):      # checked before anything is read
            self.close_connection = True
            return self._json(413, {"error": "too large"})
        raw = self.rfile.read(n) or b"{}"
        if self.path.startswith("/gw/"):
            return self._proxy("POST", raw)
        try:
            data = json.loads(raw)
        except ValueError:
            return self._json(400, {"error": "bad JSON"})
        if self.path == "/api/control":
            if isinstance(data, dict) and "age_days" in data:
                # the flock's age is counted from the chicks' arrival by the gateway, not set by hand
                return self._json(403, {"error": "the flock age follows the start date; it cannot be set here"})
            self.hub.c.publish("flockguard/house/control", json.dumps(data), qos=1)
            return self._json(200, {"ok": True})
        if self.path == "/api/cmd":
            try:
                return self._json(200, self.hub.command(int(data["section"]), data["device"], data["value"]))
            except (KeyError, ValueError):
                return self._json(400, {"error": "need section, device and value"})
        return self._json(404, {"error": "not found"})


def gateway_idle_s(gateway: str, token: str = "") -> float | None:
    """Seconds since the dashboard or a 3D page last asked the gateway; None when it can't be read."""
    try:
        req = urllib.request.Request(gateway + "/agent", headers={"X-FG-Token": token} if token else {})
        with urllib.request.urlopen(req, timeout=5) as r:
            v = json.load(r).get("viewer_idle_s")
        return float(v) if isinstance(v, (int, float)) else None
    except (OSError, ValueError):
        return None


def idle_reset_due(hub: Hub, idle_s: float, gw_idle: float | None) -> bool:
    """True when the house runs faster than x1 and nobody has watched it for idle_s seconds:
    no 3D page connected here and no dashboard or 3D request at the gateway (owner's choice,
    16 Dec: a forgotten x30 must not keep spending agent runs all night)."""
    if hub.speed <= 1.0 or hub.watched_ago() < idle_s:
        return False
    return gw_idle is None or gw_idle >= idle_s


def watch_idle(hub: Hub, gateway: str, token: str, idle_s: float, every: float = 30.0):
    while True:
        time.sleep(every)
        if idle_reset_due(hub, idle_s, gateway_idle_s(gateway, token) if hub.speed > 1.0 else None):
            hub.c.publish("flockguard/house/control", json.dumps(
                {"speed": 1, "kind": "control",
                 "note": f"speed back to x1: no dashboard or 3D page open for {idle_s / 60:g} min"}), qos=1)
            hub.speed = 1.0
            print(f"viewer: nobody watching for {idle_s / 60:g} min, house speed back to x1", flush=True)


def _token_from_env_file(path: str) -> str:
    """FG_API_TOKEN from the gateway's .env (the same file the gateway reads)."""
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("FG_API_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8901)
    ap.add_argument("--mqtt-host", default="127.0.0.1")
    ap.add_argument("--mqtt-port", type=int, default=1883)
    ap.add_argument("--gateway", default="http://127.0.0.1:8000")
    ap.add_argument("--bind", default="127.0.0.1", help="0.0.0.0 to serve other machines (set a password)")
    ap.add_argument("--password-file", default="", help="file with user:password; asks for it with HTTP basic auth")
    ap.add_argument("--open", action="store_true",
                    help="serve other machines with no password, WATCH-ONLY: no approvals, goals, commands or controls")
    ap.add_argument("--dashboard-port", type=int, default=0,
                    help="port of the FlockGuard dashboard on the same host: adds a link to it in the header")
    ap.add_argument("--gateway-env", default=str(Path(__file__).resolve().parents[3] / "gateway" / ".env"),
                    help="where to read FG_API_TOKEN if it is not in the environment")
    ap.add_argument("--open-goals", action="store_true",
                    default=os.environ.get("FG_VIEWER_OPEN_GOALS", "") in ("1", "true", "yes"),
                    help="with --open: still accept goals for the agent (not approvals or controls); "
                         "default from FG_VIEWER_OPEN_GOALS")
    ap.add_argument("--open-control", action="store_true",
                    default=os.environ.get("FG_VIEWER_OPEN_CONTROL", "") in ("1", "true", "yes"),
                    help="with --open: also accept approvals and device controls (anyone with the link); "
                         "default from FG_VIEWER_OPEN_CONTROL")
    ap.add_argument("--dashboard-farm", default="", help="farm id of this twin in the dashboard (?farm=...)")
    ap.add_argument("--idle-speed-min", type=float, default=10.0,
                    help="put the house back to x1 after this many minutes with no dashboard or 3D page open "
                         "(0 = never)")
    a = ap.parse_args()
    Handler.dashboard_port, Handler.dashboard_farm = a.dashboard_port, a.dashboard_farm
    if a.password_file:
        cred = Path(a.password_file).read_text(encoding="utf-8").strip()
        Handler.auth = "Basic " + base64.b64encode(cred.encode()).decode()
    elif a.bind not in ("127.0.0.1", "localhost") and not a.open:
        raise SystemExit("serving other machines without --password-file: add --open for a watch-only viewer")
    Handler.watch_only = bool(a.open and not a.password_file)
    Handler.open_goals = bool(Handler.watch_only and a.open_goals)
    Handler.open_control = bool(Handler.watch_only and a.open_control)
    Handler.token = os.environ.get("FG_API_TOKEN", "") or _token_from_env_file(a.gateway_env)
    Handler.hub = Hub(a.mqtt_host, a.mqtt_port)
    Handler.gateway = a.gateway.rstrip("/")
    if a.idle_speed_min > 0:
        threading.Thread(target=watch_idle, args=(Handler.hub, Handler.gateway, Handler.token,
                                                  a.idle_speed_min * 60), daemon=True).start()
    srv = ThreadingHTTPServer((a.bind, a.port), partial(Handler, directory=str(HERE)))
    srv.daemon_threads = True
    print(f"3D viewer on http://{a.bind}:{a.port}{' (password)' if Handler.auth else ' (watch-only)' if Handler.watch_only else ''}  (MQTT {a.mqtt_host}:{a.mqtt_port}, gateway {a.gateway})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
