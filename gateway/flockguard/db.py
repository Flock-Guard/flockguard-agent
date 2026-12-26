"""SQLite storage: readings, actions, approvals, device state, settings and an
event log (the "Database API" tool).  docs/database.md explains every table.

Durability (the gateway runs on a Raspberry Pi SD card and acceptance test 9
pulls its power):
    journal_mode=WAL      a write is appended to a log; a power cut mid-write
                          loses at most that write, never the database
    synchronous=NORMAL    the safe, fast pairing with WAL
    busy_timeout=5000     a second writer (the CLI, a backup) waits instead of
                          failing with "database is locked"
Schema changes are numbered migrations tracked in PRAGMA user_version, so an
existing database on the Pi is upgraded in place and keeps its data.

Command line (no sqlite3 binary needed on the Pi):
    python -m flockguard.db status [--db flockguard.db]
    python -m flockguard.db check  [--db flockguard.db]
    python -m flockguard.db backup [--db flockguard.db] [--to FILE | --dir backups]
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

# -- schema -------------------------------------------------------------------
# Each migration runs once, in order, inside one transaction together with the
# user_version bump: it either fully applies or not at all.  Never edit a
# migration that has shipped; add a new one.
MIGRATIONS: list[tuple[int, str, list[str]]] = [
    (1, "baseline: readings, actions, approvals, settings, events", [
        """CREATE TABLE IF NOT EXISTS readings (
            id INTEGER PRIMARY KEY, ts REAL NOT NULL, section TEXT NOT NULL,
            temp REAL, rh REAL, co2 REAL, nh3 REAL, tank_l REAL, ok INTEGER DEFAULT 1)""",
        "CREATE INDEX IF NOT EXISTS ix_readings ON readings(section, ts)",
        """CREATE TABLE IF NOT EXISTS actions (
            id INTEGER PRIMARY KEY, ts REAL NOT NULL, section TEXT, device TEXT NOT NULL,
            value TEXT, category TEXT NOT NULL, status TEXT NOT NULL, reason TEXT, detail TEXT)""",
        """CREATE TABLE IF NOT EXISTS approvals (
            id INTEGER PRIMARY KEY, ts REAL NOT NULL, action_id INTEGER NOT NULL,
            expires_at REAL NOT NULL, status TEXT NOT NULL, decided_by TEXT, decided_at REAL)""",
        "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT, ts REAL NOT NULL)",
        """CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY, ts REAL NOT NULL, kind TEXT NOT NULL, section TEXT, detail TEXT)""",
    ]),
    (2, "device state survives a restart; ack result on every action; device state per reading", [
        """CREATE TABLE IF NOT EXISTS device_state (
            section TEXT NOT NULL, device TEXT NOT NULL, value REAL NOT NULL,
            source TEXT NOT NULL, ts REAL NOT NULL, PRIMARY KEY (section, device))""",
        "ALTER TABLE actions ADD COLUMN cmd_id TEXT",
        "ALTER TABLE actions ADD COLUMN ack_status TEXT",
        "ALTER TABLE actions ADD COLUMN acked_at REAL",
        "ALTER TABLE actions ADD COLUMN ack_ms INTEGER",
        "ALTER TABLE readings ADD COLUMN devices TEXT",
    ]),
    (3, "indexes for the dashboard, the report and pending approvals", [
        "CREATE INDEX IF NOT EXISTS ix_actions_ts ON actions(ts)",
        "CREATE INDEX IF NOT EXISTS ix_events_kind_ts ON events(kind, ts)",
        "CREATE INDEX IF NOT EXISTS ix_events_ts ON events(ts)",
        "CREATE INDEX IF NOT EXISTS ix_approvals_status ON approvals(status)",
        "CREATE INDEX IF NOT EXISTS ix_approvals_action ON approvals(action_id)",
    ]),
    (4, "flock log: deaths, night visits, fuel and electricity entered by people (impact measures)", [
        """CREATE TABLE IF NOT EXISTS flock_log (
            id INTEGER PRIMARY KEY, ts REAL NOT NULL, day TEXT NOT NULL, flock TEXT NOT NULL,
            kind TEXT NOT NULL, section TEXT, value REAL NOT NULL, unit TEXT,
            source TEXT NOT NULL, note TEXT, deleted INTEGER NOT NULL DEFAULT 0)""",
        "CREATE INDEX IF NOT EXISTS ix_flock_log ON flock_log(flock, kind, day)",
    ]),
    (5, "worker confirms tasks and manual actions; a weight sample keeps each bird's weight", [
        "ALTER TABLE actions ADD COLUMN confirmed_at REAL",
        "ALTER TABLE flock_log ADD COLUMN data TEXT",
    ]),
    (6, "an entry sent again from a phone's offline queue is stored once", [
        "ALTER TABLE flock_log ADD COLUMN client_id TEXT",
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_flock_log_client ON flock_log(client_id) WHERE client_id IS NOT NULL",
    ]),
]
LATEST_VERSION = MIGRATIONS[-1][0]
DEVICE_NAMES = {"fan", "curtain", "heater", "mist", "alarm"}   # what the ESP32 reports in "state"
BACKUP_KEEP = 7


class SchemaTooNew(RuntimeError):
    """The database was written by a newer gateway; refuse rather than corrupt it."""


class DB:
    def __init__(self, path: str = ":memory:", busy_timeout_ms: int = 5000):
        self.path = path
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=busy_timeout_ms / 1000)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        self.conn.execute("PRAGMA foreign_keys=ON")
        if self.in_memory:
            self.journal_mode = self.conn.execute("PRAGMA journal_mode").fetchone()[0]
        else:
            self.journal_mode = self.conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            self.conn.execute("PRAGMA synchronous=NORMAL")
        self.migrated_from = self.migrate()
        # a demo reset starts the rate limits afresh (actions before it don't count); 0 = never reset
        self.epoch = float(self.get_setting("demo_epoch", 0) or 0)

    @property
    def in_memory(self) -> bool:
        return self.path in ("", ":memory:") or self.path.startswith("file::memory:")

    # -- migrations ----------------------------------------------------------
    def version(self) -> int:
        with self._lock:
            return self.conn.execute("PRAGMA user_version").fetchone()[0]

    def migrate(self) -> int:
        """Bring the schema to LATEST_VERSION; returns the version found."""
        with self._lock:
            found = self.version()
            if found > LATEST_VERSION:
                raise SchemaTooNew(f"database schema v{found} is newer than this gateway (v{LATEST_VERSION}); "
                                   f"update the gateway code instead of opening it with an old one")
            if found == LATEST_VERSION:
                return found
            has_tables = self.conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0] > 0
            if has_tables and not self.in_memory:
                # safety copy before changing a database that already holds data
                # (a database from before versioning has user_version 0 but tables)
                self.backup(f"{self.path}.pre-v{LATEST_VERSION}.bak")
            for number, _title, statements in MIGRATIONS:
                if number <= found:
                    continue
                try:
                    self.conn.execute("BEGIN IMMEDIATE")
                    for sql in statements:
                        self.conn.execute(sql)
                    self.conn.execute(f"PRAGMA user_version={number}")
                    self.conn.execute("COMMIT")
                except Exception:
                    self.conn.execute("ROLLBACK")
                    raise
            return found

    # -- generic helpers ---------------------------------------------------
    def _exec(self, sql: str, args: tuple = ()) -> int:
        with self._lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.lastrowid

    def _change(self, sql: str, args: tuple = ()) -> int:
        """Run an UPDATE/DELETE and return how many rows it changed."""
        with self._lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.rowcount

    def _all(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    # -- flock log (impact measures entered by people) --------------------------
    def add_flock_entry(self, *, day: str, flock: str, kind: str, value: float, source: str,
                        section: str | None = None, unit: str | None = None, note: str | None = None,
                        data: Any = None, client_id: str | None = None) -> int:
        return self._exec("INSERT INTO flock_log(ts,day,flock,kind,section,value,unit,source,note,data,client_id) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (time.time(), day, flock, kind, section, float(value), unit, source, note,
                           None if data is None else json.dumps(data), client_id))

    def move_flock_entries(self, old: str, new: str) -> int:
        """The flock's start date (its id) was corrected: its entries stay with it."""
        return self._change("UPDATE flock_log SET flock=? WHERE flock=?", (new, old))

    def flock_entry_by_client(self, client_id: str) -> dict | None:
        rows = self._all("SELECT * FROM flock_log WHERE client_id=?", (client_id,))
        return rows[0] if rows else None

    def flock_entries(self, flock: str | None = None) -> list[dict[str, Any]]:
        if flock:
            return self._all("SELECT * FROM flock_log WHERE deleted=0 AND flock=? ORDER BY day, ts", (flock,))
        return self._all("SELECT * FROM flock_log WHERE deleted=0 ORDER BY day, ts")

    def delete_flock_entry(self, entry_id: int) -> bool:
        """Soft delete: the row stays for the record, it just stops counting."""
        return self._change("UPDATE flock_log SET deleted=1 WHERE id=? AND deleted=0", (entry_id,)) == 1

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # -- readings ----------------------------------------------------------
    def add_reading(self, section: str, r: dict, ts: float | None = None) -> int:
        state = r.get("state")
        devices = json.dumps(state) if isinstance(state, dict) else None
        return self._exec(
            "INSERT INTO readings(ts,section,temp,rh,co2,nh3,tank_l,ok,devices) VALUES(?,?,?,?,?,?,?,?,?)",
            (ts or time.time(), section, r.get("temp"), r.get("rh"), r.get("co2"),
             r.get("nh3"), r.get("tank_l"), int(r.get("ok", True)), devices),
        )

    def latest(self, section: str) -> dict | None:
        rows = self._all("SELECT * FROM readings WHERE section=? ORDER BY ts DESC LIMIT 1", (section,))
        return rows[0] if rows else None

    def history(self, section: str, hours: float) -> list[dict]:
        since = time.time() - hours * 3600
        return self._all("SELECT * FROM readings WHERE section=? AND ts>=? ORDER BY ts", (section, since))

    # -- device state (last known position of each actuator) ------------------
    def set_device_state(self, section: str, devices: dict, source: str, ts: float | None = None) -> int:
        """Upsert the known devices; unknown names and non-numbers are ignored
        (the ESP32 contract: fan, curtain, heater, mist, alarm as numbers)."""
        ts = ts or time.time()
        rows = []
        for dev, val in (devices or {}).items():
            if dev not in DEVICE_NAMES:
                continue
            try:
                rows.append((section, dev, float(val), source, ts))
            except (TypeError, ValueError):
                continue
        if not rows:
            return 0
        with self._lock:
            self.conn.executemany(
                "INSERT INTO device_state(section,device,value,source,ts) VALUES(?,?,?,?,?) "
                "ON CONFLICT(section,device) DO UPDATE SET value=excluded.value, source=excluded.source, "
                "ts=excluded.ts WHERE excluded.ts >= device_state.ts", rows)
            self.conn.commit()
        return len(rows)

    def device_state(self, section: str) -> dict:
        return {r["device"]: _num(r["value"])
                for r in self._all("SELECT device,value FROM device_state WHERE section=?", (section,))}

    def device_state_rows(self) -> list[dict]:
        return self._all("SELECT * FROM device_state ORDER BY section, device")

    # -- actions & approvals -----------------------------------------------
    def add_action(self, a: dict, category: str, status: str) -> int:
        return self._exec(
            "INSERT INTO actions(ts,section,device,value,category,status,reason,detail) VALUES(?,?,?,?,?,?,?,?)",
            (time.time(), a.get("section"), a["device"], json.dumps(a.get("value")), category,
             status, a.get("reason", ""), json.dumps(a, ensure_ascii=False)),
        )

    def set_action_status(self, action_id: int, status: str) -> None:
        self._exec("UPDATE actions SET status=? WHERE id=?", (status, action_id))

    def demo_reset(self, now: float) -> dict:
        """Close everything left open by the last demo session: pending approvals and their actions,
        open worker items. Nothing is deleted; history stays for the report."""
        with self._lock:
            ap = self._change("UPDATE approvals SET status='cancelled', decided_by='demo_reset', decided_at=? "
                              "WHERE status='pending'", (now,))
            act = self._change("UPDATE actions SET status='cancelled' WHERE status IN ('waiting_approval','assigned')")
            tasks = self._change("UPDATE actions SET status='cancelled' WHERE confirmed_at IS NULL AND status='done' "
                                 "AND device IN ('worker_task','feed_schedule','isolate_section')")
        self.set_setting("demo_epoch", now)
        self.set_setting("target_temp_c", None)
        self.epoch = now
        return {"approvals": ap, "actions": act, "tasks": tasks}

    def confirm_action(self, action_id: int, new_status: str | None = None) -> bool:
        """The worker says it's done: set confirmed_at once (and the status, for a manual action).
        False if it was already confirmed."""
        if new_status:
            return self._change("UPDATE actions SET confirmed_at=?, status=? WHERE id=? AND confirmed_at IS NULL",
                                (time.time(), new_status, action_id)) == 1
        return self._change("UPDATE actions SET confirmed_at=? WHERE id=? AND confirmed_at IS NULL",
                            (time.time(), action_id)) == 1

    def set_action_ack(self, action_id: int, ack: dict, sent_at: float, acked_at: float | None = None) -> None:
        """Store the ESP32's answer: status, when it came and how long it took.
        A missing ack (no_ack) keeps acked_at and ack_ms empty."""
        status = ack.get("status")
        if status == "no_ack":
            acked_at, ms = None, None
        else:
            acked_at = acked_at or time.time()
            ms = max(0, round((acked_at - sent_at) * 1000))
        self._exec("UPDATE actions SET cmd_id=?, ack_status=?, acked_at=?, ack_ms=? WHERE id=?",
                   (ack.get("id"), status, acked_at, ms, action_id))

    def get_action(self, action_id: int) -> dict | None:
        rows = self._all("SELECT * FROM actions WHERE id=?", (action_id,))
        if not rows:
            return None
        row = rows[0]
        row["action"] = json.loads(row["detail"])
        return row

    def actions(self, limit: int = 50) -> list[dict]:
        return self._all("SELECT * FROM actions ORDER BY id DESC LIMIT ?", (limit,))

    def recent_actions(self, section: str | None, since: float) -> list[dict]:
        """Actions that actually ran or were sent (for the rules engine's rate
        limits): not the rejected, waiting or expired ones. Nothing from before a demo reset."""
        since = max(since, self.epoch)
        return self._all("SELECT ts, device, value, status FROM actions WHERE section IS ? AND ts>=? "
                         "AND status NOT IN ('rejected_by_rules','waiting_approval','rejected_by_owner','expired','replaced','cancelled') "
                         "ORDER BY ts", (section, since))

    def ack_times(self, since: float) -> list[dict]:
        return self._all("SELECT section, device, ack_status, ack_ms FROM actions "
                         "WHERE ts>=? AND ack_status IS NOT NULL ORDER BY ts", (since,))

    def add_approval(self, action_id: int, expires_at: float) -> int:
        return self._exec(
            "INSERT INTO approvals(ts,action_id,expires_at,status) VALUES(?,?,?,?)",
            (time.time(), action_id, expires_at, "pending"),
        )

    def get_approval(self, approval_id: int) -> dict | None:
        rows = self._all("SELECT * FROM approvals WHERE id=?", (approval_id,))
        return rows[0] if rows else None

    def claim_approval(self, approval_id: int, status: str, by: str) -> bool:
        """Move a pending approval to approved / rejected / expired in one atomic
        step.  True only for the single caller that made the change, so the
        Telegram button, the dashboard and the expiry timer can never all act
        on the same request."""
        return self._change("UPDATE approvals SET status=?, decided_by=?, decided_at=? "
                            "WHERE id=? AND status='pending'",
                            (status, by, time.time(), approval_id)) == 1

    def decide_approval(self, approval_id: int, status: str, by: str) -> None:
        """Kept for old callers; new code uses claim_approval()."""
        self.claim_approval(approval_id, status, by)

    def approvals(self, status: str | None = None) -> list[dict]:
        if status:
            return self._all("SELECT * FROM approvals WHERE status=? ORDER BY id DESC", (status,))
        return self._all("SELECT * FROM approvals ORDER BY id DESC LIMIT 50")

    # -- settings (owner-approved values such as a target-temperature override) --
    def get_setting(self, key: str, default: Any = None) -> Any:
        rows = self._all("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def set_setting(self, key: str, value: Any) -> None:
        if value is None:
            self._exec("DELETE FROM settings WHERE key=?", (key,))
        else:
            self._exec("INSERT OR REPLACE INTO settings(key,value,ts) VALUES(?,?,?)",
                       (key, json.dumps(value, ensure_ascii=False), time.time()))

    # -- events (audit log + reports) ---------------------------------------
    def log(self, kind: str, section: str | None = None, **detail) -> int:
        return self._exec("INSERT INTO events(ts,kind,section,detail) VALUES(?,?,?,?)",
                          (time.time(), kind, section, json.dumps(detail, ensure_ascii=False, default=str)))

    def events(self, since_hours: float = 24, kind: str | None = None) -> list[dict]:
        since = time.time() - since_hours * 3600
        if kind:
            return self._all("SELECT * FROM events WHERE kind=? AND ts>=? ORDER BY ts", (kind, since))
        return self._all("SELECT * FROM events WHERE ts>=? ORDER BY ts", (since,))

    # -- health and backups --------------------------------------------------
    def integrity(self) -> str:
        """'ok' when SQLite finds no damage."""
        with self._lock:
            return self.conn.execute("PRAGMA integrity_check").fetchone()[0]

    def backup(self, dest: str) -> str:
        """Consistent copy of the live database (safe while the gateway writes)."""
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        tmp = f"{dest}.part"
        out = sqlite3.connect(tmp)
        try:
            with self._lock:
                self.conn.backup(out)
            out.execute("PRAGMA journal_mode=DELETE")      # one self-contained file
        finally:
            out.close()
        os.replace(tmp, dest)                              # never leave a half-written backup
        return dest

    def backup_daily(self, directory: str, keep: int = BACKUP_KEEP, today: dt.date | None = None) -> str | None:
        """flockguard-YYYY-MM-DD.db in `directory`, keeping the newest `keep`."""
        if self.in_memory:
            return None
        day = (today or dt.date.today()).isoformat()
        dest = self.backup(str(Path(directory) / f"flockguard-{day}.db"))
        olds = sorted(Path(directory).glob("flockguard-????-??-??.db"))
        for p in olds[:-keep] if keep > 0 else []:
            p.unlink(missing_ok=True)
        return dest

    def status(self) -> dict:
        counts = {t: self._all(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"]
                  for t in ("readings", "actions", "approvals", "events", "settings", "device_state", "flock_log")}
        size = None if self.in_memory else sum(
            os.path.getsize(p) for p in (self.path, f"{self.path}-wal") if os.path.exists(p))
        return {"path": self.path, "schema_version": self.version(), "latest_version": LATEST_VERSION,
                "journal_mode": self.journal_mode, "size_bytes": size, "rows": counts,
                "last_backup": self.get_setting("last_backup_file")}


def _num(v: float) -> float | int:
    return int(v) if float(v).is_integer() else v


def main(argv: list[str] | None = None) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="python -m flockguard.db", description="FlockGuard database tools")
    p.add_argument("command", choices=["status", "check", "backup"])
    p.add_argument("--db", default=os.environ.get("FG_DB_PATH", "flockguard.db"))
    p.add_argument("--to", help="backup file (default: dated file in --dir)")
    p.add_argument("--dir", default=os.environ.get("FG_BACKUP_DIR", "backups"))
    a = p.parse_args(argv)
    if not os.path.exists(a.db):
        print(f"no database at {a.db}")
        return 1
    db = DB(a.db)
    try:
        if a.command == "status":
            print(json.dumps(db.status(), indent=2, ensure_ascii=False))
        elif a.command == "check":
            res = db.integrity()
            print(res)
            return 0 if res == "ok" else 2
        else:
            dest = db.backup(a.to) if a.to else db.backup_daily(a.dir)
            check = DB(dest)
            res = check.integrity()
            check.close()
            print(f"{dest} ({res})")
            return 0 if res == "ok" else 2
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
