"""GET /impact: the dashboard's impact page, per day, only from what was measured or entered."""
import datetime as dt
import time

from fastapi.testclient import TestClient

from flockguard import flock_log, reference as ref
from flockguard.app import Gateway, create_api
from flockguard.bus import SimBus
from flockguard.config import Config
from flockguard.db import DB
from flockguard.notify import ConsoleNotifier
from flockguard.report import band_hours
from flockguard.weather import FixedWeather


def gw_():
    cfg = Config()
    cfg.sections, cfg.backup_dir = ["1", "2"], ""
    cfg.flock_start_date = (dt.date.today() - dt.timedelta(days=10)).isoformat()
    return Gateway(cfg, bus=SimBus(cfg.sections), notifier=ConsoleNotifier(),
                   weather=FixedWeather(temp=20), db=DB(":memory:"))


def test_band_hours_counts_gaps_at_most_5_minutes():
    rows = [{"ts": 0, "temp": 30, "ok": 1}, {"ts": 60, "temp": 25, "ok": 1}, {"ts": 3660, "temp": 25, "ok": 1}]
    out, seen = band_hours(rows, 25)
    assert out == round(60 / 3600, 2) and seen == round((60 + 300) / 3600, 2)


def test_impact_from_measured_and_entered_data():
    gw = gw_()
    yesterday = dt.datetime.combine(dt.date.today() - dt.timedelta(days=1), dt.time(12, 0)).timestamp()
    t_y = ref.target_temp(9)
    for i in range(61):                       # one hour yesterday, section 1 cold the whole time
        gw.db.add_reading("1", {"temp": t_y - 4, "ok": True}, ts=yesterday + i * 60)
        gw.db.add_reading("2", {"temp": t_y, "ok": True}, ts=yesterday + i * 60)
    flock_log.add(gw, "mortality", 4, "worker", section="1")
    flock_log.add(gw, "mortality", 30, "owner", flock="past-1")
    flock_log.add(gw, "weight", 0, "worker", weights=[250, 260, 270])
    d = TestClient(create_api(gw)).get("/impact?days=7").json()
    day = next(x for x in d["temperature"]["daily"] if x["age_days"] == 9)
    assert day["by_section"]["1"]["hours_outside"] == 1.0 and day["by_section"]["2"]["hours_outside"] == 0
    assert day["hours_outside"] == 0.5 and day["hours_outside_worst"] == 1.0 and day["target_c"] == t_y
    assert d["mortality"]["flock"] == 4 and d["mortality"]["daily"][-1]["count"] == 4
    assert d["mortality"]["past"][0]["mortality"] == 30
    assert d["weight"]["samples"][0]["mean_g"] == 260 and d["weight"]["samples"][0]["age_days"] == 10
    assert d["weight"]["curve"][0] == {"age_days": 0, "target_g": round(ref.body_weight_g(0))}
    assert "body weight (weigh a sample)" not in d["not_measured"]
    assert any("night visits" in x for x in d["not_measured"])


def test_impact_with_nothing_yet():
    d = TestClient(create_api(gw_())).get("/impact").json()
    assert d["temperature"]["daily"] == [] and d["response"]["count"] == 0
    assert d["mortality"]["flock"] == 0 and d["weight"]["samples"] == []
    assert "body weight (weigh a sample)" in d["not_measured"]
    assert d["energy"]["flock"]["electricity_kwh"] is None
