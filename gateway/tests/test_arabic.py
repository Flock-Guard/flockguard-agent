"""Everything a person reads is Arabic: rule reasons (reasons_ar), approval
requests, answers to Approve/Reject, the emergency message, water alerts and
the daily report.  The agent and the logs keep English."""
import random
import re
import time

import pytest

from flockguard import arabic as ar
from flockguard import report, rulebook, safety
from flockguard.app import Gateway, create_api
from flockguard.bus import SimBus
from flockguard.config import Config
from flockguard.db import DB
from flockguard.notify import ConsoleNotifier, TelegramNotifier
from flockguard.safety import Context, classify
from flockguard.weather import FixedWeather

ARABIC = re.compile(r"[؀-ۿ]")
# Latin words allowed in Arabic text: units, names and chemical symbols
ALLOWED = {"ppm", "Aviagen", "ESP32", "CO", "NH", "Telegram", "LLM"}


def english_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[A-Za-z_]{2,}", text) if w not in ALLOWED}


# ---------------- rule reasons ----------------
def test_every_rulebook_reason_has_arabic():
    for c in rulebook.CASES:
        v = classify(c.action, c.context)
        for r in v.reasons_ar:
            assert ARABIC.search(r), f"{c.rule}: no Arabic in {r!r}"


def test_every_reason_for_random_actions_has_arabic():
    rng = random.Random(11)
    devices = sorted(safety.DEVICES) + ["x"]
    values = [0, 1, 50, 100, 120, 300, 301, -5, "abc", None, "auto", 25.5, 40]
    readings = [None, rulebook.R(), rulebook.R(ok=False), rulebook.R(temp=35), rulebook.R(temp=17, nh3=28),
                rulebook.R(rh=75), {"ok": True}]
    for _ in range(3000):
        dev = rng.choice(devices)
        ctx = Context(reading=rng.choice(readings), devices=rng.choice([{}, {"fan": 50, "curtain": 30, "heater": 1}]),
                      outside=rng.choice([None, rulebook.COLD_OUT, rulebook.HOT_OUT, rulebook.OK_OUT]),
                      age_days=rng.choice([2, 21]), target_temp=22, now=rulebook.NOW,
                      recent=rng.choice([[], [rulebook.done(dev, 30, 20), rulebook.done(dev, 70, 2)]]))
        v = classify({"device": dev, "value": rng.choice(values)}, ctx)
        assert v.reasons_ar and all(ARABIC.search(r) for r in v.reasons_ar), (dev, v.reasons)
        assert all(not ARABIC.search(str(r)) for r in v.reasons), "the agent's reasons stay English"


def test_reasons_are_still_plain_strings_for_the_agent_and_logs():
    v = classify({"device": "fan", "value": 40}, rulebook.ctx(rulebook.R(temp=26),
                                                              devices={"fan": 80, "heater": 0, "curtain": 20}))
    assert isinstance(v.reasons[0], str) and v.reasons[0].startswith("inside 26")
    import json
    assert json.loads(json.dumps(v.reasons)) == [str(v.reasons[0])]


@pytest.mark.parametrize("n,noun,text", [(1, "minute", "دقيقة واحدة"), (2, "minute", "دقيقتين"),
                                         (3, "minute", "3 دقائق"), (11, "minute", "11 دقيقة"),
                                         (12, "command", "12 أمراً"), (6, "task", "6 مهام"),
                                         (0, "day", "أقل من يوم"), (30, "minute", "30 دقيقة")])
def test_arabic_counting(n, noun, text):
    assert ar.count(n, noun) == text


