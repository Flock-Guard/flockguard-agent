"""The owner's house profile (setup wizard), devices worked by hand, worker confirmations, weight samples."""
import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from flockguard import flock_log, house
from flockguard.agent import Agent, ScriptedLLM
from flockguard.app import Gateway, create_api
from flockguard.bus import SimBus
from flockguard.config import Config
from flockguard.db import DB
from flockguard.notify import ConsoleNotifier
from flockguard.weather import FixedWeather


class Recorder(ConsoleNotifier):
    def __init__(self):
        self.sent = []

    def send(self, text, to="owner"):
        self.sent.append((to, text))

    def request_approval(self, approval_id, text):
        self.sent.append(("owner", text))


def gw_(db=None, age=10, outside=12, **env):
    cfg = Config()
    cfg.sections, cfg.backup_dir = ["1", "2", "3"], ""
    cfg.flock_start_date = (dt.date.today() - dt.timedelta(days=age)).isoformat()
    for k, v in env.items():
        setattr(cfg, k, v)
    gw = Gateway(cfg, bus=SimBus(cfg.sections), notifier=Recorder(),
                 weather=FixedWeather(temp=outside, wind_kmh=5, rain_mm=0), db=db or DB(":memory:"))
    return gw


def cold(gw, sec="1"):
    gw.db.add_reading(sec, {"temp": gw.target_temp() - 3, "rh": 60, "co2": 1500, "nh3": 8, "tank_l": 10, "ok": True})


MANUAL_COAL = {"house_type": "open", "birds": 3000,
               "heating": {"fuel": "coal", "mode": "manual", "levels": 2, "sections": ["1", "3"]},
               "windows": {"mode": "manual"}, "fans": {"mode": "none"}, "mist": {"mode": "none"},
               "water": {"mode": "sensor", "capacity_l": 500, "sections": ["1"]}}


# -- the profile ----------------------------------------------------------------------
def test_unconfigured_profile_keeps_env_behaviour():
    gw = gw_()
    p = gw.profile
    assert p["configured"] is False
    assert p["heating"]["mode"] == "auto" and p["heating"]["levels"] == 3
    assert gw.cfg.birds_per_section == 350 and gw.cfg.tank_capacity_l == 20
    assert gw.house_facts() == gw.cfg.house_profile()        # nothing new told to the agent


def test_save_profile_applies_and_survives_restart(tmp_path):
    path = str(tmp_path / "fg.db")
    gw = gw_(DB(path))
    gw.save_profile(MANUAL_COAL)
    assert gw.cfg.birds_per_section == 1000 and gw.cfg.tank_capacity_l == 500
    assert gw.cfg.heater_levels == 2 and gw.cfg.heaters() == ["1", "3"] and gw.cfg.fan_role == "none"
    facts = " ".join(gw.tools.house)
    assert "OPEN-SIDED" in facts and "BY HAND" in facts and "coal" in facts
    gw2 = gw_(DB(path))
    assert gw2.profile["configured"] is True and gw2.profile["heating"]["fuel"] == "coal"
    assert gw2.cfg.heater_levels == 2


@pytest.mark.parametrize("bad, word", [
    ({"birds": 0}, "عدد الطيور"),
    ({"house_type": "tent"}, "نوع العنبر"),
    ({"heating": {"mode": "auto", "fuel": "coal", "sections": ["9"]}}, "القسم 9"),
    ({"heating": {"mode": "auto", "fuel": "coal", "levels": 5}}, "درجات"),
    ({"notes": "x" * 301}, "الملاحظات"),
])
def test_bad_values_get_arabic_reasons(bad, word):
    gw = gw_()
    with pytest.raises(house.ProfileError) as e:
        gw.save_profile(bad)
    assert word in e.value.ar
    assert gw.profile["configured"] is False


def test_no_heating_clears_fuel_and_refuses_heater():
    gw = gw_()
    gw.save_profile({"heating": {"mode": "none"}})
    assert gw.profile["heating"]["fuel"] == "none"
    cold(gw)
    res = gw.runner.propose({"section": "1", "device": "heater", "value": 1, "reason": "cold"})
    assert res["status"] == "rejected_by_rules" and "لا يوجد دفاية" in res["reasons_ar"][0]


