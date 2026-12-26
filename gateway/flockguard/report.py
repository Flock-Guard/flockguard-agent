"""Reporting Module (proposal Table 6): the daily report and the impact
measures in proposal Table 11 that the gateway can measure itself.

Everything here is computed from the database; nothing is estimated.  Measures
that need a person or extra hardware (mortality per flock, night visits,
energy) are listed as "not measured" instead of being guessed.
"""
from __future__ import annotations

import json
import statistics
import time

from . import flock_log
from .arabic import count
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


def band_hours(rows: list[dict], target: float, band: float = ref.TEMP_BAND) -> tuple[float, float]:
    """(hours outside the band, hours with readings) for one run of readings."""
    out = seen = 0.0
    for a, b in zip(rows, rows[1:]):
        t = a.get("temp")
        if t is None or not a.get("ok", 1):
            continue
        gap = min(b["ts"] - a["ts"], MAX_GAP_S)
        seen += gap
        if abs(t - target) > band:
            out += gap
    return round(out / 3600, 2), round(seen / 3600, 2)


def impact(gw, days: int = 14) -> dict:
    """The impact page (proposal Table 11), per day where it can be: hours outside the target band,
    response time, deaths against past flocks, weight against Aviagen, energy, night visits.
    Only what was measured or entered; the rest is listed in not_measured."""
    import datetime as dt

    days = max(1, min(int(days), 60))
    today = dt.date.today()
    first = today - dt.timedelta(days=days - 1)
    since = time.mktime(first.timetuple())
    override = gw.target_override()
    start = gw.cfg.flock_start_date and dt.date.fromisoformat(gw.cfg.flock_start_date)
    per_day: dict[str, dict] = {}
    for s in gw.cfg.sections:
        rows = gw.db.history(s, (time.time() - since) / 3600)
        by: dict[str, list] = {}
        for r in rows:
            by.setdefault(dt.date.fromtimestamp(r["ts"]).isoformat(), []).append(r)
        for day, rs in by.items():
            if start:
                age = (dt.date.fromisoformat(day) - start).days
            else:
                age = gw.age_days() - (today - dt.date.fromisoformat(day)).days
            if age < 0:
                continue
            target = override if override is not None else ref.target_temp(age)
            out, seen = band_hours(rs, target)
            d = per_day.setdefault(day, {"day": day, "age_days": round(age), "target_c": target, "by_section": {}})
            d["by_section"][s] = {"hours_outside": out, "hours_measured": seen}
    daily = []
    for day in sorted(per_day):
        d = per_day[day]
        secs = list(d["by_section"].values())
        d["hours_outside"] = round(sum(x["hours_outside"] for x in secs) / len(secs), 2)   # house average
        d["hours_outside_worst"] = max(x["hours_outside"] for x in secs)
        d["hours_measured"] = round(sum(x["hours_measured"] for x in secs) / len(secs), 2)
        daily.append(d)
    rt = [m for s in gw.cfg.sections for m in response_minutes(gw.db, s, since)]
    rt.sort()
    acts = [a for a in gw.db.actions(5000) if a["ts"] >= since]
    worker = [a for a in acts if a["device"] in ("worker_task", "feed_schedule", "isolate_section")
              or a["status"] == "assigned" or a.get("confirmed_at")]
    fl = flock_log.summary(gw)
    per_m: dict[str, int] = {}
    for e in gw.db.flock_entries(fl["flock"]):
        if e["kind"] == "mortality":
            per_m[e["day"]] = per_m.get(e["day"], 0) + int(e["value"])
    age_now = int(gw.age_days())
    curve_to = min(56, max(age_now + 7, 14))
    w = fl.get("weights") or {}
    out = {
        "days": days, "from": first.isoformat(), "to": today.isoformat(), "age_days": round(gw.age_days(), 1),
        "temperature": {"band_c": ref.TEMP_BAND, "daily": daily,
                        "note": "hours_outside = the sections' average; hours_outside_worst = the worst section"},
        "response": {"count": len(rt), "median_min": round(statistics.median(rt), 1) if rt else None,
                     "avg_min": round(sum(rt) / len(rt), 1) if rt else None},
        "actions": {"by_category": {c: sum(1 for a in acts if a["category"] == c) for c in ("A", "B", "C", "REJECT")},
                    "worker_items": len(worker), "worker_confirmed": sum(1 for a in worker if a.get("confirmed_at"))},
        "mortality": {"daily": [{"day": d, "count": n} for d, n in sorted(per_m.items()) if d >= first.isoformat()],
                      "flock": fl["mortality"]["flock"], "pct": fl["mortality"]["pct"], "birds": fl["birds"],
                      "past": [{"flock": p["flock"], "mortality": p["mortality"],
                                "pct": round(100 * p["mortality"] / fl["birds"], 2) if fl["birds"] and p["mortality"] else None}
                               for p in fl["past"]],
                      "past_avg": fl["mortality"]["past_avg"]},
        "weight": {"samples": [{k: h[k] for k in ("day", "n", "mean_g", "target_g", "section")}
                               | {"age_days": _age_of(start, h["day"], gw)} for h in w.get("history", [])],
                   "curve": [{"age_days": a, "target_g": round(ref.body_weight_g(a))} for a in range(0, curve_to + 1)],
                   "source": "Aviagen, Indian River Broiler Performance Objectives 2022"},
        "energy": {"flock": {"fuel": fl["fuel"],
                             # None = nobody entered electricity yet (0 would look like a measured zero)
                             "electricity_kwh": fl["electricity_kwh"] if any(
                                 e["kind"] == "electricity" for e in gw.db.flock_entries(fl["flock"])) else None},
                   "past": [{"flock": p["flock"], "fuel": p["fuel"], "electricity_kwh": p["electricity_kwh"]}
                            for p in fl["past"] if p["fuel"] or p["electricity_kwh"]]},
        "night_visits": fl["night_visits"],
        "not_measured": flock_log.not_measured(fl) + ([] if w.get("latest") else ["body weight (weigh a sample)"]),
    }
    return out


