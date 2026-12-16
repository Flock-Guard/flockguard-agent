"""Viewer server: serves the 2D page and bridges MQTT <-> browser (no browser MQTT library).

    cd sim/twin                (in the flockguard repo)
    .venv\\Scripts\\python viewer\\server.py            # http://127.0.0.1:8900

GET  /api/stream   Server-Sent Events: sim state, gateway readings, commands and acks
POST /api/control  JSON -> flockguard/sim/control (scenario, outside, speed, faults ...)
POST /api/cmd      {"device": "fan", "value": 60} -> flockguard/<section>/cmd, waits for the ack
                   (ids start with "manual-" so the page can tell them from the agent's)
/gw/<path>         passed to the gateway API (--gateway): the agent's steps, actions, approvals;
                   POSTs carry X-FG-Token from FG_API_TOKEN (environment or gateway/.env). Local only.
Everything else: files from this folder.
"""
from __future__ import annotations

import argparse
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

HERE = Path(__file__).parent
VENDOR = (HERE.parent / "viewer3d" / "vendor").resolve()


class Hub:
    """One MQTT connection shared by every open page."""

    def __init__(self, host: str, port: int, section: str):
        self.section = section
        self.clients: list[queue.Queue] = []
        self.lock = threading.Lock()
        self.last_state: str | None = None
        self.last_mockup: str | None = None
        self.last_worker: list[str] = []      # replayed to a page opened later
        self.acks: dict[str, dict] = {}
        self.ack_cv = threading.Condition()
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"flockguard-viewer-{uuid.uuid4().hex[:6]}")
        c.on_connect = self._on_connect
        c.on_message = self._on_message
        c.connect(host, port)
        c.loop_start()
        self.c = c

    def _on_connect(self, cl, *_a):
        cl.subscribe("flockguard/sim/state")
        cl.subscribe("flockguard/mockup/state")      # mockup_node.py: every section, tanks, layout
        cl.subscribe("flockguard/mockup/worker")     # worker.py --mockup: what the worker did
        for kind in ("readings", "cmd", "ack"):
            cl.subscribe(f"flockguard/{self.section}/{kind}")

    def _on_message(self, _c, _u, msg):
        try:
            data = json.loads(msg.payload)
        except ValueError:
            return
        kind = {"flockguard/mockup/state": "mockup", "flockguard/mockup/worker": "worker"}.get(
            msg.topic, msg.topic.rsplit("/", 1)[1])
        if kind not in ("state", "mockup", "worker", "readings", "cmd", "ack"):
            return                 # (amqtt also delivers retained messages of other topics)
        if kind == "ack":
            with self.ack_cv:
                self.acks[data.get("id", "")] = data
                self.ack_cv.notify_all()
        event = json.dumps({"kind": kind, "at": time.time(), "data": data}, separators=(",", ":"))
        if kind == "state":
            self.last_state = event
        elif kind == "mockup":
            self.last_mockup = event
        elif kind == "worker":
            self.last_worker = (self.last_worker + [event])[-10:]
        with self.lock:
            for q in self.clients:
                if q.full():
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        pass
                q.put_nowait(event)

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=50)
        if self.last_state:
            q.put_nowait(self.last_state)
        if self.last_mockup:
            q.put_nowait(self.last_mockup)
        for w in self.last_worker:
            q.put_nowait(w)
        with self.lock:
            self.clients.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.clients:
                self.clients.remove(q)

    # things that happen inside one section: the side panel means the section it shows. The
    # weather, speed, pause and reset stay house-wide (in the mock-up both zones share them).
    SECTION_KEYS = ("fault", "drift", "wet_spot", "inside_temp_c", "inside_rh", "inside_nh3_ppm", "inside_co2_ppm")

    def control(self, data: dict):
        if "section" not in data and any(k in data for k in self.SECTION_KEYS):
            data = {**data, "section": self.section}
        self.c.publish("flockguard/sim/control", json.dumps(data), qos=1)

    def command(self, device: str, value, timeout: float = 5.0) -> dict:
        cid = f"manual-{uuid.uuid4().hex[:10]}"
        self.c.publish(f"flockguard/{self.section}/cmd",
                       json.dumps({"id": cid, "device": device, "value": value}), qos=1)
        end = time.time() + timeout
        with self.ack_cv:
            while cid not in self.acks and time.time() < end:
                self.ack_cv.wait(timeout=end - time.time())
            return self.acks.pop(cid, {"id": cid, "status": "no_ack",
                                       "reason": f"no confirmation within {timeout:g} s"})


