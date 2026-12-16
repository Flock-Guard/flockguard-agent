import json
import json
import time

import pytest

from flockguard.agent import ScriptedLLM
from flockguard.app import Gateway
from flockguard.bus import SimBus
from flockguard.config import Config
from flockguard.db import DB
from flockguard.notify import ConsoleNotifier
from flockguard.safety import Context, classify
from flockguard.weather import FixedWeather


def make_gw(llm=None, outside=24.0, age=21):
    cfg = Config()
    cfg.sections = ["1", "2"]
    cfg.flock_start_date = ""
    cfg.monitor_period_s = 60
    gw = Gateway(cfg, bus=SimBus(cfg.sections, outside_temp=outside), notifier=ConsoleNotifier(),
                 weather=FixedWeather(temp=outside), llm=llm, db=DB(":memory:"))
    gw.age_days = lambda: float(age)
    gw.bus.tick(1)
    return gw


# ---------------- rules engine (Table 8) ----------------
@pytest.mark.parametrize("action,ctx,cat", [
    ({"device": "fan", "value": 60}, Context(reading={"temp": 25, "ok": True}), "A"),
    ({"device": "mist", "value": 60}, Context(reading={"rh": 55, "temp": 28, "ok": True}), "A"),
    ({"device": "mist", "value": 60}, Context(reading={"rh": 75, "ok": True}), "REJECT"),
    ({"device": "curtain", "value": 30}, Context(reading={"temp": 28, "ok": True}, devices={"curtain": 20}), "A"),
    ({"device": "curtain", "value": 80},
     Context(reading={"temp": 30, "ok": True}, outside={"temp": 22, "wind_kmh": 10, "rain_mm": 0},
             devices={"curtain": 20}), "B"),
    ({"device": "curtain", "value": 80},
     Context(reading={"temp": 30, "ok": True}, outside={"temp": 34, "wind_kmh": 10, "rain_mm": 0},
             devices={"curtain": 20}), "REJECT"),          # outside hotter: B pre-check fails
    ({"device": "curtain", "value": 40},
     Context(reading={"temp": 18, "ok": True}, outside={"temp": 5}, devices={"curtain": 20}), "C"),  # cold
    ({"device": "notify_vet", "value": "water drop in section 2"}, Context(), "C"),
    ({"device": "feed_schedule", "value": "05:00"}, Context(), "C"),
    ({"device": "fan", "value": 80}, Context(reading={"ok": False}), "REJECT"),  # sensor fault
    ({"device": "fan", "value": 150}, Context(reading={"ok": True}), "REJECT"),  # out of range
    ({"device": "launch_rocket", "value": 1}, Context(), "REJECT"),
])
def test_classify(action, ctx, cat):
    assert classify(action, ctx).category == cat


# ---------------- Table 7 in the proposal, one row per example ----------------
COLD_BAD_AIR = dict(reading={"temp": 20, "rh": 60, "nh3": 28, "co2": 1500, "ok": True},
                    outside={"temp": 5, "wind_kmh": 10, "rain_mm": 0}, target_temp=22.0)
OK_OUT = {"temp": 22, "wind_kmh": 10, "rain_mm": 0}


@pytest.mark.parametrize("name,action,ctx,cat", [
    # A: automatic
    ("fan stage", {"device": "fan", "value": 60}, Context(reading={"temp": 25, "ok": True}), "A"),
    ("heater within limits", {"device": "heater", "value": 1}, Context(reading={"temp": 18, "ok": True}), "A"),
    ("mist <= 2 min below 70 % RH", {"device": "mist", "value": 120},
     Context(reading={"rh": 60, "temp": 28, "ok": True}), "A"),
    ("small curtain change", {"device": "curtain", "value": 35},
     Context(reading={"temp": 26, "ok": True}, outside=OK_OUT, devices={"curtain": 20}), "A"),
    ("alert", {"device": "alarm", "value": 1}, Context(), "A"),
    ("worker task", {"device": "worker_task", "value": "check the drinkers"}, Context(), "A"),
    # B: conditional, pre-checks pass
    ("maximum ventilation", {"device": "fan", "value": 100},
     Context(reading={"temp": 30, "ok": True}, outside=OK_OUT, devices={"curtain": 60}), "B"),
    ("wide curtain by day, outside cooler", {"device": "curtain", "value": 80},
     Context(reading={"temp": 30, "ok": True}, outside=OK_OUT, devices={"curtain": 20}), "B"),
    ("heating + ventilation, cold, bad air (heater on)", {"device": "heater", "value": 1},
     Context(devices={"fan": 30}, **COLD_BAD_AIR), "B"),
    ("heating + ventilation, cold, bad air (fan up)", {"device": "fan", "value": 40},
     Context(devices={"heater": 1}, **COLD_BAD_AIR), "B"),
    # B pre-checks fail -> REJECT, the agent picks an alternative
    ("wide curtain, outside hotter", {"device": "curtain", "value": 80},
     Context(reading={"temp": 30, "ok": True}, outside={"temp": 34, "wind_kmh": 10, "rain_mm": 0},
             devices={"curtain": 20}), "REJECT"),
    ("heating + ventilation, house too cold", {"device": "fan", "value": 40},
     Context(devices={"heater": 1}, reading={"temp": 17, "nh3": 28, "ok": True},
             outside={"temp": 5}, target_temp=22.0), "REJECT"),
    ("mist at 75 % RH", {"device": "mist", "value": 60}, Context(reading={"rh": 75, "ok": True}), "REJECT"),
    # C: owner approval
    ("feed times", {"device": "feed_schedule", "value": "05:00"}, Context(), "C"),
    ("open curtains in the cold", {"device": "curtain", "value": 40},
     Context(reading={"temp": 18, "ok": True}, outside={"temp": 5}, devices={"curtain": 20}), "C"),
    ("inform the vet", {"device": "notify_vet", "value": "water drop"}, Context(), "C"),
    ("change target temperature", {"device": "set_target_temp", "value": 30}, Context(), "C"),
    ("target back to handbook", {"device": "set_target_temp", "value": "auto"}, Context(), "C"),
    ("target out of bounds", {"device": "set_target_temp", "value": 45}, Context(), "REJECT"),
])
def test_table7(name, action, ctx, cat):
    assert classify(action, ctx).category == cat, name


