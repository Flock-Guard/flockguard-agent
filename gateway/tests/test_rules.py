"""Agent rules (docs/rules.md): every rulebook example, the generated document,
and the rules working through the real gateway (rate limits from the database,
re-check at approval time, no reading = no command)."""
import time
from pathlib import Path

import pytest

from flockguard import rulebook, safety
from flockguard.agent import ScriptedLLM
from flockguard.app import Gateway
from flockguard.bus import SimBus
from flockguard.config import Config
from flockguard.db import DB
from flockguard.notify import ConsoleNotifier
from flockguard.safety import Context, classify
from flockguard.weather import FixedWeather

DOC = Path(__file__).resolve().parents[2] / "docs" / "rules.md"


@pytest.mark.parametrize("case", rulebook.CASES, ids=[f"{c.group}-{c.rule[:40]}" for c in rulebook.CASES])
def test_rulebook_example(case):
    v = classify(case.action, case.context)
    assert v.category == case.expected, v.reasons
    assert v.reasons, "every decision carries a reason"


def test_every_device_has_an_example():
    covered = {c.action["device"] for c in rulebook.CASES}
    assert safety.DEVICES <= covered | {"launch_rocket"}


def test_rules_doc_is_up_to_date():
    assert DOC.read_text() == rulebook.markdown(), \
        "docs/rules.md is stale: run  python -m flockguard.rulebook > ../docs/rules.md"


def test_reasons_never_empty_for_random_actions():
    """Whatever the agent sends, the engine answers with a category and a reason
    and never raises."""
    import random
    rng = random.Random(7)
    devices = sorted(safety.DEVICES) + ["x", None]
    values = [0, 1, 50, 100, 300, 301, -5, "abc", None, {"a": 1}, "auto", 25.5]
    for _ in range(2000):
        dev, val = rng.choice(devices), rng.choice(values)
        reading = rng.choice([None, rulebook.R(), rulebook.R(ok=False), rulebook.R(temp=35), {"ok": True}])
        devs = rng.choice([{}, {"fan": 50, "curtain": 30, "heater": 1}, {"fan": "?"}])
        v = classify({"device": dev, "value": val}, Context(reading=reading, devices=devs,
                                                             outside=rng.choice([None, rulebook.COLD_OUT])))
        assert v.category in ("A", "B", "C", "REJECT") and v.reasons


# ---------------- through the gateway ----------------
def gw_with(temp=22.0, outside=22.0, age=21, devices=None):
    cfg = Config()
    cfg.sections, cfg.flock_start_date, cfg.backup_dir = ["1", "2"], "", ""
    bus = SimBus(cfg.sections, outside_temp=outside)
    if devices:
        bus.state["1"]["devices"].update(devices)
    gw = Gateway(cfg, bus=bus, notifier=ConsoleNotifier(), weather=FixedWeather(temp=outside, wind_kmh=10, rain_mm=0),
                 db=DB(":memory:"))
    gw.age_days = lambda: float(age)
    gw.db.set_setting("target_temp_c", 22.0)
    gw.db.add_reading("1", {"temp": temp, "rh": 60, "co2": 1500, "nh3": 8, "ok": True})
    return gw


def P(gw, device, value):
    return gw.runner.propose({"section": "1", "device": device, "value": value, "reason": "test"})


def test_no_reading_means_no_command():
    gw = gw_with()
    res = gw.runner.propose({"section": "2", "device": "fan", "value": 60, "reason": "t"})   # section 2 has no reading
    assert res["status"] == "rejected_by_rules" and "no current reading" in res["reasons"][0]
    assert gw.bus.commands == []


def test_oscillating_fan_is_stopped_by_the_rate_limit():
    gw = gw_with()
    assert P(gw, "fan", 60)["status"] == "done"
    assert P(gw, "fan", 80)["status"] == "done"
    res = P(gw, "fan", 40)                                    # back down a moment later
    assert res["status"] == "rejected_by_rules" and "changed direction" in res["reasons"][0]
    assert [c["value"] for c in gw.bus.commands] == [60, 80]