def test_heater_in_a_section_without_one_is_refused():
    gw = gw_()
    gw.save_profile({"heating": {"mode": "auto", "fuel": "gas", "sections": ["1"]}})
    cold(gw, "2")
    res = gw.runner.propose({"section": "2", "device": "heater", "value": 1})
    assert res["status"] == "rejected_by_rules"


# -- devices worked by hand ------------------------------------------------------------
def test_manual_heater_becomes_a_worker_task_until_confirmed():
    gw = gw_()
    gw.save_profile(MANUAL_COAL)
    cold(gw)
    sent_before = len(gw.bus.sent) if hasattr(gw.bus, "sent") else None
    res = gw.runner.propose({"section": "1", "device": "heater", "value": 1, "reason": "القسم بارد"})
    assert res["status"] == "assigned" and "الدفاية" in res["task_ar"]
    if sent_before is not None:
        assert len(gw.bus.sent) == sent_before                  # nothing went to the hardware
    to, text = gw.notifier.sent[-1]
    assert to == "worker" and "الدفاية" in text and "تمّ" in text
    api = TestClient(create_api(gw))
    a = next(x for x in api.get("/actions").json() if x["id"] == res["action_id"])
    assert a["todo"] is True and a["status"] == "assigned" and a["task_ar"]
    r = api.post(f"/actions/{res['action_id']}/done", json={})
    assert r.status_code == 200 and r.json()["status"] == "done"
    a = next(x for x in api.get("/actions").json() if x["id"] == res["action_id"])
    assert a["todo"] is False and a["confirmed_at"]
    assert gw.db.device_state("1").get("heater") == 1          # the worker's confirmation sets the state
    assert api.post(f"/actions/{res['action_id']}/done", json={}).status_code == 409


def test_a_new_manual_command_replaces_the_open_one():
    gw = gw_(outside=26)                  # a warm day: opening the windows is not the cold-weather C case
    gw.save_profile(MANUAL_COAL)
    gw.db.add_reading("1", {"temp": gw.target_temp() + 3, "rh": 60, "co2": 1500, "nh3": 8, "tank_l": 10, "ok": True})
    first = gw.runner.propose({"section": "1", "device": "curtain", "value": 30})
    second = gw.runner.propose({"section": "1", "device": "curtain", "value": 40})
    assert first["status"] == second["status"] == "assigned"
    assert gw.db.get_action(first["action_id"])["status"] == "replaced"


def test_hold_control_leaves_a_hand_fed_stove_alone():
    gw = gw_()
    gw.save_profile(MANUAL_COAL)
    cold(gw)
    gw.bus.send_command("1", "heater", 0)
    assert gw.hold_step("1") is None


def test_worker_task_is_confirmed_by_the_worker():
    gw = gw_()
    res = gw.runner.propose({"section": "2", "device": "worker_task", "value": "افحص خط الشرب في القسم 2"})
    assert res["status"] == "done"
    api = TestClient(create_api(gw))
    a = next(x for x in api.get("/actions").json() if x["id"] == res["action_id"])
    assert a["todo"] is True and "خط الشرب" in a["task_ar"]
    assert api.post(f"/actions/{res['action_id']}/done", json={"note": "تم"}).status_code == 200
    a = next(x for x in api.get("/actions").json() if x["id"] == res["action_id"])
    assert a["todo"] is False
    assert any(e["kind"] == "task_confirmed" for e in gw.db.events(1))


def test_a_device_command_is_not_a_task():
    gw = gw_(outside=26)                  # a warm day: opening the windows is not the cold-weather C case
    gw.db.add_reading("1", {"temp": gw.target_temp() + 3, "rh": 60, "co2": 1500, "nh3": 8, "tank_l": 10, "ok": True})
    res = gw.runner.propose({"section": "1", "device": "curtain", "value": 30})
    assert res["status"] == "done"
    api = TestClient(create_api(gw))
    a = next(x for x in api.get("/actions").json() if x["id"] == res["action_id"])
    assert "todo" not in a
    assert api.post(f"/actions/{res['action_id']}/done", json={}).status_code == 409
    assert api.post("/actions/9999/done", json={}).status_code == 404


