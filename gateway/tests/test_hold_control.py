"""Hold control and the fixes from the 3D house run on 15 Dec: the agent heated 15 -> 34 °C and
cooled back to 20 °C because it was only called outside the normal band and jumped the stove 0 -> 3."""
import json
import time

from flockguard import reference as ref
from flockguard.safety import Context, classify

from test_gateway import make_gw


def _reading(gw, s, temp, **kw):
    gw.db.add_reading(s, {"temp": temp, "rh": 60, "co2": 1500, "nh3": 8, "tank_l": 10, "ok": True, **kw})


def _set_heater(gw, s, level):
    gw.bus.send_command(s, "heater", level)


def _heater_cmds(gw):
    return [c["value"] for c in gw.bus.commands if c["device"] == "heater"]


def test_critical_cold_is_critical():
    assert ref.classify_state({"temp": 20.0, "ok": True}, 21, 26.0)[0] == "critical"   # 6 below
    assert ref.classify_state({"temp": 23.0, "ok": True}, 21, 26.0)[0] == "cold"


def test_hold_steps_one_level_up_when_below_target():
    gw = make_gw(age=21)
    t = gw.target_temp()
    _reading(gw, "1", t - 1.0)
    _reading(gw, "2", t)                         # on target: nothing
    gw.bus.commands.clear()
    gw.hold_step("1"); gw.hold_step("2")
    assert _heater_cmds(gw) == [1]
    ev = gw.db.events(kind="hold_step")
    d = ev[0]["detail"] if isinstance(ev[0]["detail"], dict) else json.loads(ev[0]["detail"])
    assert d["heater_to"] == 1 and d["status"] == "done"


def test_hold_waits_for_the_stove_to_act_then_steps_again():
    gw = make_gw(age=21)
    t = gw.target_temp()
    _reading(gw, "1", t - 1.0)
    gw.bus.commands.clear()
    gw.hold_step("1"); gw.hold_step("1")         # second call is inside the 10-min gap
    assert _heater_cmds(gw) == [1]
    gw.cfg.time_scale = 1e6                      # the simulation at a huge speed: the gap is over at once
    time.sleep(0.01)
    gw.hold_step("1")
    assert _heater_cmds(gw) == [1, 2]


def test_hold_steps_down_when_above_target_and_stops_at_off():
    gw = make_gw(age=21)
    t = gw.target_temp()
    gw.cfg.time_scale = 1e6
    _set_heater(gw, "1", 1)
    _reading(gw, "1", t + 1.0)
    gw.bus.commands.clear()
    gw.hold_step("1")
    assert _heater_cmds(gw) == [0]
    time.sleep(0.01)
    gw.hold_step("1")                            # already off: nothing more
    assert _heater_cmds(gw) == [0]


def test_hold_does_nothing_on_a_fault_or_when_disabled():
    gw = make_gw(age=21)
    t = gw.target_temp()
    _reading(gw, "1", t - 3, ok=False)
    gw.bus.commands.clear()
    gw.hold_step("1")
    assert _heater_cmds(gw) == []
    gw.cfg.hold_control = False
    _reading(gw, "1", t - 3)
    gw.hold_step("1")
    assert _heater_cmds(gw) == []


def test_hold_only_where_there_is_a_stove():
    gw = make_gw(age=21)
    gw.cfg.heater_sections = "1"
    _reading(gw, "2", gw.target_temp() - 2)
    gw.bus.commands.clear()
    gw.hold_step("2")
    assert _heater_cmds(gw) == []


def test_monitor_runs_the_hold_step_without_calling_it_an_agent_run():
    gw = make_gw(age=21)
    t = gw.target_temp()
    gw.latest = lambda s: {"temp": t - 0.8, "rh": 60, "co2": 1500, "nh3": 8, "ok": True}   # normal band
    out = gw.monitor_once()
    assert not [o for o in out if o.get("section") == "1"]          # no agent run: it is "normal"
    assert not [o for o in out if o.get("level") == "hold"]
    assert gw.db.events(kind="hold_step")


