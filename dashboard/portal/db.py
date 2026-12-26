"""Accounts, customers, farms and houses for the FlockGuard portal (SQLite, standard library only).

The model, from the top:

    platform admin (the FlockGuard team)
      └── customer (one company or family farm business)
            ├── farms (a place: "مزرعة الشيخ نجار")
            │     └── houses (one broiler house = one FlockGuard gateway on a Raspberry Pi)
            └── people: owners (see and approve everything of the customer, manage workers)
                        workers (see only the farms an owner gave them, never approve)

Every row of a customer carries customer_id, and every query that a customer's person makes
is scoped by the customer of their session, read from the database on each request, never
from the request (as in SWB Fleet). An id from another customer is "not found", never
"forbidden", so nothing about another customer can be learned by guessing ids.

Passwords: scrypt (hashlib), a random salt per password. Sessions: a random token in an
HttpOnly cookie; only its SHA-256 is stored. Gateway tokens (X-FG-Token) live here, on the
server, and never reach a browser.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA_VERSION = 2
SESSION_DAYS = 14
ROLES = ("admin", "owner", "worker")
ROLE_AR = {"admin": "مدير المنصة", "owner": "مالك", "worker": "عامل"}
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.@-]{3,64}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  phone TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  active INTEGER NOT NULL DEFAULT 1,
  created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  name TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('admin', 'owner', 'worker')),
  customer_id INTEGER REFERENCES customers(id),
  pw_hash TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  must_change INTEGER NOT NULL DEFAULT 1,
  created REAL NOT NULL,
  last_login REAL,
  CHECK ((role = 'admin') = (customer_id IS NULL))
);
CREATE TABLE IF NOT EXISTS farms (
  id INTEGER PRIMARY KEY,
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  name TEXT NOT NULL,
  location TEXT NOT NULL DEFAULT '',
  created REAL NOT NULL,
  UNIQUE (id, customer_id)
);
CREATE TABLE IF NOT EXISTS houses (
  id INTEGER PRIMARY KEY,
  customer_id INTEGER NOT NULL,
  farm_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'real' CHECK (kind IN ('real', 'sim')),
  gateway TEXT NOT NULL,
  token TEXT NOT NULL DEFAULT '',
  viewer_port INTEGER,
  note TEXT NOT NULL DEFAULT '',
  created REAL NOT NULL,
  FOREIGN KEY (farm_id, customer_id) REFERENCES farms(id, customer_id)
);
CREATE TABLE IF NOT EXISTS worker_farms (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  farm_id INTEGER NOT NULL REFERENCES farms(id) ON DELETE CASCADE,
  PRIMARY KEY (user_id, farm_id)
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created REAL NOT NULL,
  expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY,
  ts REAL NOT NULL,
  user_id INTEGER,
  customer_id INTEGER,
  action TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT ''
);
-- a farmer asks for an account on «اطلب حساباً»; the platform admin approves (customer + farm + owner) or refuses
CREATE TABLE IF NOT EXISTS signup_requests (
  id INTEGER PRIMARY KEY,
  ts REAL NOT NULL,
  name TEXT NOT NULL,
  phone TEXT NOT NULL,
  area TEXT NOT NULL DEFAULT '',
  house_type TEXT NOT NULL DEFAULT '',
  birds INTEGER,
  note TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
  decided_by INTEGER,
  decided_at REAL,
  customer_id INTEGER,
  reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_users_customer ON users(customer_id);
CREATE INDEX IF NOT EXISTS idx_farms_customer ON farms(customer_id);
CREATE INDEX IF NOT EXISTS idx_houses_farm ON houses(farm_id);
CREATE INDEX IF NOT EXISTS idx_audit_customer ON audit(customer_id, ts);
"""


class PortalError(Exception):
    """A refused request: status and an Arabic message for the page."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def not_found() -> PortalError:
    return PortalError(404, "غير موجود")


# ---------- passwords ----------
def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${dk.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, dk = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=len(dk) // 2)
        return hmac.compare_digest(got.hex(), dk)
    except (ValueError, TypeError):
        return False


def password_problem(pw: str) -> str | None:
    if not isinstance(pw, str) or len(pw) < 8:
        return "يجب أن تتكون كلمة السر من 8 أحرف على الأقل"
    if len(pw) > 200:
        return "كلمة السر طويلة جداً"
    return None


def new_password() -> str:
    """A temporary password the admin or owner hands over; the person changes it at first sign-in."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3))


