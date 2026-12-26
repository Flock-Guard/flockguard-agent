"""The FlockGuard portal: one dashboard for many customers, each with farms and houses.

It serves the dashboard's files and, behind a sign-in, forwards each person's requests to
the gateway of a house they may see (the gateways are unchanged: each still runs one house).

    /api/login, /api/logout, /api/me, /api/me/password        signing in
    /farms                       the houses this person may see (the dashboard's farm list)
    /farms/h<id>/<gateway path>  forwarded to that house's gateway, with its X-FG-Token
    /api/team...                 an owner's people (owners and workers, farms per worker)
    /api/admin/...               the FlockGuard team: customers, farms, houses, people
    /api/audit                   who did what

Who may do what (checked here on every request, not only by the page):

    platform admin  every customer, farm, house and person; sees every house, and may approve and send goals
                    (approvals are the owner's: the proposal's rule)
    owner           everything of their own customer: all its farms and houses, approve,
                    send goals to the agent, add workers and owners, give workers farms
    worker          only the farms an owner gave them: readings, charts, tasks, the log; enters deaths and
                    weight samples and confirms tasks done; never approves, never sends goals, never
                    changes the house settings

Writes to a house's gateway (POST), by role:

    /approvals/<id>, /goals, /house, /settings/flock|alerts, /flock/entries/<id>/delete   owner, admin
    /flock/entries (worker: kinds mortality and weight only), /actions/<id>/done   owner, admin, worker
"""
from __future__ import annotations

import gzip
import json
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler
from .static import allowed as static_allowed
from pathlib import Path

from .db import ROLE_AR, PortalDB, PortalError, new_password, not_found

COOKIE = "fg_session"
GATEWAY_API = ("/readings", "/guidance", "/water", "/goals", "/actions", "/approvals", "/events", "/report",
               "/weather", "/db", "/llm/usage", "/flock", "/house", "/health", "/demo/reset", "/impact", "/timeline",
               "/settings", "/camera")
# POSTs forwarded to a gateway, by who may send them (anything else is 404)
OWNER_WRITES = re.compile(r"^/(approvals/[^/]+|goals|house|settings/(?:flock|alerts)|flock/entries/\d+/delete)$")
STAFF_WRITES = re.compile(r"^/(flock/entries|actions/\d+/done)$")      # the worker too
ADMIN_WRITES = re.compile(r"^/demo/reset$")     # «إعادة العرض»: the platform admin only (others get 404)
WORKER_KINDS = {"mortality", "weight"}                                  # what a worker enters in the flock log
HOUSE_PATH = re.compile(r"^/farms/h(\d+)(/[^?#]*)(\?.*)?$")
FAILS_MAX, FAILS_WINDOW_S = 8, 15 * 60          # sign-in attempts per address and name
SIGNUPS_MAX, SIGNUPS_WINDOW_S = 3, 60 * 60      # access requests per address
PHONE_RE = re.compile(r"^\+?[0-9]{6,16}$")
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _phone(v) -> str:
    """One way to write a number: Arabic-Indic digits become 0-9, spaces and dashes go
    («+963 991-234 567» and «+٩٦٣٩٩١٢٣٤٥٦٧» are the same phone)."""
    s = str(v or "").translate(_DIGITS)
    return re.sub(r"[\s\-().]", "", s)[:20]


def device_name(ua: str) -> str:
    """«Chrome على Android» from a User-Agent, for «الأجهزة التي سجّلت منها» (no version, no details)."""
    ua = ua or ""
    os_ = ("Android" if "Android" in ua else "iPhone" if "iPhone" in ua else "iPad" if "iPad" in ua
           else "Windows" if "Windows" in ua else "Mac" if "Macintosh" in ua else "Linux" if "Linux" in ua else "")
    br = ("Edge" if "Edg/" in ua else "Samsung Internet" if "SamsungBrowser" in ua else "Firefox" if "Firefox" in ua
          else "Chrome" if "Chrome" in ua else "Safari" if "Safari" in ua else "")
    if br and os_:
        return f"{br} على {os_}"
    return br or os_ or "جهاز غير معروف"


def _clean(v, n: int) -> str:
    return " ".join(str(v or "").split())[:n]


# how the gateway's report starts its AI usage line (report.py); the second is an older gateway's
AI_LINES = ("المساعد الذكي:", "الذكاء الاصطناعي:")


def _without_ai(path: str, data: bytes) -> bytes:
    """Owners and workers don't see the AI's usage and cost: drop it from the report and the events."""
    try:
        doc = json.loads(data)
    except ValueError:
        return data
    if path == "/report" and isinstance(doc, dict):
        if isinstance(doc.get("data"), dict):
            doc["data"].pop("llm", None)
        if isinstance(doc.get("text"), str):
            doc["text"] = "\n".join(l for l in doc["text"].split("\n") if not l.startswith(AI_LINES))
    elif path == "/events" and isinstance(doc, list):
        doc = [e for e in doc if not (isinstance(e, dict) and e.get("kind") == "llm_usage")]
    else:
        return data
    return json.dumps(doc, ensure_ascii=False).encode()