def test_reversal_wait_is_in_house_time():
    now = time.time()
    recent = [{"ts": now - 20, "device": "curtain", "value": "20", "status": "done"},
              {"ts": now - 10, "device": "curtain", "value": "40", "status": "done"}]
    base = dict(reading={"temp": 24, "rh": 60, "co2": 1500, "nh3": 8, "ok": True}, age_days=21,
                outside={"temp": 20, "wind_kmh": 5, "rain_mm": 0}, devices={"curtain": 40}, target_temp=22.0,
                section="1", recent=recent, now=now)
    act = {"section": "1", "device": "curtain", "value": 30, "reason": "t"}
    assert classify(act, Context(**base)).category == "REJECT"                 # 10 s ago on a farm
    assert classify(act, Context(**base, time_scale=60)).category == "A"       # = 10 house-minutes ago


def test_critical_cold_safe_steps_raise_the_stove_one_level():
    gw = make_gw(age=21)
    t = gw.target_temp()
    _reading(gw, "1", t - 7)
    ctx = gw.context("1")
    out = gw.runner.safe_steps("1", ctx, ["cold"], "test", "اختبار")
    assert {"device": "heater", "value": 1, "status": "done"} in out


def test_hold_stops_retrying_a_stove_the_device_refuses():
    """The simulated house takes the stoves out in summer (PR #111) and refuses heater commands;
    a broken stove does the same. The hold step must not keep sending them."""
    gw = make_gw(age=21)
    gw.cfg.time_scale = 1e6
    t = gw.target_temp()
    _reading(gw, "1", t - 1.0)
    real = gw.bus.send_command
    gw.bus.send_command = lambda sec, dev, val: {"status": "refused", "reason": "summer: no stoves"} \
        if dev == "heater" else real(sec, dev, val)
    gw.hold_step("1")
    gw.cfg.time_scale = 1.0                      # within the hour after the refusal
    gw.hold_step("1")
    refused = [a for a in gw.db.recent_actions("1", 0) if a["device"] == "heater"]
    assert len(refused) == 1 and refused[0]["status"] == "device_refused"


# ---- FG_AGENT_NEEDS_VIEWER: the monitor calls the agent only while a page is open ----
class _CountingAgent:
    def __init__(self):
        self.goals = []

    def run(self, goal, source):
        self.goals.append((source, goal))
        return {"answer": "ok", "trace": []}


def _watch_gw(t_off):
    gw = make_gw(age=21)
    gw.cfg.agent_needs_viewer = True
    gw.agent = _CountingAgent()
    t = gw.target_temp()
    gw.latest = lambda s: {"temp": t + t_off, "rh": 60, "co2": 1500, "nh3": 8, "ok": True}
    return gw


def test_no_open_page_no_agent_run_then_it_runs_at_once():
    gw = _watch_gw(-3.0)                          # "cold" in both sections
    gw.monitor_once()
    assert gw.agent.goals == []                   # nobody watching: no tokens
    assert gw.db.events(kind="agent_idle")
    gw.saw_viewer()                               # someone opens the dashboard
    gw.monitor_once()
    assert len([g for g in gw.agent.goals if g[0] == "monitor"]) == 2   # not held back by a wait


def test_no_open_page_critical_still_gets_safe_steps():
    gw = _watch_gw(-7.0)                          # critical cold
    gw.monitor_once()
    assert gw.agent.goals == []
    assert gw.db.events(kind="emergency_fallback")
    assert 1 in _heater_cmds(gw) or gw.db.events(kind="hold_step")


def test_a_person_s_goal_runs_without_an_open_page():
    gw = _watch_gw(0.0)
    gw.run_goal("قيّم حالة العنبر", source="owner")
    assert gw.agent.goals and gw.agent.goals[0][0] == "owner"


def test_viewer_window_and_real_farm_default():
    gw = make_gw(age=21)
    assert gw.watched()                           # a real farm: always
    gw.cfg.agent_needs_viewer = True
    assert not gw.watched()
    gw.saw_viewer()
    assert gw.watched()
    gw._last_viewer -= gw.cfg.viewer_window_s + 1
    assert not gw.watched()


def test_api_header_marks_a_viewer():
    from fastapi.testclient import TestClient
    from flockguard.app import create_api
    gw = make_gw(age=21)
    gw.cfg.agent_needs_viewer = True
    c = TestClient(create_api(gw))
    assert c.get("/agent").json()["watched"] is False
    c.get("/readings")                            # a script: no header
    assert c.get("/agent").json()["watched"] is False
    c.get("/readings", headers={"X-FG-Viewer": "1"})
    assert c.get("/agent").json()["watched"] is True