# ---------------- messages through the gateway ----------------
def gw_with(temp=22.0, outside=22.0):
    cfg = Config()
    cfg.sections, cfg.flock_start_date, cfg.backup_dir = ["1", "2"], "", ""
    gw = Gateway(cfg, bus=SimBus(cfg.sections, outside_temp=outside), notifier=ConsoleNotifier(),
                 weather=FixedWeather(temp=outside, wind_kmh=10, rain_mm=0), db=DB(":memory:"))
    gw.age_days = lambda: 21.0
    gw.db.set_setting("target_temp_c", 22.0)
    gw.db.add_reading("1", {"temp": temp, "rh": 60, "co2": 1500, "nh3": 8, "ok": True})
    return gw


def propose(gw, device, value, reason="الهواء ثقيل في القسم"):
    return gw.runner.propose({"section": "1", "device": device, "value": value, "reason": reason,
                              "expected_effect": "تحسّن الهواء خلال ساعة"})


def people_texts(gw):
    return [m["text"] for m in gw.notifier.sent]


def test_approval_request_is_arabic():
    gw = gw_with(outside=5.0)
    propose(gw, "curtain", 40)
    text = people_texts(gw)[-1]
    assert "الستارة: فتح 40%" in text and "لماذا يحتاج موافقتك" in text and "(برد)" in text
    assert english_words(text) == set(), text


@pytest.mark.parametrize("device,value,shown", [
    ("set_target_temp", 30, "الحرارة المستهدفة: 30 °م"), ("set_target_temp", "auto", "حسب دليل Aviagen"),
    ("notify_vet", "انخفاض الماء", "إبلاغ الطبيب البيطري: انخفاض الماء"), ("isolate_section", 1, "عزل القسم: عزل"),
    ("feed_schedule", "5 صباحاً", "مواعيد العلف: 5 صباحاً")])
def test_every_c_action_reads_in_arabic(device, value, shown):
    gw = gw_with()
    propose(gw, device, value)
    text = people_texts(gw)[-1]
    assert shown in text and english_words(text) == set(), text


def test_answers_to_the_buttons_are_arabic():
    gw = gw_with()
    a = propose(gw, "notify_vet", "انخفاض الماء")["approval_id"]
    b = propose(gw, "feed_schedule", "5 صباحاً")["approval_id"]
    outs = [gw.runner.decide(a, True, "owner"), gw.runner.decide(b, False, "owner"),
            gw.runner.decide(a, True, "owner"), gw.runner.decide(999, True, "owner")]
    assert [o["code"] for o in outs] == ["approved", "rejected", "already", "unknown"]
    for o in outs:
        assert ARABIC.search(o["message"]) and english_words(o["message"]) == set(), o["message"]
    assert "نُفّذ" in outs[0]["message"] and "تمت الموافقة" in outs[2]["message"]


def test_expired_and_blocked_answers_are_arabic():
    gw = gw_with(outside=5.0)
    a = propose(gw, "curtain", 40)["approval_id"]
    gw.db._exec("UPDATE approvals SET expires_at=? WHERE id=?", (time.time() - 1, a))
    out = gw.runner.decide(a, True, "owner")
    assert out["code"] == "expired" and english_words(out["message"]) == set()
    b = propose(gw, "curtain", 40)["approval_id"]
    gw.db.add_reading("1", {"temp": 22, "ok": False})
    out = gw.runner.decide(b, True, "owner")
    assert out["code"] == "blocked"
    msg = people_texts(gw)[-1]
    assert "الظروف تغيّرت" in msg and "عطل في الحساس" in msg and english_words(msg) == set(), msg


def test_http_409_detail_is_arabic():
    from fastapi.testclient import TestClient
    gw = gw_with()
    a = propose(gw, "notify_vet", "x")["approval_id"]
    c = TestClient(create_api(gw))
    assert c.post(f"/approvals/{a}", json={"approve": True}).status_code == 200
    r = c.post(f"/approvals/{a}", json={"approve": True})
    assert r.status_code == 409 and ARABIC.search(r.json()["detail"])


