"""Reporting Module (proposal Table 6): the daily report and the impact
measures in proposal Table 11 that the gateway can measure itself.

Everything here is computed from the database; nothing is estimated.  Measures
that need a person or extra hardware (mortality per flock, night visits,
energy) are listed as "not measured" instead of being guessed.
"""
from __future__ import annotations

import json
import time

from . import flock_log
from . import reference as ref

MAX_GAP_S = 5 * 60   # a reading counts for at most 5 minutes (a gap is not "in band")


def hours_outside_band(rows: list[dict], target: float, band: float = ref.TEMP_BAND) -> float:
    """Hours in which the temperature was more than `band` °C from the target."""
    secs = 0.0
    for a, b in zip(rows, rows[1:]):
        t = a.get("temp")
        if t is not None and a.get("ok", 1) and abs(t - target) > band:
            secs += min(b["ts"] - a["ts"], MAX_GAP_S)
    return round(secs / 3600, 2)


def response_minutes(db, section: str, since: float) -> list[float]:
    """Minutes from each detected deviation to the first action that ran for
    that section after it (proposal Table 11: time from alert to action)."""
    devs = [e for e in db.events((time.time() - since) / 3600, kind="deviation") if e["section"] == section]
    acts = [e for e in db.events((time.time() - since) / 3600, kind="action_executed") if e["section"] == section]
    out = []
    for d in devs:
        after = [a["ts"] for a in acts if a["ts"] >= d["ts"]]
        if after:
            out.append(round((min(after) - d["ts"]) / 60, 1))
    return out