def test_heater_cannot_heat_a_warm_house():
    gw = gw_with(temp=25)
    res = P(gw, "heater", 1)
    assert res["status"] == "rejected_by_rules" and "make it worse" in res["reasons"][0]


def test_duplicate_worker_task_is_not_sent_twice():
    gw = gw_with()
    assert P(gw, "worker_task", "افحص المشارب")["status"] == "done"
    assert P(gw, "worker_task", "افحص المشارب")["status"] == "rejected_by_rules"
    assert sum("افحص المشارب" in m["text"] for m in gw.notifier.sent) == 1


def test_approval_is_checked_again_with_the_conditions_of_now():
    """Curtain opening in the cold (C) is requested; before the owner answers,
    the sensor fails.  Approving must not move the curtain on bad data."""
    gw = gw_with(outside=5.0)
    res = P(gw, "curtain", 40)
    assert res["status"] == "waiting_approval"
    gw.db.add_reading("1", {"temp": 22, "ok": False})
    out = gw.runner.decide(res["approval_id"], True, "owner")
    assert out["ok"] and out["result"]["status"] == "rejected_by_rules"
    assert gw.bus.commands == []
    assert gw.db.get_action(res["action_id"])["status"] == "rejected_by_rules"
    assert gw.db.get_approval(res["approval_id"])["status"] == "approved"
    assert gw.db.events(1, kind="approval_blocked")
    assert any("الظروف تغيّرت" in m["text"] for m in gw.notifier.sent)


def test_approval_still_runs_when_conditions_are_the_same():
    gw = gw_with(outside=5.0)
    res = P(gw, "curtain", 40)
    out = gw.runner.decide(res["approval_id"], True, "owner")
    assert out["result"]["status"] == "done" and gw.bus.commands[-1]["value"] == 40


def test_set_limits_is_refused_and_not_offered_to_the_agent():
    gw = gw_with()
    assert P(gw, "set_limits", {"rh_max": 95})["status"] == "rejected_by_rules"
    text = str([t for t in gw.tools.schemas if "propose_action" in str(t)])
    assert "propose_action" in text and "set_limits" not in text


def test_mist_limit_matches_the_esp32():
    gw = gw_with(temp=27)
    assert P(gw, "mist", 301)["status"] == "rejected_by_rules"
    import importlib.util
    spec = importlib.util.spec_from_file_location("fake_node", Path(__file__).parents[1] / "tools/fake_node.py")
    node = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(node)                                            # the firmware reference
    assert safety.MIST_MAX_S == node.MIST_MAX_S


def test_emergency_steps_still_run_in_a_critical_state():
    """Rate limits must never block the emergency rule's correcting moves."""
    gw = gw_with(temp=30, devices={"fan": 30, "curtain": 20})             # +8 °C: critical
    for v in (50, 30, 50, 30):                                              # recent back-and-forth
        gw.db.add_action({"section": "1", "device": "fan", "value": v}, "A", "done")
    res = P(gw, "isolate_section", 1)
    gw.db._exec("UPDATE approvals SET expires_at=? WHERE id=?", (time.time() - 1, res["approval_id"]))
    gw.runner.expire_due()
    fans = [c for c in gw.bus.commands if c["device"] == "fan"]
    assert fans and fans[-1]["value"] > 30


def test_agent_gets_the_reason_and_picks_an_alternative():
    """Scripted agent: tries to turn the fans down in the heat, is told why, then raises them."""
    gw = gw_with(temp=27, devices={"fan": 60, "curtain": 20})
    llm = ScriptedLLM([
        {"tool_calls": [("propose_action", {"section": "1", "device": "fan", "value": 20, "reason": "save power"})]},
        {"tool_calls": [("propose_action", {"section": "1", "device": "fan", "value": 90, "reason": "too hot"})]},
        {"content": "done"},
    ])
    gw.agent = __import__("flockguard.agent", fromlist=["Agent"]).Agent(llm, gw.tools, gw.db)
    gw.run_goal("keep the birds comfortable")
    rows = gw.db.actions()
    assert [(r["value"], r["status"]) for r in reversed(rows)] == [("20", "rejected_by_rules"), ("90", "done")]
