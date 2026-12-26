"""«الإعدادات»: start a new flock (age, target, past flocks) and the daily report's time."""
import datetime as dt

from fastapi.testclient import TestClient

from flockguard import reference as ref
from flockguard.app import Gateway, create_api
from flockguard.bus import SimBus
from flockguard.config import Config
from flockguard.db import DB
from flockguard.notify import ConsoleNotifier
from flockguard.weather import FixedWeather


def gw_(db=None):
    cfg = Config()
    cfg.sections, cfg.backup_dir = ["1", "2"], ""
    cfg.flock_start_date = (dt.date.today() - dt.timedelta(days=30)).isoformat()
    return Gateway(cfg, bus=SimBus(cfg.sections), notifier=ConsoleNotifier(),
                   weather=FixedWeather(temp=20), db=db or DB(":memory:"))


def test_new_flock_sets_age_clears_owner_target_and_keeps_the_old_one():
    gw = gw_()
    c = TestClient(create_api(gw))
    old = gw.cfg.flock_start_date
    gw.db.set_setting("target_temp_c", 30.0)                       # an owner target of the old flock
    c.post("/flock/entries", json={"kind": "mortality", "value": 4, "section": "1", "source": "owner"})
    start = (dt.date.today() - dt.timedelta(days=2)).isoformat()
    r = c.post("/settings/flock", json={"start_date": start, "birds": 1200})
    assert r.status_code == 200, r.text
    f = r.json()["flock"]
    assert f["age_days"] == 2 and f["birds"] == 1200 and not f["owner_target"]
    assert f["target_c"] == round(ref.target_temp(2), 1)
    assert f["finished"][-1]["id"] == old
    fl = c.get("/flock").json()
    assert fl["mortality"]["flock"] == 0                            # the new flock starts empty
    assert fl["mortality"]["past_avg"] == 4                         # the old one counts as a past flock
    assert any(e["kind"] == "flock_started" for e in gw.db.events(1))


def test_new_flock_refuses_bad_dates_in_arabic():
    c = TestClient(create_api(gw_()))
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    for bad in (tomorrow, "2020-01-01", "غداً", gw_().cfg.flock_start_date):
        r = c.post("/settings/flock", json={"start_date": bad})
        assert r.status_code == 422 and any("\u0600" <= ch <= "\u06ff" for ch in r.json()["detail"]), bad


def test_flock_start_survives_a_restart(tmp_path):
    path = str(tmp_path / "fg.db")
    gw = gw_(DB(path))
    start = (dt.date.today() - dt.timedelta(days=5)).isoformat()
    gw.start_flock(start)
    again = gw_(DB(path))                                           # env still says 30 days
    assert again.cfg.flock_start_date == start and int(again.age_days()) == 5


def test_report_time_and_off():
    gw = gw_()
    c = TestClient(create_api(gw))
    r = c.post("/settings/alerts", json={"report_hour": 19})
    assert r.status_code == 200 and gw.cfg.report_hour == 19 and r.json()["alerts"]["report_on"]
    c.post("/settings/alerts", json={"report_on": False})
    assert gw.cfg.report_hour == 99
    a = c.get("/settings").json()["alerts"]
    assert a["report_on"] is False and a["report_hour"] == 19
    assert set(a["telegram"]) == {"bot", "owner", "worker"} and all(v is False for v in a["telegram"].values())
    assert c.post("/settings/alerts", json={"report_hour": 25}).status_code == 422


def _day(n):
    return (dt.date.today() - dt.timedelta(days=n)).isoformat()


def test_the_old_flock_keeps_its_own_bird_count():
    gw = gw_()
    gw.save_profile({"birds": 1000})
    gw.start_flock(_day(2), 1200)
    f = gw.farm_settings()["flock"]
    assert f["birds"] == 1200 and f["finished"][-1]["birds"] == 1000


def test_correcting_the_date_keeps_the_same_flock():
    gw = gw_()
    c = TestClient(create_api(gw))
    gw.start_flock(_day(10))
    gw.db.set_setting("target_temp_c", 30.0)
    c.post("/flock/entries", json={"kind": "mortality", "value": 5, "section": "1", "source": "owner"})
    before = len(gw.farm_settings()["flock"]["finished"])
    r = c.post("/settings/flock", json={"start_date": _day(9), "correct": True})
    assert r.status_code == 200, r.text
    f = r.json()["flock"]
    assert f["age_days"] == 9 and f["owner_target"] and len(f["finished"]) == before
    assert c.get("/flock").json()["mortality"]["flock"] == 5
    assert any(e["kind"] == "flock_corrected" for e in gw.db.events(1))


def test_two_flocks_never_share_a_start_date():
    gw = gw_()
    old = gw.cfg.flock_start_date
    gw.start_flock(_day(2))
    r = TestClient(create_api(gw)).post("/settings/flock", json={"start_date": old, "birds": 777})
    assert r.status_code == 422 and gw.cfg.flock_start_date == _day(2) and gw.profile["birds"] != 777


def test_a_new_flock_does_not_skip_the_house_setup(tmp_path):
    path = str(tmp_path / "fg.db")
    gw = gw_(DB(path))
    assert gw.profile["configured"] is False
    gw.start_flock(_day(2), 1200)
    assert gw.profile["configured"] is False
    again = gw_(DB(path))
    assert again.profile["configured"] is False and again.profile["birds"] == 1200
    again.save_profile({"birds": 1300})
    assert again.profile["configured"] and gw_(DB(path)).profile["configured"]
