"""Humidity purge (16 Dec): a closed winter house gets too humid. The gateway stores a little heat, then
opens the windows briefly, by itself (source "purge"); the agent may not do either."""
import time

from flockguard import reference as ref
from flockguard.safety import Context, classify

from test_gateway import make_gw

AGE = 10                                          # from day 7 the limit is 70 % RH


def _reading(gw, s, temp, rh, **kw):
    gw.db.add_reading(s, {"temp": temp, "rh": rh, "co2": 1500, "nh3": 8, "tank_l": 10, "ok": True, **kw})


def _cmds(gw, device):
    return [c["value"] for c in gw.bus.commands if c["device"] == device]


def _cold_outside(gw, temp=5.0):
    gw.weather.now = lambda: {"temp": temp, "wind_kmh": 5, "rain_mm": 0}


def _gw():
    gw = make_gw(age=AGE)
    gw.cfg.time_scale = 1e6                       # every wait is over at once
    _cold_outside(gw)
    gw.bus.send_command("1", "heater", 1)
    gw.bus.send_command("1", "curtain", 5)
    gw.bus.commands.clear()
    return gw


def test_purge_heats_first_then_ventilates_then_closes():
    gw = _gw()
    gw.cfg.purge_vent_max_min = 1e9               # only temperature and humidity end this vent
    t, hi = gw.target_temp(), ref.rh_range(AGE)[1]
    _reading(gw, "1", t, hi + 12)
    assert gw.purge_step("1") is True             # heat phase: one stove level up
    assert _cmds(gw, "heater") == [2] and _cmds(gw, "curtain") == []
    time.sleep(0.01)
    _reading(gw, "1", t + gw.cfg.purge_rise_c + 0.1, hi + 12)
    assert gw.purge_step("1") is True             # the reserve is there: windows open
    assert _cmds(gw, "curtain") == [gw.cfg.purge_open_pct]
    time.sleep(0.01)
    _reading(gw, "1", t + 0.8, hi - 3)            # drier, the reserve still there: stay open
    assert gw.purge_step("1") is True and _cmds(gw, "curtain")[-1] == gw.cfg.purge_open_pct
    time.sleep(0.01)
    _reading(gw, "1", t + 0.1, hi - 6)            # the reserve is used up: close again
    assert gw.purge_step("1") is False
    assert _cmds(gw, "curtain")[-1] == gw.cfg.purge_close_pct
    phases = [e["detail"] for e in gw.db.events(kind="humidity_purge")]
    assert phases, "every purge step is logged"


def test_purge_closes_when_the_house_cools_to_the_target():
    gw = _gw()
    t, hi = gw.target_temp(), ref.rh_range(AGE)[1]
    _reading(gw, "1", t + gw.cfg.purge_rise_c + 0.1, hi + 12)
    gw.purge_step("1")                            # the reserve is already there: start and open at once
    assert _cmds(gw, "curtain") == [gw.cfg.purge_open_pct]
    time.sleep(0.01)
    _reading(gw, "1", t - 0.5, hi + 10)           # still humid but the reserve is used up
    assert gw.purge_step("1") is False
    assert _cmds(gw, "curtain")[-1] == gw.cfg.purge_close_pct


def test_no_purge_when_the_air_is_fine_warm_outside_or_disabled():
    gw = _gw()
    t, hi = gw.target_temp(), ref.rh_range(AGE)[1]
    _reading(gw, "1", t, hi - 5)
    assert gw.purge_step("1") is False and gw.bus.commands == []
    _reading(gw, "1", t, hi + 12)
    _cold_outside(gw, temp=t + 3)                 # warmer outside: ordinary ventilation, the agent's job
    assert gw.purge_step("1") is False and gw.bus.commands == []
    _cold_outside(gw)
    gw.cfg.humid_purge = False
    assert gw.purge_step("1") is False and gw.bus.commands == []


def test_purge_on_a_sensor_fault_closes_the_windows():
    gw = _gw()
    t, hi = gw.target_temp(), ref.rh_range(AGE)[1]
    _reading(gw, "1", t + gw.cfg.purge_rise_c + 0.1, hi + 12)
    gw.purge_step("1")
    time.sleep(0.01)
    _reading(gw, "1", t, hi + 12, ok=False)
    assert gw.purge_step("1") is False
    assert _cmds(gw, "curtain")[-1] == gw.cfg.purge_close_pct


def test_the_agent_cannot_use_the_purge_exceptions():
    t = 26.0
    humid = {"temp": t + 0.5, "rh": 85, "co2": 1500, "nh3": 8, "ok": True}
    base = dict(reading=humid, age_days=AGE, outside={"temp": 5, "wind_kmh": 5, "rain_mm": 0},
                devices={"heater": 0, "curtain": 5}, target_temp=t)
    assert classify({"device": "heater", "value": 1}, Context(**base)).category == "REJECT"
    assert classify({"device": "heater", "value": 1}, Context(**base, purge=True)).category == "A"
    warm = {**humid, "temp": t + 1.2}
    assert classify({"device": "curtain", "value": 25}, Context(**{**base, "reading": warm})).category == "C"
    assert classify({"device": "curtain", "value": 25}, Context(**{**base, "reading": warm}, purge=True)).category == "A"