def _gateway_path(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in GATEWAY_API)


def _online(gateway: str) -> bool:
    try:
        with urllib.request.urlopen(gateway.rstrip("/") + "/guidance", timeout=2) as res:
            return res.status == 200
    except Exception:
        return False


def public_user(u: dict, db: PortalDB) -> dict:
    cust = db.one("SELECT id, name FROM customers WHERE id = ?", (u["customer_id"],)) if u["customer_id"] else None
    return {"id": u["id"], "username": u["username"], "name": u["name"], "role": u["role"], "role_ar": ROLE_AR[u["role"]],
            "phone": u.get("phone") or "", "customer": cust, "must_change": bool(u["must_change"]),
            "can": {"approve": u["role"] in ("owner", "admin"), "goals": u["role"] in ("owner", "admin"),
                    "house": u["role"] in ("owner", "admin"), "log": True, "done": True,
                    "team": u["role"] in ("owner", "admin"), "admin": u["role"] == "admin"}}


class PortalHandler(SimpleHTTPRequestHandler):
    db: PortalDB = None            # set by main()
    secure_cookie = False
    fails: dict = {}
    fails_lock = threading.Lock()
    online_cache: dict = {}        # gateway -> (time, online)

    # ---------- plumbing ----------
    def log_message(self, fmt, *args):            # no request lines with cookies or paths of others
        pass

    def _send(self, status: int, data, ctype="application/json", headers=None, date=None):
        if not isinstance(data, (bytes, bytearray)):
            data = json.dumps(data, ensure_ascii=False).encode()
        zipped = len(data) > 2048 and "gzip" in (self.headers.get("Accept-Encoding") or "")
        if zipped:
            data = gzip.compress(data, compresslevel=5)
        self.send_response_only(status)
        self.send_header("Server", "FlockGuard-portal")
        self.send_header("Date", date or self.date_time_string())
        self.send_header("Content-Type", ctype)
        if zipped:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _err(self, e: PortalError):
        # X-FG-Session: none tells the page that the session itself ended (sign in again); a 401/403 the
        # gateway sends back through _forward has no such header, and the page shows it as an error
        self._send(e.status, {"detail": e.message}, headers={"X-FG-Session": "none"} if getattr(e, "session", False) else None)

    def _token(self) -> str | None:
        c = SimpleCookie(self.headers.get("Cookie") or "")
        return c[COOKIE].value if COOKIE in c else None

    def _user(self) -> dict:
        u = self.db.session_user(self._token())
        if not u:
            e = PortalError(401, "سجّل الدخول")
            e.session = True
            raise e
        return u

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 64 * 1024:
            raise PortalError(413, "الطلب كبير جداً")
        raw = self.rfile.read(n) if n else b""
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            raise PortalError(400, "تعذّرت قراءة الطلب، حدّث الصفحة وحاول مجدداً")
        if not isinstance(data, dict):
            raise PortalError(400, "تعذّرت قراءة الطلب، حدّث الصفحة وحاول مجدداً")
        for k, v in data.items():                # no field is a novel: names 80, notes 500 (audit, 22 Dec)
            if isinstance(v, str) and len(v) > (500 if k in ("note", "reason") else 200):
                raise PortalError(400, "النص طويل جداً")
            if isinstance(v, dict):
                for v2 in v.values():
                    if isinstance(v2, str) and len(v2) > 200:
                        raise PortalError(400, "النص طويل جداً")
        return data

    def _same_origin(self) -> None:
        """Writes only from this site: JSON bodies (a form on another site cannot send them
        without asking first) and, when the browser says where it came from, this host."""
        origin = self.headers.get("Origin")
        if origin and origin.split("://", 1)[-1] != (self.headers.get("Host") or ""):
            raise PortalError(403, "طلب من موقع آخر")
        if self.command == "POST" and "application/json" not in (self.headers.get("Content-Type") or ""):
            raise PortalError(415, "JSON فقط")

    def end_headers(self):
        if not getattr(self, "_api", False):
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    # ---------- dispatch ----------
    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_DELETE(self):
        self._route("DELETE")

    def _route(self, method: str):
        path = self.path.split("?", 1)[0]
        self._api = path.startswith("/api/") or path == "/farms" or path.startswith("/farms/")
        if not self._api:
            if method != "GET":
                return self.send_error(405)
            if not static_allowed(path):        # only the app's own files, never code, tests or the database
                return self.send_error(404)
            return super().do_GET()
        try:
            if method != "GET":
                self._same_origin()
            if path == "/api/login" and method == "POST":
                return self._login()
            if path == "/api/logout" and method == "POST":
                return self._logout()
            if path == "/api/signup" and method == "POST":
                return self._signup()
            user = self._user()
            if user["must_change"] and path not in ("/api/me", "/api/me/password"):
                raise PortalError(403, "غيّر كلمة السر المؤقتة أولاً")
            if path == "/api/me" and method == "GET":
                return self._send(200, public_user(user, self.db))
            if path == "/api/me/password" and method == "POST":
                return self._my_password(user)
            if path.startswith("/api/me"):
                return self._me(user, method, path)
            if path == "/farms" and method == "GET":
                return self._houses(user)
            m = HOUSE_PATH.match(self.path)
            if m:
                return self._forward(user, int(m.group(1)), m.group(2), m.group(3) or "", method)
            if path.startswith("/api/team"):
                return self._team(user, method, path)
            if path.startswith("/api/admin/"):
                return self._admin(user, method, path)
            if path == "/api/audit" and method == "GET":
                return self._audit(user)
            raise not_found()
        except PortalError as e:
            self._err(e)

    def _query(self) -> dict:
        from urllib.parse import parse_qs, urlsplit
        return {k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()}

    # ---------- signing in ----------
    def _login(self):
        b = self._body()
        key = f"{self.client_address[0]}|{(b.get('username') or '').lower()}"
        now = time.time()
        with self.fails_lock:
            recent = [t for t in self.fails.get(key, []) if now - t < FAILS_WINDOW_S]
            self.fails[key] = recent
            if len(recent) >= FAILS_MAX:
                raise PortalError(429, "محاولات كثيرة، حاول مجدداً بعد ربع ساعة")
        got = self.db.login(b.get("username", ""), b.get("password", ""), device_name(self.headers.get("User-Agent")))
        if not got:
            with self.fails_lock:
                self.fails.setdefault(key, []).append(now)
            raise PortalError(401, "اسم الدخول أو كلمة السر غير صحيحة، أو الحساب موقوف")
        token, u = got
        with self.fails_lock:
            self.fails.pop(key, None)
        self.db.log(u, u["customer_id"], "login")
        cookie = f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={14 * 86400}"
        if self.secure_cookie:
            cookie += "; Secure"
        self._send(200, public_user(self.db.session_user(token), self.db), headers={"Set-Cookie": cookie})

    def _logout(self):
        t = self._token()
        if t:
            self.db.logout(t)
        self._send(200, {"ok": True}, headers={"Set-Cookie": f"{COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})

    def _my_password(self, user):
        b = self._body()
        full = self.db.one("SELECT pw_hash FROM users WHERE id = ?", (user["id"],))
        from .db import check_password
        if not check_password(b.get("old", ""), full["pw_hash"]):
            raise PortalError(400, "كلمة السر الحالية غير صحيحة")
        if b.get("new") == b.get("old"):
            raise PortalError(400, "اختر كلمة سر جديدة")
        self.db.set_password(user["id"], b.get("new", ""), must_change=False)
        token = self._token()
        # every other session of this person ends; this one stays
        self.db.run("DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                    (user["id"], __import__("hashlib").sha256(token.encode()).hexdigest()))
        self.db.log(user, user["customer_id"], "password.changed")
        self._send(200, public_user(self.db.session_user(token), self.db))

    # ---------- «اطلب حساباً»: a farmer asks, the platform admin decides ----------
    def _signup(self):
        b = self._body()
        if b.get("website"):                     # a hidden field people never fill: a bot
            return self._send(200, {"ok": True})
        now = time.time()
        key = f"signup|{self.client_address[0]}"
        with self.fails_lock:                    # stored requests per address (a typo doesn't count)
            recent = [t for t in self.fails.get(key, []) if now - t < SIGNUPS_WINDOW_S]
            self.fails[key] = recent
            if len(recent) >= SIGNUPS_MAX:
                raise PortalError(429, "أُرسلت طلبات كثيرة من هذا الجهاز، حاول بعد ساعة")
        name, phone = _clean(b.get("name"), 80), _phone(b.get("phone"))
        if len(name) < 2:
            raise PortalError(400, "اكتب اسمك")
        if not PHONE_RE.fullmatch(phone):
            raise PortalError(400, "اكتب رقم هاتف صحيحاً (أرقام فقط، ويمكن أن يبدأ بـ +)")
        house_type = b.get("house_type") if b.get("house_type") in ("open", "closed") else ""
        birds = b.get("birds")
        if birds not in (None, ""):
            try:
                birds = int(birds)
            except (TypeError, ValueError):
                raise PortalError(400, "عدد الطيور رقم") from None
            if not 50 <= birds <= 500_000:
                raise PortalError(400, "عدد الطيور بين 50 و500000")
        else:
            birds = None
        if self.db.one("SELECT id FROM signup_requests WHERE phone = ? AND status = 'pending'", (phone,)):
            raise PortalError(409, "وصلنا طلب بهذا الرقم، وسنتواصل معك قريباً")
        rid = self.db.run("INSERT INTO signup_requests (ts, name, phone, area, house_type, birds, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
                          (now, name, phone, _clean(b.get("area"), 80), house_type, birds, _clean(b.get("note"), 300)))
        with self.fails_lock:
            self.fails.setdefault(key, []).append(now)
        self.db.log(None, None, "signup.requested", {"request": rid})
        self._send(201, {"ok": True})

    # ---------- «حسابي»: my profile, my devices, what I did ----------
    def _me(self, user, method, path):
        db = self.db
        if path == "/api/me" and method == "POST":
            b = self._body()
            if "name" in b:
                name = _clean(b["name"], 80)
                if len(name) < 2:
                    raise PortalError(400, "اكتب الاسم")
                db.run("UPDATE users SET name = ? WHERE id = ?", (name, user["id"]))
            if "phone" in b:
                phone = _phone(b["phone"])
                if phone and not PHONE_RE.fullmatch(phone):
                    raise PortalError(400, "اكتب رقم هاتف صحيحاً (أرقام فقط، ويمكن أن يبدأ بـ +)")
                db.run("UPDATE users SET phone = ? WHERE id = ?", (phone, user["id"]))
            db.log(user, user["customer_id"], "profile.changed", {k: True for k in ("name", "phone") if k in b})
            return self._send(200, public_user(db.session_user(self._token()), db))
        if path == "/api/me/sessions" and method == "GET":
            return self._send(200, [{**r, "current": r["id"] == user["session_id"]} for r in db.sessions_of(user["id"])])
        if path == "/api/me/sessions/end-others" and method == "POST":
            n = db.run("DELETE FROM sessions WHERE user_id = ? AND rowid != ?", (user["id"], user["session_id"]))
            db.log(user, user["customer_id"], "sessions.ended", {"others": True})
            return self._send(200, {"ok": True})
        m = re.fullmatch(r"/api/me/sessions/(\d+)/end", path)
        if m and method == "POST":
            sid = int(m.group(1))
            if sid == user["session_id"]:
                raise PortalError(400, "لإنهاء هذا الجهاز اضغط «خروج»")
            if not db.end_session(user["id"], sid):
                raise not_found()
            db.log(user, user["customer_id"], "sessions.ended", {"session": sid})
            return self._send(200, {"ok": True})
        if path == "/api/me/activity" and method == "GET":
            rows = db.q("SELECT ts, action, detail FROM audit WHERE user_id = ? ORDER BY id DESC LIMIT 50", (user["id"],))
            return self._send(200, rows)
        raise not_found()

    # ---------- houses and the gateway ----------
    def _is_online(self, gateway: str) -> bool:
        hit = self.online_cache.get(gateway)
        if hit and time.time() - hit[0] < 20:
            return hit[1]
        up = _online(gateway)
        self.online_cache[gateway] = (time.time(), up)
        return up

    def _houses(self, user):
        houses = self.db.visible_houses(user)
        with ThreadPoolExecutor(max(1, min(16, len(houses)))) as pool:
            up = list(pool.map(lambda h: self._is_online(h["gateway"]), houses)) if houses else []
        names = {c["id"]: c["name"] for c in self.db.q("SELECT id, name FROM customers")} if user["role"] == "admin" else {}
        read_only = user["role"] not in ("owner", "admin")   # the admin acts too (owner's choice, 16 Dec: demo video)
        out = []
        for h, u in zip(houses, up):
            out.append({"id": f"h{h['id']}", "name": f"{h['farm_name']} · {h['name']}", "house": h["name"],
                        "farm_id": h["farm_id"], "farm": h["farm_name"], "kind": h["kind"], "note": h["note"],
                        "viewer_port": h["viewer_port"], "online": u, "read_only": read_only,
                        "customer": names.get(h["customer_id"])})
        self._send(200, out)

    def _forward(self, user, house_id: int, path: str, query: str, method: str):
        h = self.db.house_for(user, house_id)
        if not _gateway_path(path):
            raise not_found()
        flock_entry = method == "POST" and path == "/flock/entries"
        if path.startswith("/demo") and (method != "POST" or user["role"] != "admin"):
            raise not_found()   # the demo reset is not there for owners and workers
        if method == "POST":
            if ADMIN_WRITES.match(path):
                pass
            elif STAFF_WRITES.match(path):
                # the flock log and «تم» on a task: the owner and the worker (and the admin, the judges' account)
                if user["role"] not in ("owner", "worker", "admin"):
                    raise PortalError(403, "التسجيل من صلاحية المالك والعامل")
            elif OWNER_WRITES.match(path):
                if user["role"] not in ("owner", "admin"):
                    raise PortalError(403, ("تغيير إعدادات العنبر من صلاحية المالك فقط" if path == "/house" or path.startswith("/settings")
                                            else "الموافقة وإرسال الأهداف من صلاحية المالك فقط") if user["role"] == "worker"
                                      else "الكتابة من صلاحية المالك")
            else:
                raise not_found()
        elif method != "GET":
            raise not_found()
        if path.startswith("/llm") and user["role"] != "admin":
            raise not_found()   # AI usage and cost are for the platform admin only
        if (path == "/goals" or path.startswith("/goals/")) and user["role"] not in ("owner", "admin"):
            raise not_found()   # the goal chat is the owner's: a worker neither sends nor reads it
        if path.startswith("/goals/") and method != "GET":
            raise not_found()   # the goal chat is the owner's (workers don't send goals)
        if path.startswith("/settings") and user["role"] not in ("owner", "admin"):
            raise not_found()   # «الإعدادات» is the owner's page
        if path == "/impact" and user["role"] not in ("owner", "admin"):
            raise not_found()   # «الأثر» is the owner's page (and the judges' admin account)
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)) if method == "POST" else None
        if method == "POST" and path.startswith("/actions/"):
            # «تم» on a task: the gateway learns who confirmed it by role (the admin counts as the owner)
            try:
                doc = json.loads(body or b"{}")
            except ValueError:
                raise PortalError(400, "طلب غير صالح") from None
            if not isinstance(doc, dict):
                raise PortalError(400, "طلب غير صالح")
            doc["by"] = "owner" if user["role"] == "admin" else user["role"]
            body = json.dumps(doc).encode()
        if flock_entry:
            try:
                doc = json.loads(body or b"{}")
            except ValueError:
                raise PortalError(400, "طلب غير صالح") from None
            if not isinstance(doc, dict):
                raise PortalError(400, "طلب غير صالح")
            # the gateway learns the role, never the person; it knows owner and worker, and the admin (the
            # judges' account) logs as the owner (16 Dec: «مصدر القيد غير معروف»)
            doc["source"] = "owner" if user["role"] == "admin" else user["role"]
            if user["role"] == "worker" and doc.get("kind") not in WORKER_KINDS:
                raise PortalError(403, "يسجّل العامل النفوق وأوزان العيّنات فقط")
            body = json.dumps(doc).encode()
        req = urllib.request.Request(h["gateway"].rstrip("/") + path + query, data=body, method=method)
        req.add_header("X-FG-Viewer", "1")         # a signed-in page is open (FG_AGENT_NEEDS_VIEWER)
        if method == "POST":
            req.add_header("Content-Type", "application/json")
            if h["token"]:
                req.add_header("X-FG-Token", h["token"])
        try:
            with urllib.request.urlopen(req, timeout=180) as res:
                status, ctype, data, date = res.status, res.headers.get("Content-Type"), res.read(), res.headers.get("Date")
        except urllib.error.HTTPError as e:
            status, ctype, data, date = e.code, e.headers.get("Content-Type"), e.read(), e.headers.get("Date")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            status, ctype, date = 502, "application/json", None
            data = json.dumps({"detail": "لا اتصال بجهاز المدجنة الآن"}, ensure_ascii=False).encode()
        if method == "GET" and status == 200 and user["role"] != "admin":
            data = _without_ai(path, data)
        if method == "POST":
            what = ("approval.decided" if path.startswith("/approvals/") else "goal.sent" if path == "/goals"
                    else "house.saved" if path == "/house" else "task.done" if path.startswith("/actions/")
                    else "flock.started" if path == "/settings/flock" else "alerts.saved" if path == "/settings/alerts"
                    else "demo.reset" if path == "/demo/reset"
                    else "flock.entry" if flock_entry else "flock.deleted")
            self.db.log(user, h["customer_id"], what, {"house": h["id"], "path": path, "status": status})
        self._send(status, data, ctype or "application/json", date=date)

    # ---------- an owner's people ----------
    def _team(self, user, method, path):
        if user["role"] not in ("owner", "admin"):
            raise not_found()
        q = self._query()
        cid = self.db.customer_of(user, int(q["customer"]) if q.get("customer", "").isdigit() else None)
        if path == "/api/team" and method == "GET":
            people = self.db.q("SELECT id, username, name, role, active, must_change, last_login, created FROM users "
                               "WHERE customer_id = ? ORDER BY role, name", (cid,))
            for p in people:
                p["farm_ids"] = [r["farm_id"] for r in self.db.q("SELECT farm_id FROM worker_farms WHERE user_id = ?", (p["id"],))]
                p["role_ar"] = ROLE_AR[p["role"]]
            farms = self.db.q("SELECT id, name, location FROM farms WHERE customer_id = ? ORDER BY name", (cid,))
            return self._send(200, {"people": people, "farms": farms})
        if path == "/api/team" and method == "POST":
            b = self._body()
            role = b.get("role", "worker")
            if role not in ("owner", "worker"):
                raise PortalError(400, "الدور: مالك أو عامل")
            pw = new_password()
            with self.db.tx():
                uid = self.db.create_user(b.get("username", ""), b.get("name", ""), role, cid, pw)
                self._set_farms(uid, cid, b.get("farm_ids") or [], role)
            self.db.log(user, cid, "team.added", {"user": uid, "role": role})
            return self._send(201, {"id": uid, "password": pw})
        m = re.fullmatch(r"/api/team/(\d+)", path)
        if m and method == "POST":
            uid = int(m.group(1))
            target = self.db.one("SELECT * FROM users WHERE id = ? AND customer_id = ?", (uid, cid))
            if not target:
                raise not_found()
            b = self._body()
            out = {"ok": True}
            with self.db.tx():
                if "name" in b:
                    if not str(b["name"]).strip():
                        raise PortalError(400, "اكتب الاسم")
                    self.db.run("UPDATE users SET name = ? WHERE id = ?", (_clean(b["name"], 80), uid))
                if "role" in b and b["role"] != target["role"]:
                    if b["role"] not in ("owner", "worker"):
                        raise PortalError(400, "الدور: مالك أو عامل")
                    if uid == user["id"]:
                        raise PortalError(400, "لا يمكنك تغيير دورك")
                    if target["role"] == "owner":
                        self._keep_an_owner(cid, uid)
                    self.db.run("UPDATE users SET role = ? WHERE id = ?", (b["role"], uid))
                    if b["role"] == "owner":
                        self.db.run("DELETE FROM worker_farms WHERE user_id = ?", (uid,))
                if "active" in b and bool(b["active"]) != bool(target["active"]):
                    if uid == user["id"]:
                        raise PortalError(400, "لا يمكنك إيقاف حسابك")
                    if not b["active"] and target["role"] == "owner":
                        self._keep_an_owner(cid, uid)
                    self.db.run("UPDATE users SET active = ? WHERE id = ?", (int(bool(b["active"])), uid))
                    if not b["active"]:
                        self.db.end_sessions(uid)
                if "farm_ids" in b:
                    role = self.db.one("SELECT role FROM users WHERE id = ?", (uid,))["role"]
                    self._set_farms(uid, cid, b["farm_ids"] or [], role)
                if b.get("reset_password"):
                    if uid == user["id"]:
                        raise PortalError(400, "غيّر كلمة سرك من «حسابي»")
                    pw = new_password()
                    self.db.set_password(uid, pw, must_change=True)
                    self.db.end_sessions(uid)
                    out["password"] = pw
            self.db.log(user, cid, "team.changed", {"user": uid, **{k: b[k] for k in ("role", "active", "farm_ids") if k in b},
                                                    **({"reset_password": True} if b.get("reset_password") else {})})
            return self._send(200, out)
        raise not_found()

    def _decide_request(self, user, rid: int):
        """approve: a customer (the farmer's name), a farm (his area), and his owner account with a temporary
        password the admin hands over; the house is added once a device is installed. reject: kept with the reason."""
        db, b = self.db, self._body()
        r = db.one("SELECT * FROM signup_requests WHERE id = ?", (rid,))
        if not r:
            raise not_found()
        if r["status"] != "pending":
            raise PortalError(409, "قُرّر هذا الطلب من قبل")
        if b.get("action") == "reject":
            db.run("UPDATE signup_requests SET status = 'rejected', decided_by = ?, decided_at = ?, reason = ? WHERE id = ?",
                   (user["id"], time.time(), _clean(b.get("reason"), 200), rid))
            db.log(user, None, "signup.rejected", {"request": rid})
            return self._send(200, {"ok": True})
        if b.get("action") != "approve":
            raise PortalError(400, "اختر: قبول أو رفض")
        pw = new_password()
        farm = _clean(b.get("farm_name"), 80) or (f"مزرعة {r['area']}" if r["area"] else "المزرعة")
        with db.tx():
            cid = db.run("INSERT INTO customers (name, phone, note, created) VALUES (?, ?, ?, ?)",
                         (_clean(b.get("customer_name"), 80) or r["name"], r["phone"],
                          f"من طلب حساب #{rid}" + (f" · {r['note']}" if r["note"] else ""), time.time()))
            db.run("INSERT INTO farms (customer_id, name, location, created) VALUES (?, ?, ?, ?)",
                   (cid, farm, r["area"], time.time()))
            uid = db.create_user(b.get("username", ""), r["name"], "owner", cid, pw)
            db.run("UPDATE users SET phone = ? WHERE id = ?", (r["phone"], uid))
            db.run("UPDATE signup_requests SET status = 'approved', decided_by = ?, decided_at = ?, customer_id = ? WHERE id = ?",
                   (user["id"], time.time(), cid, rid))
        db.log(user, cid, "signup.approved", {"request": rid, "owner": uid})
        return self._send(201, {"customer_id": cid, "owner_id": uid, "password": pw})

    def _keep_an_owner(self, cid: int, leaving: int) -> None:
        n = self.db.one("SELECT COUNT(*) n FROM users WHERE customer_id = ? AND role = 'owner' AND active = 1 AND id != ?",
                        (cid, leaving))["n"]
        if n == 0:
            raise PortalError(400, "يجب أن يبقى مالك واحد فعّال على الأقل")

    def _set_farms(self, uid: int, cid: int, farm_ids, role: str) -> None:
        if role != "worker":
            self.db.run("DELETE FROM worker_farms WHERE user_id = ?", (uid,))
            return
        ids = {int(f) for f in farm_ids if str(f).isdigit()}
        own = {r["id"] for r in self.db.q("SELECT id FROM farms WHERE customer_id = ?", (cid,))}
        if ids - own:
            raise not_found()
        self.db.run("DELETE FROM worker_farms WHERE user_id = ?", (uid,))
        for f in ids:
            self.db.run("INSERT INTO worker_farms (user_id, farm_id) VALUES (?, ?)", (uid, f))

    # ---------- the FlockGuard team ----------
    def _admin(self, user, method, path):
        if user["role"] != "admin":
            raise not_found()
        db = self.db
        if path == "/api/admin/requests" and method == "GET":
            return self._send(200, db.q("SELECT * FROM signup_requests ORDER BY status = 'pending' DESC, ts DESC LIMIT 100"))
        m = re.fullmatch(r"/api/admin/requests/(\d+)", path)
        if m and method == "POST":
            return self._decide_request(user, int(m.group(1)))
        if path == "/api/admin/customers" and method == "GET":
            rows = db.q("SELECT * FROM customers ORDER BY name")
            for c in rows:
                c["farms"] = db.one("SELECT COUNT(*) n FROM farms WHERE customer_id = ?", (c["id"],))["n"]
                c["houses"] = db.one("SELECT COUNT(*) n FROM houses WHERE customer_id = ?", (c["id"],))["n"]
                c["people"] = db.one("SELECT COUNT(*) n FROM users WHERE customer_id = ?", (c["id"],))["n"]
            return self._send(200, rows)
        if path == "/api/admin/customers" and method == "POST":
            b = self._body()
            name = _clean(b.get("name"), 80)
            if not name:
                raise PortalError(400, "اكتب اسم العميل")
            owner = b.get("owner") or {}
            pw = new_password()
            with db.tx():
                cid = db.run("INSERT INTO customers (name, phone, note, created) VALUES (?, ?, ?, ?)",
                             (name, str(b.get("phone") or ""), str(b.get("note") or ""), time.time()))
                uid = db.create_user(owner.get("username", ""), owner.get("name", ""), "owner", cid, pw)
            db.log(user, cid, "customer.created", {"name": name, "owner": uid})
            return self._send(201, {"id": cid, "owner_id": uid, "password": pw})
        m = re.fullmatch(r"/api/admin/customers/(\d+)", path)
        if m:
            cid = int(m.group(1))
            c = db.one("SELECT * FROM customers WHERE id = ?", (cid,))
            if not c:
                raise not_found()
            if method == "GET":
                farms = db.q("SELECT * FROM farms WHERE customer_id = ? ORDER BY name", (cid,))
                houses = db.q("SELECT id, farm_id, name, kind, gateway, viewer_port, note, token != '' AS has_token "
                              "FROM houses WHERE customer_id = ? ORDER BY name", (cid,))
                for f in farms:
                    f["houses"] = [h for h in houses if h["farm_id"] == f["id"]]
                ready = db.one("SELECT COUNT(*) n FROM users WHERE customer_id = ? AND role = 'owner' AND active = 1 AND must_change = 0",
                               (cid,))["n"] > 0
                return self._send(200, {**c, "farms": farms, "owner_ready": ready})
            if method == "POST":
                b = self._body()
                for k in ("name", "phone", "note"):
                    if k in b:
                        if k == "name" and not str(b[k]).strip():
                            raise PortalError(400, "اكتب اسم العميل")
                        db.run(f"UPDATE customers SET {k} = ? WHERE id = ?", (str(b[k]).strip(), cid))
                if "active" in b:
                    db.run("UPDATE customers SET active = ? WHERE id = ?", (int(bool(b["active"])), cid))
                    if not b["active"]:
                        db.run("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE customer_id = ?)", (cid,))
                db.log(user, cid, "customer.changed", {k: b[k] for k in b if k in ("name", "phone", "note", "active")})
                return self._send(200, {"ok": True})
        m = re.fullmatch(r"/api/admin/customers/(\d+)/farms", path)
        if m and method == "POST":
            cid = int(m.group(1))
            if not db.one("SELECT id FROM customers WHERE id = ?", (cid,)):
                raise not_found()
            b = self._body()
            name = _clean(b.get("name"), 80)
            if not name:
                raise PortalError(400, "اكتب اسم المزرعة")
            fid = db.run("INSERT INTO farms (customer_id, name, location, created) VALUES (?, ?, ?, ?)",
                         (cid, name, str(b.get("location") or "").strip(), time.time()))
            db.log(user, cid, "farm.created", {"farm": fid, "name": name})
            return self._send(201, {"id": fid})
        m = re.fullmatch(r"/api/admin/farms/(\d+)", path)
        if m:
            f = db.one("SELECT * FROM farms WHERE id = ?", (int(m.group(1)),))
            if not f:
                raise not_found()
            if method == "POST":
                b = self._body()
                for k in ("name", "location"):
                    if k in b:
                        if k == "name" and not str(b[k]).strip():
                            raise PortalError(400, "اكتب اسم المزرعة")
                        db.run(f"UPDATE farms SET {k} = ? WHERE id = ?", (str(b[k]).strip(), f["id"]))
                db.log(user, f["customer_id"], "farm.changed", {"farm": f["id"]})
                return self._send(200, {"ok": True})
            if method == "DELETE":
                if db.one("SELECT id FROM houses WHERE farm_id = ?", (f["id"],)):
                    raise PortalError(400, "احذف عنابر المزرعة أولاً")
                db.run("DELETE FROM farms WHERE id = ?", (f["id"],))
                db.log(user, f["customer_id"], "farm.deleted", {"farm": f["id"], "name": f["name"]})
                return self._send(200, {"ok": True})
        m = re.fullmatch(r"/api/admin/farms/(\d+)/houses", path)
        if m and method == "POST":
            f = db.one("SELECT * FROM farms WHERE id = ?", (int(m.group(1)),))
            if not f:
                raise not_found()
            h = self._house_fields(self._body(), new=True)
            hid = db.run("INSERT INTO houses (customer_id, farm_id, name, kind, gateway, token, viewer_port, note, created) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (f["customer_id"], f["id"], h["name"], h["kind"], h["gateway"], h.get("token", ""),
                          h.get("viewer_port"), h.get("note", ""), time.time()))
            db.log(user, f["customer_id"], "house.created", {"house": hid, "name": h["name"]})
            return self._send(201, {"id": hid})
        m = re.fullmatch(r"/api/admin/houses/(\d+)", path)
        if m:
            h0 = db.one("SELECT * FROM houses WHERE id = ?", (int(m.group(1)),))
            if not h0:
                raise not_found()
            if method == "POST":
                h = self._house_fields(self._body(), new=False)
                for k, v in h.items():
                    db.run(f"UPDATE houses SET {k} = ? WHERE id = ?", (v, h0["id"]))
                self.online_cache.pop(h0["gateway"], None)
                db.log(user, h0["customer_id"], "house.changed", {"house": h0["id"], "fields": sorted(k for k in h if k != "token")
                                                                  + (["token"] if "token" in h else [])})
                return self._send(200, {"ok": True})
            if method == "DELETE":
                db.run("DELETE FROM houses WHERE id = ?", (h0["id"],))
                db.log(user, h0["customer_id"], "house.deleted", {"house": h0["id"], "name": h0["name"]})
                return self._send(200, {"ok": True})
        if path == "/api/admin/admins" and method == "GET":
            return self._send(200, db.q("SELECT id, username, name, active, last_login FROM users WHERE role = 'admin' ORDER BY name"))
        if path == "/api/admin/admins" and method == "POST":
            b = self._body()
            pw = new_password()
            uid = db.create_user(b.get("username", ""), b.get("name", ""), "admin", None, pw)
            db.log(user, None, "admin.added", {"user": uid})
            return self._send(201, {"id": uid, "password": pw})
        raise not_found()

    def _house_fields(self, b: dict, new: bool) -> dict:
        out = {}
        if new or "name" in b:
            out["name"] = _clean(b.get("name"), 80)
            if not out["name"]:
                raise PortalError(400, "اكتب اسم العنبر")
        if new or "kind" in b:
            out["kind"] = b.get("kind") or "real"
            if out["kind"] not in ("real", "sim"):
                raise PortalError(400, "النوع: حقيقي أو محاكاة")
        if new or "gateway" in b:
            gw = str(b.get("gateway") or "").strip().rstrip("/")
            if not re.fullmatch(r"https?://[A-Za-z0-9.\-\[\]:]+(/[A-Za-z0-9._~\-/]*)?", gw):
                raise PortalError(400, "عنوان البوابة: مثل http://192.168.1.20:8000")
            out["gateway"] = gw
        if b.get("token") is not None and (new or b.get("token") != ""):
            out["token"] = str(b["token"]).strip()          # "" on edit = keep; to clear, send "-"
            if out["token"] == "-":
                out["token"] = ""
        if "viewer_port" in b:
            vp = b.get("viewer_port")
            out["viewer_port"] = int(vp) if str(vp or "").isdigit() and 0 < int(vp) < 65536 else None
        if "note" in b:
            out["note"] = str(b.get("note") or "").strip()
        return out

    def _audit(self, user):
        q = self._query()
        if user["role"] == "worker":
            raise not_found()
        cid = self.db.customer_of(user, int(q["customer"]) if q.get("customer", "").isdigit() else None) \
            if (user["role"] != "admin" or q.get("customer")) else None
        if cid is None:
            rows = self.db.q("SELECT a.*, u.name AS who FROM audit a LEFT JOIN users u ON u.id = a.user_id ORDER BY a.id DESC LIMIT 200")
        else:
            rows = self.db.q("SELECT a.*, u.name AS who FROM audit a LEFT JOIN users u ON u.id = a.user_id "
                             "WHERE a.customer_id = ? ORDER BY a.id DESC LIMIT 200", (cid,))
        self._send(200, rows)


def make_handler(db: PortalDB, directory: Path, secure_cookie: bool = False):
    import functools

    class H(PortalHandler):
        pass
    H.db, H.secure_cookie, H.fails, H.online_cache = db, secure_cookie, {}, {}
    H.extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript", ".mjs": "text/javascript",
                       ".webmanifest": "application/manifest+json"}
    return functools.partial(H, directory=str(directory))