def test_emergency_message_is_arabic():
    gw = gw_with(temp=30)                               # +8 °C: critical
    a = propose(gw, "isolate_section", 1)["approval_id"]
    gw.db._exec("UPDATE approvals SET expires_at=? WHERE id=?", (time.time() - 1, a))
    gw.runner.expire_due()
    msg = next(t for t in people_texts(gw) if "انتهت مهلة" in t)
    assert "الصفارة تشغيل" in msg and "المراوح" in msg and "نُفّذ" in msg
    assert english_words(msg) == set(), msg
    assert any(m["to"] == "worker" and "«تم»" in m["text"] for m in gw.notifier.sent)   # an instruction, not the alarm


def test_water_alert_and_report_are_arabic():
    gw = gw_with()
    now = time.time()
    for i in range(48):                                  # yesterday: normal drinking
        gw.db.add_reading("1", {"temp": 22, "tank_l": 20 - i * 0.25, "ok": True}, ts=now - 86400 - (47 - i) * 600)
    for i in range(48):                                  # today: much less
        gw.db.add_reading("1", {"temp": 22, "tank_l": 20 - i * 0.05, "ok": True}, ts=now - (47 - i) * 600)
    w = gw.tools.water_today("1", now=now)
    assert w["alert"] and w["alert_reasons"] and all(ARABIC.search(r) for r in w["alert_reasons_ar"])
    gw.check_water()
    alert = next(t for t in people_texts(gw) if "تنبيه الماء" in t)
    assert english_words(alert) == set(), alert
    text = report.daily_report(gw)["text"]
    water_lines = [l for l in text.splitlines() if "الماء" in l]
    assert water_lines and all(english_words(l) == set() for l in water_lines), water_lines


def test_telegram_shows_the_arabic_answer():
    gw = gw_with()
    tg = TelegramNotifier("TOKEN", "111", "222")
    calls = []
    tg._post = lambda method, **p: calls.append((method, p)) or {"ok": True, "result": {"message_id": 1}}
    gw.runner.notifier = tg
    a = propose(gw, "notify_vet", "انخفاض الماء")["approval_id"]
    cq = {"id": "q", "from": {"id": 111}, "data": f"approve:{a}",
          "message": {"message_id": 5, "chat": {"id": 111}, "text": "طلب موافقة"}}
    tg.handle_update({"callback_query": cq}, gw.runner.decide, None)
    edited = next(p["text"] for m, p in calls if m == "editMessageText")
    answer = next(p["text"] for m, p in calls if m == "answerCallbackQuery")
    assert "تمت الموافقة" in edited and english_words(edited) == set()
    assert ARABIC.search(answer)


def test_agent_is_told_to_write_for_people_in_arabic():
    from flockguard.agent import SYSTEM_PROMPT
    gw = gw_with()
    spec = str([t for t in gw.tools.schemas if "propose_action" in str(t)])
    assert "Arabic" in SYSTEM_PROMPT and "simple Arabic" in spec


def test_deviation_event_and_report_title_are_arabic_for_the_dashboard():
    gw = gw_with(outside=20.0)
    gw.cfg.followup_after_min = 0
    gw.bus.set_scenario("1", "ammonia")                 # bad air: a deviation
    gw.bus.state["1"]["devices"].update(fan=0, curtain=0)
    for _ in range(300):
        gw.monitor_once()
        if gw.db.events(1, kind="deviation"):
            break
    ev = gw.db.events(1, kind="deviation")
    assert ev, "the monitor should log a deviation"
    import json as _json
    d = ev[-1]["detail"] if isinstance(ev[-1]["detail"], dict) else _json.loads(ev[-1]["detail"])
    assert d["problems_ar"] and all(english_words(p) == set() for p in d["problems_ar"]), d
    rid = report.daily_report(gw)["report_id"]
    rep = next(e for e in gw.db.events(1, kind="report") if e["id"] == rid)
    rd = rep["detail"] if isinstance(rep["detail"], dict) else _json.loads(rep["detail"])
    assert rd["title"] == "التقرير اليومي"