def _age_of(start, day: str, gw) -> int | None:
    import datetime as dt
    if start:
        return (dt.date.fromisoformat(day) - start).days
    return None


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
            "median_ms": round(statistics.median(ms)) if ms else None, "max_ms": ms[-1] if ms else None}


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
        y = w["yesterday_same_hours_l"]
        e = w.get("expected_l") or {}
        if w.get("note_ar"):                 # too little data: no expectation, say why (like the dashboard)
            lines.append(f"• الماء اليوم {w['today_l']} لتر ({w['note_ar']})")
        else:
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
    lines.append(f"\n**الإجراءات:** تلقائية {by_cat['A']}، بعد فحص {by_cat['B']}، بموافقة المالك {by_cat['C']}، "
                 f"رفضته القواعد {by_cat['REJECT']}")
    lines.append(f"الموافقات: قُبل {by_status['approved']}، رُفض {by_status['rejected']}، "
                 f"انتهت مهلته {by_status['expired']}، معلّق {by_status['pending']}")
    k = data["acks"]
    if k["commands"]:
        lines.append(f"أوامر الأجهزة: {k['commands']}، نُفّذ {k['by_status'].get('done', 0)}، "
                     f"رفضه الجهاز {k['by_status'].get('refused', 0)}، بلا تأكيد {k['by_status'].get('no_ack', 0)}"
                     + (f"؛ {ack_words(k['median_ms'], k['max_ms'])}" if k["median_ms"] is not None else ""))
    u = data["llm"]
    lines.append("المساعد الذكي: " + (count(u['calls'], 'call') if u['calls'] else "لم يُستدعَ")
                 + (f"، الكلفة ${u['cost_usd']}" if u["cost_usd"] is not None else ""))
    fl_lines = flock_log.report_lines(fl)
    if fl_lines:
        lines.append("")
        lines += fl_lines
    text = "\n".join(lines)
    rid = (gw.db.log("report", None, title="التقرير اليومي", body=text, data=json.loads(json.dumps(data, default=str)))
           if store else None)
    return {"report_id": rid, "text": text, "data": data}


def ack_words(median_ms: float, max_ms: float) -> str:
    """Device confirmation time in plain words (no ms), like the dashboard's ackTime()."""
    def one(ms: float) -> str:
        return "فوراً" if ms < 2000 else f"خلال {count(round(ms / 1000), 'second')}"
    return f"أكّدت الأجهزة عادةً {one(median_ms)}، وأبطأ تأكيد {one(max_ms)}"
