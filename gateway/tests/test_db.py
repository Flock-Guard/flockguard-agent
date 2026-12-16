"""Database hardening (docs/database.md): durability, migrations, device state
across restarts, ack results, atomic approvals, indexes and backups."""
import datetime as dt
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from flockguard import db as dbmod
from flockguard import report
from flockguard.app import Gateway
from flockguard.bus import MqttBus, SimBus
from flockguard.config import Config
from flockguard.db import DB, LATEST_VERSION, SchemaTooNew
from flockguard.notify import ConsoleNotifier
from flockguard.weather import FixedWeather

GATEWAY_DIR = Path(__file__).resolve().parents[1]

# The schema exactly as it was before versioned migrations (main before this change).
LEGACY_SCHEMA = """
CREATE TABLE readings (id INTEGER PRIMARY KEY, ts REAL NOT NULL, section TEXT NOT NULL,
    temp REAL, rh REAL, co2 REAL, nh3 REAL, tank_l REAL, ok INTEGER DEFAULT 1);
CREATE INDEX ix_readings ON readings(section, ts);
CREATE TABLE actions (id INTEGER PRIMARY KEY, ts REAL NOT NULL, section TEXT, device TEXT NOT NULL,
    value TEXT, category TEXT NOT NULL, status TEXT NOT NULL, reason TEXT, detail TEXT);
CREATE TABLE approvals (id INTEGER PRIMARY KEY, ts REAL NOT NULL, action_id INTEGER NOT NULL,
    expires_at REAL NOT NULL, status TEXT NOT NULL, decided_by TEXT, decided_at REAL);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT, ts REAL NOT NULL);
CREATE TABLE events (id INTEGER PRIMARY KEY, ts REAL NOT NULL, kind TEXT NOT NULL, section TEXT, detail TEXT);
"""


class FakeMqtt(MqttBus):
    """MqttBus without a broker: same device-state memory and restore logic,
    commands answered at once like the ESP32 would."""

    def __init__(self, sections, answer=None):
        self.sections, self.handlers, self.sent = sections, [], []
        self._devices = {s: {} for s in sections}
        self.answer = answer          # None = "done" with state; else a fixed ack dict

    def send_command(self, section, device, value):
        self.sent.append((section, device, value))
        if self.answer is not None:
            return dict(self.answer)
        self._devices[section][device] = value
        return {"id": f"cmd-{len(self.sent)}", "status": "done", "state": dict(self._devices[section])}

    def tick(self, minutes=1.0):
        pass


def gateway(db, bus=None, backup_dir=""):
    cfg = Config()
    cfg.sections, cfg.flock_start_date, cfg.backup_dir = ["1", "2"], "", backup_dir
    gw = Gateway(cfg, bus=bus or FakeMqtt(cfg.sections), notifier=ConsoleNotifier(),
                 weather=FixedWeather(temp=22, wind_kmh=10, rain_mm=0), db=db)
    gw.age_days = lambda: 21.0
    return gw


def cols(db, table):
    return {r["name"] for r in db._all(f"PRAGMA table_info({table})")}


# ---------------- step 1: durability settings ----------------
def test_file_db_uses_wal_and_safe_settings(tmp_path):
    db = DB(str(tmp_path / "fg.db"))
    q = lambda p: db.conn.execute(f"PRAGMA {p}").fetchone()[0]
    assert q("journal_mode") == "wal"
    assert q("synchronous") == 1            # NORMAL
    assert q("busy_timeout") == 5000
    assert q("foreign_keys") == 1
    assert db.integrity() == "ok"


def test_memory_db_still_works_for_tests_and_scenarios():
    db = DB(":memory:")
    assert db.in_memory and db.journal_mode == "memory"
    assert db.version() == LATEST_VERSION
    db.add_reading("1", {"temp": 24, "ok": True})
    assert db.latest("1")["temp"] == 24


def test_writer_waits_for_a_lock_instead_of_failing(tmp_path):
    path = str(tmp_path / "fg.db")
    db = DB(path)
    other = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")           # e.g. a backup or the CLI holding the write lock
    threading.Timer(0.5, lambda: other.execute("COMMIT")).start()
    t0 = time.time()
    db.add_reading("1", {"temp": 25})          # must wait, not raise "database is locked"
    assert time.time() - t0 >= 0.4
    assert db.latest("1")["temp"] == 25


