"""Development server for the dashboard (standard library only).

Serves the files in this folder and forwards the gateway API paths to the
gateway, so the browser sees one origin and the gateway needs no CORS.

    python dev_server.py                      # http://localhost:8800, gateway on :8000
    python dev_server.py --host 0.0.0.0       # open it from a phone on the same Wi-Fi
    python dev_server.py --gateway http://192.168.1.20:8000
    python dev_server.py --read-only          # no approvals or goals from this page
    python dev_server.py --farms farms.json   # several farms, one gateway each (#54); read-only

With --farms the dashboard lists the farms (GET /farms) and calls
/farms/<id>/readings, /farms/<id>/approvals, ...; each is forwarded to that
farm's own gateway. The gateways are unchanged: each one still runs one farm.
Without --farms there is one farm, "main", on --gateway.

Who can write. POST /approvals and POST /goals move equipment and spend LLM
credit, POST /house changes how the agent runs the house, and POST /flock/entries
and POST /actions/{id}/done are the flock log and the worker's «تم»; the dashboard
has no login. POST /demo/reset («إعادة العرض», only when the gateway runs with
FG_DEMO=1) closes open approvals and tasks and restarts the simulated house.
GET /health (gateway, bus, sensors, weather, AI) is read by every page.
With --read-only every POST gets 403
and the gateway's /docs page is not forwarded, so approvals go through Telegram
only. --read-only is the default with --farms (that setup is for a server
others can open); pass --no-read-only to allow writes there.
When writes are allowed and a gateway has FG_API_TOKEN set, this server adds
the X-FG-Token header from its own environment: FG_API_TOKEN, or for a farm the
variable named by its "token_env". The token never reaches the browser or git.

On the Raspberry Pi the gateway itself should serve this folder; see README.md.
"""
from __future__ import annotations

import argparse
import functools
import gzip
import json
import os
import re
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from portal.static import allowed as static_allowed
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
API_PREFIXES = ("/readings", "/guidance", "/water", "/goals", "/actions", "/approvals", "/events", "/house",
                "/report", "/weather", "/db", "/llm/usage", "/flock", "/health", "/demo/reset", "/impact", "/timeline",
                "/settings", "/camera")
DOCS_PREFIXES = ("/docs", "/openapi.json")   # the gateway's Swagger page: never when read-only


FARM_PATH = re.compile(r"^/farms/([A-Za-z0-9_-]+)(/.*)$")
# What /farms may tell the browser about a farm. The gateway address stays on the server.
PUBLIC_KEYS = ("id", "name", "house", "kind", "note", "viewer_port")


def is_api(path: str, docs: bool = False) -> bool:
    path = path.split("?", 1)[0]
    prefixes = API_PREFIXES + DOCS_PREFIXES if docs else API_PREFIXES
    return any(path == p or path.startswith(p + "/") for p in prefixes)


def load_farms(path: str | None, gateway: str) -> list[dict]:
    if not path:
        return [{"id": "main", "name": "المزرعة", "kind": "real", "gateway": gateway}]
    farms = json.loads(Path(path).read_text(encoding="utf-8"))
    ids = [f["id"] for f in farms]
    if not farms or len(set(ids)) != len(ids) or not all(re.fullmatch(r"[A-Za-z0-9_-]+", i) for i in ids):
        raise SystemExit(f"{path}: need at least one farm, each with a unique id of letters, digits, - or _")
    for f in farms:
        f["gateway"] = f["gateway"].rstrip("/")
    return farms


def online(farm: dict) -> bool:
    try:
        with urllib.request.urlopen(farm["gateway"] + "/guidance", timeout=2) as res:
            return res.status == 200
    except Exception:
        return False


