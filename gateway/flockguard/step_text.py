"""Plain-Arabic explanations of one agent step, for people watching the agent work.

The agent's tool results are JSON for the model. The dashboard and the 3D viewer show people what
each step found (`found_ar`), and for an action what the rules decided and why (`rule_ar`). Built
here, from the real results, so the screens never guess. No personal data: farm numbers only.
"""
from __future__ import annotations

import json

DEV_AR = {"fan": "المراوح", "curtain": "النوافذ/الستارة", "heater": "الدفاية", "mist": "الرذاذ", "alarm": "الإنذار",
          "worker_task": "مهمة للعامل", "notify_vet": "إبلاغ البيطري", "set_target_temp": "الحرارة المستهدفة",
          "isolate_section": "عزل القسم", "set_limits": "تغيير الحدود"}
CATEGORY_AR = {"A": "A · تلقائي ضمن الحدود", "B": "B · مشروط، نجحت الفحوص المسبقة",
               "C": "C · يحتاج موافقة المالك", "REJECT": "مرفوض من محرك القواعد"}
STATUS_AR = {"done": "نُفّذ وأكّده الجهاز", "sent": "أُرسل", "waiting_approval": "بانتظار موافقة المالك",
             "rejected_by_rules": "رفضته القواعد", "rejected_before": "رُفض سابقاً في التشغيل نفسه، فلم يُعِده",
             "device_no_ack": "لم يؤكّد الجهاز خلال 5 ثوانٍ، فلم يُحتسب منفّذاً", "device_refused": "رفضته طبقة الأمان في ESP32"}


def _n(v, d=1):
    try:
        t = f"{float(v):.{d}f}"
        return t.rstrip("0").rstrip(".") if "." in t else t     # 20 stays 20 (was "2"), 3500 stays 3500
    except (TypeError, ValueError):
        return "—"


def _devices(r: dict) -> str:
    d = r.get("devices")
    if isinstance(d, str):
        try:
            d = json.loads(d)
        except ValueError:
            d = {}
    if not isinstance(d, dict) or not d:
        return ""
    parts = []
    if d.get("heater") is not None:
        parts.append("الدفاية " + (f"م{int(float(d['heater']))}" if float(d["heater"]) else "مطفأة"))
    if d.get("curtain") is not None:
        parts.append(f"النوافذ {_n(d['curtain'], 0)}%")
    if d.get("fan"):
        parts.append(f"المراوح {_n(d['fan'], 0)}%")
    if d.get("mist"):
        parts.append("الرذاذ يعمل")
    return "، ".join(parts)


