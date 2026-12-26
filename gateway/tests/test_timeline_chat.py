"""GET /timeline (the day bar) and GET /goals/chat (the agent chat), and the worker's urgent task wording."""
import datetime as dt
import time

from fastapi.testclient import TestClient

from flockguard import reference as ref
from flockguard.actions import urgent_task_ar
from flockguard.agent import ScriptedLLM
from flockguard.app import Gateway, create_api
from flockguard.bus import SimBus
from flockguard.config import Config
from flockguard.db import DB
from flockguard.notify import ConsoleNotifier
from flockguard.safety import Context
from flockguard.weather import FixedWeather


def gw_(llm=None):
    cfg = Config()
    cfg.sections, cfg.backup_dir = ["1", "2"], ""
    cfg.flock_start_date = (dt.date.today() - dt.timedelta(days=10)).isoformat()
    return Gateway(cfg, bus=SimBus(cfg.sections), notifier=ConsoleNotifier(),
                   weather=FixedWeather(temp=20), db=DB(":memory:"), llm=llm)


def test_timeline_stretches_gaps_and_marks():
    gw = gw_()
    t = ref.target_temp(10)
    now = time.time()
    for i in range(30):                                   # 30 min normal, then 30 min hot
        gw.db.add_reading("1", {"temp": t, "ok": True}, ts=now - 3600 + i * 60)
        gw.db.add_reading("1", {"temp": t + 4, "ok": True}, ts=now - 1800 + i * 60)
    gw.db.add_reading("2", {"temp": t, "ok": True}, ts=now - 3000)
    gw.db.add_reading("2", {"temp": t, "ok": True}, ts=now - 600)      # 40 min silent in between
    gw.runner.propose({"section": "1", "device": "alarm", "value": 1, "reason": "test"})
    d = TestClient(create_api(gw)).get("/timeline?hours=2").json()
    s1 = d["sections"]["1"]
    assert [x["level"] for x in s1["segments"]] == ["normal", "hot"]
    assert s1["segments"][1]["level_ar"] == "حار"
    assert any(m["kind"] == "device" and m["device"] == "alarm" for m in s1["marks"])
    assert [x["level"] for x in d["sections"]["2"]["segments"]] == ["normal", "none", "normal"]


def test_goal_chat_keeps_the_question_when_no_model():
    gw = gw_()                                            # no model configured
    c = TestClient(create_api(gw))
    c.post("/goals", json={"goal": "كيف حال العنبر؟"})
    g = c.get("/goals/chat").json()["goals"]
    assert g[-1]["goal"] == "كيف حال العنبر؟" and g[-1]["status"] == "unavailable"
    assert "غير مفعّل" in g[-1]["reason_ar"]


def test_goal_chat_steps_and_answer():
    llm = ScriptedLLM([{"tool_calls": [("get_readings", {})]},
                       {"content": "العنبر بخير."}])
    gw = gw_(llm)
    c = TestClient(create_api(gw))
    c.post("/goals", json={"goal": "قيّم العنبر"})
    g = c.get("/goals/chat").json()["goals"][-1]
    assert g["status"] == "done" and g["answer"] == "العنبر بخير."
    assert [s["tool"] for s in g["steps"]] == ["get_readings"]


def test_monitor_goals_are_not_in_the_chat():
    gw = gw_()
    gw.db.log("goal_received", None, goal="deviation in section 1", source="monitor")
    assert TestClient(create_api(gw)).get("/goals/chat").json()["goals"] == []


def test_urgent_task_is_an_instruction_not_an_alarm():
    hot = urgent_task_ar("1", Context(reading={"temp": 35.7, "ok": True}, age_days=7, outside={}, devices={},
                                      target_temp=26.7, has_fans=False), 35.7, 26.7)
    assert hot.startswith("افتح الشبابيك في القسم 1 كلها") and "35.7" in hot and "«تم»" in hot
    assert "الوكيل" not in hot and "حالة حرجة" not in hot
    cold = urgent_task_ar("2", Context(reading={"temp": 19, "ok": True}, age_days=7, outside={}, devices={},
                                       target_temp=26.7, has_fans=True), 19, 26.7)
    assert "الدفاية" in cold
    fault = urgent_task_ar("1", Context(reading={"ok": False}, age_days=7, outside={}, devices={}, target_temp=26.7),
                           None, 26.7)
    assert "الحساس" in fault


def test_timeline_uses_whole_day_age_like_the_monitor():
    # day 7: above 70 % RH is wet litter ([H] Table 6.1). A reading from a minute ago is day 7 too
    # (it was 6.99 days, so the humidity problem vanished from the bar while the monitor flagged it)
    gw = gw_()
    gw.cfg.flock_start_date = (dt.date.today() - dt.timedelta(days=7)).isoformat()
    now = time.time()
    ts = now - 60
    if dt.date.fromtimestamp(ts) != dt.date.today():      # a minute after midnight: yesterday was day 6
        ts = now
    gw.db.add_reading("1", {"temp": ref.target_temp(7), "rh": 76, "ok": True}, ts=ts)
    d = TestClient(create_api(gw)).get("/timeline?hours=1").json()
    assert ref.classify_state({"temp": ref.target_temp(7), "rh": 76}, gw.age_days())[0] == "air"
    assert [x["level"] for x in d["sections"]["1"]["segments"]] == ["air"]


def test_goal_chat_shows_only_what_people_asked():
    """The worker's report goals (English machine text in the sim), the camera's and the monitor's stay out of
    the owner's chat (found recording the demo, 23 Dec)."""
    gw = gw_()
    for goal, src in [("Worker report, section 1: S1 worker: refilled the water tank.", "worker"),
                      ("Camera, section 2: chicks huddled.", "camera"),
                      ("Monitoring alert for section 1", "monitor"),
                      ("سجّل 3 نفوق بالقسم 2", "owner"),
                      ("شو الوضع؟", "telegram")]:
        gw.db.log("goal_received", None, goal=goal, source=src)
    asked = [g["goal"] for g in TestClient(create_api(gw)).get("/goals/chat").json()["goals"]]
    assert asked == ["سجّل 3 نفوق بالقسم 2", "شو الوضع؟"]


def test_worker_report_sent_to_goals_stays_out_of_the_chat():
    """The sim worker relays its report through POST /goals; before 24 Dec every POST /goals was logged as
    the owner's, so the English report still showed in the owner's chat (found re-recording the demo)."""
    gw = gw_()
    c = TestClient(create_api(gw))
    c.post("/goals", json={"goal": "Worker report, section 3: replaced the fuse.", "source": "worker"})
    c.post("/goals", json={"goal": "قيّم حالة العنبر"})
    c.post("/goals", json={"goal": "شو الوضع؟", "source": "monitor"})     # only "worker" is taken from the body
    import json
    got = {d["goal"]: d["source"] for d in (json.loads(r[0]) for r in gw.db.conn.execute(
        "SELECT detail FROM events WHERE kind = 'goal_received'"))}
    assert got == {"Worker report, section 3: replaced the fuse.": "worker", "قيّم حالة العنبر": "owner", "شو الوضع؟": "owner"}
    asked = [g["goal"] for g in c.get("/goals/chat").json()["goals"]]
    assert asked == ["قيّم حالة العنبر", "شو الوضع؟"]