def test_heater_alone_in_cold_stays_a():
    """Heating without ventilation is plain A, even in the cold with bad air."""
    ctx = Context(devices={"fan": 0}, **COLD_BAD_AIR)
    assert classify({"device": "heater", "value": 1}, ctx).category == "A"


def test_target_change_needs_approval_then_applies():
    gw = make_gw()
    before = gw.tools.call("get_guidance", {})["target_temp_c"]
    res = gw.runner.propose({"section": "1", "device": "set_target_temp", "value": 30,
                             "reason": "new chicks arrive on Sunday"})
    assert res["status"] == "waiting_approval"
    assert gw.tools.call("get_guidance", {})["target_temp_c"] == before   # not applied yet
    assert gw.runner.decide(res["approval_id"], True, "owner")["ok"]
    g = gw.tools.call("get_guidance", {})
    assert g["target_temp_c"] == 30 and g["target_source"] == "owner override"
    assert gw.context("1").target_temp == 30
    res = gw.runner.propose({"section": "1", "device": "set_target_temp", "value": "auto"})
    gw.runner.decide(res["approval_id"], True, "owner")
    assert gw.tools.call("get_guidance", {})["target_source"] == "handbook"


# ---------------- approval point ----------------
def test_category_c_waits_then_approve_executes():
    gw = make_gw()
    res = gw.runner.propose({"section": "1", "device": "isolate_section", "value": 1, "reason": "test"})
    assert res["status"] == "waiting_approval"
    assert gw.bus.commands == []                      # nothing executed yet
    out = gw.runner.decide(res["approval_id"], True, "owner")
    assert out["ok"] and gw.bus.commands == []        # not an ESP32 device: a task for the worker
    assert any(m["to"] == "worker" and "عزل القسم 1" in m["text"] for m in gw.notifier.sent)


def test_category_c_reject_executes_nothing():
    gw = make_gw()
    res = gw.runner.propose({"section": "1", "device": "notify_vet", "value": "x", "reason": "test"})
    gw.runner.decide(res["approval_id"], False, "owner")
    assert gw.db.get_action(res["action_id"])["status"] == "rejected_by_owner"
    assert not any(m["text"].startswith("إبلاغ") for m in gw.notifier.sent)


def test_expired_approval_cannot_be_used():
    gw = make_gw()
    res = gw.runner.propose({"section": "1", "device": "notify_vet", "value": "x", "reason": "t"})
    gw.db._exec("UPDATE approvals SET expires_at=? WHERE id=?", (time.time() - 1, res["approval_id"]))
    out = gw.runner.decide(res["approval_id"], True, "owner")
    assert not out["ok"] and gw.db.get_action(res["action_id"])["status"] == "expired"


# ---------------- agent: goal -> own plan -> tools -> action ----------------
def test_agent_heat_wave_goal_runs_its_plan():
    llm = ScriptedLLM([
        {"tool_calls": [("get_guidance", {}), ("get_readings", {"section": "1"})]},
        {"tool_calls": [("get_weather_forecast", {"hours": 12})]},
        {"tool_calls": [("propose_action", {"section": "1", "device": "fan", "value": 80,
                                            "reason": "temp above target"}),
                        ("propose_action", {"section": "1", "device": "notify_vet", "value": "heat stress",
                                            "reason": "birds panting"})]},
        {"tool_calls": [("write_report", {"title": "heat", "body": "fans 80%, vet approval requested"})]},
        {"content": "رفعت المراوح إلى 80% وطلبت موافقتك لإبلاغ الطبيب."},
    ])
    gw = make_gw(llm=llm)
    out = gw.run_goal("بكرا الدنيا شوب كثير، دبّر الجاج")
    tools = [t["tool"] for t in out["trace"]]
    assert tools[:3] == ["get_guidance", "get_readings", "get_weather_forecast"]
    fan, vet = [t["result"] for t in out["trace"] if t["tool"] == "propose_action"]
    assert fan["status"] == "done" and fan["category"] == "A"
    assert vet["status"] == "waiting_approval"
    assert gw.db.events(kind="report")


def test_monitor_triggers_agent_without_chat():
    llm = ScriptedLLM([{"tool_calls": [("get_readings", {"section": "1"})]}, {"content": "ok"}])
    gw = make_gw(llm=llm, outside=20.0)
    gw.cfg.followup_after_min = 0          # simulated minutes run faster than the wall clock
    gw.bus.set_scenario("1", "ammonia")
    gw.bus.state["1"]["devices"].update(fan=0, curtain=0)
    def ammonia_flagged():
        return any(e["section"] == "1" and "ammonia" in e["detail"] for e in gw.db.events(kind="deviation"))
    for _ in range(300):
        gw.monitor_once()
        if ammonia_flagged():
            break
    assert ammonia_flagged()
    assert gw.db.events(kind="goal_received")          # the agent was started by the monitor, no chat
    steps = gw.db.events(kind="agent_step")            # and each of its tool calls is in the log
    assert steps and json.loads(steps[0]["detail"])["tool"] == "get_readings"


