"""Monitor fixes found on the simulation with the real agent (14 Dec):
- the same mild problem that doesn't change calls the agent less and less often;
- when the agent can't run in a critical state, the gateway takes the safe steps itself."""
import types

import flockguard.app as app_mod
from flockguard.agent import ScriptedLLM

from test_gateway import make_gw


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def time(self):
        return self.t


def with_clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(app_mod, "time", types.SimpleNamespace(time=c.time, sleep=lambda s: None))
    return c


def fixed(gw, readings):
    """The monitor sees these readings (per section) whatever the simulator does."""
    gw.latest = lambda s: readings.get(s)


DRY = {"temp": 26.7, "rh": 40, "co2": 1500, "nh3": 8, "ok": True}       # age 7, on target: only dry air (< 50 %)
OK = {"temp": 26.7, "rh": 60, "co2": 1500, "nh3": 8, "ok": True}
HOT = {"temp": 33.0, "rh": 60, "co2": 1500, "nh3": 8, "ok": True}       # +11 °C: critical


def test_same_mild_problem_backs_off(monkeypatch):
    gw = make_gw(age=7)
    clock = with_clock(monkeypatch)
    runs = []
    gw.run_goal = lambda goal, source="owner": runs.append(clock.t) or {"answer": "ok", "trace": []}
    fixed(gw, {"1": DRY, "2": OK})
    start = clock.t
    for minute in range(0, 4 * 60 + 1):                 # four hours, one check a minute
        clock.t = start + minute * 60
        gw.monitor_once()
    gaps = [round((b - a) / 60) for a, b in zip(runs, runs[1:])]
    assert gaps[:4] == [15, 30, 60, 120], gaps          # not every 15 minutes any more
    assert len(runs) == 5


def test_a_worse_level_is_not_held_back(monkeypatch):
    gw = make_gw(age=7)
    clock = with_clock(monkeypatch)
    runs = []
    gw.run_goal = lambda goal, source="owner": runs.append(goal) or {"answer": "ok", "trace": []}
    readings = {"1": DRY, "2": OK}
    fixed(gw, readings)
    gw.monitor_once()
    clock.t += 120
    readings["1"] = {**DRY, "temp": 30.5}               # now hot as well: worse than dry air
    gw.monitor_once()
    assert len(runs) == 2 and "level=air" in runs[0] and "level=air" not in runs[1]


def test_back_to_normal_resets_the_back_off(monkeypatch):
    gw = make_gw(age=7)
    clock = with_clock(monkeypatch)
    runs = []
    gw.run_goal = lambda goal, source="owner": runs.append(clock.t) or {"answer": "ok", "trace": []}
    readings = {"1": DRY, "2": OK}
    fixed(gw, readings)
    for _ in range(3):                                  # runs at 0, 15, 45 min
        gw.monitor_once(); clock.t += 15 * 60
        gw.monitor_once(); clock.t += 30 * 60
    readings["1"] = OK
    gw.monitor_once()
    clock.t += 30 * 60                                  # normal for 30 min: the episode is over
    gw.monitor_once()
    clock.t += 60
    readings["1"] = DRY
    gw.monitor_once()                                   # a new episode: called again at once
    assert runs[-1] == clock.t


def broken_llm():
    class Down:
        def chat(self, messages, tools):
            raise ConnectionError("model service unreachable")
    return Down()


def test_agent_down_in_a_critical_state_takes_safe_steps():
    gw = make_gw(llm=broken_llm())
    gw.bus.send_command("1", "heater", 1)
    fixed(gw, {"1": HOT, "2": OK})
    out = gw.monitor_once()                             # must not raise
    assert out and out[0]["result"]["unavailable"]
    acts = {a["device"]: a for a in gw.db.actions() if a["section"] == "1"}
    assert acts["alarm"]["status"] == "done"
    assert acts["heater"]["status"] == "done" and float(acts["heater"]["value"]) == 0
    assert acts["fan"]["status"] == "done"
    assert acts["worker_task"]["status"] == "done"
    ev = gw.db.events(1, kind="emergency_fallback")
    assert ev and "agent_unavailable" in ev[-1]["detail"]
    assert any("الوكيل الذكي غير متاح" in m["text"] for m in gw.notifier.sent)
    assert gw.db.events(1, kind="agent_unavailable")


def test_no_model_configured_also_falls_back_in_critical():
    gw = make_gw(llm=None)
    fixed(gw, {"1": HOT, "2": OK})
    gw.monitor_once()
    assert any(a["device"] == "alarm" for a in gw.db.actions())


def test_a_run_cap_counts_as_unavailable():
    gw = make_gw(llm=ScriptedLLM([{"content": "x"}]))
    gw.agent.run = lambda goal, source="owner": {"answer": "agent budget reached: skipped", "trace": [], "skipped": True}
    fixed(gw, {"1": HOT, "2": OK})
    gw.monitor_once()
    assert any(a["device"] == "alarm" for a in gw.db.actions())


def test_mild_problem_with_the_agent_down_takes_no_steps():
    gw = make_gw(llm=broken_llm(), age=7)
    fixed(gw, {"1": DRY, "2": OK})
    gw.monitor_once()
    assert gw.db.actions() == []                        # only critical gets the fallback


def test_agent_failure_on_an_owner_goal_answers_instead_of_crashing():
    gw = make_gw(llm=broken_llm())
    res = gw.run_goal("قيّم حالة العنبر", source="telegram")
    assert res["unavailable"] and "could not run" in res["answer"]