# ---------- the database ----------
class PortalDB:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA busy_timeout = 5000")
        if self.path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
            self.conn.execute("PRAGMA synchronous = NORMAL")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _migrate(self) -> None:
        """v2 (22 Dec): the person's phone, and which device each session is on and when it was last used."""
        def cols(t):
            return {r[1] for r in self.conn.execute(f"PRAGMA table_info({t})")}
        if "phone" not in cols("users"):
            self.conn.execute("ALTER TABLE users ADD COLUMN phone TEXT NOT NULL DEFAULT ''")
        have = cols("sessions")
        if "device" not in have:
            self.conn.execute("ALTER TABLE sessions ADD COLUMN device TEXT NOT NULL DEFAULT ''")
        if "last_seen" not in have:
            self.conn.execute("ALTER TABLE sessions ADD COLUMN last_seen REAL")

    # small helpers
    def q(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()) -> dict | None:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def run(self, sql: str, args=()) -> int:
        with self.lock:
            return self.conn.execute(sql, args).lastrowid

    def tx(self):
        """BEGIN IMMEDIATE ... COMMIT, holding the lock (for checks that must not race)."""
        db = self

        class _Tx:
            def __enter__(self):
                db.lock.acquire()
                db.conn.execute("BEGIN IMMEDIATE")
                return db

            def __exit__(self, et, ev, tb):
                try:
                    db.conn.execute("ROLLBACK" if et else "COMMIT")
                finally:
                    db.lock.release()
        return _Tx()

    def log(self, user: dict | None, customer_id: int | None, action: str, detail: dict | str = "") -> None:
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False)
        self.run("INSERT INTO audit (ts, user_id, customer_id, action, detail) VALUES (?, ?, ?, ?, ?)",
                 (time.time(), user["id"] if user else None, customer_id, action, detail))

    # ---------- users and sessions ----------
    def count_admins(self) -> int:
        return self.one("SELECT COUNT(*) n FROM users WHERE role = 'admin' AND active = 1")["n"]

    def create_user(self, username: str, name: str, role: str, customer_id: int | None, password: str,
                    must_change: bool = True) -> int:
        username, name = (username or "").strip(), (name or "").strip()
        if not USERNAME_RE.fullmatch(username):
            raise PortalError(400, "اسم الدخول: من 3 إلى 64 حرفاً إنكليزياً أو رقماً أو . _ - @")
        if not name:
            raise PortalError(400, "اكتب الاسم")
        if role not in ROLES:
            raise PortalError(400, "دور غير معروف")
        if (role == "admin") != (customer_id is None):
            raise PortalError(400, "مدير المنصة لا يتبع عميلاً، أما المالك والعامل فيجب أن يتبعا عميلاً")
        p = password_problem(password)
        if p:
            raise PortalError(400, p)
        if self.one("SELECT id FROM users WHERE username = ?", (username,)):
            raise PortalError(409, "اسم الدخول مستخدم")
        return self.run("INSERT INTO users (username, name, role, customer_id, pw_hash, must_change, created) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (username, name, role, customer_id, hash_password(password), int(must_change), time.time()))

    def login(self, username: str, password: str, device: str = "") -> tuple[str, dict] | None:
        u = self.one("SELECT * FROM users WHERE username = ?", ((username or "").strip(),))
        # always spend the scrypt time, so a wrong username is not faster than a wrong password
        ok = check_password(password or "", u["pw_hash"] if u else hash_password("x" * 12))
        if not u or not ok or not u["active"]:
            return None
        if u["customer_id"] is not None:
            c = self.one("SELECT active FROM customers WHERE id = ?", (u["customer_id"],))
            if not c or not c["active"]:
                return None
        token = secrets.token_urlsafe(32)
        now = time.time()
        self.run("INSERT INTO sessions (token_hash, user_id, created, expires, device, last_seen) VALUES (?, ?, ?, ?, ?, ?)",
                 (_h(token), u["id"], now, now + SESSION_DAYS * 86400, device[:120], now))
        self.run("UPDATE users SET last_login = ? WHERE id = ?", (now, u["id"]))
        self.run("DELETE FROM sessions WHERE expires < ?", (now,))
        return token, u

    def session_user(self, token: str | None) -> dict | None:
        """The signed-in person, read fresh on every request (a new role or a turned-off
        account applies at once)."""
        if not token:
            return None
        row = self.one("SELECT u.*, s.expires, s.last_seen AS session_seen, s.rowid AS session_id FROM sessions s "
                       "JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?", (_h(token),))
        if not row or row["expires"] < time.time() or not row["active"]:
            return None
        if not row["session_seen"] or time.time() - row["session_seen"] > 60:     # «آخر استخدام», at most once a minute
            self.run("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (time.time(), _h(token)))
        if row["customer_id"] is not None:
            c = self.one("SELECT active FROM customers WHERE id = ?", (row["customer_id"],))
            if not c or not c["active"]:
                return None
        row.pop("pw_hash", None)
        return row

    def logout(self, token: str) -> None:
        self.run("DELETE FROM sessions WHERE token_hash = ?", (_h(token),))

    def end_sessions(self, user_id: int) -> None:
        self.run("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    def set_password(self, user_id: int, pw: str, must_change: bool) -> None:
        p = password_problem(pw)
        if p:
            raise PortalError(400, p)
        self.run("UPDATE users SET pw_hash = ?, must_change = ? WHERE id = ?", (hash_password(pw), int(must_change), user_id))

    # ---------- my sessions (the devices I'm signed in on) ----------
    def sessions_of(self, user_id: int) -> list[dict]:
        return self.q("SELECT rowid AS id, created, last_seen, device FROM sessions WHERE user_id = ? AND expires > ? "
                      "ORDER BY COALESCE(last_seen, created) DESC", (user_id, time.time()))

    def end_session(self, user_id: int, session_id: int) -> bool:
        with self.lock:
            return self.conn.execute("DELETE FROM sessions WHERE rowid = ? AND user_id = ?", (session_id, user_id)).rowcount > 0

    # ---------- what a person may see ----------
    def visible_farms(self, user: dict, customer_id: int | None = None) -> list[dict]:
        if user["role"] == "admin":
            if customer_id is None:
                return self.q("SELECT * FROM farms ORDER BY customer_id, name")
            return self.q("SELECT * FROM farms WHERE customer_id = ? ORDER BY name", (customer_id,))
        if user["role"] == "owner":
            return self.q("SELECT * FROM farms WHERE customer_id = ? ORDER BY name", (user["customer_id"],))
        return self.q("SELECT f.* FROM farms f JOIN worker_farms w ON w.farm_id = f.id "
                      "WHERE w.user_id = ? AND f.customer_id = ? ORDER BY f.name", (user["id"], user["customer_id"]))

    def visible_houses(self, user: dict) -> list[dict]:
        farms = {f["id"]: f for f in self.visible_farms(user)}
        if not farms:
            return []
        marks = ",".join("?" * len(farms))
        rows = self.q(f"SELECT * FROM houses WHERE farm_id IN ({marks}) ORDER BY farm_id, name", tuple(farms))
        for h in rows:
            h["farm_name"] = farms[h["farm_id"]]["name"]
        return rows

    def house_for(self, user: dict, house_id: int) -> dict:
        """The house if this person may see it, else 404."""
        h = next((x for x in self.visible_houses(user) if x["id"] == house_id), None)
        if not h:
            raise not_found()
        return h

    def customer_of(self, user: dict, customer_id: int | None) -> int:
        """Which customer a request acts for: an owner's own; an admin names one."""
        if user["role"] == "admin":
            if customer_id is None or not self.one("SELECT id FROM customers WHERE id = ?", (customer_id,)):
                raise not_found()
            return customer_id
        return user["customer_id"]


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