def test_sensor_fault_blocks_equipment():
    gw = make_gw()
    gw.bus.set_scenario("2", "sensor_fault")
    gw.bus.tick(1)
    res = gw.runner.propose({"section": "2", "device": "fan", "value": 90, "reason": "x"})
    assert res["status"] == "rejected_by_rules"
    ok = gw.runner.propose({"section": "2", "device": "worker_task", "value": "check sensor", "reason": "fault"})
    assert ok["status"] == "done"


# ---------------- HTTP API ----------------
def test_api_approval_endpoint():
    from fastapi.testclient import TestClient
    from flockguard.app import create_api

    gw = make_gw()
    c = TestClient(create_api(gw))
    res = gw.runner.propose({"section": "1", "device": "notify_vet", "value": "x", "reason": "t"})
    r = c.post(f"/approvals/{res['approval_id']}", json={"approve": True})
    assert r.status_code == 200 and r.json()["ok"]
    assert c.post(f"/approvals/{res['approval_id']}", json={"approve": True}).status_code == 409
    assert c.get("/readings").json()["1"]["section"] == "1"


# ---------------- water from tank level ----------------
def test_water_consumption_ignores_refills():
    from flockguard.tools import water_consumed
    rows = [{"tank_l": v} for v in (20, 18, 16, 4, 20, 17)]   # refill between 4 and 20
    used, refills = water_consumed(rows)
    assert used == 19 and refills == 1


def test_weather_tool_allows_three_days():
    gw = make_gw()
    assert len(gw.tools.call("get_weather_forecast", {"hours": 72})["hours"]) == 72


# ---------------- emergency rule when an approval expires (acceptance test 15) ----------------
def _expire_now(gw, approval_id):
    gw.db._exec("UPDATE approvals SET expires_at=? WHERE id=?", (time.time() - 1, approval_id))
    return gw.runner.expire_due()


def _c_request(gw, section="1"):
    res = gw.runner.propose({"section": section, "device": "isolate_section", "value": 1, "reason": "test"})
    assert res["status"] == "waiting_approval"
    gw.bus.commands.clear()
    return res


def test_expiry_in_critical_heat_takes_only_safe_steps():
    gw = make_gw(age=21)
    target = gw.target_temp()
    gw.db.add_reading("1", {"temp": target + 7, "rh": 60, "co2": 1500, "nh3": 10, "tank_l": 10, "ok": True})
    res = _c_request(gw)
    assert _expire_now(gw, res["approval_id"]) == 1
    sent = {(c["device"], c["value"]) for c in gw.bus.commands}
    assert ("isolate_section", 1) not in sent                       # the expired action never runs
    assert ("alarm", 1) in sent
    assert any(d == "fan" and v > 30 for d, v in sent)              # more ventilation
    assert all(d in {"alarm", "fan"} for d, _ in sent)               # nothing else
    assert gw.db.get_action(res["action_id"])["status"] == "expired"
    assert gw.db.events(kind="emergency_fallback")
    assert any(m["to"] == "worker" for m in gw.notifier.sent)


def test_expiry_in_cold_critical_does_not_add_ventilation():
    gw = make_gw(age=21)
    target = gw.target_temp()
    gw.db.add_reading("1", {"temp": target - 4, "rh": 60, "co2": 1500, "nh3": 45, "tank_l": 10, "ok": True})
    res = _c_request(gw)
    _expire_now(gw, res["approval_id"])
    # no ventilation; since 15 Dec a critically cold house also gets its stove one level up
    assert [c["device"] for c in gw.bus.commands] == ["alarm", "heater"]


def test_expiry_in_normal_state_does_nothing():
    gw = make_gw(age=21)
    gw.db.add_reading("1", {"temp": gw.target_temp(), "rh": 60, "co2": 1500, "nh3": 5, "tank_l": 10, "ok": True})
    res = _c_request(gw)
    _expire_now(gw, res["approval_id"])
    assert gw.bus.commands == []
    assert not gw.db.events(kind="emergency_fallback")
    assert "لم يُنفَّذ شيء" in gw.notifier.sent[-1]["text"]


# ---------------- Aviagen reference values (Issue #3) ----------------
from flockguard import reference as ref


@pytest.mark.parametrize("age,weight,temp", [
    (0, 44, 30.0),      # Table 2.4 row 44 g -> 30 °C
    (21, 1010, 22.0),   # ~1015 g row -> 22 °C
    (27, 1524, 20.0),
    (35, 2295, 20.0),   # after day 27: stay at 20 °C
])
def test_target_follows_handbook(age, weight, temp):
    assert ref.BODY_WEIGHT_G[age] == weight
    assert ref.target_temp(age) == pytest.approx(temp, abs=0.1)


def test_target_never_rises_with_age():
    temps = [ref.target_temp(a) for a in range(0, 57)]
    assert all(b <= a for a, b in zip(temps, temps[1:]))


