"""What the dashboard shows as a day in pictures and as a chat with the agent.

timeline(): per section, the last N hours as coloured stretches (the same levels as the
monitor's classify_state) with a marker for each thing that was done (a device that moved,
a task the worker confirmed). goal_chat(): the goals people typed, each with the agent's
steps and its answer, or the plain reason it could not answer.
Both only read the database; nothing is estimated.
"""
from __future__ import annotations

import json
import datetime as dt
import time

from . import arabic as ar
from . import reference as ref

GAP_S = 5 * 60          # no reading for 5 min = a hole in the bar (the node was silent)
SHOWN = {"fan", "heater", "mist", "curtain", "alarm", "worker_task", "isolate_section", "feed_schedule",
         "set_target_temp", "notify_vet"}

LEVEL_AR = {"normal": "طبيعي", "warm": "أدفأ قليلاً", "air": "الهواء يحتاج تهوية", "hot": "حار", "cold": "بارد",
            "critical": "خطر", "fault": "عطل في القياس", "none": "لا قراءات"}

REASON_AR = {"no_model": "المساعد غير مفعّل على هذه المدجنة (لا يوجد مفتاح للنموذج اللغوي)",
             "skipped": "بلغ المساعد الحد الأقصى لعدد التشغيلات الآن"}


def _detail(row: dict) -> dict:
    try:
        return json.loads(row.get("detail") or "{}") or {}
    except (TypeError, ValueError):
        return {}


def timeline(gw, hours: float = 24) -> dict:
    hours = max(1.0, min(float(hours), 72.0))
    now = time.time()
    since = now - hours * 3600
    age_now, override = gw.age_days(), gw.target_override()
    today = dt.date.today()
    out = {}
    acts = [a for a in gw.db.actions(limit=2000) if a["ts"] >= since]
    for sec in gw._sections():
        segs: list[dict] = []
        last_ts = None
        for r in gw.db.history(sec, hours):
            # whole days, like Gateway.age_days(): a reading from minutes ago is the same age as now
            # (age_now - minutes/1440 made it 6.99 on day 7, so the day-7 humidity limit vanished)
            age = max(0.0, age_now - (today - dt.date.fromtimestamp(r["ts"])).days)
            level = ref.classify_state(r, age, override)[0]
            if last_ts is not None and r["ts"] - last_ts > GAP_S:
                segs.append({"from": last_ts, "to": r["ts"], "level": "none"})
            if segs and segs[-1]["level"] == level:
                segs[-1]["to"] = r["ts"]
            else:
                start = last_ts if last_ts is not None and r["ts"] - last_ts <= GAP_S else r["ts"]
                segs.append({"from": start, "to": r["ts"], "level": level})
            last_ts = r["ts"]
        for sg in segs:
            sg["level_ar"] = LEVEL_AR.get(sg["level"], sg["level"])
        marks = []
        for a in sorted((a for a in acts if a.get("section") == sec and a["device"] in SHOWN), key=lambda a: a["ts"]):
            if a["status"] in ("done", "assigned"):
                value = a.get("value")
                try:
                    value = json.loads(value)
                except (TypeError, ValueError):
                    pass
                worker = a["device"] in ("worker_task", "isolate_section", "feed_schedule") or a["status"] == "assigned"
                marks.append({"t": a["ts"], "kind": "worker" if worker else "device", "device": a["device"],
                              "text_ar": "مهمة للعامل" if a["device"] == "worker_task" else ar.action(a["device"], value),
                              "category": a.get("category"), "action_id": a["id"]})
            if a.get("confirmed_at"):
                marks.append({"t": a["confirmed_at"], "kind": "confirmed", "device": a["device"],
                              "text_ar": "العامل أكّد: تم", "action_id": a["id"]})
        out[sec] = {"segments": segs, "marks": sorted(marks, key=lambda m: m["t"])}
    return {"hours": hours, "from": since, "to": now, "levels_ar": LEVEL_AR, "sections": out}


AUTO_SOURCES = ("monitor", "camera", "worker")      # goals the system sends itself (the worker's are the sim's reports)


def goal_chat(gw, limit: int = 10, hours: float = 72) -> dict:
    """The newest goals people sent (not the monitor's, the camera's or the worker reports'), oldest first,
    each with its steps and answer. The worker's report goals are English machine text: recording the demo
    (23 Dec) one showed up in the owner's chat as if he had asked it."""
    evs = gw.db.events(since_hours=hours)
    goals = []
    for e in evs:
        if e["kind"] != "goal_received":
            continue
        d = _detail(e)
        if d.get("source") in AUTO_SOURCES:     # the owner's chat shows what people asked, not the system's own goals
            continue
        goals.append({"t": e["ts"], "goal": d.get("goal", ""), "source": d.get("source") or "owner",
                      "steps": [], "answer": None, "status": "running", "reason_ar": None})
    goals = goals[-limit:]
    for g in goals:
        key = g["goal"][:200]
        for e in evs:
            if e["ts"] < g["t"]:
                continue
            d = _detail(e)
            if (d.get("goal") or "")[:200] != key:
                continue
            if e["kind"] == "agent_step" and g["status"] == "running":
                g["steps"].append({"t": e["ts"], "tool": d.get("tool"), "found_ar": d.get("found_ar"),
                                   "status": d.get("status"), "category": d.get("category"),
                                   "category_ar": d.get("category_ar"), "rule_ar": d.get("rule_ar")})
            elif e["kind"] in ("goal_finished", "goal_step_limit") and g["status"] == "running":
                if e["kind"] == "goal_finished":
                    g["answer"], g["status"], g["done_t"] = d.get("answer"), "done", e["ts"]
            elif e["kind"] == "agent_unavailable" and g["status"] == "running":
                err = d.get("error") or ""
                g["status"], g["done_t"] = "unavailable", e["ts"]
                g["reason_ar"] = REASON_AR.get(err, "تعذّر الوصول إلى خدمة المساعد الآن (الإنترنت أو الرصيد)")
        if g["status"] == "running" and time.time() - g["t"] > 15 * 60:
            g["status"] = "unknown"          # e.g. the gateway restarted during the run
    return {"goals": goals}
