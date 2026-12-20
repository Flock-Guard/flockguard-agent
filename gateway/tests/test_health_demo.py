"""Weak network and the final's demo day: GET /health, the weather fallback, model errors, POST /demo/reset."""
import datetime as dt
import time

import pytest
from fastapi.testclient import TestClient

from flockguard import weather as wx
from flockguard.app import Gateway, create_api, llm_error_kind
from flockguard.bus import SimBus
from flockguard.config import Config
from flockguard.db import DB
from flockguard.notify import ConsoleNotifier
from flockguard.weather import FixedWeather, OpenMeteo


def gw_(demo=False, weather=None):
    cfg = Config()
    cfg.sections, cfg.backup_dir, cfg.demo = ["1", "2"], "", demo
    cfg.flock_start_date = (dt.date.today() - dt.timedelta(days=10)).isoformat()
    return Gateway(cfg, bus=SimBus(cfg.sections), notifier=ConsoleNotifier(),
                   weather=weather or FixedWeather(temp=26, wind_kmh=5, rain_mm=0), db=DB(":memory:"))


def reading(gw, sec="1", **kw):
    gw.db.add_reading(sec, {"temp": gw.target_temp() + 3, "rh": 60, "co2": 1500, "nh3": 8, "tank_l": 10, "ok": True, **kw})


# -- weather on a weak network ---------------------------------------------------------
def rows_from(hour0: dt.datetime, n=72):
    return [{"time": (hour0 + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:00"), "temp": 10 + i % 5,
             "rh": 70, "wind_kmh": 5, "rain_mm": 0} for i in range(n)]


def test_weather_keeps_the_last_forecast_when_the_internet_drops(monkeypatch):
    om = OpenMeteo(36.2, 37.16)
    start = dt.datetime.now().replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=2)
    monkeypatch.setattr(om, "_fetch", lambda: rows_from(start))
    assert len(om.forecast(72)) == 72 and om.last_error is None
    om._cache = (time.time() - 3600, om._cache[1])            # an hour old: time to fetch again

    def down():
        raise ConnectionError("no internet")
    monkeypatch.setattr(om, "_fetch", down)
    rows = om.forecast(12)
    assert rows and all(r["stale"] for r in rows)
    assert rows[0]["time"] >= dt.datetime.now().strftime("%Y-%m-%dT%H:00")   # only what is still ahead
    assert om.using_stale and om.last_error == "ConnectionError"
    calls = []
    monkeypatch.setattr(om, "_fetch", lambda: calls.append(1) or rows_from(start))
    om.forecast(3)
    assert not calls                                          # waits RETRY_AFTER_S before trying again
    om._next_try = 0
    om.forecast(3)
    assert calls and not om.using_stale and om.last_error is None


def test_weather_too_old_is_an_error(monkeypatch):
    om = OpenMeteo(36.2, 37.16)
    om._cache = (time.time() - wx.STALE_OK_S - 10, rows_from(dt.datetime.now()))

    def down():
        raise ConnectionError("no internet")
    monkeypatch.setattr(om, "_fetch", down)
    with pytest.raises(ConnectionError):
        om.forecast(3)
    assert om.now() is None


# -- model errors ------------------------------------------------------------------------
class Err(Exception):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status_code = status


class APIConnectionError(Exception):
    pass


def test_llm_error_kinds():
    assert llm_error_kind(Err("Insufficient Balance", 402)) == "credit"
    assert llm_error_kind(Err("Authentication Fails", 401)) == "key"
    assert llm_error_kind(APIConnectionError("down")) == "network"
    assert llm_error_kind(Err("boom", 500)) == "other"


class FailingAgent:
    def __init__(self, exc):
        self.exc = exc

    def run(self, goal, source="owner"):
        raise self.exc


def test_health_reports_a_model_out_of_credit():
    gw = gw_()
    gw.agent = FailingAgent(Err("Insufficient Balance", 402))
    res = gw.run_goal("قيّم حالة العنبر")
    assert res["unavailable"]
    h = TestClient(create_api(gw)).get("/health").json()
    assert h["llm"]["state"] == "down" and h["llm"]["kind"] == "credit"
    assert h["rules"]["state"] == "ok" and h["gateway"]["state"] == "ok"


def test_health_readings_and_weather():
    gw = gw_()
    api = TestClient(create_api(gw))
    h = api.get("/health").json()
    assert h["readings"]["state"] == "none" and h["llm"]["state"] == "off"
    assert h["weather"]["state"] == "offline_source" and h["demo"] is False
    reading(gw, "1")
    reading(gw, "2")
    h = api.get("/health").json()
    assert h["readings"]["state"] == "ok" and h["readings"]["newest_s"] <= 1
    gw.db.add_reading("2", {"temp": 20, "ok": True}, ts=time.time() - 3600)
    gw.db._exec("DELETE FROM readings WHERE section='2' AND ts > ?", (time.time() - 60,))
    assert api.get("/health").json()["readings"]["state"] == "partial"


# -- demo reset -----------------------------------------------------------------------
def test_demo_reset_only_in_demo_mode():
    assert TestClient(create_api(gw_())).post("/demo/reset").status_code == 404


def test_demo_reset_closes_what_the_last_session_left_open():
    gw = gw_(demo=True, weather=FixedWeather(temp=5, wind_kmh=5, rain_mm=0))
    reading(gw, "1")
    task = gw.runner.propose({"section": "1", "device": "worker_task", "value": "افحص خط الشرب في القسم 1"})
    vet = gw.runner.propose({"section": "1", "device": "notify_vet", "value": "استهلاك الماء منخفض"})
    assert task["status"] == "done" and vet["status"] == "waiting_approval"
    gw.db.set_setting("target_temp_c", 30)
    again = gw.runner.propose({"section": "1", "device": "worker_task", "value": "افحص خط الشرب في القسم 1"})
    assert again["status"] == "rejected_by_rules"                  # the same task again within 30 min
    api = TestClient(create_api(gw))
    out = api.post("/demo/reset").json()
    assert out["approvals"] == 1 and out["tasks"] == 1
    assert gw.db.approvals("pending") == [] and gw.db.get_setting("target_temp_c") is None
    acts = {a["id"]: a for a in api.get("/actions").json()}
    assert acts[task["action_id"]]["status"] == "cancelled" and not acts[task["action_id"]].get("todo")
    assert api.post(f"/approvals/{vet['approval_id']}", json={"approve": True}).status_code == 409
    # the next judge starts with fresh rate limits
    assert gw.runner.propose({"section": "1", "device": "worker_task",
                              "value": "افحص خط الشرب في القسم 1"})["status"] == "done"
    assert any(e["kind"] == "demo_reset" for e in gw.db.events(1))


def test_an_entry_sent_twice_from_the_offline_queue_is_stored_once():
    gw = gw_()
    api = TestClient(create_api(gw))
    e = {"kind": "mortality", "value": 3, "section": "1", "source": "worker", "client_id": "phone-abc-1"}
    first = api.post("/flock/entries", json=e).json()
    again = api.post("/flock/entries", json=e).json()
    assert again["id"] == first["id"] and again["duplicate"] is True
    assert api.get("/flock").json()["mortality"]["flock"] == 3