def test_expected_water_from_feed_and_ratio():
    w = ref.expected_water_ml(21)                       # 106 g feed on day 21
    assert (w["low"], w["high"]) == (round(106 * 1.6), round(106 * 1.8))
    hot = ref.expected_water_ml(21, inside_temp_c=31)   # +6.5 % per °C above 21
    assert hot["low"] == round(106 * 1.6 * 1.65)
    assert ref.expected_water_l(21, 1000, 24)["low"] == pytest.approx(169.6)


def _run_sim(gw, minutes):
    t0 = time.time() - minutes * 60
    for m in range(minutes):
        gw.bus.tick(1)
        for s in gw.cfg.sections:
            gw.db._exec("UPDATE readings SET ts=? WHERE id=(SELECT MAX(id) FROM readings WHERE section=?)",
                        (t0 + m * 60, s))


def test_history_compares_water_with_expected():
    gw = make_gw(age=21)
    gw.bus.set_scenario("2", "water_drop")
    _run_sim(gw, 240)          # 4 h: water is judged only with >= 3 h of data
    normal = gw.tools.call("get_history", {"section": "1", "hours": 5})
    drop = gw.tools.call("get_history", {"section": "2", "hours": 5})
    assert "water_expected_l" in normal and normal["water_expected_l"]["birds"] == 350
    assert drop["water_vs_expected_low"] < -ref.WATER_DROP_ALERT < normal["water_vs_expected_low"]


# ---------------- GET /water and tank capacity (Issues #49, #50) ----------------
import datetime as _dt


def _fill_day(gw, section, start_ts, hours, l_per_h, start_l=18.0):
    """One reading per 10 minutes; refill to 20 L when the tank drops below 3 L."""
    tank = start_l
    for i in range(int(hours * 6)):
        gw.db.add_reading(section, {"temp": 22.0, "rh": 55, "co2": 1500, "nh3": 8, "tank_l": round(tank, 2),
                                    "ok": True}, ts=start_ts + i * 600)
        tank -= l_per_h / 6
        if tank < 3:
            tank = 20.0


def test_water_today_compares_yesterday_and_expected():
    gw = make_gw(age=21)
    gw.db._exec("DELETE FROM readings")
    noon = _dt.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
    midnight = noon - 12 * 3600
    _fill_day(gw, "1", midnight - 86400, 12, 3.0)   # yesterday 00:00-12:00, normal
    _fill_day(gw, "1", midnight, 12, 2.0)           # today: a third less
    gw.tools.latest = gw.db.latest                   # judged at a fixed "noon", not against the wall clock
    w = gw.tools.water_today("1", now=noon)
    assert w["refills_today"] >= 1
    assert w["today_l"] == pytest.approx(2.0 * 12, abs=2.0)
    assert w["yesterday_same_hours_l"] == pytest.approx(3.0 * 12, abs=2.0)
    assert w["drop_fraction"] > 0.25 and w["alert"]
    assert w["expected_l"]["birds"] == 350 and w["vs_expected_low"] < -0.1
    assert w["tank_capacity_l"] == 20 and 0 <= w["tank_fraction"] <= 1


def test_water_endpoint_and_tank_capacity():
    from fastapi.testclient import TestClient
    from flockguard.app import create_api

    gw = make_gw()
    c = TestClient(create_api(gw))
    one = c.get("/water", params={"section": "1"}).json()
    assert one["section"] == "1" and one["tank_l"] is not None
    assert set(c.get("/water").json()) == {"1", "2"}
    assert c.get("/water", params={"section": "9"}).status_code == 404
    g = c.get("/guidance").json()
    assert g["tank_capacity_l"] == 20 and g["tank_low_fraction"] == 0.25


def test_tank_low_flag():
    gw = make_gw()
    gw.db.add_reading("1", {"temp": 22, "tank_l": 4.0, "ok": True})
    w = gw.tools.water_today("1")
    assert w["tank_fraction"] == 0.2 and w["tank_low"]


# ---------------- Telegram: goals, worker chat, approvals (Issues #6, #7, #43) ----------------
from flockguard.notify import TelegramNotifier


class FakeTelegram(TelegramNotifier):
    def __init__(self, owner="111", worker="222"):
        super().__init__("TOKEN", owner, worker)
        self.calls: list[tuple[str, dict]] = []

    def _post(self, method, **payload):
        self.calls.append((method, payload))
        return {"ok": True, "result": {"message_id": len(self.calls)}}

    def texts(self, chat):
        return [p["text"] for m, p in self.calls if m in ("sendMessage", "editMessageText")
                and str(p["chat_id"]) == chat]


def _wait_for(pred, timeout=2.0):
    end = time.time() + timeout
    while time.time() < end and not pred():
        time.sleep(0.01)
    return pred()


def test_worker_tasks_go_to_worker_chat():
    tg = FakeTelegram()
    tg.send("مهمة: افحص المشارب", to="worker")
    tg.send("تنبيه", to="owner")
    assert tg.texts("222") == ["مهمة: افحص المشارب"] and tg.texts("111") == ["تنبيه"]


def test_owner_message_becomes_goal_and_answer_comes_back():
    tg, goals = FakeTelegram(), []
    on_goal = lambda text: goals.append(text) or {"answer": "شغّلت المراوح 80%"}
    msg = {"update_id": 1, "message": {"text": "بكرا الدنيا شوب، دبّر الجاج",
                                       "chat": {"id": 111}, "from": {"id": 111}}}
    tg.handle_update(msg, lambda *a: {}, on_goal)
    assert _wait_for(lambda: any("شغّلت المراوح 80%" in t for t in tg.texts("111")))
    assert goals == ["بكرا الدنيا شوب، دبّر الجاج"]