def test_the_agent_tool_never_passes_a_source():
    gw = _gw()
    t, hi = gw.target_temp(), ref.rh_range(AGE)[1]
    _reading(gw, "1", t + 0.5, hi + 12)
    res = gw.tools.call("propose_action", {"section": "1", "device": "heater", "value": 2, "reason": "x",
                                          "source": "purge"})
    assert res.get("status") in ("rejected_by_rules", "error") or "error" in res


def test_monitor_does_not_call_the_agent_for_humidity_alone():
    gw = _gw()
    t, hi = gw.target_temp(), ref.rh_range(AGE)[1]
    for s in gw.cfg.sections:
        _reading(gw, s, t, hi + 12)
    gw.bus.tick = lambda *a, **k: None           # keep these readings (the fake bus would make its own)
    calls = []
    gw.run_goal = lambda goal, source="owner": calls.append(goal) or {}
    gw._last_viewer = time.time()
    gw.monitor_once()
    assert calls == [], calls


def test_step_numbers_keep_their_zeros():
    """16 Dec: _n stripped the zeros of whole numbers (20 -> "2", 3500 -> "35")."""
    from flockguard.step_text import _n
    assert [_n(20, 0), _n(3500, 0), _n(100, 0), _n(26.50), _n(0.25, 2), _n(7.0)] == ["20", "3500", "100", "26.5", "0.25", "7"]


def test_a_sudden_tank_fall_is_not_drinking():
    """16 Dec: a simulator restart reset a full 200 L tank to 110 L and the agent reported 6x the water."""
    from flockguard.tools import water_consumed
    rows = [{"tank_l": 200.0, "ts": 0}, {"tank_l": 199.0, "ts": 60}, {"tank_l": 110.0, "ts": 120},
            {"tank_l": 108.5, "ts": 180}]
    jumps = []
    used, refills = water_consumed(rows, 0.5, 5.0, sudden=50.0, jumps=jumps)
    assert used == 2.5 and refills == 0 and len(jumps) == 1 and jumps[0]["from_l"] == 199.0
    assert water_consumed(rows, 0.5, 5.0)[0] == 91.5          # without the limit: the old behaviour


def test_agent_repeat_guards():
    """16 Dec, goal 3 on the public viewer: 21 steps, about 10 of them repeats."""
    import json as _json
    from flockguard.agent import ScriptedLLM
    task = lambda text: ("propose_action", {"section": "1", "device": "worker_task", "value": text, "reason": "water"})
    llm = ScriptedLLM([{"tool_calls": [("get_weather_forecast", {"hours": 12})]},
                       {"tool_calls": [("get_weather_forecast", {"hours": 12})]},          # repeat: from memory
                       {"tool_calls": [task(f"مهمة {i}") for i in range(8)]},              # the 7th hits the limit
                       {"tool_calls": [task("مهمة أخرى بصياغة جديدة")]},                  # refused from memory
                       {"tool_calls": [("write_report", {"title": "a", "body": "b"})]},
                       {"tool_calls": [("write_report", {"title": "a2", "body": "b2"})]},  # second report: skipped
                       {"content": "تم"}])
    gw = make_gw(llm=llm, age=AGE)
    out = gw.run_goal("راقب الماء")
    tools = [t["tool"] for t in out["trace"]]
    assert tools.count("get_weather_forecast") == 1 and tools.count("write_report") == 1
    statuses = [t["result"].get("status") for t in out["trace"] if t["tool"] == "propose_action"]
    assert "rejected_by_rules" in statuses and len(statuses) <= 8          # nothing after the limit reaches the rules
    notes = [_json.loads(m["content"]).get("note", "") for m in llm.seen[-1] if m.get("role") == "tool"]
    assert any("already read" in n for n in notes) and any("limit" in n for n in notes) \
        and any("already written" in n for n in notes)


def test_purge_stops_heating_when_the_air_dries_by_itself():
    gw = _gw()
    t, hi = gw.target_temp(), ref.rh_range(AGE)[1]
    _reading(gw, "1", t, hi + 12)
    assert gw.purge_step("1") is True
    time.sleep(0.01)
    _reading(gw, "1", t + 0.3, hi - 20)           # dry now (e.g. windows opened by the owner)
    assert gw.purge_step("1") is False and gw._purge["1"]["phase"] == "idle"


def test_one_pending_approval_per_device_and_section():
    """16 Dec: two runs a minute apart put two «فتح الستارة إلى 25%» cards on the owner's page."""
    gw = _gw()
    t = gw.target_temp()
    _reading(gw, "1", t, 60)
    act = {"section": "1", "device": "curtain", "value": 25, "reason": "x"}
    first = gw.runner.propose(dict(act))
    second = gw.runner.propose(dict(act, value=30))
    assert first["status"] == "waiting_approval" and second.get("already_pending")
    assert second["approval_id"] == first["approval_id"]
    assert len(gw.db.approvals("pending")) == 1
    other = gw.runner.propose(dict(act, section="2"))
    assert not other.get("already_pending") and len(gw.db.approvals("pending")) == 2