class Handler(SimpleHTTPRequestHandler):
    hub: Hub

    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def translate_path(self, path):
        # three.js for the 3D mock-up comes from the 3D viewer's offline copy (no internet needed)
        if path.startswith("/vendor/"):
            rel = path.split("?", 1)[0][len("/vendor/"):]
            target = (VENDOR / rel).resolve()
            if VENDOR in target.parents:
                return str(target)
        return super().translate_path(path)

    def _json(self, code: int, data: dict):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/gw/"):
            return self._proxy("GET")
        if self.path != "/api/stream":
            return super().do_GET()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        q = self.hub.subscribe()
        try:
            while True:
                try:
                    event = q.get(timeout=15)
                    self.wfile.write(f"data: {event}\n\n".encode())
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            self.hub.unsubscribe(q)

    gateway = ""
    token = ""

    def _proxy(self, method, body=None):
        if not self.gateway:
            return self._json(502, {"error": "no gateway (--gateway)"})
        headers = {"Content-Type": "application/json"} if body is not None else {}
        if self.token:
            headers["X-FG-Token"] = self.token
        req = urllib.request.Request(self.gateway + self.path[3:], data=body, method=method, headers=headers)
        try:
            # POST /goals waits for the whole agent run
            with urllib.request.urlopen(req, timeout=600 if method == "POST" else 8) as r:
                data, code = r.read(), r.status
        except urllib.error.HTTPError as e:
            data, code = e.read(), e.code
        except (urllib.error.URLError, OSError):
            return self._json(502, {"error": "gateway not running"})
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(n) or b"{}"
        if self.path.startswith("/gw/"):
            return self._proxy("POST", raw)
        try:
            data = json.loads(raw)
        except ValueError:
            return self._json(400, {"error": "bad JSON"})
        if self.path == "/api/control":
            self.hub.control(data)
            return self._json(200, {"ok": True})
        if self.path == "/api/cmd":
            if "device" not in data or "value" not in data:
                return self._json(400, {"error": "need device and value"})
            return self._json(200, self.hub.command(data["device"], data["value"]))
        return self._json(404, {"error": "not found"})


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8900)
    ap.add_argument("--mqtt-host", default="127.0.0.1")
    ap.add_argument("--mqtt-port", type=int, default=1883)
    ap.add_argument("--section", default="1")
    ap.add_argument("--gateway", default="", help="gateway API for /gw/ (e.g. http://127.0.0.1:8002)")
    ap.add_argument("--gateway-env", default=str(HERE.resolve().parents[2] / "gateway" / ".env"))
    args = ap.parse_args()
    Handler.gateway = args.gateway.rstrip("/")
    Handler.token = os.environ.get("FG_API_TOKEN", "")
    env = Path(args.gateway_env)
    if not Handler.token and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("FG_API_TOKEN="):
                Handler.token = line.split("=", 1)[1].split("#")[0].strip()
    Handler.hub = Hub(args.mqtt_host, args.mqtt_port, args.section)
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), partial(Handler, directory=str(HERE)))
    srv.daemon_threads = True
    print(f"viewer on http://127.0.0.1:{args.port}  (MQTT {args.mqtt_host}:{args.mqtt_port}, section {args.section})",
          flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