def found_ar(tool: str, args: dict, result) -> str:
    """One or two short lines: what this step found or did."""
    if not isinstance(result, dict):
        return ""
    if "error" in result:
        return "تعذّر: " + str(result["error"])[:120]
    try:
        if tool == "get_readings":
            out = []
            for sec, r in result.items():
                if not isinstance(r, dict):
                    continue
                line = (f"القسم {sec}: {_n(r.get('temp'))}° · رطوبة {_n(r.get('rh'), 0)}% · "
                        f"NH₃ {_n(r.get('nh3'))} · CO₂ {_n(r.get('co2'), 0)}")
                if not r.get("ok", True):
                    line += " · ⚠ عطل حساس"
                dv = _devices(r)
                out.append(line + (f" ({dv})" if dv else ""))
            return "\n".join(out)
        if tool == "get_history":
            t = result.get("temp") or {}
            s = f"القسم {result.get('section')}، آخر {_n(result.get('hours'))} ساعة ({result.get('n', 0)} قراءة)"
            if t:
                s += f": الحرارة {_n(t.get('min'))}–{_n(t.get('max'))}°"
            if result.get("water_used_l") is not None:
                s += f" · شرب {_n(result['water_used_l'], 2)} ل"
                e = result.get("water_expected_l") or {}
                if e.get("low") is not None:
                    s += f" (المتوقع {_n(e['low'], 2)}–{_n(e.get('high'), 2)} ل)"
            j = str(result.get("water_judgement") or "")
            if j.startswith("not judged"):
                s += " · البيانات قليلة، فلا حكم على الماء بعد"
            return s
        if tool == "get_guidance":
            s = f"عمر الفوج {_n(result.get('age_days'), 0)} يوماً: الهدف {_n(result.get('target_temp_c'))}° حسب Aviagen"
            lv = result.get("levels_c") or {}
            if lv:
                s += f" (طبيعي {_n(lv.get('cold_below'))}–{_n(lv.get('warm_above'))}°)"
            s += f" · الأمونيا تحت {_n(result.get('nh3_max_ppm'), 0)} ppm · CO₂ تحت {_n(result.get('co2_max_ppm'), 0)} ppm"
            return s
        if tool == "get_weather_forecast":
            hs = [h for h in result.get("hours") or [] if isinstance(h, dict) and h.get("temp") is not None]
            if not hs:
                return "لا توجد توقعات"
            ts = [h["temp"] for h in hs]
            srcs = {str(h.get("source") or "").lower() for h in hs}       # the first hour is the house itself, the rest the forecast
            src = next((x for x in srcs if "open-meteo" in x), next(iter(srcs - {"house now"}), "") or "")
            src = "Open-Meteo (حقيقي)" if "open-meteo" in src else ("طقس المحاكاة" if src else "")
            return f"{len(hs)} ساعة قادمة: من {_n(min(ts))}° إلى {_n(max(ts))}°" + (f" · المصدر {src}" if src else "")
        if tool == "get_recent_actions":
            acts = result.get("actions") or []
            if not acts:
                return f"لا توجد إجراءات مسجّلة في آخر {_n(result.get('hours'), 0)} ساعة"
            st = result.get("count_by_status") or {}
            done = st.get("done", 0)
            cap = len(acts) >= 40                  # the tool returns at most the 40 newest
            return ((f"آخر {len(acts)} إجراء (الحد الأقصى) من آخر {_n(result.get('hours'), 0)} ساعة: {done} نُفّذ" if cap
                     else f"{len(acts)} إجراء في آخر {_n(result.get('hours'), 0)} ساعة: {done} نُفّذ")
                    + (f"، {len(acts) - done} غير ذلك" if len(acts) > done else ""))
        if tool == "get_flock_log":
            m = result.get("mortality") or {}
            return (f"سجل الفوج: نفوق اليوم {_n(m.get('today'), 0)}، والفوج كله {_n(m.get('flock'), 0)}"
                    + (f" ({_n(m.get('pct'))}%)" if m.get("pct") is not None else ""))
        if tool == "get_flock_view":
            if result.get("error"):
                return "لا توجد كاميرا"
            LAY = {"huddled": "متلاصقة", "few": "قليلة تحت الكاميرا", "even": "منتشرة بشكل طبيعي", "unknown": "لا يمكن الحكم"}
            SIGN = {"cold": " (علامة برد)"}
            parts = []
            for sec, r in result.items():
                if not isinstance(r, dict) or "layout" not in r:
                    continue
                t = f"القسم {sec}: {LAY.get(r['layout'], r['layout'])}{SIGN.get(r.get('sign'), '')}"
                if r.get("still_birds"):
                    t += f"، {len(r['still_birds'])} طير لم يتحرّك"
                parts.append(t)
            return "الكاميرا: " + (" · ".join(parts) if parts else "لا صور بعد")
        if tool == "send_alert":
            if isinstance(result, dict) and result.get("status") == "not_sent":
                return "لم يصل التنبيه: تيليجرام لا يستجيب"
            return "أرسل للمالك: " + str(args.get("message") or "")[:160]
        if tool == "write_report":
            return "كتب تقريراً: " + str(args.get("title") or "")[:120]
        if tool == "propose_action":
            if result.get("status") == "done":         # only a device can confirm; a task or a target has none
                dev = (args or {}).get("device")
                if dev in ("worker_task", "isolate_section"):
                    return "أُرسلت مهمة للعامل"
                if dev in ("set_target_temp", "notify_vet"):
                    return "نُفّذ"
            return STATUS_AR.get(result.get("status"), str(result.get("status") or ""))
    except Exception:          # an explanation must never break the agent
        return ""
    return ""


def action_details(result) -> dict:
    """For propose_action: what the rules decided and why, in Arabic, and how it ended."""
    if not isinstance(result, dict):
        return {}
    out = {}
    cat = result.get("category") or {"rejected_by_rules": "REJECT", "rejected_before": "REJECT",
                                     "waiting_approval": "C"}.get(result.get("status"))
    if cat:
        out["category"] = cat
        out["category_ar"] = CATEGORY_AR.get(cat, cat)
    if result.get("reasons_ar"):
        out["rule_ar"] = list(result["reasons_ar"])[:3]
    for k in ("action_id", "approval_id"):
        if result.get(k) is not None:
            out[k] = result[k]
    return out