class Handler(SimpleHTTPRequestHandler):
    farms: list[dict] = []
    read_only = False

    def _is_api(self) -> bool:
        path = self.path.split("?", 1)[0]
        # /docs only for a single gateway: its page loads /openapi.json from the root,
        # which would always go to the first farm.
        docs = not self.read_only and len(self.farms) == 1
        return path == "/farms" or bool(FARM_PATH.match(path)) or is_api(path, docs)

    def _target(self) -> tuple[str, str] | None:
        """(gateway, path on it) for this request, or None for an unknown farm.
        Paths without /farms/<id> go to the first farm, as before #54."""
        m = FARM_PATH.match(self.path)
        if not m:
            return self.farms[0]["gateway"], self.path
        farm = next((f for f in self.farms if f["id"] == m.group(1)), None)
        if farm is None or not is_api(m.group(2)):
            return None
        return farm["gateway"], m.group(2)

    def _farm(self) -> dict:
        m = FARM_PATH.match(self.path)
        return next((f for f in self.farms if m and f["id"] == m.group(1)), self.farms[0])

    def _farm_list(self) -> None:
        with ThreadPoolExecutor(len(self.farms)) as pool:
            up = list(pool.map(online, self.farms))
        out = [{**{k: f[k] for k in PUBLIC_KEYS if k in f}, "online": u, "read_only": self.read_only}
               for f, u in zip(self.farms, up)]
        self._send(200, "application/json", json.dumps(out, ensure_ascii=False).encode())

    def _send(self, status: int, ctype: str, data: bytes, date: str | None = None) -> None:
        # 48 h of readings is close to 1 MB of JSON per section; gzip makes it ~10x smaller,
        # which matters when the dashboard is opened over the internet.
        zipped = len(data) > 2048 and "gzip" in (self.headers.get("Accept-Encoding") or "")
        if zipped:
            data = gzip.compress(data, compresslevel=5)
        # Pass on the gateway's Date, not ours: the page measures the gateway's clock with it.
        self.log_request(status)
        self.send_response_only(status)
        self.send_header("Server", self.version_string())
        self.send_header("Date", date or self.date_time_string())
        self.send_header("Content-Type", ctype)
        if zipped:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _forward(self) -> None:
        if self.path.split("?", 1)[0] == "/farms":
            return self._farm_list()
        target = self._target()
        if target is None:
            return self._send(404, "application/json", b'{"detail": "unknown farm"}')
        gateway, path = target
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        req = urllib.request.Request(gateway + path, data=body, method=self.command)
        if self.headers.get("Content-Type"):
            req.add_header("Content-Type", self.headers["Content-Type"])
        req.add_header("X-FG-Viewer", "1")         # a page is open: the agent may run (FG_AGENT_NEEDS_VIEWER)
        token = os.environ.get(self._farm().get("token_env") or "FG_API_TOKEN", "")
        if self.command == "POST" and token:
            req.add_header("X-FG-Token", token)
        date = None
        try:
            with urllib.request.urlopen(req, timeout=180) as res:   # POST /goals can take a while
                status, ctype, data = res.status, res.headers.get("Content-Type"), res.read()
                date = res.headers.get("Date")
        except urllib.error.HTTPError as e:                      # e.g. 409 for an expired approval
            status, ctype, data = e.code, e.headers.get("Content-Type"), e.read()
            date = e.headers.get("Date")
        except (urllib.error.URLError, TimeoutError) as e:
            status, ctype = 502, "application/json"
            data = ('{"detail": "gateway unreachable (%s)"}' % type(e).__name__).encode()
        self._send(status, ctype or "application/json", data, date)

    def do_GET(self):
        if self._is_api():
            return self._forward()
        if not static_allowed(self.path.split("?", 1)[0]):   # the app's files only (same rule as the portal)
            return self.send_error(404)
        return super().do_GET()

    def do_POST(self):
        if not self._is_api():
            return self.send_error(404)
        if self.read_only:
            return self._send(403, "application/json", b'{"detail": "read-only dashboard: approve from Telegram"}')
        return self._forward()

    def end_headers(self):
        if not self._is_api():
            self.send_header("Cache-Control", "no-store")   # always load the latest files while developing
        super().end_headers()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8800)
    ap.add_argument("--gateway", default="http://127.0.0.1:8000")
    ap.add_argument("--farms", help="JSON list of farms (see farms.example.json); overrides --gateway")
    ap.add_argument("--read-only", action=argparse.BooleanOptionalAction, default=None,
                    help="refuse every POST (403) and hide /docs; the default with --farms")
    args = ap.parse_args()

    Handler.farms = load_farms(args.farms, args.gateway.rstrip("/"))
    Handler.read_only = bool(args.farms) if args.read_only is None else args.read_only
    Handler.extensions_map.update({".js": "text/javascript", ".mjs": "text/javascript",
                                   ".webmanifest": "application/manifest+json"})
    server = ThreadingHTTPServer((args.host, args.port), functools.partial(Handler, directory=str(HERE)))
    print(f"Dashboard on http://{'localhost' if args.host in ('127.0.0.1', '0.0.0.0') else args.host}:{args.port}"
          f"  ->  " + ", ".join(f"{f['id']}: {f['gateway']}" for f in Handler.farms)
          + ("  (read-only)" if Handler.read_only else ""))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
