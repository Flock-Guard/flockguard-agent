"""Flock log: the impact measures only people can give (proposal Table 11).

- mortality: dead birds the worker removes, entered daily (dashboard or Telegram «نفوق 3»)
- night_visit: the owner's night visits (button or Telegram «زيارة»)
- fuel / electricity: used per flock, entered by the owner (from bills or fuel bought)
- weight: a sample of birds weighed by the worker or the owner (each bird in grams); the gateway works
  out the average, the spread (CV %) and the uniformity, and compares the average with the Aviagen
  Performance Objectives 2022 weight for the flock's age
- past flocks: rough numbers for the last flocks, from the owner's memory, so this flock
  has something to be compared with ("past-1" = the flock before this one)

The agent reads them with get_flock_log (questions about mortality); it never moves equipment from them.
No names or personal data: an entry records the role that made it (owner/worker), not who.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re

KINDS = {"mortality", "night_visit", "fuel", "electricity", "weight"}
FUEL_UNITS = {"diesel_l": "لتر مازوت", "coal_kg": "كغ فحم", "gas_kg": "كغ غاز", "wood_kg": "كغ حطب"}
SOURCES = {"owner", "worker", "dashboard", "telegram:owner", "telegram:worker",
           "assistant:owner"}          # the owner told the assistant in the chat (agent tool log_flock_entry)
WORKER_KINDS = {"mortality", "weight"}    # a worker enters deaths and weight samples
LIMITS = {"mortality": 20000, "night_visit": 1, "fuel": 100000, "electricity": 1000000, "weight": 6000}
WEIGHT_MIN_G, WEIGHT_MAX_G = 20, 6000       # a day-old chick is ~40 g, a 56-day bird under 5 kg
SAMPLE_MAX = 300
UNIFORM_BAND = 0.10                       # uniformity: birds within ±10 % of the sample's average
PAST = re.compile(r"^past-[1-5]$")


class FlockLogError(ValueError):
    """A bad entry; the message is Arabic, for the person who made it."""


def current_flock(gw) -> str:
    return gw.cfg.flock_start_date or "current"


def weight_stats(weights: list[float]) -> dict:
    """n, average, CV % and uniformity % (share of birds within ±10 % of the average)."""
    n = len(weights)
    mean = sum(weights) / n
    sd = math.sqrt(sum((w - mean) ** 2 for w in weights) / (n - 1)) if n > 1 else 0.0
    within = sum(1 for w in weights if abs(w - mean) <= UNIFORM_BAND * mean)
    return {"n": n, "mean_g": round(mean), "min_g": round(min(weights)), "max_g": round(max(weights)),
            "cv_pct": round(100 * sd / mean, 1) if n > 1 else None,
            "uniformity_pct": round(100 * within / n) if n > 1 else None}


def _check_weights(weights) -> list[float]:
    if not isinstance(weights, list) or not weights:
        raise FlockLogError("أدخل وزن طير واحد على الأقل")
    if len(weights) > SAMPLE_MAX:
        raise FlockLogError(f"العيّنة أكبر من {SAMPLE_MAX} طير")
    out = []
    for i, w in enumerate(weights, 1):
        try:
            w = float(w)
        except (TypeError, ValueError):
            raise FlockLogError(f"الوزن رقم {i} ليس رقماً") from None
        if not WEIGHT_MIN_G <= w <= WEIGHT_MAX_G:
            raise FlockLogError(f"الوزن رقم {i} ({w:g} غ) غير معقول: يجب أن يكون بين {WEIGHT_MIN_G} و{WEIGHT_MAX_G} غرام")
        out.append(w)
    return out


def add(gw, kind: str, value: float, source: str, section: str | None = None, day: str | None = None,
        unit: str | None = None, note: str | None = None, flock: str = "current",
        weights: list | None = None, client_id: str | None = None) -> dict:
    client_id = (str(client_id).strip()[:64] or None) if client_id else None
    if client_id:
        old = gw.db.flock_entry_by_client(client_id)
        if old:                     # the phone sent it again (its first answer was lost on a weak network)
            return {"id": old["id"], "duplicate": True, "summary": summary(gw)}
    if kind not in KINDS:
        raise FlockLogError("نوع القيد غير معروف")
    if source not in SOURCES:
        raise FlockLogError("مصدر القيد غير معروف")
    if source.endswith("worker") and kind not in WORKER_KINDS:
        raise FlockLogError("العامل يسجّل النفوق وأوزان العيّنة فقط")
    data = None
    if kind == "weight":
        if flock not in ("current", "", None):
            raise FlockLogError("أوزان العيّنة للفوج الحالي فقط")
        data = _check_weights(weights if weights is not None else [value])
        value = weight_stats(data)["mean_g"]
    past = bool(PAST.match(flock or ""))
    if past and kind == "night_visit":
        raise FlockLogError("زيارات الليل للفوج الحالي فقط")
    if past and source.endswith("worker"):
        raise FlockLogError("أرقام الأفواج السابقة للمالك فقط")
    if not past and flock not in ("current", "", None):
        raise FlockLogError("يجب أن يكون الفوج الحالي أو past-1 لـ past-5")
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise FlockLogError("يجب أن تكون القيمة رقماً") from None
    if kind == "night_visit":
        value = 1.0
    if kind != "weight" and (value < 0 or value > LIMITS[kind] or (kind == "mortality" and value != int(value))):
        raise FlockLogError("القيمة غير معقولة" if kind != "mortality" else "يجب أن يكون عدد النافق رقماً صحيحاً معقولاً")
    if kind == "mortality" and value == 0:
        raise FlockLogError("لا داعي لتسجيل صفر")
    if section in ("", None) or past:
        section = None
    elif str(section) not in gw.cfg.sections:
        raise FlockLogError(f"لا يوجد قسم {section}")
    if kind == "fuel":
        if unit not in FUEL_UNITS:
            raise FlockLogError("اختر نوع الوقود: مازوت أو فحم أو غاز أو حطب")
    elif kind == "electricity":
        unit = "kwh"
    elif kind == "weight":
        unit = "g"
    else:
        unit = None
    today = dt.date.today()
    if past:
        day = today.isoformat()
    else:
        try:
            d = dt.date.fromisoformat(day) if day else today
        except ValueError:
            raise FlockLogError("التاريخ غير صحيح") from None
        if d > today:
            raise FlockLogError("لا يمكن التسجيل ليوم لم يأتِ بعد")
        start = gw.cfg.flock_start_date and dt.date.fromisoformat(gw.cfg.flock_start_date)
        if start and d < start:
            raise FlockLogError("هذا اليوم قبل بداية الفوج الحالي")
        day = d.isoformat()
    note = (note or "").strip()[:200] or None
    fid = flock if past else current_flock(gw)
    eid = gw.db.add_flock_entry(day=day, flock=fid, kind=kind, value=value, source=source,
                                section=str(section) if section else None, unit=unit, note=note, data=data,
                                client_id=client_id)
    return {"id": eid, "summary": summary(gw)}


def birds(gw) -> int:
    return int(gw.cfg.birds_per_section) * len(gw.cfg.sections)


def _totals(rows: list[dict]) -> dict:
    out = {"mortality": 0, "night_visits": 0, "fuel": {}, "electricity_kwh": 0.0}
    for r in rows:
        if r["kind"] == "mortality":
            out["mortality"] += int(r["value"])
        elif r["kind"] == "night_visit":
            out["night_visits"] += 1
        elif r["kind"] == "fuel":
            out["fuel"][r["unit"]] = round(out["fuel"].get(r["unit"], 0) + r["value"], 1)
        elif r["kind"] == "electricity":
            out["electricity_kwh"] = round(out["electricity_kwh"] + r["value"], 1)
    return out


def summary(gw) -> dict:
    """This flock's totals, today, the last 7 days, and the past flocks to compare with."""
    fid = current_flock(gw)
    rows = gw.db.flock_entries(fid)
    today = dt.date.today()
    week_ago = (today - dt.timedelta(days=6)).isoformat()
    t = _totals(rows)
    n = birds(gw)
    by_section: dict[str, int] = {}
    per_day: dict[str, int] = {}
    for r in rows:
        if r["kind"] == "mortality":
            if r["section"]:
                by_section[r["section"]] = by_section.get(r["section"], 0) + int(r["value"])
            per_day[r["day"]] = per_day.get(r["day"], 0) + int(r["value"])
    last7 = [{"day": (today - dt.timedelta(days=i)).isoformat(),
              "mortality": per_day.get((today - dt.timedelta(days=i)).isoformat(), 0)} for i in range(6, -1, -1)]
    past = []
    for i in range(1, 6):
        pr = gw.db.flock_entries(f"past-{i}")
        if pr:
            pt = _totals(pr)
            past.append({"flock": f"past-{i}", **pt, "note": next((r["note"] for r in pr if r["note"]), None)})
    for f in reversed(gw.db.get_setting("finished_flocks") or []):   # flocks ended from «الإعدادات»
        fr = gw.db.flock_entries(f["id"])
        past.append({"flock": f["id"], **_totals(fr), "note": f"فوج من {f['start']} إلى {f['end']}",
                     "birds": f.get("birds")})
    past_m = [p["mortality"] for p in past if p["mortality"]]
    weights = weights_summary(gw, [r for r in rows if r["kind"] == "weight"])
    return {
        "flock": fid, "age_days": gw.age_days(), "birds": n, "birds_per_section": gw.cfg.birds_per_section,
        "mortality": {
            "today": per_day.get(today.isoformat(), 0), "flock": t["mortality"],
            "pct": round(100 * t["mortality"] / n, 2) if n else None, "by_section": by_section, "last7": last7,
            "past_avg": round(sum(past_m) / len(past_m)) if past_m else None,
            # entered at all? (0 deaths written down is a real answer, not "not measured")
            "entries": sum(1 for r in rows if r["kind"] == "mortality"),
        },
        "night_visits": {"week": sum(1 for r in rows if r["kind"] == "night_visit" and r["day"] >= week_ago),
                         "flock": t["night_visits"]},
        "fuel": t["fuel"], "electricity_kwh": t["electricity_kwh"],
        "weights": weights,
        "past": past,
        "entries": [{k: r[k] for k in ("id", "day", "kind", "section", "value", "unit", "source", "note")}
                    for r in rows[-60:]][::-1],
    }


