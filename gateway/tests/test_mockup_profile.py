"""The physical two-section mock-up's house layout (profiles/mockup.env):
one open space, mixing fans, one stove on section 1, one tank read by section 1 feeding both."""
import time

from flockguard.agent import ScriptedLLM
from flockguard.app import Gateway
from flockguard.bus import SimBus
from flockguard.config import Config
from flockguard.db import DB
from flockguard.notify import ConsoleNotifier
from flockguard.weather import FixedWeather


def mockup_cfg(**over):
    cfg = Config()
    cfg.sections = ["1", "2"]
    cfg.flock_start_date = ""
    cfg.shared_air = True
    cfg.fan_role = "mixing"
    cfg.heater_sections = "1"
    cfg.tank_sections = "1:1,2"
    cfg.tank_capacity_l = 1.5
    cfg.birds_per_section = 2
    for k, v in over.items():
        setattr(cfg, k, v)
    return cfg


def make(cfg, llm=None, outside=15.0, age=28):
    gw = Gateway(cfg, bus=SimBus(cfg.sections, outside_temp=outside), notifier=ConsoleNotifier(),
                 weather=FixedWeather(temp=outside), llm=llm, db=DB(":memory:"))
    gw.age_days = lambda: float(age)
    gw.bus.tick(1)
    return gw


def test_profile_file_parses_like_the_settings():
    import os
    import pathlib
    env = {}
    for line in (pathlib.Path(__file__).parent.parent / "profiles" / "mockup.env").read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    old = dict(os.environ)
    try:
        os.environ.update(env)
        cfg = Config()
    finally:
        os.environ.clear()
        os.environ.update(old)
    assert cfg.tank_map() == {"1": ["1", "2"]}
    assert cfg.heaters() == ["1"]
    assert cfg.fan_role == "mixing" and cfg.shared_air
    assert cfg.tank_capacity_l == 1.5 and cfg.birds_per_section == 2
    assert cfg.weather == "fixed" and cfg.fixed_weather.startswith("20,")


def test_simulator_defaults_have_no_house_facts():
    cfg = Config()
    assert cfg.tank_map() == {} and cfg.heaters() == [] and cfg.house_profile() == []


def test_heater_only_in_the_section_with_the_stove():
    gw = make(mockup_cfg())
    for s in ("1", "2"):
        gw.bus.state[s]["temp"] = 14.0          # cold: heating is the right direction
        gw.bus.tick(0)
    ok = gw.runner.propose({"section": "1", "device": "heater", "value": 1, "reason": "cold"})
    no = gw.runner.propose({"section": "2", "device": "heater", "value": 1, "reason": "cold"})
    assert ok["status"] == "done"
    assert no["status"] == "rejected_by_rules"
    assert any("no heater" in r for r in no["reasons"])
    assert gw.bus.commands[-1]["section"] == "1"   # nothing was sent to section 2


def test_heater_everywhere_by_default():
    gw = make(mockup_cfg(heater_sections=""))
    gw.bus.state["2"]["temp"] = 14.0
    gw.bus.tick(0)
    assert gw.runner.propose({"section": "2", "device": "heater", "value": 1, "reason": "cold"})["status"] == "done"


def test_shared_tank_expects_water_for_both_sections():
    gw = make(mockup_cfg())
    one = gw.tools.birds_for("1")
    assert one == 4                                  # 2 birds x 2 sections drink from section 1's tank
    w1 = gw.tools.water_today("1")
    assert w1["expected_l"]["birds"] == 4


def test_section_without_tank_is_never_a_water_alarm():
    gw = make(mockup_cfg())
    now = time.time()
    for k in range(6):                               # section 2 sends tank_l = null for 5 hours
        gw.db.add_reading("2", {"temp": 20, "rh": 60, "co2": 900, "nh3": 5, "tank_l": None, "ok": True},
                          ts=now - 5 * 3600 + k * 3600)
    w2 = gw.tools.water_today("2", now=now)
    assert w2["alert"] is False
    assert w2.get("fed_by_section") == "1"
    assert "section 1" in w2["note"]


def test_agent_gets_the_house_facts():
    llm = ScriptedLLM([{"content": "ok"}])
    gw = make(mockup_cfg(), llm=llm)
    gw.run_goal("قيّم حالة العنبر")
    first = llm.seen[0][1]["content"]
    assert "[This house:" in first
    assert "open the curtains first" in first and "section(s) 1 have a heater" in first
    assert "judge water on section 1 only" in first
    assert gw.tools.t_get_guidance()["house"] == gw.cfg.house_profile()


def test_no_house_line_for_the_simulator():
    llm = ScriptedLLM([{"content": "ok"}])
    cfg = Config()
    cfg.sections = ["1", "2"]
    cfg.flock_start_date = ""
    gw = make(cfg, llm=llm)
    gw.run_goal("قيّم حالة العنبر")
    assert "[This house:" not in llm.seen[0][1]["content"]
    assert "house" not in gw.tools.t_get_guidance()


# ---------------- small tank: noise band scaled to the tank ----------------
def test_tank_thresholds_scale_with_the_tank():
    from flockguard.tools import tank_thresholds
    assert tank_thresholds(20) == (0.2, 0.5)        # simulator / farm tank unchanged
    assert tank_thresholds(1.5) == (0.015, 0.3)     # mock-up tank


def _fill_day(gw, hours, ml_per_h, now, noise=0.006):
    """Section 1 readings every 10 min for `hours`, the tank draining at `ml_per_h` with sensor noise."""
    import random
    rnd = random.Random(7)
    n = int(hours * 6)
    for k in range(n + 1):
        level = 1.5 - ml_per_h / 1000 * k / 6 + rnd.uniform(-noise, noise)
        gw.db.add_reading("1", {"temp": 20, "rh": 60, "co2": 900, "nh3": 5, "tank_l": round(level, 3), "ok": True},
                          ts=now - (n - k) * 600)


def _day_clock(hour):
    import datetime as dt
    d = dt.datetime.now().replace(hour=hour, minute=0, second=0, microsecond=0)
    return d.timestamp()


def test_mockup_tank_not_judged_too_early():
    gw = make(mockup_cfg())
    now = _day_clock(4)
    _fill_day(gw, 4, 48, now)
    w = gw.tools.water_today("1", now=now)
    assert w["alert"] is False and "too little" in w["note"]


def test_mockup_tank_normal_drip_is_no_alarm():
    gw = make(mockup_cfg())
    now = _day_clock(10)
    _fill_day(gw, 10, 48, now)
    w = gw.tools.water_today("1", now=now)
    assert w["vs_expected_low"] is not None and w["alert"] is False, w


def test_mockup_tank_half_closed_drip_is_a_drop():
    gw = make(mockup_cfg())
    now = _day_clock(10)
    _fill_day(gw, 10, 22, now)                      # drip closed halfway (acceptance test 14)
    w = gw.tools.water_today("1", now=now)
    assert w["alert"] is True and w["vs_expected_low"] < -0.1, w


def test_old_tank_rule_would_have_raised_a_false_alarm():
    """Why the band is scaled: with the 20 L band the 1.5 L tank looks like no drinking at all."""
    from flockguard.tools import water_consumed
    rows = [{"tank_l": 1.5 - 0.048 * h / 6} for h in range(0, 19)]   # 3 h at 48 ml/h, every 10 min
    assert water_consumed(rows) == (0.0, 0)                      # old 0.2 L band: nothing counted
    assert water_consumed(rows, 0.015, 0.3)[0] >= 0.12           # scaled band: ~0.14 L counted