def test_two_connections_read_and_write_together(tmp_path):
    """Gateway writing while the CLI / another process reads and writes (WAL)."""
    path = str(tmp_path / "fg.db")
    a, b = DB(path), DB(path)
    errors = []

    def write(db, n, kind):
        try:
            for i in range(n):
                db.add_reading("1", {"temp": i}) if kind == "r" else db.log("tick", "1", i=i)
        except Exception as e:  # pragma: no cover - the test fails below
            errors.append(e)

    def read():
        try:
            for _ in range(200):
                b.history("1", 1)
                b.events(1)
        except Exception as e:  # pragma: no cover
            errors.append(e)

    ts = [threading.Thread(target=write, args=(a, 300, "r")), threading.Thread(target=write, args=(b, 300, "e")),
          threading.Thread(target=read)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert errors == []
    assert len(a.history("1", 1)) == 300 and len(a.events(1, kind="tick")) == 300
    assert a.integrity() == "ok"


def _child(code: str) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = str(GATEWAY_DIR)
    return subprocess.Popen([sys.executable, "-c", code], env=env, stdout=subprocess.PIPE, text=True)


def test_killed_process_keeps_every_committed_row(tmp_path):
    """Acceptance test 9 pulls the Pi's power; the closest a test can get is
    SIGKILL with no clean close: committed rows must all be there."""
    path = tmp_path / "fg.db"
    p = _child(f"from flockguard.db import DB\nimport time\ndb = DB({str(path)!r})\n"
               f"for i in range(300): db.add_reading('1', {{'temp': i}})\n"
               f"print('done', flush=True)\ntime.sleep(60)\n")
    assert p.stdout.readline().strip() == "done"
    p.send_signal(signal.SIGKILL)
    p.wait()
    db = DB(str(path))
    assert db.integrity() == "ok"
    assert db._all("SELECT COUNT(*) n FROM readings")[0]["n"] == 300


def test_killed_mid_write_leaves_a_healthy_database(tmp_path):
    path = tmp_path / "fg.db"
    p = _child(f"from flockguard.db import DB\ndb = DB({str(path)!r})\nprint('go', flush=True)\n"
               f"i = 0\nwhile True:\n    db.add_reading('1', {{'temp': i}}); db.log('tick', '1', i=i); i += 1\n")
    assert p.stdout.readline().strip() == "go"
    time.sleep(0.4)
    p.send_signal(signal.SIGKILL)
    p.wait()
    db = DB(str(path))
    assert db.integrity() == "ok"
    n = db._all("SELECT COUNT(*) n FROM readings")[0]["n"]
    assert n > 0
    assert db.latest("1")["temp"] == n - 1      # the rows are consecutive: nothing half-written


# ---------------- step 2: versioned migrations ----------------
def test_new_database_gets_every_migration(tmp_path):
    db = DB(str(tmp_path / "fg.db"))
    assert db.migrated_from == 0 and db.version() == LATEST_VERSION
    assert {"cmd_id", "ack_status", "acked_at", "ack_ms"} <= cols(db, "actions")
    assert "devices" in cols(db, "readings")
    assert {"section", "device", "value", "source", "ts"} == cols(db, "device_state")


def test_existing_pi_database_is_upgraded_in_place_and_keeps_its_data(tmp_path):
    path = tmp_path / "fg.db"
    old = sqlite3.connect(path)
    old.executescript(LEGACY_SCHEMA)
    old.execute("INSERT INTO readings(ts,section,temp,ok) VALUES(?,?,?,1)", (time.time(), "1", 26.5))
    old.execute("INSERT INTO actions(ts,section,device,value,category,status,reason,detail) "
                "VALUES(?,?,?,?,?,?,?,?)", (time.time(), "1", "fan", "60", "A", "done", "hot", '{"device":"fan"}'))
    old.execute("INSERT INTO settings(key,value,ts) VALUES('target_temp_c','29',?)", (time.time(),))
    old.commit()
    old.close()

    db = DB(str(path))
    assert db.migrated_from == 0 and db.version() == LATEST_VERSION
    assert db.latest("1")["temp"] == 26.5
    assert db.actions()[0]["device"] == "fan" and db.actions()[0]["ack_status"] is None
    assert db.get_setting("target_temp_c") == 29
    # a safety copy of the old database was taken before the change
    bak = Path(f"{path}.pre-v{LATEST_VERSION}.bak")
    assert bak.exists()
    copy = sqlite3.connect(bak)
    assert copy.execute("PRAGMA user_version").fetchone()[0] == 0
    assert copy.execute("SELECT temp FROM readings").fetchone()[0] == 26.5


def test_reopening_runs_nothing_again(tmp_path):
    path = str(tmp_path / "fg.db")
    DB(path).add_reading("1", {"temp": 20})
    db = DB(path)
    assert db.migrated_from == LATEST_VERSION
    assert not list(tmp_path.glob("*.bak"))          # no copy when nothing changes


def test_a_failing_migration_changes_nothing(tmp_path, monkeypatch):
    path = str(tmp_path / "fg.db")
    DB(path).close()
    bad = (LATEST_VERSION + 1, "broken", ["CREATE TABLE half_done(x)", "THIS IS NOT SQL"])
    monkeypatch.setattr(dbmod, "MIGRATIONS", dbmod.MIGRATIONS + [bad])
    monkeypatch.setattr(dbmod, "LATEST_VERSION", bad[0])
    with pytest.raises(sqlite3.OperationalError):
        DB(path)
    check = sqlite3.connect(path)
    assert check.execute("PRAGMA user_version").fetchone()[0] == LATEST_VERSION
    assert check.execute("SELECT name FROM sqlite_master WHERE name='half_done'").fetchone() is None


def test_database_from_a_newer_gateway_is_refused(tmp_path):
    path = str(tmp_path / "fg.db")
    DB(path).conn.execute(f"PRAGMA user_version={LATEST_VERSION + 5}")
    with pytest.raises(SchemaTooNew):
        DB(path)


def test_migration_numbers_are_ordered_and_unique():
    nums = [m[0] for m in dbmod.MIGRATIONS]
    assert nums == list(range(1, len(nums) + 1))


# ---------------- step 3: device state survives a restart ----------------
def test_device_state_after_restart_changes_the_rule_decision(tmp_path):
    """Before: after a restart the gateway believed curtain = 0 %, so 30 -> 45
    looked like a large opening (0 -> 45).  Now the last known 30 % is restored."""
    path = str(tmp_path / "fg.db")
    gw1 = gateway(DB(path))
    gw1.db.add_reading("1", {"temp": 27, "rh": 60, "co2": 1500, "nh3": 8, "ok": True})
    for v in (15, 30):
        assert gw1.runner.propose({"section": "1", "device": "curtain", "value": v, "reason": "t"})["status"] == "done"
    gw1.db.close()

    gw2 = gateway(DB(path))                       # new process, empty bus memory
    assert gw2.context("1").devices == {"curtain": 30}
    assert gw2.db.events(1, kind="device_state_restored")
    gw2.db.add_reading("1", {"temp": 27, "rh": 60, "co2": 1500, "nh3": 8, "ok": True})
    res = gw2.runner.propose({"section": "1", "device": "curtain", "value": 45, "reason": "t"})
    assert res["category"] == "A" and "30% -> 45%" in res["reasons"][0]


def test_live_state_from_the_node_wins_over_the_saved_one():
    bus = FakeMqtt(["1"])
    bus._devices["1"] = {"curtain": 50}
    bus.restore_state({"1": {"curtain": 30, "fan": 40}})
    assert bus.device_state("1") == {"curtain": 50, "fan": 40}


def test_sim_bus_restores_too():
    bus = SimBus(["1"])
    bus.restore_state({"1": {"curtain": 70}, "9": {"fan": 1}})
    assert bus.device_state("1")["curtain"] == 70


def test_state_in_readings_is_stored(tmp_path):
    gw = gateway(DB(str(tmp_path / "fg.db")))
    gw._store_reading("1", {"temp": 25, "ok": True,
                            "state": {"fan": 60, "curtain": 20, "heater": True, "mist": "on", "pump": 1}})
    assert gw.db.device_state("1") == {"fan": 60, "curtain": 20, "heater": 1}   # bad / unknown ignored
    assert json.loads(gw.db.latest("1")["devices"])["fan"] == 60
    assert {r["source"] for r in gw.db.device_state_rows()} == {"reading"}


def test_an_older_state_never_overwrites_a_newer_one():
    db = DB()
    db.set_device_state("1", {"fan": 80}, source="ack", ts=200)
    db.set_device_state("1", {"fan": 10}, source="reading", ts=100)     # late, out-of-order message
    assert db.device_state("1") == {"fan": 80}
    db.set_device_state("1", {"fan": 40}, source="reading", ts=300)
    assert db.device_state("1") == {"fan": 40}


# ---------------- step 4: ack result on every action ----------------
def test_done_ack_is_stored_with_its_time(tmp_path):
    gw = gateway(DB(str(tmp_path / "fg.db")))
    gw.db.add_reading("1", {"temp": 27, "ok": True})
    aid = gw.runner.propose({"section": "1", "device": "fan", "value": 60, "reason": "warm"})["action_id"]
    a = gw.db.get_action(aid)
    assert a["status"] == "done" and a["ack_status"] == "done"
    assert a["cmd_id"] == "cmd-1" and a["acked_at"] >= a["ts"] and 0 <= a["ack_ms"] < 1000
    assert gw.db.device_state_rows()[0]["source"] == "ack"


@pytest.mark.parametrize("ack,status", [
    ({"id": "x1", "status": "refused", "reason": "RH >= 80%"}, "device_refused"),
    ({"id": "x2", "status": "no_ack", "reason": "no confirmation within 5s"}, "device_no_ack"),
])
def test_refused_and_missing_acks_are_stored(ack, status):
    gw = gateway(DB(), bus=FakeMqtt(["1", "2"], answer=ack))
    gw.db.add_reading("1", {"temp": 27, "ok": True})
    aid = gw.runner.propose({"section": "1", "device": "fan", "value": 60, "reason": "warm"})["action_id"]
    a = gw.db.get_action(aid)
    assert a["status"] == status and a["ack_status"] == ack["status"] and a["cmd_id"] == ack["id"]
    if ack["status"] == "no_ack":
        assert a["acked_at"] is None and a["ack_ms"] is None
    assert gw.db.device_state("1") == {}          # nothing confirmed, nothing remembered


def test_daily_report_shows_ack_numbers():
    gw = gateway(DB())
    gw.db.add_reading("1", {"temp": 27, "ok": True})
    for v in (40, 60):
        gw.runner.propose({"section": "1", "device": "fan", "value": v, "reason": "warm"})
    gw.runner.propose({"section": "1", "device": "worker_task", "value": "check", "reason": "x"})  # no command
    rep = report.daily_report(gw)
    k = rep["data"]["acks"]
    assert k["commands"] == 2 and k["by_status"] == {"done": 2} and k["median_ms"] is not None
    assert "أوامر الأجهزة: 2" in rep["text"]


# ---------------- step 5: atomic approvals ----------------
def _pending(gw):
    res = gw.runner.propose({"section": "1", "device": "notify_vet", "value": "water drop", "reason": "x"})
    assert res["status"] == "waiting_approval"
    return res["approval_id"]


def test_claim_succeeds_once():
    gw = gateway(DB())
    ap = _pending(gw)
    assert gw.db.claim_approval(ap, "approved", "owner") is True
    assert gw.db.claim_approval(ap, "rejected", "owner") is False
    assert gw.db.get_approval(ap)["status"] == "approved"


def test_two_approvals_at_the_same_moment_execute_once(tmp_path, monkeypatch):
    """Telegram button and dashboard pressed together.  The read is slowed down
    so both see 'pending' (the old check-then-write code executed twice)."""
    gw = gateway(DB(str(tmp_path / "fg.db")))
    ap = _pending(gw)
    real = gw.db.get_approval
    monkeypatch.setattr(gw.db, "get_approval", lambda i: (real(i), time.sleep(0.2))[0])
    out, gate = [], threading.Barrier(2)

    def press(by):
        gate.wait()
        out.append(gw.runner.decide(ap, True, by))

    ts = [threading.Thread(target=press, args=(b,)) for b in ("telegram", "dashboard")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(o["ok"] for o in out) == [False, True]
    assert len(gw.db.events(1, kind="message_sent")) == 1
    assert len(gw.db.events(1, kind="approval_granted")) == 1


def test_expiry_timer_cannot_undo_an_approval():
    """expire_due() read the pending list just before the owner pressed Approve."""
    gw = gateway(DB())
    ap = _pending(gw)
    snapshot = gw.db.get_approval(ap)
    assert gw.runner.decide(ap, True, "owner")["ok"]
    gw.runner._expire(snapshot)
    assert gw.db.get_approval(ap)["status"] == "approved"
    assert not gw.db.events(1, kind="approval_expired")


def test_owner_cannot_approve_after_expiry_claimed_it():
    gw = gateway(DB())
    ap = _pending(gw)
    gw.runner._expire(gw.db.get_approval(ap))
    res = gw.runner.decide(ap, True, "owner")
    assert not res["ok"] and res["code"] == "already" and res["status"] == "expired"
    assert not gw.db.events(1, kind="message_sent")


# ---------------- step 6: indexes and backups ----------------
def test_indexes_exist_and_are_used():
    db = DB()
    names = {r["name"] for r in db._all("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"ix_readings", "ix_actions_ts", "ix_events_kind_ts", "ix_events_ts",
            "ix_approvals_status", "ix_approvals_action"} <= names
    plan = " ".join(r["detail"] for r in db._all(
        "EXPLAIN QUERY PLAN SELECT * FROM events WHERE kind=? AND ts>=? ORDER BY ts", ("x", 0)))
    assert "ix_events_kind_ts" in plan
    plan = " ".join(r["detail"] for r in db._all(
        "EXPLAIN QUERY PLAN SELECT * FROM approvals WHERE status=?", ("pending",)))
    assert "ix_approvals_status" in plan


def test_backup_is_a_complete_standalone_copy(tmp_path):
    db = DB(str(tmp_path / "fg.db"))
    for i in range(50):
        db.add_reading("1", {"temp": i})
    db.set_device_state("1", {"fan": 60}, source="ack")
    dest = db.backup(str(tmp_path / "b" / "copy.db"))
    assert not Path(f"{dest}.part").exists()
    raw = sqlite3.connect(dest)                  # one self-contained file, no -wal needed
    assert raw.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    raw.close()
    copy = DB(dest)
    assert copy.integrity() == "ok" and copy.version() == LATEST_VERSION
    assert len(copy.history("1", 1)) == 50 and copy.device_state("1") == {"fan": 60}


def test_daily_backups_keep_the_newest_seven(tmp_path):
    db = DB(str(tmp_path / "fg.db"))
    d0 = dt.date(2026, 12, 1)
    for i in range(10):
        db.backup_daily(str(tmp_path / "bk"), today=d0 + dt.timedelta(days=i))
    files = sorted(p.name for p in (tmp_path / "bk").glob("*.db"))
    assert files == [f"flockguard-2026-12-{d:02d}.db" for d in range(4, 11)]
    assert DB().backup_daily(str(tmp_path / "x")) is None                    # nothing to copy in memory


def test_gateway_backs_up_once_a_day(tmp_path):
    gw = gateway(DB(str(tmp_path / "fg.db")), backup_dir=str(tmp_path / "bk"))
    first = gw.backup_if_due()
    assert first and Path(first).exists()
    assert gw.backup_if_due() is None
    assert gw.db.get_setting("last_backup_file") == first
    assert gw.db.events(1, kind="backup")
    gw.monitor_once()                                   # the job runs from the loop without errors
    assert gateway(DB(), backup_dir=str(tmp_path / "bk2")).backup_if_due() is None


def test_a_failed_backup_is_retried_on_the_next_loop(tmp_path, monkeypatch):
    gw = gateway(DB(str(tmp_path / "fg.db")), backup_dir=str(tmp_path / "bk"))
    real = gw.db.backup_daily
    monkeypatch.setattr(gw.db, "backup_daily", lambda d: (_ for _ in ()).throw(OSError("disk full")))
    gw.monitor_once()                                   # logged, the loop keeps running
    assert gw.db.get_setting("last_backup") is None
    monkeypatch.setattr(gw.db, "backup_daily", real)
    assert gw.backup_if_due() is not None


def test_cli_status_check_and_backup(tmp_path, capsys):
    path = str(tmp_path / "fg.db")
    DB(path).add_reading("1", {"temp": 21})
    assert dbmod.main(["status", "--db", path]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["schema_version"] == LATEST_VERSION and st["rows"]["readings"] == 1 and st["journal_mode"] == "wal"
    assert dbmod.main(["check", "--db", path]) == 0 and capsys.readouterr().out.strip() == "ok"
    assert dbmod.main(["backup", "--db", path, "--to", str(tmp_path / "b.db")]) == 0
    assert capsys.readouterr().out.strip().endswith("(ok)")
    assert dbmod.main(["status", "--db", str(tmp_path / "missing.db")]) == 1


def test_db_endpoint(tmp_path):
    from fastapi.testclient import TestClient
    from flockguard.app import create_api

    gw = gateway(DB(str(tmp_path / "fg.db")))
    gw._store_reading("1", {"temp": 25, "ok": True, "state": {"fan": 30}})
    body = TestClient(create_api(gw)).get("/db").json()
    assert body["schema_version"] == LATEST_VERSION and body["rows"]["readings"] == 1
    assert body["device_state"][0]["device"] == "fan"