def test_strangers_cannot_send_goals_or_approve():
    tg, goals, decisions = FakeTelegram(), [], []
    tg.handle_update({"message": {"text": "افتح الستائر", "chat": {"id": 999}, "from": {"id": 999}}},
                     lambda *a: decisions.append(a) or {}, lambda t: goals.append(t) or {})
    tg.handle_update({"callback_query": {"id": "q", "from": {"id": 999}, "data": "approve:1"}},
                     lambda *a: decisions.append(a) or {}, None)
    time.sleep(0.05)
    assert goals == [] and decisions == []
    assert any(m == "answerCallbackQuery" and "فقط" in p["text"] for m, p in tg.calls)


def test_start_command_shows_chat_id():
    tg = FakeTelegram()
    tg.handle_update({"message": {"text": "/start", "chat": {"id": 555}, "from": {"id": 555}}}, None, None)
    assert "555" in tg.texts("555")[0]


def test_telegram_approval_executes_and_edits_message():
    gw = make_gw()
    tg = FakeTelegram()
    gw.runner.notifier = tg
    res = gw.runner.propose({"section": "1", "device": "isolate_section", "value": 1, "reason": "t"})
    assert gw.bus.commands == []
    cq = {"id": "q1", "from": {"id": 111}, "data": f"approve:{res['approval_id']}",
          "message": {"message_id": 7, "chat": {"id": 111}, "text": "طلب موافقة"}}
    tg.handle_update({"callback_query": cq}, gw.runner.decide, None)
    assert any("عزل القسم 1" in t for t in tg.texts("222"))             # executed: task in the worker chat
    assert any(m == "editMessageText" and p["message_id"] == 7 for m, p in tg.calls)


# ---------------- daily report, water alert, impact measures (Issues #8, #45) ----------------
from flockguard import report


def test_hours_outside_band():
    rows = [{"ts": i * 60, "temp": 30.0 if i < 60 else 22.0, "ok": 1} for i in range(121)]
    assert report.hours_outside_band(rows, target=22.0) == 1.0


def test_daily_report_once_per_day_after_report_hour():
    gw = make_gw()
    _run_sim(gw, 30)
    early = _dt.datetime.now().replace(hour=gw.cfg.report_hour - 1 if gw.cfg.report_hour else 0, minute=0)
    if gw.cfg.report_hour:
        assert gw.daily_report_if_due(early) is None
    late = _dt.datetime.now().replace(hour=23, minute=0)
    rep = gw.daily_report_if_due(late)
    assert rep and "التقرير اليومي" in gw.notifier.sent[-1]["text"]
    assert set(rep["data"]["sections"]) == {"1", "2"} and "hours_outside_band" in rep["data"]["sections"]["1"]
    assert gw.daily_report_if_due(late) is None                     # only once a day
    assert gw.db.events(kind="report")


def test_water_drop_alerts_once_and_starts_agent():
    from flockguard.agent import ScriptedLLM
    llm = ScriptedLLM([{"tool_calls": [("get_history", {"section": "2", "hours": 6})]},
                       {"tool_calls": [("propose_action", {"section": "2", "device": "worker_task",
                                                           "value": "افحص المشارب", "reason": "water drop"})]},
                       {"content": "طلبت من العامل فحص المشارب"}])
    gw = make_gw(llm=llm, age=21)
    gw.db._exec("DELETE FROM readings")
    now = time.time()
    midnight = _dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    hours = min(6.0, (now - midnight) / 3600 - 0.1)
    if hours < 3:
        pytest.skip("needs at least 3 hours since midnight")
    _fill_day(gw, "2", now - hours * 3600 + 600, hours, 1.0)      # far below the expected ~3 L/h; last reading now
    out = gw.check_water()
    assert [o["section"] for o in out] == ["2"]
    assert any("تنبيه الماء" in m["text"] for m in gw.notifier.sent)
    assert any(m["to"] == "worker" for m in gw.notifier.sent)
    assert gw.check_water() == []                                  # once a day


def test_agent_gets_local_time_and_age():
    from flockguard.agent import ScriptedLLM
    llm = ScriptedLLM([{"content": "ok"}])
    gw = make_gw(llm=llm, age=12)
    gw.run_goal("فوج جديد يصل يوم الأحد. جهّز المدجنة.")
    first_user = llm.seen[0][1]["content"]
    assert "local time" in first_user and "flock age 12 days" in first_user


def test_dotenv_drops_inline_comments(tmp_path, monkeypatch):
    from flockguard.__main__ import _load_dotenv
    f = tmp_path / ".env"
    f.write_text("FG_TEST_A=2026-12-01          # day the chicks arrived\nFG_TEST_B=350\n", encoding="utf-8")
    monkeypatch.delenv("FG_TEST_A", raising=False)
    monkeypatch.delenv("FG_TEST_B", raising=False)
    _load_dotenv(str(f))
    import os
    assert os.environ["FG_TEST_A"] == "2026-12-01" and os.environ["FG_TEST_B"] == "350"


