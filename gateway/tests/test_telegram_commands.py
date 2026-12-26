"""Telegram /status and /report (Issue #28): answered from the gateway's data, never by the agent."""
import datetime as dt
import json

import httpx

from flockguard import tg_commands
from flockguard.app import Gateway
from flockguard.bus import SimBus
from flockguard.config import Config
from flockguard.db import DB
from flockguard.notify import ConsoleNotifier, TelegramNotifier
from flockguard.weather import FixedWeather


def gw_():
    cfg = Config()
    cfg.sections, cfg.backup_dir, cfg.birds_per_section = ["1", "2"], "", 500
    cfg.flock_start_date = (dt.date.today() - dt.timedelta(days=7)).isoformat()
    gw = Gateway(cfg, bus=SimBus(cfg.sections), notifier=ConsoleNotifier(),
                 weather=FixedWeather(temp=12, wind_kmh=5, rain_mm=0), db=DB(":memory:"))
    t = gw.target_temp()
    gw.db.add_reading("1", {"temp": t, "rh": 60, "co2": 900, "nh3": 8, "tank_l": 10, "ok": True})
    gw.db.add_reading("2", {"temp": t - 4, "rh": 60, "co2": 900, "nh3": 8, "tank_l": 10, "ok": True})
    return gw


def test_status_lists_each_section_its_state_and_what_needs_attention():
    gw = gw_()
    s = tg_commands.status_text(gw)
    assert "القسم 1" in s and "طبيعي" in s
    assert "القسم 2" in s and "بارد" in s and "يحتاج انتباهاً" in s
    assert f"{gw.target_temp():g} °م" in s and "عمر الفوج 7" in s
    assert "الطقس في الخارج: 12.0 °م" in s


def test_status_names_waiting_approvals_and_open_worker_tasks():
    gw = gw_()
    gw.runner.propose({"section": "1", "device": "set_target_temp", "value": 30, "reason": "فوج جديد"})
    gw.runner.propose({"section": "1", "device": "worker_task", "value": "افحص المشارب"})
    s = tg_commands.status_text(gw)
    assert "1 طلب موافقة بانتظار قرارك" in s and "1 مهمة مفتوحة عند العامل" in s


def test_status_says_when_a_node_is_silent():
    gw = gw_()
    gw.db.add_reading("2", {"temp": 25, "rh": 60, "ok": True}, ts=1.0)       # very old
    gw.db.conn.execute("DELETE FROM readings WHERE section='2' AND ts > 1.0")
    assert "الجهاز صامت" in tg_commands.status_text(gw)


def test_report_for_the_owner_only_and_help_for_anything_else():
    gw = gw_()
    assert "التقرير" in tg_commands.handle(gw, "/report", "owner")
    assert "لصاحب المزرعة فقط" in tg_commands.handle(gw, "/report", "worker")
    assert "/status" in tg_commands.handle(gw, "/help", "owner")
    assert "/status" in tg_commands.handle(gw, "/whatever", "worker")
    assert "القسم 1" in tg_commands.handle(gw, "/status@FlockGuardbot", "owner")       # the form a group sends
    assert tg_commands.handle(gw, "نفوق 3", "owner") is None                          # not a command
    assert tg_commands.handle(gw, "/start", "owner") is None                          # the notifier answers it


def test_the_report_command_does_not_store_a_report():
    gw = gw_()
    before = len(gw.db.events(kind="report"))
    tg_commands.handle(gw, "/report", "owner")
    assert len(gw.db.events(kind="report")) == before


def _tg():
    tg = TelegramNotifier("123:ABC", "111", "222")
    tg.sent = []

    def handler(req):
        body = json.loads(req.content or b"{}")
        tg.sent.append((req.url.path.rsplit("/", 1)[-1], body))
        return httpx.Response(200, json={"ok": True, "result": {}})
    tg.http = httpx.Client(transport=httpx.MockTransport(handler))
    return tg


def _msg(text, chat="111", who="111"):
    return {"message": {"text": text, "chat": {"id": chat}, "from": {"id": who}}}


def test_a_command_from_telegram_is_answered_without_the_agent():
    gw, tg = gw_(), _tg()
    goals = []
    on_cmd = lambda text, role: tg_commands.handle(gw, text, role)
    tg.handle_update(_msg("/status"), lambda *a: {}, lambda t: goals.append(t) or {}, None, on_cmd)
    tg.handle_update(_msg("/report"), lambda *a: {}, lambda t: goals.append(t) or {}, None, on_cmd)
    tg.handle_update(_msg("/status", chat="222", who="999"), lambda *a: {}, lambda t: goals.append(t) or {}, None, on_cmd)
    assert goals == []                                                          # no AI call for a command
    texts = [b.get("text", "") for m, b in tg.sent if m == "sendMessage"]
    assert len(texts) == 3 and "القسم 1" in texts[0] and "التقرير" in texts[1]
    assert [b["chat_id"] for m, b in tg.sent if m == "sendMessage"][2] == "222"        # the worker's chat


def test_a_command_from_a_stranger_is_ignored():
    gw, tg = gw_(), _tg()
    tg.handle_update(_msg("/status", chat="555", who="555"), lambda *a: {}, lambda t: {}, None,
                     lambda text, role: tg_commands.handle(gw, text, role))
    assert tg.sent == []


def test_a_failing_command_answers_politely():
    tg = _tg()
    def boom(text, role):
        raise RuntimeError("db locked")
    tg.handle_update(_msg("/status"), lambda *a: {}, lambda t: {}, None, boom)
    assert "تعذّر تنفيذ الأمر" in tg.sent[0][1]["text"]