def ack_stats(db, since: float) -> dict:
    """How the ESP32 answered commands (proposal: an action is not done without
    the device's confirmation; contract: ack within 5 s)."""
    rows = db.ack_times(since)
    ms = sorted(r["ack_ms"] for r in rows if r["ack_ms"] is not None)
    by = {}
    for r in rows:
        by[r["ack_status"]] = by.get(r["ack_status"], 0) + 1
    return {"commands": len(rows), "by_status": by,
            "median_ms": ms[len(ms) // 2] if ms else None, "max_ms": ms[-1] if ms else None}


def llm_usage(gw, hours: float = 24) -> dict:
    """Tokens used by the agent (proposal: LLM calls $3-10 a month).  The cost
    is shown only when prices are configured; nothing is assumed."""
    ev = gw.db.events(hours, kind="llm_usage")
    d = [json.loads(e["detail"]) for e in ev]
    out = {"calls": len(d), "prompt_tokens": sum(x.get("prompt_tokens", 0) for x in d),
           "completion_tokens": sum(x.get("completion_tokens", 0) for x in d)}
    try:
        p_in, p_out = float(gw.cfg.llm_price_in), float(gw.cfg.llm_price_out)
        out["cost_usd"] = round(out["prompt_tokens"] / 1e6 * p_in + out["completion_tokens"] / 1e6 * p_out, 4)
    except (TypeError, ValueError):
        out["cost_usd"] = None
    return out


def daily_report(gw, hours: float = 24, store: bool = True) -> dict:
    """Build the report, store it as a 'report' event (unless store=False, for the dashboard) and return it."""
    now = time.time()
    since = now - hours * 3600
    age = gw.age_days()
    target = gw.target_temp()
    data: dict = {"age_days": age, "target_temp_c": target, "hours": hours, "sections": {}}
    lines = [f"📋 **التقرير اليومي**", f"عمر الفوج {age:.0f} يوم · الحرارة المستهدفة {target:g} °م"]
    for s in gw.cfg.sections:
        rows = gw.db.history(s, hours)
        sec: dict = {"readings": len(rows)}
        lines.append(f"\n**القسم {s}**")
        if rows:
            for k in ("temp", "rh", "co2", "nh3"):
                vals = [r[k] for r in rows if r[k] is not None]
                if vals:
                    sec[k] = {"min": round(min(vals), 1), "max": round(max(vals), 1),
                              "avg": round(sum(vals) / len(vals), 1)}
            sec["hours_outside_band"] = hours_outside_band(rows, target)
            sec["sensor_fault_readings"] = sum(1 for r in rows if not r["ok"])
            if "temp" in sec:
                lines.append(f"• الحرارة {sec['temp']['min']}–{sec['temp']['max']} °م "
                             f"(خارج النطاق {sec['hours_outside_band']} ساعة)")
            if "nh3" in sec:
                lines.append(f"• الأمونيا حتى {sec['nh3']['max']} ppm (الحد {ref.NH3_MAX_PPM:g})")
            if "co2" in sec:
                lines.append(f"• CO₂ حتى {sec['co2']['max']:.0f} ppm (الحد {ref.CO2_MAX_PPM:.0f})")
            if sec["sensor_fault_readings"]:
                lines.append(f"• قراءات حساس معطّلة: {sec['sensor_fault_readings']}")
        else:
            lines.append("• لا قراءات")
        w = gw.tools.water_today(s)
        sec["water"] = w
        if w["yesterday_same_hours_l"] is not None or w["today_l"]:
            y = w["yesterday_same_hours_l"]
            e = w.get("expected_l") or {}
            lines.append(f"• الماء اليوم {w['today_l']} لتر"
                         + (f"، والمتوقع {round(e['low'], 1)}–{round(e['high'], 1)} لتر" if e.get("low") is not None else "")
                         + (f"، وأمس في الساعات نفسها {y} لتر" if y is not None else "، ولا قراءات لأمس في الساعات نفسها"))
        if w["alert"]:
            lines.append("• ⚠️ انخفاض في الماء: " + "؛ ".join(w["alert_reasons_ar"]))
        if w["tank_low"]:
            lines.append(f"• ⚠️ الخزان منخفض ({w['tank_fraction']:.0%})")
        rt = response_minutes(gw.db, s, since)
        sec["response_minutes"] = rt
        if rt:
            lines.append(f"• زمن الاستجابة للانحراف: متوسط {sum(rt) / len(rt):.1f} دقيقة ({len(rt)} مرة)")
        data["sections"][s] = sec

    acts = [a for a in gw.db.actions(500) if a["ts"] >= since]
    by_cat = {c: sum(1 for a in acts if a["category"] == c) for c in ("A", "B", "C", "REJECT")}
    aps = [a for a in gw.db.approvals() if a["ts"] >= since]
    by_status = {st: sum(1 for a in aps if a["status"] == st) for st in ("approved", "rejected", "expired", "pending")}
    data["actions"], data["approvals"] = by_cat, by_status
    data["llm"] = llm_usage(gw, hours)
    data["acks"] = ack_stats(gw.db, since)
    fl = flock_log.summary(gw)
    data["flock_log"] = {k: v for k, v in fl.items() if k != "entries"}
    data["not_measured"] = flock_log.not_measured(fl)
    lines.append(f"\n**الإجراءات:** تلقائي (A) {by_cat['A']}، بشروط (B) {by_cat['B']}، بموافقة المالك (C) {by_cat['C']}، "
                 f"رفضته القواعد {by_cat['REJECT']}")
    lines.append(f"الموافقات: قُبل {by_status['approved']}، رُفض {by_status['rejected']}، "
                 f"انتهت مهلته {by_status['expired']}، معلّق {by_status['pending']}")
    k = data["acks"]
    if k["commands"]:
        lines.append(f"أوامر الأجهزة: {k['commands']}، نُفّذ {k['by_status'].get('done', 0)}، "
                     f"رفضه ESP32 {k['by_status'].get('refused', 0)}، بلا تأكيد {k['by_status'].get('no_ack', 0)}"
                     + (f"؛ زمن التأكيد الوسيط {k['median_ms']} ms (الأقصى {k['max_ms']} ms)"
                        if k["median_ms"] is not None else ""))
    u = data["llm"]
    lines.append(f"الذكاء الاصطناعي: {u['calls']} استدعاء، {u['prompt_tokens'] + u['completion_tokens']:,} رمز"
                 + (f"، الكلفة ${u['cost_usd']}" if u["cost_usd"] is not None else ""))
    fl_lines = flock_log.report_lines(fl)
    if fl_lines:
        lines.append("")
        lines += fl_lines
    text = "\n".join(lines)
    rid = (gw.db.log("report", None, title="التقرير اليومي", body=text, data=json.loads(json.dumps(data, default=str)))
           if store else None)
    return {"report_id": rid, "text": text, "data": data}