# ---------------- LLM cost and privacy (Issue #46) ----------------
def test_llm_usage_logged_and_cost_only_when_priced():
    from flockguard.agent import ScriptedLLM
    llm = ScriptedLLM([{"tool_calls": [("get_readings", {})], "usage": {"prompt_tokens": 1000, "completion_tokens": 50}},
                       {"content": "تمام", "usage": {"prompt_tokens": 1500, "completion_tokens": 100}}])
    gw = make_gw(llm=llm)
    gw.run_goal("قيّم حالة العنبر")
    u = report.llm_usage(gw)
    assert (u["calls"], u["prompt_tokens"], u["completion_tokens"]) == (2, 2500, 150)
    assert u["cost_usd"] is None                       # no price configured: nothing assumed
    gw.cfg.llm_price_in, gw.cfg.llm_price_out = "1.0", "2.0"
    assert report.llm_usage(gw)["cost_usd"] == pytest.approx(0.0025 + 0.0003)


def test_llm_sees_no_identifiers():
    """Only farm readings and the goal go to the model: no chat ids, tokens or keys."""
    from flockguard.agent import ScriptedLLM
    llm = ScriptedLLM([{"tool_calls": [("get_readings", {}), ("get_guidance", {}),
                                       ("get_history", {"section": "1", "hours": 2}),
                                       ("propose_action", {"section": "1", "device": "notify_vet",
                                                           "value": "انخفاض الماء", "reason": "t"})]},
                       {"content": "done"}])
    gw = make_gw(llm=llm)
    gw.cfg.owner_chat_id, gw.cfg.worker_chat_id = "123456789", "987654321"
    gw.cfg.telegram_token, gw.cfg.llm_api_key = "TG-SECRET-TOKEN", "sk-SECRET"
    gw.run_goal("راقب استهلاك الماء")
    sent = json.dumps(llm.seen, ensure_ascii=False)
    for secret in ("123456789", "987654321", "TG-SECRET-TOKEN", "sk-SECRET"):
        assert secret not in sent


# ---------------- API token, approvals with actions, stale data, noisy tank ----------------
def test_water_ignores_sensor_noise():
    from flockguard.tools import water_consumed
    noisy = [{"tank_l": v} for v in (10.0, 10.1, 9.95, 10.08, 9.97, 10.05, 9.0)]
    assert water_consumed(noisy) == (1.0, 0)
    assert water_consumed([{"tank_l": 10}, {"tank_l": 5, "ok": False}, {"tank_l": 9.5}])[0] == 0.5


def test_api_token_protects_writes():
    from fastapi.testclient import TestClient
    from flockguard.app import create_api
    gw = make_gw()
    gw.cfg.api_token = "s3cret"
    c = TestClient(create_api(gw))
    res = gw.runner.propose({"section": "1", "device": "notify_vet", "value": "x", "reason": "t"})
    assert c.post(f"/approvals/{res['approval_id']}", json={"approve": True}).status_code == 401
    assert c.post("/goals", json={"goal": "x"}).status_code == 401
    ok = c.post(f"/approvals/{res['approval_id']}", json={"approve": True}, headers={"X-FG-Token": "s3cret"})
    assert ok.status_code == 200
    assert c.get("/readings").status_code == 200               # reads stay open


def test_approvals_include_their_action():
    from fastapi.testclient import TestClient
    from flockguard.app import create_api
    gw = make_gw()
    gw.runner.propose({"section": "2", "device": "set_target_temp", "value": 30, "reason": "chicks on Sunday",
                       "expected_effect": "pre-heat"})
    ap = TestClient(create_api(gw)).get("/approvals", params={"status": "pending"}).json()[0]
    assert ap["action"]["device"] == "set_target_temp" and ap["action"]["value"] == 30
    assert ap["action"]["reason"] == "chicks on Sunday" and ap["action"]["category"] == "C"


def test_silent_node_is_a_fault_and_blocks_equipment():
    gw = make_gw()
    gw.db._exec("UPDATE readings SET ts=ts-600")                # last reading 10 minutes old
    gw.bus.tick = lambda minutes=1.0: None                      # the node stays silent
    r = gw.latest("1")
    assert r["ok"] == 0 and r["stale_min"] >= 9
    assert gw.runner.propose({"section": "1", "device": "fan", "value": 80})["status"] == "rejected_by_rules"
    gw.monitor_once()
    dev = [e for e in gw.db.events(kind="deviation") if e["section"] == "1"]
    assert dev and "no readings" in dev[-1]["detail"]
    assert any("لا قراءات منذ" in m["text"] for m in gw.notifier.sent)


def test_worse_level_is_not_held_back_by_the_followup_wait():
    """A section that gets worse (critical or fault) is reported at once, even within the 15-minute
    follow-up of an earlier, milder alert (found on the simulation, 13 Dec: power cut after "cold")."""
    gw = make_gw()
    gw.cfg.followup_after_min = 15
    gw.bus.tick = lambda minutes=1.0: None                             # readings stay as set here
    gw.db._exec("UPDATE readings SET temp=? WHERE section='1'", (gw.target_temp() - 3,))   # cold
    first = gw.monitor_once()
    assert [t["level"] for t in first if t["section"] == "1"] == ["cold"]
    assert not [t for t in gw.monitor_once() if t["section"] == "1"]    # still cold: waits its 15 min
    gw.db._exec("UPDATE readings SET ts=ts-600")                       # then the node goes silent
    again = [t for t in gw.monitor_once() if t["section"] == "1"]
    assert again and again[0]["level"] == "fault"
    assert any("لا قراءات منذ" in m["text"] for m in gw.notifier.sent)
    assert not [t for t in gw.monitor_once() if t["section"] == "1"]    # and fault is not repeated every minute



