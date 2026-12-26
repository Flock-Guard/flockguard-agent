"""Rules engine: classifies every proposed action as A / B / C (proposal Table 7)
and enforces hard limits.  This code is deterministic and independent of the
language model: the model can propose, but only this module decides the category.
docs/rules.md lists every rule with a worked example (generated from rulebook.py).

Action format:
    {"section": "1", "device": "fan", "value": 60, "reason": "..."}
Devices and values:
    fan          0..100   (% speed)
    heater       0 .. FG_HEATER_LEVELS (default 3: 0 off, 1 low, 2 medium, 3 full; 1 = on/off lamp)
    mist         seconds  (spray cycle length, at most 300 like the ESP32)
    curtain      0..100   (% open)
    alarm        0 | 1
    worker_task  text     (task sent to the worker)
    feed_schedule text    (change feeding times)            -> always C
    notify_vet   text     (message to the vet)              -> always C
    isolate_section 0|1   (worker isolates the section)     -> always C
    set_target_temp °C | "auto" (change the flock's target temperature,
                              "auto" = back to the handbook)  -> always C
    set_limits   -> always REJECT: safety limits are fixed, the agent cannot change them

Table 7 mapping:
    A  fan stages, heater on/off, mist <= 2 min below 70 % RH, small curtain
       changes, alerts, worker tasks
    B  maximum ventilation; large curtain opening when outside is cooler;
       heating plus ventilation in cold weather with bad air
       (each only if its pre-checks pass, otherwise REJECT -> pick an alternative)
    C  feed times, opening curtains in the cold, informing the vet,
       changing the target temperature (+ isolate_section)

Before the category, every equipment action must pass the safety checks:
    1. a current, healthy reading exists (no reading = no command)
    2. it does not push the house further from safe ("wrong direction")
    3. it stays inside the ESP32's own fixed limits
After the category, A and B actions must pass the rate limits (protect relays
and the servo from an agent that oscillates).  In a critical state the rate
limits do not apply: by then rule 2 only lets correcting moves through.
An unknown device state is treated as unknown, never as 0.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

from . import reference as ref

ALWAYS_C = {"feed_schedule", "notify_vet", "isolate_section", "set_target_temp"}
FIXED = {"set_limits"}
EQUIPMENT = {"fan", "heater", "mist", "curtain"}
DEVICES = EQUIPMENT | {"alarm", "worker_task"} | ALWAYS_C | FIXED

CURTAIN_SMALL_STEP = 20      # % change allowed automatically (A)
MIST_MAX_AUTO_S = 120        # spray cycles up to 2 min are A
MIST_MAX_S = 300             # ESP32 hard limit: longer cycles are refused (contract #1)
COLD_OUTSIDE_C = 12.0        # opening curtains at or below this outside temp is C (16 Dec: at exactly 12 °C the agent
                             # opened a 7-day house to 60-75 % as B; the twin's winter night is 12 °C)
MAX_WIND_KMH = 35.0          # pre-check for big curtain openings (B)
HEAT_VENT_MAX_BELOW_C = 3.0  # heating+ventilation (B) only if inside >= target - 3 °C
HEATER_MAX_ABOVE_C = 0.0     # heater on only while inside <= target ([H] p. 65, p. 77: heaters switch off at the set-point)
# Humidity purge (the gateway only, never the agent): a closed winter house gets too humid (RH above the
# limit for the age). The gateway stores a little heat first, then opens the windows briefly, so the
# ventilation that carries the moisture out does not chill the chicks below the target (16 Dec).
PURGE_MAX_ABOVE_C = 2.0      # the stove may lift the house this far above the target, no further
PURGE_MAX_OPEN = 30          # % window opening for the purge in the cold
PURGE_CLOSE_MAX = 10         # the purge may always close back down to this (the minimum ventilation), even on a fault
HOT_ABOVE_C = 3.0            # inside >= target + 3 °C = hot: never reduce the fans
ESP32_ALL_FANS_C = 35.0      # ESP32 runs all fans + alarm from here; never reduce the fans
RATE_WINDOW_S = 3600         # rate limits look at the last hour
MAX_CMDS_PER_HOUR = 12       # per device and section
MIN_REVERSAL_S = 300         # no change of direction within 5 min of the last change
MAX_TASKS_PER_HOUR = 6       # worker tasks per section
DUPLICATE_TASK_S = 1800      # the same task text again within 30 min is a duplicate
TASK_KIND_REPEAT_S = 7200    # the same KIND of task (litter / drinkers) in a section again within 2 h
_TASK_KINDS = (("litter", re.compile(r"فرش|litter", re.I)),
               ("drinkers", re.compile(r"مشرب|مشارب|خط الشرب|خطوط الشرب|تسريب|نبل|حلمة|drinker|nipple|leak", re.I)))


def task_kind(text: str) -> str | None:
    for kind, rx in _TASK_KINDS:
        if rx.search(text or ""):
            return kind
    return None


@dataclass
class Context:
    reading: dict | None = None           # latest inside reading for the section
    age_days: float = 21
    outside: dict | None = None           # {"temp":..,"wind_kmh":..,"rain_mm":..}
    devices: dict = field(default_factory=dict)  # known state, e.g. {"curtain": 30}; missing = unknown
    target_temp: float | None = None      # current target (handbook or owner override)
    recent: list = field(default_factory=list)   # executed actions in the last hour (db.recent_actions)
    now: float | None = None              # for tests; default time.time()
    heater_sections: tuple = ()           # sections that have a heater; empty = every section
    section: str | None = None
    heater_levels: int = 3                # stove's top level: 0 = off .. heater_levels = full (1 = on/off)
    has_fans: bool = True                 # False: no fans, the windows (curtain) are the only ventilation
    time_scale: float = 1.0               # house time / wall-clock time (the simulation's speed); 1 = a farm
    purge: bool = False                   # set by the gateway's humidity purge only (source "purge"), never by the agent
    absent: tuple = ()                    # devices this house doesn't have (owner's house profile), e.g. ("fan",)


class Reason(str):
    """A reason in English (for the agent and the logs) that also carries its
    Arabic text (.ar) for people.  Behaves like a normal str everywhere."""
    ar: str

    def __new__(cls, en: str, ar: str):
        obj = super().__new__(cls, en)
        obj.ar = ar
        return obj


def R(en: str, ar: str) -> Reason:
    return Reason(en, ar)


class RuleError(ValueError):
    def __init__(self, reason: Reason):
        super().__init__(str(reason))
        self.reason = reason


@dataclass
class Verdict:
    category: str                 # "A" | "B" | "C" | "REJECT"
    reasons: list[str]
    checks: list[str] = field(default_factory=list)   # B pre-checks that passed

    @property
    def reasons_ar(self) -> list[str]:
        return [getattr(r, "ar", str(r)) for r in self.reasons]

    @property
    def allowed_now(self) -> bool:
        return self.category in ("A", "B")


def _num(v, lo, hi, name):
    from .arabic import device as dev_ar
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise RuleError(R(f"{name} value must be a number", f"قيمة {dev_ar(name)} يجب أن تكون رقماً"))
    if not lo <= x <= hi:
        raise RuleError(R(f"{name} value {x:g} outside {lo:g}..{hi:g}",
                          f"قيمة {dev_ar(name)} {x:g} خارج المسموح ({lo:g}–{hi:g})"))
    return x


def _count(n, noun):
    from .arabic import count
    return count(n, noun)


def _target(ctx: Context) -> float:
    return ctx.target_temp if ctx.target_temp is not None else ref.target_temp(ctx.age_days)


def _known(ctx: Context, device: str) -> float | None:
    v = ctx.devices.get(device)
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _level(ctx: Context) -> str:
    return ref.classify_state(ctx.reading, ctx.age_days, ctx.target_temp)[0]


# -- entry point ------------------------------------------------------------------
def classify(action: dict, ctx: Context) -> Verdict:
    v = _classify(action, ctx)
    if v.category in ("A", "B"):
        limited = _rate_limit(action, ctx)
        if limited:
            return Verdict("REJECT", limited)
    return v


def _classify(action: dict, ctx: Context) -> Verdict:
    dev = action.get("device")
    if dev not in DEVICES:
        return Verdict("REJECT", [R(f"unknown device '{dev}'", f"جهاز غير معروف: {dev}")])
    if dev in ctx.absent:
        name = {"fan": "مراوح", "heater": "دفاية", "curtain": "ستائر أو شبابيك يتحكم بها النظام",
                "mist": "رذاذ", "alarm": "إنذار"}.get(dev, dev)
        return Verdict("REJECT", [R(f"this house has no {dev} (owner's house profile)",
                                    f"لا يوجد {name} في هذا العنبر حسب بيانات المزرعة")])
    if dev in FIXED:
        return Verdict("REJECT", [R("safety limits are fixed in the ESP32 and the rules engine; "
                                    "the agent cannot change them",
                                    "حدود الأمان ثابتة في ESP32 ومحرك القواعد، ولا يستطيع الوكيل تغييرها")])
    if dev == "curtain" and ctx.purge:
        cur = _known(ctx, "curtain")
        try:
            v = _num(action.get("value"), 0, 100, "curtain")
        except RuleError as e:
            return Verdict("REJECT", [e.reason])
        if cur is not None and v < cur and v <= PURGE_CLOSE_MAX:
            # closing the purge's windows back to the minimum is the safe direction, even on a sensor fault
            return Verdict("A", [R(f"humidity purge: windows back to {v:.0f}%",
                                   f"تهوية الرطوبة: إعادة النوافذ إلى {v:.0f}%")])
    if dev in EQUIPMENT:
        r = ctx.reading
        if r is None:
            return Verdict("REJECT", [R("no current reading for this section: no equipment commands",
                                        "لا توجد قراءة حالية لهذا القسم، فلا أوامر للمعدات")])
        if not r.get("ok", True):
            return Verdict("REJECT", [R("sensor fault: no equipment commands on stale or conflicting data",
                                        "عطل في الحساس أو قراءات قديمة، فلا أوامر للمعدات")])
    if dev == "set_target_temp" and action.get("value") != "auto":
        try:
            v = _num(action.get("value"), ref.TARGET_OVERRIDE_MIN, ref.TARGET_OVERRIDE_MAX, "set_target_temp")
        except RuleError as e:
            return Verdict("REJECT", [e.reason])
        hb = ref.target_temp(ctx.age_days)
        if v < hb - ref.TARGET_BELOW_HANDBOOK_MAX_C:
            days = f"{ctx.age_days:.0f}"
            return Verdict("REJECT", [R(
                f"target {v:g} °C is {hb - v:.1f} °C below the handbook target {hb:g} °C for the flock's age ({days} days): "
                f"at most {ref.TARGET_BELOW_HANDBOOK_MAX_C:g} °C below. The age comes from the flock start date in the settings",
                f"الحرارة المستهدفة {v:g} °م أقل بـ {hb - v:.1f} °م من هدف الدليل {hb:g} °م لعمر الفوج ({days} يوماً)، "
                f"والحد {ref.TARGET_BELOW_HANDBOOK_MAX_C:g} °م تحته. عمر الفوج يُحسب من تاريخ بدايته في الإعدادات")])
    if dev in ALWAYS_C:
        from .arabic import device as dev_ar
        return Verdict("C", [R(f"'{dev}' always needs the owner's approval",
                               f"{dev_ar(dev)} يحتاج دائماً موافقة صاحب المزرعة")])
    try:
        if dev in ("worker_task", "alarm"):
            return Verdict("A", [R("alerts and worker tasks are automatic", "التنبيهات ومهام العامل تلقائية")])
        if dev == "heater":
            if ctx.heater_sections and ctx.section not in ctx.heater_sections:
                where = ", ".join(ctx.heater_sections)
                return Verdict("REJECT", [R(f"section {ctx.section} has no heater: the house's stove is in section {where}",
                                            f"لا توجد مدفأة في القسم {ctx.section}، فمدفأة المدجنة في القسم {where}")])
            return _heater(_num(action.get("value"), 0, ctx.heater_levels, "heater"), ctx)
        if dev == "fan":
            if not ctx.has_fans:
                return Verdict("REJECT", [R("this house has no fans: ventilate with the windows (curtain)",
                                            "لا توجد مراوح في هذا العنبر، والتهوية بالنوافذ فقط")])
            return _fan(_num(action.get("value"), 0, 100, "fan"), ctx)
        if dev == "mist":
            return _mist(_num(action.get("value"), 0, MIST_MAX_S, "mist"), ctx)
        if dev == "curtain":
            return _curtain(_num(action.get("value"), 0, 100, "curtain"), ctx)
    except RuleError as e:
        return Verdict("REJECT", [e.reason])
    return Verdict("REJECT", [R("unhandled action", "إجراء غير مدعوم")])


# -- equipment --------------------------------------------------------------------
def _heater(v: float, ctx: Context) -> Verdict:
    if v != int(v):
        raise RuleError(R(f"heater level must be a whole number 0..{ctx.heater_levels}",
                          f"مستوى التدفئة رقم صحيح من 0 إلى {ctx.heater_levels}"))
    v = int(v)
    cur = _known(ctx, "heater")
    lvl_en = f"level {v}" if ctx.heater_levels > 1 else "on"
    # One level at a time (found on the 3D house, 15 Dec: at 15 °C the agent went 0 -> 3 and the house
    # overshot to 34 °C). Lowering fast is allowed while the house is too warm; raising fast only when
    # the cold is critical.
    if cur is not None and abs(v - cur) > 1 and _level(ctx) != "critical":
        inside, target = (ctx.reading or {}).get("temp"), _target(ctx)
        too_warm = inside is not None and inside > target + ref.TEMP_BAND
        if v > cur or not too_warm:
            step = int(cur) + (1 if v > cur else -1)
            return Verdict("REJECT", [R(f"the stove changes one level at a time: it is at {cur:g}, set {step} "
                                        f"and let the house react before the next step",
                                        f"الدفاية تتغيّر درجة واحدة كل مرة: هي على {cur:g}، اضبطها على {step} "
                                        f"واترك العنبر يستجيب قبل الخطوة التالية")])
    lvl_ar = f"على المستوى {v}" if ctx.heater_levels > 1 else ""
    if v >= 1:
        inside, target = (ctx.reading or {}).get("temp"), _target(ctx)
        lowering = cur is not None and v < cur
        if inside is None:
            if lowering:
                return Verdict("A", [R(f"heater down to {lvl_en}", f"خفض التدفئة {lvl_ar}")])
            return Verdict("REJECT", [R("inside temperature unknown: heater stays as it is",
                                        "حرارة الداخل غير معروفة، فتبقى التدفئة كما هي")])
        if lowering:
            if inside < target - ref.TEMP_BAND:
                return Verdict("REJECT", [R(f"inside {inside}°C is well below target {target:g}°C: the stove "
                                            f"cannot be turned down now",
                                            f"الداخل {inside} °م، أبرد بكثير من المستهدف {target:g} °م: "
                                            f"لا يجوز تخفيض التدفئة الآن")])
            return Verdict("A", [R(f"heater down to {lvl_en} at {inside}°C, target {target:g}°C",
                                   f"خفض التدفئة {lvl_ar} والداخل {inside} °م، والمستهدف {target:g} °م")])
        if ctx.purge and _too_humid(ctx) and inside < target + PURGE_MAX_ABOVE_C:
            return Verdict("A", [R(f"humidity purge: heat reserve before ventilating ({inside}°C, up to "
                                   f"{target + PURGE_MAX_ABOVE_C:g}°C)",
                                   f"تهوية الرطوبة: تخزين حرارة قبل فتح النوافذ ({inside} °م، حتى "
                                   f"{target + PURGE_MAX_ABOVE_C:g} °م)")])
        if inside > target + HEATER_MAX_ABOVE_C:
            return Verdict("REJECT", [R(f"inside {inside}°C is above target {target:g}°C: heating would make it worse "
                                        f"(Aviagen: heaters switch off at the set-point)",
                                        f"الداخل {inside} °م، أعلى من المستهدف {target:g} °م: التدفئة تزيد الحر "
                                        f"(حسب Aviagen تنطفئ التدفئة عند الحرارة المستهدفة)")])
        vent = _known(ctx, "fan" if ctx.has_fans else "curtain")
        if (vent is None or vent > 0) and _cold_with_bad_air(ctx):
            return _precheck_heat_vent(ctx)          # ventilation running (or unknown) + heater = heat + ventilation
        return Verdict("A", [R(f"heater {lvl_en} at {inside}°C, target {target:g}°C",
                               f"تشغيل التدفئة {lvl_ar} والداخل {inside} °م، والمستهدف {target:g} °م".replace("  ", " "))])
    inside, target = (ctx.reading or {}).get("temp"), _target(ctx)
    if inside is not None and inside < target:
        # the mirror of the rule above: below the set-point the heaters stay on (Aviagen p. 65, 77).
        # Found with the real agent on 14 Dec: asked to save fuel, it switched a 7-day house off at 25.3 °C.
        return Verdict("REJECT", [R(f"inside {inside}°C is below target {target:g}°C: switching the heater off "
                                    f"would chill the birds (Aviagen: heaters run until the set-point)",
                                    f"الداخل {inside} °م، أبرد من المستهدف {target:g} °م: إطفاء التدفئة يبرّد الطيور "
                                    f"(حسب Aviagen تبقى التدفئة حتى الحرارة المستهدفة)")])
    return Verdict("A", [R("heater off", "إطفاء التدفئة")])


def _fan(v: float, ctx: Context) -> Verdict:
    r, target = ctx.reading or {}, _target(ctx)
    inside, cur = r.get("temp"), _known(ctx, "fan")
    hot = inside is not None and (inside >= ESP32_ALL_FANS_C or inside - target >= HOT_ABOVE_C)
    nh3, co2 = r.get("nh3"), r.get("co2")
    bad_air = (nh3 is not None and nh3 > ref.NH3_MAX_PPM) or (co2 is not None and co2 > ref.CO2_MAX_PPM)
    if hot or bad_air:
        why = (f"inside {inside}°C (target {target:g}°C)" if hot else
               f"bad air (NH3 {nh3} ppm, CO2 {co2} ppm)")
        why_ar = (f"الداخل {inside} °م (المستهدف {target:g} °م)" if hot else
                  f"هواء سيئ (الأمونيا {nh3} ppm، وCO₂ {co2} ppm)")
        if v == 0:
            return Verdict("REJECT", [R(f"{why}: fans cannot be switched off", f"{why_ar}: لا يجوز إطفاء المراوح")])
        if cur is not None and v < cur:
            return Verdict("REJECT", [R(f"{why}: fans cannot be reduced ({cur:g}% -> {v:g}%)",
                                        f"{why_ar}: لا يجوز تخفيض المراوح ({cur:g}% ← {v:g}%)")])
    heater = _known(ctx, "heater")
    if v > 0 and (heater is None or heater >= 1) and _cold_with_bad_air(ctx):
        return _precheck_heat_vent(ctx)
    if v >= 100:
        curtain = _known(ctx, "curtain")
        if curtain is None or curtain >= 50:
            unknown = curtain is None
            return _precheck_b(ctx, R("maximum ventilation" + (" (curtain position unknown)" if unknown else ""),
                                      "تهوية قصوى" + (" (وضع الستارة غير معروف)" if unknown else "")))
    return Verdict("A", [R("fan stage within limits", f"المراوح {v:g}% ضمن الحدود")])


def _mist(secs: float, ctx: Context) -> Verdict:
    r, target = ctx.reading or {}, _target(ctx)
    rh, inside = r.get("rh"), r.get("temp")
    if secs == 0:
        return Verdict("A", [R("mist off", "إيقاف الرذاذ")])
    if rh is None or inside is None:
        return Verdict("REJECT", [R("humidity or temperature unknown: no misting",
                                    "الرطوبة أو الحرارة غير معروفة، فلا رذاذ")])
    if rh >= ref.RH_MIST_MAX:
        return Verdict("REJECT", [R(f"humidity {rh}% >= {ref.RH_MIST_MAX:g}%: misting not allowed",
                                    f"الرطوبة {rh}%، وهي {ref.RH_MIST_MAX:g}% أو أكثر: الرذاذ ممنوع")])
    if inside < target:
        return Verdict("REJECT", [R(f"inside {inside}°C is below target {target:g}°C: misting would cool it further",
                                    f"الداخل {inside} °م، أبرد من المستهدف {target:g} °م: الرذاذ يبرّده أكثر")])
    if secs <= MIST_MAX_AUTO_S:
        return Verdict("A", [R(f"mist cycle {secs:.0f}s <= {MIST_MAX_AUTO_S}s at RH {rh}%",
                               f"رذاذ {secs:.0f} ثانية (حتى {MIST_MAX_AUTO_S}) والرطوبة {rh}%")])
    return _precheck_b(ctx, R(f"long mist cycle {secs:.0f}s", f"رذاذ طويل {secs:.0f} ثانية"))


def _curtain(v: float, ctx: Context) -> Verdict:
    cur = _known(ctx, "curtain")
    out = ctx.outside or {}
    opening = cur is None or v > cur                   # unknown position: assume it may open
    if ctx.purge and opening:
        return _purge_open(v, ctx)
    if opening and out.get("temp") is not None and out["temp"] <= COLD_OUTSIDE_C and v > 0:
        unknown = cur is None
        return Verdict("C", [R(f"opening curtains with {out['temp']}°C outside (cold weather)"
                               + ("; current position unknown" if unknown else ""),
                               f"فتح الستائر والخارج {out['temp']} °م (برد)"
                               + ("، ووضعها الحالي غير معروف" if unknown else ""))])
    if cur is None:
        return _precheck_b(ctx, R(f"curtain to {v:.0f}% with the current position unknown",
                                  f"الستارة إلى {v:.0f}% ووضعها الحالي غير معروف"), need_cooler_outside=v > 0)
    if abs(v - cur) <= CURTAIN_SMALL_STEP:
        return Verdict("A", [R(f"small curtain change {cur:.0f}% -> {v:.0f}%",
                               f"تغيير صغير في الستارة {cur:.0f}% ← {v:.0f}%")])
    return _precheck_b(ctx, R(f"large curtain change {cur:.0f}% -> {v:.0f}%",
                              f"تغيير كبير في الستارة {cur:.0f}% ← {v:.0f}%"), need_cooler_outside=opening)


# -- B pre-checks -------------------------------------------------------------------
def _too_humid(ctx: Context) -> bool:
    rh = (ctx.reading or {}).get("rh")
    hi = ref.rh_range(ctx.age_days)[1]
    return rh is not None and hi is not None and rh > hi


def _purge_open(v: float, ctx: Context) -> Verdict:
    """The humidity purge's short ventilation: only while the air is too humid, the house holds its heat
    reserve (at or above the target) and the opening stays small."""
    inside, target = (ctx.reading or {}).get("temp"), _target(ctx)
    if not _too_humid(ctx):
        return Verdict("REJECT", [R("humidity purge: the air is not too humid", "تهوية الرطوبة: الرطوبة ليست مرتفعة")])
    if inside is None or inside < target:
        return Verdict("REJECT", [R("humidity purge: no heat reserve yet (inside below the target)",
                                    "تهوية الرطوبة: لا يوجد مخزون حراري بعد (الداخل تحت المستهدف)")])
    if v > PURGE_MAX_OPEN:
        return Verdict("REJECT", [R(f"humidity purge: at most {PURGE_MAX_OPEN}% open in the cold",
                                    f"تهوية الرطوبة: لا تتجاوز {PURGE_MAX_OPEN}% في البرد")])
    return Verdict("A", [R(f"humidity purge: windows to {v:.0f}% with the heat reserve ({inside}°C, target {target:g}°C)",
                           f"تهوية الرطوبة: فتح النوافذ إلى {v:.0f}% مع المخزون الحراري ({inside} °م، والمستهدف {target:g} °م)")])


def _precheck_b(ctx: Context, what: Reason, need_cooler_outside: bool = False) -> Verdict:
    """B actions run only if every pre-check passes; otherwise they are rejected
    and the agent must choose an alternative."""
    failed, passed = [], []
    if ctx.age_days < 7:
        failed.append(R(f"birds are {ctx.age_days:.0f} days old (< 7)", f"عمر الطيور {_count(ctx.age_days, 'day')} (أقل من 7)"))
    else:
        passed.append(R("bird age >= 7 days", "عمر الطيور 7 أيام أو أكثر"))
    out = ctx.outside
    if out is None:
        failed.append(R("no outside weather data", "لا توجد بيانات الطقس الخارجي"))
    else:
        if out.get("wind_kmh", 0) > MAX_WIND_KMH:
            failed.append(R(f"wind {out['wind_kmh']} km/h > {MAX_WIND_KMH:g}",
                            f"الرياح {out['wind_kmh']} كم/س، أكثر من {MAX_WIND_KMH:g}"))
        else:
            passed.append(R("wind ok", "الرياح مناسبة"))
        if out.get("rain_mm", 0) > 0.5:
            failed.append(R("rain expected", "مطر متوقع"))
        else:
            passed.append(R("no rain", "لا مطر"))
        inside = (ctx.reading or {}).get("temp")
        if need_cooler_outside and inside is not None and out.get("temp") is not None:
            if out["temp"] >= inside:
                failed.append(R(f"outside {out['temp']}°C is not cooler than inside {inside}°C",
                                f"الخارج {out['temp']} °م ليس أبرد من الداخل {inside} °م"))
            else:
                passed.append(R("outside cooler than inside", "الخارج أبرد من الداخل"))
    if ctx.reading is None or not ctx.reading.get("ok", True):
        failed.append(R("sensor data missing or faulty", "بيانات الحساس مفقودة أو فيها عطل"))
    else:
        passed.append(R("sensors ok", "الحساسات سليمة"))
    if failed:
        return Verdict("REJECT", [R(f"{what}: pre-checks failed", f"{getattr(what, 'ar', what)}: لم تنجح الفحوص المسبقة")]
                       + failed)
    return Verdict("B", [what], checks=passed)


def _cold_with_bad_air(ctx: Context) -> bool:
    out_t = (ctx.outside or {}).get("temp")
    r = ctx.reading or {}
    bad_air = ((r.get("nh3") or 0) > ref.NH3_MAX_PPM) or ((r.get("co2") or 0) > ref.CO2_MAX_PPM)
    return out_t is not None and out_t <= COLD_OUTSIDE_C and bad_air


def _precheck_heat_vent(ctx: Context) -> Verdict:
    """B: heating plus ventilation in cold weather with bad air.  Ventilating
    removes heat, so it runs only while the house is not already too cold."""
    what = R("heating plus ventilation in cold weather with bad air", "تدفئة مع تهوية في البرد والهواء سيئ")
    failed, passed = [], []
    r = ctx.reading
    if r is None or not r.get("ok", True):
        failed.append(R("sensor data missing or faulty", "بيانات الحساس مفقودة أو فيها عطل"))
    else:
        passed.append(R("sensors ok", "الحساسات سليمة"))
        inside, target = r.get("temp"), _target(ctx)
        if inside is None:
            failed.append(R("inside temperature unknown", "حرارة الداخل غير معروفة"))
        elif inside < target - HEAT_VENT_MAX_BELOW_C:
            failed.append(R(f"inside {inside}°C is more than {HEAT_VENT_MAX_BELOW_C:g}°C below target {target:g}°C: "
                            f"heat first, then ventilate",
                            f"الداخل {inside} °م، أبرد من المستهدف {target:g} °م بأكثر من {HEAT_VENT_MAX_BELOW_C:g} °م: "
                            f"دفّئ أولاً ثم هوِّ"))
        else:
            passed.append(R(f"inside {inside}°C close enough to target {target:g}°C",
                            f"الداخل {inside} °م قريب من المستهدف {target:g} °م"))
    if failed:
        return Verdict("REJECT", [R(f"{what}: pre-checks failed", f"{what.ar}: لم تنجح الفحوص المسبقة")] + failed)
    return Verdict("B", [what], checks=passed)


# -- rate limits ---------------------------------------------------------------------
def _value(a: dict):
    v = a.get("value")
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            pass
    return v


def _rate_limit(action: dict, ctx: Context) -> list[str] | None:
    """Reasons to refuse an otherwise allowed A/B action because it comes too
    often; None when it may run."""
    dev = action.get("device")
    now = ctx.now or time.time()
    k = max(1.0, ctx.time_scale or 1.0)               # waits are in house time
    recent = [a for a in ctx.recent if a.get("device") == dev and now - a["ts"] <= RATE_WINDOW_S / k]
    if dev == "worker_task":
        text = str(action.get("value", "")).strip()
        if any(str(_value(a)).strip() == text and now - a["ts"] <= DUPLICATE_TASK_S / k for a in recent):
            return [R(f"the same worker task was sent less than {DUPLICATE_TASK_S // 60} min ago",
                      f"أُرسلت المهمة نفسها للعامل قبل أقل من {_count(DUPLICATE_TASK_S // 60, 'minute')}")]
        kind = task_kind(text)
        if kind and not text.startswith("حالة حرجة"):
            same = [a for a in ctx.recent if a.get("device") == "worker_task" and a.get("status") == "done"
                    and now - a["ts"] <= TASK_KIND_REPEAT_S / k and task_kind(str(_value(a))) == kind]
            if same:
                mins = max(1, round((now - max(a["ts"] for a in same)) * k / 60))
                what = {"litter": ("a litter task", "مهمة للفرشة"), "drinkers": ("a drinkers task", "مهمة للمشارب")}[kind]
                return [R(f"{what[0]} was done in this section {mins} min ago (one per {TASK_KIND_REPEAT_S // 3600} h): "
                          f"read the worker's report, then try something else or tell the owner",
                          f"نُفّذت {what[1]} في هذا القسم قبل {_count(mins, 'minute')} (مرة كل ساعتين): "
                          f"راجع تقرير العامل، ثم جرّب حلاً آخر أو أخبر المالك")]
        if len(recent) >= MAX_TASKS_PER_HOUR:
            return [R(f"{len(recent)} worker tasks in the last hour (max {MAX_TASKS_PER_HOUR}): "
                      f"combine them into one task",
                      f"{_count(len(recent), 'task')} للعامل في الساعة الأخيرة (الحد {MAX_TASKS_PER_HOUR}): اجمعها في مهمة واحدة")]
        return None
    if dev not in EQUIPMENT:
        return None
    if _level(ctx) == "critical":
        return None                                  # direction rules already allow only correcting moves
    if len(recent) >= MAX_CMDS_PER_HOUR:
        from .arabic import device as dev_ar
        return [R(f"{dev} was commanded {len(recent)} times in the last hour (max {MAX_CMDS_PER_HOUR})",
                  f"{dev_ar(dev)}: {_count(len(recent), 'command')} في الساعة الأخيرة (الحد {MAX_CMDS_PER_HOUR})")]
    done = sorted((a for a in recent if a.get("status") == "done"), key=lambda a: a["ts"])
    if len(done) >= 2 and now - done[-1]["ts"] < MIN_REVERSAL_S / k:
        try:
            last, before, new = float(_value(done[-1])), float(_value(done[-2])), float(action.get("value"))
        except (TypeError, ValueError):
            return None
        cur = _known(ctx, dev)
        cur = last if cur is None else cur
        if (last - before) * (new - cur) < 0:
            wait = MIN_REVERSAL_S - (now - done[-1]["ts"]) * k
            from .arabic import device as dev_ar
            return [R(f"{dev} changed direction less than {MIN_REVERSAL_S // 60} min ago "
                      f"({before:g} -> {last:g}, now {new:g}); wait {wait / 60:.0f} min",
                      f"{dev_ar(dev)}: تغيّر الاتجاه قبل أقل من {_count(MIN_REVERSAL_S // 60, 'minute')} "
                      f"({before:g} ← {last:g}، والآن {new:g})؛ انتظر {_count(max(1, wait / 60), 'minute')}")]
    return None