def test_agent_is_told_about_the_house():
    gw = gw_()
    gw.save_profile(MANUAL_COAL)
    llm = ScriptedLLM([{"content": "تم"}])
    gw.agent = Agent(llm, gw.tools, gw.db)
    gw.agent.run("قيّم حالة العنبر")
    first = json.dumps(llm.seen[0], ensure_ascii=False)
    assert "BY HAND" in first and "OPEN-SIDED" in first
    assert any("BY HAND" in f for f in gw.tools.t_get_guidance()["house"])


# -- API ---------------------------------------------------------------------------------
def test_house_api_with_token():
    gw = gw_(api_token="t0k")
    api = TestClient(create_api(gw))
    r = api.get("/house").json()
    assert r["configured"] is False and r["sections"] == ["1", "2", "3"] and r["profile"]["heating"]
    assert api.post("/house", json={"profile": {"birds": 900}}).status_code == 401
    r = api.post("/house", json={"profile": {"birds": 0}}, headers={"X-FG-Token": "t0k"})
    assert r.status_code == 422 and "عدد الطيور" in r.json()["detail"]
    r = api.post("/house", json={"profile": MANUAL_COAL}, headers={"X-FG-Token": "t0k"})
    assert r.status_code == 200 and r.json()["configured"] is True
    assert r.json()["profile"]["heating"]["fuel"] == "coal" and r.json()["summary_ar"]


def test_seed_profile_from_env(tmp_path, monkeypatch):
    f = tmp_path / "house.json"
    f.write_text(json.dumps({"house_type": "open", "birds": 1500}), encoding="utf-8")
    monkeypatch.setenv("FG_HOUSE_PROFILE", str(f))
    gw = gw_()
    assert gw.profile["configured"] is True and gw.cfg.birds_per_section == 500


# -- weight samples ---------------------------------------------------------------------
def test_weight_sample_statistics_and_target():
    gw = gw_(age=14)
    ws = [400, 420, 440, 460, 480, 500, 380, 450]
    out = flock_log.add(gw, "weight", 0, "worker", section="2", weights=ws)
    w = out["summary"]["weights"]["latest"]
    assert w["n"] == 8 and w["mean_g"] == round(sum(ws) / 8)
    assert w["age_days"] == 14 and w["target_g"] > 0
    assert w["diff_pct"] == round(100 * (w["mean_g"] - w["target_g"]) / w["target_g"], 1)
    assert 0 < w["cv_pct"] < 15 and 0 < w["uniformity_pct"] <= 100
    assert any(l.startswith("الوزن") for l in flock_log.report_lines(out["summary"]))
    assert gw.tools.t_get_flock_log()["weight"]["mean_g"] == w["mean_g"]


@pytest.mark.parametrize("ws, word", [([], "واحد على الأقل"), ([400, 9000], "غير معقول"),
                                      ([400, "x"], "ليس رقماً"), ([500] * 301, "أكبر من")])
def test_bad_weight_samples(ws, word):
    gw = gw_()
    with pytest.raises(flock_log.FlockLogError) as e:
        flock_log.add(gw, "weight", 0, "owner", weights=ws)
    assert word in str(e.value)


def test_weight_api_worker_allowed():
    gw = gw_()
    api = TestClient(create_api(gw))
    r = api.post("/flock/entries", json={"kind": "weight", "weights": [300, 320, 310], "source": "worker"})
    assert r.status_code == 200
    s = api.get("/flock").json()
    assert s["weights"]["latest"]["n"] == 3 and len(s["weights"]["history"]) == 1
    r = api.post("/flock/entries", json={"kind": "weight", "weights": [5], "source": "worker"})
    assert r.status_code == 422