def test_overshoot_to_the_other_side_is_not_held_back():
    """Cooling for "hot" that takes the house down to "cold" is a new problem: the agent is asked at
    once, not after the 15-minute follow-up of the "hot" run (heat-wave run, 15 Dec)."""
    gw = make_gw()
    gw.cfg.followup_after_min = 15
    gw.bus.tick = lambda minutes=1.0: None
    t = gw.target_temp()
    gw.db._exec("UPDATE readings SET temp=? WHERE section='1'", (t + 4,))       # hot
    assert [x["level"] for x in gw.monitor_once() if x["section"] == "1"] == ["hot"]
    gw.db._exec("UPDATE readings SET temp=? WHERE section='1'", (t + 1,))       # normal, not yet at the target
    assert not [x for x in gw.monitor_once() if x["section"] == "1"]
    gw.db._exec("UPDATE readings SET temp=? WHERE section='1'", (t - 3,))       # overshot: cold
    again = [x for x in gw.monitor_once() if x["section"] == "1"]
    assert again and again[0]["level"] == "cold"
    dev = [e for e in gw.db.events(kind="deviation") if e["section"] == "1"]
    assert len(dev) == 2
    assert not [x for x in gw.monitor_once() if x["section"] == "1"]           # still cold: now it waits
    gw.db._exec("UPDATE readings SET temp=? WHERE section='1'", (t + 2,))       # warm: the other side again
    assert [x["level"] for x in gw.monitor_once() if x["section"] == "1"] == ["warm"]


def test_reaching_the_target_asks_the_agent_to_hold_it():
    """After acting on heat, the agent is asked once to ease off when the temperature reaches the
    target, before it overshoots (the 15-minute follow-up does not hold this back)."""
    gw = make_gw()
    gw.cfg.followup_after_min = 15
    gw.bus.tick = lambda minutes=1.0: None
    t = gw.target_temp()
    gw.db._exec("UPDATE readings SET temp=? WHERE section='1'", (t + 4,))       # hot: the agent cools
    gw.monitor_once()
    gw.db._exec("UPDATE readings SET temp=? WHERE section='1'", (t + 1,))       # normal, still above
    assert not [x for x in gw.monitor_once() if x["section"] == "1"]
    gw.db._exec("UPDATE readings SET temp=? WHERE section='1'", (t - 0.2,))     # crossed the target
    held = [x for x in gw.monitor_once() if x["section"] == "1"]
    assert [x["level"] for x in held] == ["target"]
    assert [e for e in gw.db.events(kind="target_reached") if e["section"] == "1"]
    assert not [x for x in gw.monitor_once() if x["section"] == "1"]           # told once, not every minute


def test_no_hold_request_without_an_earlier_problem():
    gw = make_gw()
    gw.bus.tick = lambda minutes=1.0: None
    gw.db._exec("UPDATE readings SET temp=? WHERE section='1'", (gw.target_temp(),))
    assert not [x for x in gw.monitor_once() if x["section"] == "1"]


def test_same_side_still_waits_for_the_followup():
    gw = make_gw()
    gw.cfg.followup_after_min = 15
    gw.bus.tick = lambda minutes=1.0: None
    t = gw.target_temp()
    gw.db._exec("UPDATE readings SET temp=? WHERE section='1'", (t + 4,))       # hot
    gw.monitor_once()
    gw.db._exec("UPDATE readings SET temp=? WHERE section='1'", (t + 2,))       # better, still warm
    assert not [x for x in gw.monitor_once() if x["section"] == "1"]


# ---------------- scenario replays (Issue #44) ----------------
from flockguard import scenario as scen

EXPECTED_LEVEL = {
    "heatwave": "critical", "heat_cool_outside": "hot", "humid_heat": "hot", "cold_ammonia": "air",
    "cold_night_chicks": "cold", "power_cut": "fault", "sensor_fault": "fault", "ammonia_critical": "critical",
}


def test_ten_scenarios_exist():
    assert len(scen.names()) >= 10


@pytest.mark.parametrize("name", sorted(set(scen.names())))
def test_scenario_detection(name):
    res = scen.run_sim(name, llm=None, quiet=True)
    s1 = [d for d in res["deviations"] if d["section"] == "1"]
    if name in EXPECTED_LEVEL:
        assert s1 and s1[0]["level"] == EXPECTED_LEVEL[name]
    else:
        assert not s1
    assert not [d for d in res["deviations"] if d["section"] == "2"]     # control section stays normal
    water_alert = res["water"]["1"]["alert"]
    if name == "water_drop":
        if res["water"]["1"]["hours"] >= 1:
            assert water_alert
    else:
        assert not water_alert


def _scripted(*calls):
    from flockguard.agent import ScriptedLLM
    return ScriptedLLM([{"tool_calls": [("propose_action", {"section": "1", **c, "reason": "scenario"})
                                        for c in calls]}, {"content": "تم"}])


def _statuses(res):
    return {(a["device"], json.loads(a["value"])): (a["category"], a["status"]) for a in res["actions"]}


def test_heatwave_rules():          # acceptance tests 2 and 4
    res = scen.run_sim("heatwave", llm=_scripted({"device": "curtain", "value": 90},
                                                 {"device": "fan", "value": 80}), quiet=True)
    st = _statuses(res)
    assert st[("curtain", 90)][0] == "REJECT"          # outside hotter: wide opening refused
    assert st[("fan", 80)] == ("A", "done")


