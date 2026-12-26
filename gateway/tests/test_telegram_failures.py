"""Telegram down or refusing (23 Dec): two monitor checks stopped halfway on it, before the agent was asked,
and httpx wrote the bot token into gateway.log with the address of the failed call."""
import logging
import time

import httpx
import pytest

from flockguard import notify
from flockguard.notify import TelegramNotifier
from flockguard.step_text import found_ar

from test_gateway import make_gw

TOKEN = "123456:SECRET-token"


@pytest.fixture(autouse=True)
def _quick(monkeypatch):
    monkeypatch.setattr(notify, "RETRY_S", 0.0)
    monkeypatch.setattr(notify, "POLL_WAIT_S", 0.05)


def _tg(answer):
    """answer(request) -> httpx.Response, or raises"""
    tg = TelegramNotifier(TOKEN, "111", "222")
    tg.calls = []

    def handler(req):
        tg.calls.append(req)
        return answer(req)
    tg.http = httpx.Client(transport=httpx.MockTransport(handler))
    return tg


def _reset(req):
    raise httpx.ConnectError(f"reset {req.url}", request=req)


def _late(req):
    raise httpx.ReadTimeout("", request=req)


@pytest.mark.parametrize("answer,tries", [
    (lambda r: httpx.Response(502, text="Bad Gateway"), 2), (_reset, 2),
    (_late, 1),                                                    # it may have arrived: not sent twice
    (lambda r: httpx.Response(401, json={"ok": False, "description": "Unauthorized"}), 1),
])
def test_a_failed_message_returns_false_and_never_logs_the_token(answer, tries, caplog):
    caplog.set_level(logging.DEBUG, logger="flockguard")
    tg = _tg(answer)
    assert tg.send("مرحبا") is False and len(tg.calls) == tries
    assert tg.request_approval(7, "طلب") is False
    assert "not sent" in caplog.text and "SECRET" not in caplog.text


def test_one_hiccup_is_retried_and_the_message_arrives():
    answers = iter([httpx.Response(502), httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})])
    assert _tg(lambda r: next(answers)).send("مرحبا") is True


def test_refused_formatting_still_goes_out_as_plain_text():
    ok = httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
    tg = _tg(lambda r: httpx.Response(400, json={"ok": False}) if b"parse_mode" in r.content else ok)
    assert tg.send("**مرحبا**") is True


def test_the_error_of_a_direct_call_has_no_token_even_in_its_traceback(caplog):
    tg = _tg(_reset)
    try:
        tg._post("answerCallbackQuery")
    except Exception:
        logging.getLogger("flockguard").exception("failed")
    assert "Traceback" in caplog.text and "SECRET" not in caplog.text


def test_the_monitor_finishes_its_check_and_asks_the_agent_when_telegram_is_down():
    gw = make_gw(age=21)
    gw.notifier = gw.runner.notifier = gw.tools.notifier = _tg(_reset)
    gw.latest = lambda s: {"temp": 36.0, "rh": 60, "co2": 1500, "nh3": 8, "ok": True}     # critical
    asked = []
    gw.run_goal = lambda goal, source="owner": asked.append(goal) or {"answer": "", "trace": []}
    gw.monitor_once()
    assert gw.notifier.calls and asked


def test_the_agent_is_told_when_its_alert_did_not_go_out():
    gw = make_gw(age=21)
    gw.notifier = gw.runner.notifier = gw.tools.notifier = _tg(_reset)
    out = gw.tools.t_send_alert("خطر")
    assert out["status"] == "not_sent" and "لم يصل" in found_ar("send_alert", {"message": "خطر"}, out)
    res = gw.runner.propose({"section": "1", "device": "worker_task", "value": "افحص الماء", "reason": "اختبار"})
    assert res["status"] == "done" and "Telegram" in res["note"]


def test_polling_waits_after_a_refusal_instead_of_asking_nonstop():
    tg = _tg(lambda r: httpx.Response(401, json={"ok": False, "error_code": 401, "description": "Unauthorized"}))
    tg.start(lambda *a: {})
    time.sleep(0.3)
    assert 1 <= len(tg.calls) <= 10
