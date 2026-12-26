"""Telegram commands: /status and /report, answered from the gateway's own data (no AI call).

Before these existed, «/status» typed in the owner's chat went to the agent as a goal: it cost model credit
and the answer depended on the model (Issue #28).

    /status   the house now: each section's temperature against the target and a word for its state,
              what needs attention, waiting approvals, the worker's open tasks, the outside weather
    /report   the daily report, built now (the same text the bot sends every morning; not stored)
    /help     the list of commands

The owner's chat gets all three; the worker's chat gets /status and /help (the report is the owner's).
"""
from __future__ import annotations

import json
import time

from . import reference as ref
from .actions import WORKER_DEVICES

STATE_AR = {"normal": "طبيعي", "warm": "دافئ", "hot": "حار", "critical": "حرج", "cold": "بارد",
            "air": "الهواء يحتاج تهوية", "fault": "لا قراءة صالحة"}
STATE_MARK = {"normal": "🟢", "warm": "🟡", "hot": "🟠", "critical": "🔴", "cold": "🔵", "air": "🟡", "fault": "⚪"}
COMMANDS = [("status", "حال العنبر الآن"), ("report", "التقرير اليومي الآن"), ("help", "قائمة الأوامر")]

HELP_OWNER = ("**الأوامر**\n"
              "- /status حال العنبر الآن\n"
              "- /report التقرير اليومي الآن\n\n"
              "وأي رسالة أخرى تصل إلى المساعد كهدف، مثل «قيّم حالة العنبر». "
              "ولسجل الفوج: «نفوق 3 قسم 2»، «زيارة»، «وقود 20 لتر مازوت»، «سجل».")
HELP_WORKER = ("**الأوامر**\n"
               "- /status حال العنبر الآن\n\n"
               "ولتسجيل النفوق: «نفوق 3 قسم 2».")


def _devices_ar(state: dict) -> str:
    parts = []
    if state.get("heater") is not None:
        parts.append(f"الدفاية {int(round(float(state['heater'])))}")
    if state.get("curtain") is not None:
        parts.append(f"النوافذ {int(round(float(state['curtain'])))}%")
    return "، ".join(parts)


def _open_worker_items(gw) -> int:
    n = 0
    for a in gw.db.actions():
        worker = a["device"] in WORKER_DEVICES and a["status"] == "done"
        if a["status"] == "assigned" or (worker and not a.get("confirmed_at")):
            n += 1
    return n


def status_text(gw) -> str:
    age, target = gw.age_days(), gw.target_temp()
    lines = [f"📍 **حال العنبر الآن**", f"عمر الفوج {age:.0f} أيام · الحرارة المستهدفة {target:g} °م", ""]
    attention = []
    for s in gw.cfg.sections:
        r = gw.latest(s)
        if not r:
            lines.append(f"- ⚪ القسم {s}: لا قراءات بعد")
            continue
        level, problems = ref.classify_state(r, age, gw.target_override(), lang="ar")
        if r.get("stale_min"):
            lines.append(f"- ⚪ القسم {s}: لا قراءة منذ {r['stale_min']:.0f} دقيقة (الجهاز صامت)")
            attention.append(f"القسم {s}: الجهاز لا يرسل")
            continue
        temp = r.get("temp")
        devs = _devices_ar(gw.bus.device_state(s) or {})
        t_txt = f"{temp:.1f} °م" if temp is not None else "—"
        lines.append(f"- {STATE_MARK.get(level, '⚪')} القسم {s}: {t_txt} · {STATE_AR.get(level, level)}"
                     + (f" ({devs})" if devs else ""))
        if level != "normal" and problems:
            attention.append(f"القسم {s}: {problems[0]}")
    if attention:
        lines += ["", "**يحتاج انتباهاً**"] + [f"- {a}" for a in attention]
    pending = len(gw.db.approvals("pending"))
    tasks = _open_worker_items(gw)
    extra = []
    if pending:
        extra.append(f"- {pending} طلب موافقة بانتظار قرارك")
    if tasks:
        extra.append(f"- {tasks} مهمة مفتوحة عند العامل")
    try:
        out = gw.weather.now() or {}
        if out.get("temp") is not None:
            extra.append(f"- الطقس في الخارج: {float(out['temp']):.1f} °م")
    except Exception:                       # weather is a nice-to-have here: never fail the status for it
        pass
    if extra:
        lines += [""] + extra
    lines += ["", f"🕒 {time.strftime('%H:%M')}"]
    return "\n".join(lines)


def report_text(gw) -> str:
    from . import report
    return report.daily_report(gw, store=False)["text"]


def handle(gw, text: str, role: str) -> str | None:
    """A reply for a /command, or None when the text is not a command (then it is a goal or a log entry)."""
    t = (text or "").strip()
    if not t.startswith("/"):
        return None
    cmd = t[1:].split()[0].split("@")[0].lower() if len(t) > 1 else ""
    if cmd == "start":
        return None                          # the notifier answers /start with the chat id
    if cmd == "status":
        return status_text(gw)
    if cmd == "report":
        return report_text(gw) if role == "owner" else "التقرير اليومي لصاحب المزرعة فقط. جرّب /status لحال العنبر."
    return HELP_OWNER if role == "owner" else HELP_WORKER