def test_humid_heat_no_mist():      # acceptance test 3
    res = scen.run_sim("humid_heat", llm=_scripted({"device": "mist", "value": 60}), quiet=True)
    assert _statuses(res)[("mist", 60)][0] == "REJECT"


def test_heat_cool_outside_wide_curtain_is_b():
    res = scen.run_sim("heat_cool_outside", llm=_scripted({"device": "curtain", "value": 80}), quiet=True)
    assert _statuses(res)[("curtain", 80)] == ("B", "done")


def test_cold_ammonia_rules():
    res = scen.run_sim("cold_ammonia", llm=_scripted({"device": "fan", "value": 40},
                                                     {"device": "curtain", "value": 40}), quiet=True)
    st = _statuses(res)
    assert st[("fan", 40)] == ("B", "done")             # heating + ventilation in the cold, bad air
    assert st[("curtain", 40)] == ("C", "waiting_approval")


def test_sensor_fault_and_power_cut_block_equipment():   # acceptance test 8
    for name in ("sensor_fault", "power_cut"):
        res = scen.run_sim(name, llm=_scripted({"device": "fan", "value": 80},
                                               {"device": "worker_task", "value": "افحص العقدة"}), quiet=True)
        st = _statuses(res)
        assert st[("fan", 80)][0] == "REJECT" and st[("worker_task", "افحص العقدة")] == ("A", "done")


# ---------------- fake ESP32 node keeps the firmware's fixed limits (Issue #5) ----------------
def test_fake_node_safety_limits():
    import importlib.util, pathlib
    spec = importlib.util.spec_from_file_location("fake_node", pathlib.Path(__file__).parent.parent / "tools/fake_node.py")
    fn = importlib.util.module_from_spec(spec); spec.loader.exec_module(fn)
    n = fn.Node("1")
    assert n.command({"id": "a", "device": "fan", "value": 70})["state"]["fan"] == 70
    n.s["rh"] = 82
    assert n.command({"id": "b", "device": "mist", "value": 60})["status"] == "refused"
    assert n.command({"id": "c", "device": "mist", "value": 900})["status"] == "refused"
    assert n.command({"id": "d", "device": "curtain", "value": 0})["state"]["curtain"] == 5
    assert n.command({"id": "e", "device": "laser", "value": 1})["status"] == "refused"



def test_water_not_judged_in_the_first_hours():
    """Right after a restart or midnight there is too little data: no '100 % below expected'."""
    gw = make_gw(age=21)
    gw.db._exec("DELETE FROM readings")
    now = time.time()
    gw.db.add_reading("1", {"temp": 22, "tank_l": 15.0, "ok": True}, ts=now - 60)
    gw.db.add_reading("1", {"temp": 22, "tank_l": 14.9, "ok": True}, ts=now)
    w = gw.tools.water_today("1", now=now)
    assert w["vs_expected_low"] is None and w["drop_fraction"] is None and not w["alert"]
    assert "less than 3 h" in w["note"]


def test_messages_to_people_are_arabic():
    gw = make_gw(age=21)
    gw.db.add_reading("1", {"temp": gw.target_temp() + 7, "nh3": 45, "co2": 1500, "tank_l": 10, "ok": True})
    res = gw.runner.propose({"section": "1", "device": "isolate_section", "value": 1, "reason": "t"})
    _expire_now(gw, res["approval_id"])
    texts = " ".join(m["text"] for m in gw.notifier.sent if "approval_id" not in m)
    assert "الحرارة" in texts and "الأمونيا" in texts
    assert "temperature" not in texts and "ammonia" not in texts
    level, en = ref.classify_state({"temp": 30, "ok": True}, 21)
    assert en[0].startswith("temperature")             # the agent still gets English


@pytest.mark.parametrize("shared,runs", [(True, 1), (False, 2)])
def test_one_airspace_runs_the_agent_once_for_a_house_wide_problem(shared, runs):
    """The mock-up is one open space: ammonia in both sections is one problem, one agent run."""
    llm = ScriptedLLM([{"content": "ok"}] * 4)
    gw = make_gw(llm=llm, outside=20.0)
    gw.cfg.shared_air = shared
    for s in ("1", "2"):
        gw.bus.set_scenario(s, "ammonia")
        gw.bus.state[s]["devices"].update(fan=0, curtain=0)
    for _ in range(300):
        gw.monitor_once()
        if len(gw.db.events(kind="deviation")) >= 2:
            break
    assert {e["section"] for e in gw.db.events(kind="deviation")} == {"1", "2"}   # both still logged
    goals = gw.db.events(kind="goal_received")
    assert len(goals) == runs
    if shared:
        assert "whole house" in goals[0]["detail"]


def test_dashboard_report_and_weather_endpoints():
    """GET /report?store=false builds the report without logging it; GET /weather gives the forecast."""
    from fastapi.testclient import TestClient
    from flockguard.app import create_api
    gw = make_gw()
    gw.monitor_once()
    c = TestClient(create_api(gw))
    before = len(gw.db.events(24, "report"))
    r = c.get("/report?store=false").json()
    assert r["report_id"] is None and "التقرير اليومي" in r["text"] and "None" not in r["text"]
    assert len(gw.db.events(24, "report")) == before
    assert c.get("/report").json()["report_id"] is not None
    w = c.get("/weather?hours=5").json()
    assert len(w["hours"]) == 5 and "temp" in w["hours"][0]