def _age_on(gw, day: str) -> float | None:
    """The flock's age on that day (None if the flock start isn't known: then today's age is used)."""
    start = gw.cfg.flock_start_date
    if not start:
        return None
    return (dt.date.fromisoformat(day) - dt.date.fromisoformat(start)).days


def weights_summary(gw, rows: list[dict]) -> dict:
    """The latest weight sample with its statistics and the Aviagen target, and up to 30 past samples."""
    from . import reference as ref
    hist = []
    for r in rows:
        try:
            ws = json.loads(r.get("data") or "null") or [r["value"]]
        except (TypeError, ValueError):
            ws = [r["value"]]
        st = weight_stats([float(w) for w in ws])
        age = _age_on(gw, r["day"])
        if age is None:
            age = gw.age_days()
        age = max(0, min(56, round(age)))
        target = round(ref.body_weight_g(age))
        hist.append({"id": r["id"], "day": r["day"], "section": r["section"], "age_days": age, **st,
                     "target_g": target, "diff_pct": round(100 * (st["mean_g"] - target) / target, 1),
                     "source": r["source"]})
    latest = hist[-1] if hist else None
    return {"latest": latest,
            "history": [{k: h[k] for k in ("day", "n", "mean_g", "target_g", "section")} for h in hist[-30:]],
            "source": "Aviagen, Indian River Broiler Performance Objectives 2022 (p. 4)"}


