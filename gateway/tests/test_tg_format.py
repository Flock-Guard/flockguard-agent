"""Telegram messages are sent as HTML: readable titles, bullets, no raw ** from the agent."""
from flockguard.tg_format import chunks, steps_list, to_html, to_plain

from test_gateway import FakeTelegram


def test_markdown_becomes_html_and_text_is_escaped():
    h = to_html("**ما وجدته:**\n- الحرارة < 30 & الرطوبة 40%\n### الخلاصة\n`fan=60`")
    assert h == "<b>ما وجدته:</b>\n• الحرارة &lt; 30 &amp; الرطوبة 40%\n<b>الخلاصة</b>\n<code>fan=60</code>"


def test_plain_has_no_marks():
    assert to_plain("**طلب موافقة #1**\n- سطر") == "طلب موافقة #1\n• سطر"


def test_worker_steps_go_one_per_line():
    assert steps_list("1) افحص المشارب 2) نظّف الفلتر 3) سجّل القراءة") == \
        "1) افحص المشارب\n2) نظّف الفلتر\n3) سجّل القراءة"
    assert steps_list("افحص الحرارة 30 درجة") == "افحص الحرارة 30 درجة"


def test_long_text_splits_on_lines():
    parts = chunks("\n".join(["سطر " * 50] * 40), limit=1000)
    assert len(parts) > 1 and all(len(p) <= 1000 for p in parts)


def test_telegram_gets_html_and_falls_back_to_plain_on_400():
    tg = FakeTelegram()
    tg.send("**تنبيه**\n- سطر")
    m, p = tg.calls[-1]
    assert p["parse_mode"] == "HTML" and p["text"] == "<b>تنبيه</b>\n• سطر"

    class Picky(FakeTelegram):
        def _post(self, method, **payload):
            if payload.get("parse_mode"):
                raise RuntimeError("400 Bad Request: can't parse entities")
            return super()._post(method, **payload)
    tg = Picky()
    tg.send("**تنبيه**")
    assert tg.calls[-1][1]["text"] == "تنبيه" and "parse_mode" not in tg.calls[-1][1]


def test_decided_approval_keeps_its_format_and_shows_the_result():
    tg = FakeTelegram()
    tg.request_approval(5, "🟠 **طلب موافقة #5**\nالستارة: فتح 40%")
    cq = {"id": "q", "from": {"id": 111}, "data": "approve:5", "message": {"message_id": 1, "chat": {"id": 111}, "text": "x"}}
    tg._on_callback(cq, lambda aid, ok, by: {"ok": True, "code": "approved", "message": "تمت الموافقة ونُفّذ"})
    edit = [p for m, p in tg.calls if m == "editMessageText"][-1]
    assert edit["text"].startswith("🟠 <b>طلب موافقة #5</b>") and edit["text"].endswith("✅ <b>تمت الموافقة ونُفّذ</b>")
