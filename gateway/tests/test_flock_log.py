"""Flock log: impact measures entered by people (proposal Table 11)."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient

from flockguard import flock_log, report
from flockguard.app import Gateway, create_api
from flockguard.bus import SimBus
from flockguard.config import Config
from flockguard.db import DB
from flockguard.notify import ConsoleNotifier
from flockguard.weather import FixedWeather

from test_gateway import FakeTelegram


def gw_():
    cfg = Config()
    cfg.sections, cfg.backup_dir, cfg.birds_per_section = ["1", "2"], "", 500
    cfg.flock_start_date = (dt.date.today() - dt.timedelta(days=10)).isoformat()
    return Gateway(cfg, bus=SimBus(cfg.sections), notifier=ConsoleNotifier(),
                   weather=FixedWeather(temp=20, wind_kmh=5, rain_mm=0), db=DB(":memory:"))


def test_parse_arabic_messages():
    assert flock_log.parse("نفوق 3") == {"kind": "mortality", "value": 3.0, "section": None}
    assert flock_log.parse("نفوق ٤ قسم ٢") == {"kind": "mortality", "value": 4.0, "section": "2"}
    assert flock_log.parse("نفوق 2 بالقسم 1")["section"] == "1"
    assert flock_log.parse("زيارة") == {"kind": "night_visit", "value": 1}
    assert flock_log.parse("وقود 20 لتر مازوت") == {"kind": "fuel", "value": 20.0, "unit": "diesel_l"}
    assert flock_log.parse("فحم 50 كغ")["unit"] == "coal_kg"
    assert flock_log.parse("كهرباء 150") == {"kind": "electricity", "value": 150.0}
    assert flock_log.parse("سجل") == {"kind": "summary"}
    assert flock_log.parse("بكرا الدنيا شوب، دبّر الجاج") is None      # a goal for the agent


def test_entries_totals_and_rules():
    gw = gw_()
    flock_log.add(gw, "mortality", 3, "worker", section="1")
    flock_log.add(gw, "mortality", 2, "owner", section="2")
    flock_log.add(gw, "night_visit", 1, "owner")
    flock_log.add(gw, "fuel", 20, "owner", unit="diesel_l")
    flock_log.add(gw, "electricity", 150, "owner")
    flock_log.add(gw, "mortality", 40, "owner", flock="past-1", note="من ذاكرة المالك")
    s = flock_log.summary(gw)
    assert s["mortality"]["today"] == 5 and s["mortality"]["flock"] == 5
    assert s["mortality"]["pct"] == 0.5 and s["mortality"]["by_section"] == {"1": 3, "2": 2}
    assert s["mortality"]["past_avg"] == 40 and s["past"][0]["note"] == "من ذاكرة المالك"
    assert s["night_visits"] == {"week": 1, "flock": 1}
    assert s["fuel"] == {"diesel_l": 20.0} and s["electricity_kwh"] == 150.0
    with pytest.raises(flock_log.FlockLogError, match="العامل"):
        flock_log.add(gw, "fuel", 5, "worker", unit="diesel_l")          # a worker only enters deaths
    with pytest.raises(flock_log.FlockLogError):
        flock_log.add(gw, "mortality", 2.5, "worker")                     # whole birds
    with pytest.raises(flock_log.FlockLogError):
        flock_log.add(gw, "mortality", 1, "worker", section="9")          # no such section
    with pytest.raises(flock_log.FlockLogError):
        flock_log.add(gw, "mortality", 1, "worker", day=(dt.date.today() + dt.timedelta(days=1)).isoformat())
    with pytest.raises(flock_log.FlockLogError):
        flock_log.add(gw, "mortality", 1, "worker", day="2000-01-01")     # before this flock
    with pytest.raises(flock_log.FlockLogError):
        flock_log.add(gw, "fuel", 5, "owner")                             # fuel needs its kind


def test_report_shows_what_was_entered_and_lists_the_rest():
    gw = gw_()
    data = report.daily_report(gw, store=False)
    assert len(data["data"]["not_measured"]) == 3
    flock_log.add(gw, "mortality", 3, "worker", section="1")
    rep = report.daily_report(gw, store=False)
    assert "النفوق: اليوم 3، الفوج كله 3 طير (0.3% من 1000)" in rep["text"]
    assert len(rep["data"]["not_measured"]) == 2 and rep["data"]["flock_log"]["mortality"]["flock"] == 3


def test_api_add_delete_and_token():
    gw = gw_()
    gw.cfg.api_token = "T"
    c = TestClient(create_api(gw))
    assert c.post("/flock/entries", json={"kind": "mortality", "value": 2, "section": "1"}).status_code == 401
    h = {"X-FG-Token": "T"}
    r = c.post("/flock/entries", json={"kind": "mortality", "value": 2, "section": "1", "source": "worker"}, headers=h)
    assert r.status_code == 200 and r.json()["summary"]["mortality"]["flock"] == 2
    bad = c.post("/flock/entries", json={"kind": "fuel", "value": 9, "unit": "diesel_l", "source": "worker"}, headers=h)
    assert bad.status_code == 422 and "العامل" in bad.json()["detail"]
    eid = r.json()["id"]
    assert c.post(f"/flock/entries/{eid}/delete", headers=h).json()["summary"]["mortality"]["flock"] == 0
    assert c.post(f"/flock/entries/{eid}/delete", headers=h).status_code == 404
    assert c.get("/flock").json()["entries"] == []


def test_telegram_owner_and_worker():
    gw = gw_()
    tg = FakeTelegram()                     # owner 111, worker chat 222
    on_flock = lambda text, role: flock_log.handle_text(gw, text, role)
    goals = []
    up = lambda chat, text: tg.handle_update({"message": {"text": text, "chat": {"id": chat}, "from": {"id": chat}}},
                                             lambda *a: {}, lambda t: goals.append(t) or {"answer": "ok"}, on_flock)
    up(222, "نفوق 3 قسم 1")
    assert "سُجّل: نفوق 3 في القسم 1" in tg.texts("222")[-1]
    up(222, "وقود 20 لتر مازوت")                       # a worker can't enter fuel
    assert "لم يُسجَّل" in tg.texts("222")[-1]
    up(111, "زيارة")
    assert "زيارة الليلة" in tg.texts("111")[-1]
    up(111, "سجل")
    assert "النفوق: اليوم 3" in tg.texts("111")[-1]
    up(999, "نفوق 50")                                   # a stranger: nothing
    assert flock_log.summary(gw)["mortality"]["flock"] == 3
    assert goals == []                                   # none of these became an agent goal