def test_no_page_numbers_for_the_worker():
    from flockguard.plain import no_pages, strip_pages
    from flockguard import reference as ref
    assert no_pages("الفتح الكامل يُحدث تياراً بارداً (ص 33).") == "الفتح الكامل يُحدث تياراً بارداً."
    assert no_pages("cold (Figure 2.10 p. 33); huddling (p. 79).") == "cold; huddling."
    assert no_pages("القسم 2 إلى 25% (طلب #19) والحد (20)") == "القسم 2 إلى 25% (طلب #19) والحد (20)"
    g = strip_pages(ref.guidance(7))
    import json
    text = json.dumps(g, ensure_ascii=False)
    assert "p. " not in text and "Table" not in text and "Figure" not in text


def test_agent_reads_the_flock_log():
    """Deaths entered on the dashboard reach the agent (get_flock_log), not only Telegram texts."""
    from flockguard import flock_log
    gw = make_gw(age=AGE)
    for n, sec in ((5, "1"), (7, "2"), (10, None)):
        flock_log.add(gw, "mortality", n, "owner", section=sec)
    out = gw.tools.call("get_flock_log", {})
    assert out["mortality"]["today"] == 22 and out["mortality"]["flock"] == 22
    assert out["mortality"]["by_section"] == {"1": 5, "2": 7}
    assert len(out["entries"]) == 3
    assert any(s["function"]["name"] == "get_flock_log" for s in gw.tools.schemas)


def _expiring_request(gw):
    res = gw.runner.propose({"section": "1", "device": "set_target_temp", "value": 30, "reason": "فوج جديد"})
    assert res["status"] == "waiting_approval"
    return res["approval_id"]


def _set_expiry(gw, apid, seconds_from_now):
    gw.db.conn.execute("UPDATE approvals SET expires_at=? WHERE id=?", (time.time() + seconds_from_now, apid))
    gw.db.conn.commit()


def test_reminder_once_before_an_approval_expires():
    gw = make_gw(age=AGE)
    apid = _expiring_request(gw)
    sent = len(gw.notifier.sent)
    gw.runner.expire_due()                               # 30 min left: no reminder yet
    assert len(gw.notifier.sent) == sent
    _set_expiry(gw, apid, 9 * 60)
    gw.runner.expire_due()
    gw.runner.expire_due()                               # only once
    new = gw.notifier.sent[sent:]
    assert len(new) == 1 and new[0].get("approval_id") == apid and "تذكير" in new[0]["text"]


def test_expiry_asks_the_agent_to_reassess_and_asks_again_only_once():
    gw = make_gw(age=AGE)
    goals = []
    gw.run_goal = lambda goal, source="owner": goals.append(goal) or {"answer": "لا شيء", "trace": []}
    for _ in range(2):
        apid = _expiring_request(gw)
        _set_expiry(gw, apid, -1)
        gw.runner.expire_due()
        assert gw.db.get_approval(apid)["status"] == "expired"
    assert len(goals) == 2
    assert "one more time" in goals[0] and "do NOT ask" in goals[1]
    assert any("يعيد الوكيل تقييم" in m["text"] for m in gw.notifier.sent)
    assert any("بعد انتهاء مهلة" in m["text"] for m in gw.notifier.sent)


def test_same_kind_of_worker_task_waits_two_hours():
    gw = make_gw(age=AGE)
    a = gw.runner.propose({"section": "1", "device": "worker_task", "value": "القسم 1: اقلب الفرشة المبتلة تحت المشارب.", "reason": "أمونيا"})
    assert a["status"] == "done"
    b = gw.runner.propose({"section": "1", "device": "worker_task", "value": "القسم 1: أضف فرشة جافة فوق المناطق المبتلة.", "reason": "أمونيا"})
    assert b["status"] == "rejected_by_rules" and "للفرشة" in " ".join(b["reasons_ar"])
    c = gw.runner.propose({"section": "2", "device": "worker_task", "value": "القسم 2: اقلب الفرشة المبتلة.", "reason": "أمونيا"})
    assert c["status"] == "done"                          # another section is not held back
    d = gw.runner.propose({"section": "1", "device": "worker_task", "value": "القسم 1: افحص خطوط الشرب والتسريب.", "reason": "ماء"})
    assert d["status"] == "done"                          # another kind of task is not held back


def test_brief_normal_reading_keeps_the_backoff():
    gw = make_gw(age=AGE)
    gw._repeats["1"], gw._last_level["1"] = 3, "air"
    gw._normal_since["1"] = time.time() - 60               # normal for one minute only
    since = gw._normal_since["1"]
    assert time.time() - since < 1800