def weight_line(w: dict) -> str | None:
    """Arabic: «الوزن: متوسط 1,050 غ من 30 طيراً (المستهدف 1,120 غ، أقل بـ6%)، التجانس 80%»."""
    if not w:
        return None
    d = w["diff_pct"]
    cmp = "مطابق للمستهدف" if abs(d) < 1 else (f"أقل بـ{abs(d):g}%" if d < 0 else f"أعلى بـ{d:g}%")
    line = (f"الوزن: متوسط {w['mean_g']:,} غ من {w['n']} طير (يوم {w['age_days']}؛ المستهدف {w['target_g']:,} غ، {cmp})")
    if w.get("uniformity_pct") is not None:
        line += f"، التجانس {w['uniformity_pct']}%"
    return line


def report_lines(s: dict) -> list[str]:
    """Arabic lines for the daily report (only what has been entered)."""
    lines = []
    m = s["mortality"]
    if m["flock"]:
        lines.append(f"النفوق: اليوم {m['today']}، الفوج كله {m['flock']} طير"
                     + (f" ({m['pct']}% من {s['birds']})" if m["pct"] is not None else "")
                     + (f"؛ متوسط الأفواج السابقة {m['past_avg']}" if m["past_avg"] is not None else ""))
    if s["night_visits"]["flock"]:
        lines.append(f"زيارات الليل: {s['night_visits']['week']} هذا الأسبوع")
    energy = [f"{v:g} {FUEL_UNITS.get(u, u)}" for u, v in s["fuel"].items()]
    if s["electricity_kwh"]:
        energy.append(f"{s['electricity_kwh']:g} كيلوواط ساعي")
    if energy:
        lines.append("الطاقة للفوج: " + "، ".join(energy))
    wl = weight_line((s.get("weights") or {}).get("latest"))
    if wl:
        lines.append(wl)
    return lines


def not_measured(s: dict) -> list[str]:
    out = []
    if not s["mortality"]["flock"]:
        out.append("mortality per flock (entered by the owner or the worker)")
    if not s["night_visits"]["flock"]:
        out.append("night visits per week (owner)")
    if not s["fuel"] and not s["electricity_kwh"]:
        out.append("electricity and fuel per flock (entered by the owner)")
    return out


# -- Telegram ------------------------------------------------------------------
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_NUM = r"(\d+(?:[.,]\d+)?)"
_SEC = r"(?:\s*(?:بال)?(?:ال)?(?:قسم|ق)\s*(\d+))?"
HELP = ("سجل الفوج على تيليجرام:\n"
        "• نفوق 3  (أو: نفوق 3 قسم 2)\n"
        "• زيارة  (زرت المدجنة الليلة، للمالك)\n"
        "• وقود 20 لتر مازوت / فحم 50 كغ / غاز 12 كغ  (للمالك)\n"
        "• كهرباء 150  (كيلوواط ساعي، للمالك)\n"
        "• سجل  (ملخص الفوج)")


def parse(text: str) -> dict | None:
    """«نفوق 3 قسم 2» → {"kind": "mortality", "value": 3, "section": "2"}; None if it's not a log message."""
    t = " ".join(text.translate(_DIGITS).split())
    if re.fullmatch(r"(?:سجل(?: الفوج)?|السجل)", t):
        return {"kind": "summary"}
    if re.fullmatch(r"(?:مساعدة السجل|سجل\?|سجل؟)", t):
        return {"kind": "help"}
    m = re.fullmatch(r"(?:نفوق|نافق|نفق|مات|ميت|موت)\s*" + _NUM + _SEC, t)
    if m:
        return {"kind": "mortality", "value": float(m.group(1).replace(",", ".")), "section": m.group(2)}
    if re.fullmatch(r"(?:زيارة|زرت(?: المدجنة)?(?: الليلة)?|زيارة ليلية)", t):
        return {"kind": "night_visit", "value": 1}
    m = re.fullmatch(r"(?:وقود|مازوت|ديزل|فحم|غاز|حطب)\s*" + _NUM + r"\s*(لتر|ل|كغ|كيلو|كغم)?\s*(مازوت|ديزل|فحم|غاز|حطب)?", t)
    if m:
        word = (m.group(3) or t.split()[0])
        unit = {"مازوت": "diesel_l", "ديزل": "diesel_l", "فحم": "coal_kg", "غاز": "gas_kg", "حطب": "wood_kg"}.get(word)
        if unit is None:
            unit = "diesel_l" if (m.group(2) or "").startswith("ل") else None
        return {"kind": "fuel", "value": float(m.group(1).replace(",", ".")), "unit": unit}
    m = re.fullmatch(r"كهرباء\s*" + _NUM + r"\s*(?:كيلوواط|kwh|ك\.و\.س)?", t, flags=re.I)
    if m:
        return {"kind": "electricity", "value": float(m.group(1).replace(",", "."))}
    return None


def summary_text(s: dict) -> str:
    m = s["mortality"]
    lines = [f"📒 سجل الفوج (عمر {s['age_days']:.0f} يوم)",
             f"النفوق: اليوم {m['today']}، الفوج {m['flock']}" + (f" ({m['pct']}%)" if m["pct"] is not None and m["flock"] else ""),
             f"زيارات الليل هذا الأسبوع: {s['night_visits']['week']}"]
    lines += [l for l in report_lines(s) if l.startswith("الطاقة")]
    return "\n".join(lines)


def handle_text(gw, text: str, role: str) -> str | None:
    """A Telegram message from the owner or the worker. Returns the Arabic reply, or None when
    the message isn't a flock-log message (then the owner's text goes to the agent as a goal)."""
    p = parse(text)
    if p is None:
        return None
    if p["kind"] == "help":
        return HELP
    if p["kind"] == "summary":
        return summary_text(summary(gw))
    try:
        add(gw, p["kind"], p["value"], f"telegram:{role}", section=p.get("section"), unit=p.get("unit"))
    except FlockLogError as e:
        return f"⚠️ لم يُسجَّل: {e}"
    s = summary(gw)
    if p["kind"] == "mortality":
        sec = f" في القسم {p['section']}" if p.get("section") else ""
        return f"✅ سُجّل: نفوق {int(p['value'])}{sec}. اليوم {s['mortality']['today']}، الفوج {s['mortality']['flock']}."
    if p["kind"] == "night_visit":
        return f"✅ سُجّلت زيارة الليلة. هذا الأسبوع {s['night_visits']['week']}."
    if p["kind"] == "fuel":
        return f"✅ سُجّل: {p['value']:g} {FUEL_UNITS[p['unit']]}."
    return f"✅ سُجّل: {p['value']:g} كيلوواط ساعي."
