"""The rulebook: one worked example for every rule of the rules engine.

The same list drives the tests (tests/test_rules.py checks that classify()
gives the expected category for each example) and docs/rules.md, which is
generated from it with the categories and reasons the engine really returns:

    python -m flockguard.rulebook > ../docs/rules.md

So the document cannot drift from the code: a test fails if it is stale.
"""
from __future__ import annotations

import time
from dataclasses import replace, dataclass, field

from . import arabic as ar
from . import reference as ref
from . import safety as S
from .safety import Context, classify

NOW = 1_800_000_000.0
OK_OUT = {"temp": 22, "wind_kmh": 10, "rain_mm": 0}      # mild weather, outside cooler than a warm house
HOT_OUT = {"temp": 34, "wind_kmh": 10, "rain_mm": 0}
COLD_OUT = {"temp": 5, "wind_kmh": 10, "rain_mm": 0}
T = 22.0                                                  # target used in the examples (°C)


def R(**kw) -> dict:
    """A healthy reading with normal values, changed by kw."""
    return {"temp": T, "rh": 60, "co2": 1500, "nh3": 8, "ok": True, **kw}


def ctx(reading="default", devices=None, outside=OK_OUT, age=21, recent=None, target=T, purge=False) -> Context:
    return Context(reading=R() if reading == "default" else reading, age_days=age, outside=outside,
                   devices={"fan": 30, "heater": 0, "curtain": 20} if devices is None else devices,
                   target_temp=target, recent=recent or [], now=NOW, purge=purge)


def done(device, value, minutes_ago, status="done"):
    return {"ts": NOW - minutes_ago * 60, "device": device, "value": value, "status": status}


@dataclass
class Case:
    group: str
    rule: str                 # the rule in Arabic (for docs/rules.md)
    situation: str            # the situation in Arabic
    action: dict
    context: Context
    expected: str             # A, B, C or REJECT
    tags: list[str] = field(default_factory=list)


def a(device, value):
    return {"section": "1", "device": device, "value": value, "reason": "example"}


CASES: list[Case] = [
    # -- 1. safety checks before the category -------------------------------------------
    Case("1", "لا قراءة = لا أوامر للمعدات", "لا توجد أي قراءة للقسم", a("fan", 60), ctx(reading=None), "REJECT"),
    Case("1", "عطل حساس = لا أوامر للمعدات", "القراءة ok=false (أو العقدة ساكتة أكثر من 3 دقائق)",
         a("heater", 1), ctx(reading=R(ok=False)), "REJECT"),
    Case("1", "الصفارة والمهام مسموحة حتى مع العطل", "عطل حساس", a("alarm", 1), ctx(reading=R(ok=False)), "A"),
    Case("1", "مهمة العامل مسموحة حتى مع العطل", "عطل حساس", a("worker_task", "افحص الحساس"),
         ctx(reading=R(ok=False)), "A"),
    Case("1", "جهاز غير معروف", "—", a("launch_rocket", 1), ctx(), "REJECT"),
    Case("1", "حدود الأمان ثابتة ولا يغيّرها الوكيل", "—", a("set_limits", {"nh3_max": 40}), ctx(), "REJECT"),
    Case("1", "قيمة خارج المدى", "مروحة 150%", a("fan", 150), ctx(), "REJECT"),
    # -- 2. heater --------------------------------------------------------------------------
    Case("2", "التدفئة ضمن الحدود = A", f"الداخل 20 °م، المستهدف {T:g}", a("heater", 1), ctx(R(temp=20)), "A"),
    Case("2", "لا تدفئة والداخل أحر من المستهدف", f"الداخل 24 °م، المستهدف {T:g}",
         a("heater", 1), ctx(R(temp=24)), "REJECT"),
    Case("2", "التدفئة فوق المستهدف ولو قليلاً = REJECT", f"الداخل 22.5 °م، المستهدف {T:g} (Aviagen ص 65 و77: تنطفئ التدفئة عند المستهدف)",
         a("heater", 1), ctx(R(temp=22.5)), "REJECT"),
    Case("2", "التدفئة عند المستهدف تماماً = A", f"الداخل {T:g} °م، المستهدف {T:g}",
         a("heater", 1), ctx(R(temp=T)), "A"),
    Case("2", "الدفاية درجة واحدة كل مرة", f"الداخل 20 °م، المستهدف {T:g}، الدفاية على 0 والمطلوب 2",
         a("heater", 2), ctx(R(temp=20)), "REJECT"),
    Case("2", "برد حرج: يُسمح بالقفز بالدفاية", f"الداخل {T - 7:g} °م (أبرد من المستهدف بـ 7)، من 0 إلى 3",
         a("heater", 3), ctx(R(temp=T - 7)), "A"),
    Case("2", "إطفاء التدفئة فوق المستهدف = A", "الداخل 30 °م", a("heater", 0), ctx(R(temp=30)), "A"),
    Case("2", "إطفاء التدفئة تحت المستهدف = مرفوض (يبرّد الطيور)", f"الداخل 20 °م، المستهدف {T:g}",
         a("heater", 0), ctx(R(temp=20)), "REJECT"),
    Case("2", "التدفئة مع التهوية في البرد مع هواء سيئ = B", "الخارج 5 °م، أمونيا 28، المروحة تعمل، الداخل 20",
         a("heater", 1), ctx(R(temp=20, nh3=28), devices={"fan": 30, "heater": 0, "curtain": 20}, outside=COLD_OUT), "B"),
    Case("2", "…ومرفوضة إذا الداخل أبرد من المستهدف بأكثر من 3 °م (دفّئ أولاً)",
         "الخارج 5 °م، أمونيا 28، المروحة تعمل، الداخل 17", a("heater", 1),
         ctx(R(temp=17, nh3=28), devices={"fan": 30, "heater": 0, "curtain": 20}, outside=COLD_OUT), "REJECT"),
    Case("2", "وضع المروحة غير معروف في البرد مع هواء سيئ = نعامله كأنها تعمل (B)",
         "الخارج 5 °م، أمونيا 28، وضع المروحة غير معروف", a("heater", 1),
         ctx(R(temp=20, nh3=28), devices={}, outside=COLD_OUT), "B"),
    # -- 3. fans ------------------------------------------------------------------------------
    Case("2", "رفع الدفاية مستوى ضمن الحدود = A", "الداخل 20 °م، الدفاية على المستوى 1", a("heater", 2),
         ctx(R(temp=20), devices={"fan": 30, "heater": 1, "curtain": 20}), "A"),
    Case("2", "خفض الدفاية مستوى فوق المستهدف = A (حتى لو الحرارة فوق المستهدف)", "الداخل 24 °م، الدفاية على المستوى 3",
         a("heater", 1), ctx(R(temp=24), devices={"fan": 30, "heater": 3, "curtain": 20}), "A"),
    Case("2", "لا رفع للدفاية فوق المستهدف", "الداخل 24 °م، الدفاية على المستوى 1", a("heater", 2),
         ctx(R(temp=24), devices={"fan": 30, "heater": 1, "curtain": 20}), "REJECT"),
    Case("2", "لا خفض للدفاية والحرارة تحت الحد الطبيعي", "الداخل 19 °م، الدفاية على المستوى 3", a("heater", 1),
         ctx(R(temp=19), devices={"fan": 30, "heater": 3, "curtain": 20}), "REJECT"),
    Case("2", "مستوى الدفاية من 0 إلى 3 فقط", "الداخل 20 °م", a("heater", 4), ctx(R(temp=20)), "REJECT"),
    Case("3", "عنبر بلا مراوح: أي أمر للمراوح مرفوض، والتهوية بالنوافذ", "تصميم بلا مراوح", a("fan", 60),
         replace(ctx(), has_fans=False), "REJECT"),
    Case("3", "درجة مروحة ضمن الحدود = A", "حالة عادية", a("fan", 60), ctx(), "A"),
    Case("3", "لا تخفيض للمراوح في الحر", f"الداخل 26 °م (المستهدف {T:g} + 4)، المروحة 80%",
         a("fan", 40), ctx(R(temp=26), devices={"fan": 80, "heater": 0, "curtain": 20}), "REJECT"),
    Case("3", "لا إطفاء للمراوح في الحر حتى لو وضعها غير معروف", "الداخل 26 °م، وضع المروحة غير معروف",
         a("fan", 0), ctx(R(temp=26), devices={}), "REJECT"),
    Case("3", "من 35 °م لا تخفيض للمراوح (مثل ESP32)", "الداخل 35 °م والمستهدف 33", a("fan", 50),
         ctx(R(temp=35), devices={"fan": 100, "heater": 0, "curtain": 20}, target=33), "REJECT"),
    Case("3", "لا تخفيض للمراوح مع أمونيا فوق الحد", "أمونيا 25 ppm، المروحة 60%", a("fan", 30),
         ctx(R(nh3=25), devices={"fan": 60, "heater": 0, "curtain": 20}), "REJECT"),
    Case("3", "رفع المراوح في الحر مسموح", "الداخل 26 °م، المروحة 40%", a("fan", 80),
         ctx(R(temp=26), devices={"fan": 40, "heater": 0, "curtain": 20}), "A"),
    Case("3", "تهوية قصوى (مراوح 100% والستارة ≥ 50%) = B", "الستارة 60%، الطقس مناسب", a("fan", 100),
         ctx(devices={"fan": 60, "heater": 0, "curtain": 60}), "B"),
    Case("3", "تهوية قصوى ووضع الستارة غير معروف = فحوص B", "وضع الستارة غير معروف، صيصان عمر 3 أيام",
         a("fan", 100), ctx(devices={"fan": 60, "heater": 0}, age=3), "REJECT"),
    Case("3", "رفع المروحة مع التدفئة في البرد مع هواء سيئ = B", "الخارج 5 °م، أمونيا 28، التدفئة تعمل",
         a("fan", 40), ctx(R(temp=20, nh3=28), devices={"fan": 20, "heater": 1, "curtain": 20}, outside=COLD_OUT), "B"),
    # -- 4. mist --------------------------------------------------------------------------------
    Case("4", "رذاذ حتى دقيقتين تحت 70% رطوبة = A", "رطوبة 60%، الداخل 26 °م", a("mist", 120),
         ctx(R(temp=26)), "A"),
    Case("4", "لا رذاذ من 70% رطوبة", "رطوبة 75%", a("mist", 60), ctx(R(temp=26, rh=75)), "REJECT"),
    Case("4", "لا رذاذ والداخل أبرد من المستهدف", "الداخل 20 °م، المستهدف 22", a("mist", 60),
         ctx(R(temp=20)), "REJECT"),
    Case("4", "لا رذاذ إذا الحرارة أو الرطوبة غير معروفة", "القراءة بلا رطوبة", a("mist", 60),
         ctx({"temp": 26, "ok": True}), "REJECT"),
    Case("4", "رذاذ أطول من دقيقتين وحتى 300 ث = B", "رطوبة 60%، الداخل 26 °م", a("mist", 240),
         ctx(R(temp=26)), "B"),
    Case("4", "أكثر من 300 ث مرفوض (حد ESP32)", "رطوبة 60%، الداخل 26 °م", a("mist", 400),
         ctx(R(temp=26)), "REJECT"),
    # -- 5. curtains ---------------------------------------------------------------------------
    Case("5", "تغيير صغير في الستارة (≤ 20%) = A", "الستارة 20%", a("curtain", 35), ctx(), "A"),
    Case("5", "فتح واسع نهاراً والخارج أبرد = B", "الستارة 20%، الداخل 30، الخارج 22", a("curtain", 80),
         ctx(R(temp=30)), "B"),
    Case("5", "فتح واسع والخارج أحر = مرفوض (يختار الوكيل بديلاً)", "الداخل 30، الخارج 34", a("curtain", 80),
         ctx(R(temp=30), outside=HOT_OUT), "REJECT"),
    Case("5", "فتح واسع مع رياح قوية = مرفوض", "رياح 50 كم/س", a("curtain", 80),
         ctx(R(temp=30), outside={"temp": 22, "wind_kmh": 50, "rain_mm": 0}), "REJECT"),
    Case("5", "فتح واسع مع صيصان أقل من 7 أيام = مرفوض", "عمر 3 أيام", a("curtain", 80),
         ctx(R(temp=30), age=3), "REJECT"),
    Case("5", "فتح الستائر في البرد = C (موافقة المالك)", "الخارج 5 °م", a("curtain", 30),
         ctx(outside=COLD_OUT), "C"),
    Case("5", "وضع الستارة غير معروف: لا يُعتبر «تغييراً صغيراً»", "الوضع غير معروف، الخارج أحر",
         a("curtain", 25), ctx(R(temp=30), devices={}, outside=HOT_OUT), "REJECT"),
    Case("5", "12 °م في الخارج تُعدّ برداً: فتح الستائر = C", "الخارج 12 °م بالضبط، الصيصان 7 أيام", a("curtain", 60),
         ctx(R(temp=T + 1), devices={"heater": 1, "curtain": 5}, outside={"temp": 12, "wind_kmh": 10, "rain_mm": 0}, age=7), "C"),
    Case("5", "وضع الستارة غير معروف في البرد = C", "الوضع غير معروف، الخارج 5 °م", a("curtain", 25),
         ctx(devices={}, outside=COLD_OUT), "C"),
    # -- humidity purge: the gateway's own fixed code (source "purge"), never the agent ----------------
    Case("2", "تهوية الرطوبة (البوابة فقط): رفع الدفاية فوق المستهدف حتى +2 °م لتخزين حرارة = A",
         f"عمر 10 أيام، الرطوبة 82%، الداخل {T + 0.5:g} °م", a("heater", 1),
         ctx(R(temp=T + 0.5, rh=82), devices={"heater": 0, "curtain": 5}, age=10, purge=True), "A"),
    Case("2", "الوكيل لا يرفع الدفاية فوق المستهدف، حتى مع الرطوبة العالية",
         f"نفس الحالة، الطلب من الوكيل", a("heater", 1),
         ctx(R(temp=T + 0.5, rh=82), devices={"heater": 0, "curtain": 5}, age=10), "REJECT"),
    Case("2", "تهوية الرطوبة: لا رفع للدفاية فوق المستهدف + 2 °م",
         f"الرطوبة 82%، الداخل {T + 2.2:g} °م", a("heater", 2),
         ctx(R(temp=T + 2.2, rh=82), devices={"heater": 1, "curtain": 5}, age=10, purge=True), "REJECT"),
    Case("5", "تهوية الرطوبة (البوابة فقط) في البرد مع مخزون حراري، حتى 30% = A",
         f"الخارج 5 °م، الرطوبة 82%، الداخل {T + 1.2:g} °م", a("curtain", 25),
         ctx(R(temp=T + 1.2, rh=82), devices={"heater": 2, "curtain": 5}, outside=COLD_OUT, age=10, purge=True), "A"),
    Case("5", "تهوية الرطوبة بلا مخزون حراري (الداخل تحت المستهدف) = مرفوض",
         f"الخارج 5 °م، الرطوبة 82%، الداخل {T - 0.5:g} °م", a("curtain", 25),
         ctx(R(temp=T - 0.5, rh=82), devices={"heater": 2, "curtain": 5}, outside=COLD_OUT, age=10, purge=True), "REJECT"),
    Case("5", "تهوية الرطوبة: إعادة النوافذ إلى الحد الأدنى مسموحة حتى مع عطل الحساس = A",
         "النوافذ 25%، الحساس معطّل", a("curtain", 5),
         ctx(R(ok=False), devices={"heater": 2, "curtain": 25}, outside=COLD_OUT, age=10, purge=True), "A"),
    Case("5", "تهوية الرطوبة لا تتجاوز 30% في البرد",
         f"الخارج 5 °م، الرطوبة 82%، الداخل {T + 1.2:g} °م", a("curtain", 50),
         ctx(R(temp=T + 1.2, rh=82), devices={"heater": 2, "curtain": 5}, outside=COLD_OUT, age=10, purge=True), "REJECT"),
    # -- 6. always C -------------------------------------------------------------------------
    Case("6", "تغيير مواعيد العلف = C", "—", a("feed_schedule", "05:00 و17:00"), ctx(), "C"),
    Case("6", "إبلاغ الطبيب البيطري = C", "—", a("notify_vet", "انخفاض الماء في القسم 1"), ctx(), "C"),
    Case("6", "تعديل الحرارة المستهدفة = C", "—", a("set_target_temp", 30), ctx(), "C"),
    Case("6", "حرارة مستهدفة خارج 18–34 °م = مرفوض", "—", a("set_target_temp", 40), ctx(), "REJECT"),
    Case("6", "حرارة مستهدفة أقل من هدف الدليل لعمر الفوج بأكثر من 3 °م = مرفوض (المالك قال عمراً خطأ)",
         "عمر الفوج 7 أيام، هدف الدليل 26.7 °م", a("set_target_temp", 22), ctx(age=7, target=None), "REJECT"),
    Case("6", "رفع الحرارة المستهدفة فوق هدف الدليل (تحضير فوج جديد) = C", "عمر الفوج 7 أيام",
         a("set_target_temp", 30), ctx(age=7, target=None), "C"),
    Case("6", "عزل القسم = C (مهمة للعامل بعد الموافقة)", "—", a("isolate_section", 1), ctx(), "C"),
    # -- 7. rate limits -----------------------------------------------------------------------
    Case("7", "لا عكس اتجاه جهاز خلال 5 دقائق من آخر تغيير", "المروحة 30→70 قبل دقيقتين، والآن 40",
         a("fan", 40), ctx(devices={"fan": 70, "heater": 0, "curtain": 20},
                           recent=[done("fan", 30, 20), done("fan", 70, 2)]), "REJECT"),
    Case("7", "نفس الاتجاه مسموح", "المروحة 30→70 قبل دقيقتين، والآن 90", a("fan", 90),
         ctx(devices={"fan": 70, "heater": 0, "curtain": 20}, recent=[done("fan", 30, 20), done("fan", 70, 2)]), "A"),
    Case("7", "العكس مسموح بعد 5 دقائق", "المروحة 30→70 قبل 6 دقائق، والآن 40", a("fan", 40),
         ctx(devices={"fan": 70, "heater": 0, "curtain": 20}, recent=[done("fan", 30, 20), done("fan", 70, 6)]), "A"),
    Case("7", "التدفئة تشغيل/إطفاء/تشغيل خلال 5 دقائق مرفوض (حماية المرحّل)", "أُطفئت قبل دقيقة بعد تشغيل",
         a("heater", 1), ctx(R(temp=20), devices={"fan": 30, "heater": 0, "curtain": 20},
                            recent=[done("heater", 1, 10), done("heater", 0, 1)]), "REJECT"),
    Case("7", f"أكثر من {S.MAX_CMDS_PER_HOUR} أمراً للجهاز في الساعة مرفوض", "12 أمراً للمروحة خلال الساعة",
         a("fan", 50), ctx(recent=[done("fan", 30 + i, 60 - 5 * i) for i in range(12)]), "REJECT"),
    Case("7", "في الحالة الحرجة لا تُطبَّق حدود التكرار (الاتجاه الصحيح فقط مسموح أصلاً)",
         "الداخل 29 °م (+7)، المروحة 30→70 قبل دقيقتين، والآن 100", a("fan", 100),
         ctx(R(temp=29), devices={"fan": 70, "heater": 0, "curtain": 60},
             recent=[done("fan", 90, 20), done("fan", 70, 2)]), "B"),
    Case("7", "نفس مهمة العامل خلال 30 دقيقة = مكررة", "أُرسلت قبل 10 دقائق",
         a("worker_task", "افحص المشارب"), ctx(recent=[done("worker_task", "افحص المشارب", 10)]), "REJECT"),
    Case("7", f"أكثر من {S.MAX_TASKS_PER_HOUR} مهام للعامل في الساعة مرفوض", "6 مهام مختلفة خلال الساعة",
         a("worker_task", "مهمة جديدة"), ctx(recent=[done("worker_task", f"مهمة {i}", 55 - 9 * i) for i in range(6)]),
         "REJECT"),
]

GROUPS = {"1": "فحوص قبل أي شيء", "2": "التدفئة", "3": "المراوح", "4": "الرذاذ", "5": "الستائر",
          "6": "الفئة C دائماً", "7": "حدود التكرار"}

CONSTANTS = [
    ("CURTAIN_SMALL_STEP", S.CURTAIN_SMALL_STEP, "%", "أقصى تغيير في الستارة يُعتبر «صغيراً» (A)"),
    ("MIST_MAX_AUTO_S", S.MIST_MAX_AUTO_S, "ث", "رذاذ حتى هذا الطول = A"),
    ("MIST_MAX_S", S.MIST_MAX_S, "ث", "أقصى رذاذ (حد ESP32 الثابت)"),
    ("RH_MIST_MAX", ref.RH_MIST_MAX, "%", "لا رذاذ من هذه الرطوبة (ESP32 يرفض من 80%)"),
    ("COLD_OUTSIDE_C", S.COLD_OUTSIDE_C, "°م", "عندها وتحتها: فتح الستائر = C"),
    ("MAX_WIND_KMH", S.MAX_WIND_KMH, "كم/س", "فحص B: أقصى رياح"),
    ("HEAT_VENT_MAX_BELOW_C", S.HEAT_VENT_MAX_BELOW_C, "°م", "تدفئة + تهوية (B) فقط إذا الداخل ≥ المستهدف ناقص هذا"),
    ("HEATER_MAX_ABOVE_C", S.HEATER_MAX_ABOVE_C, "°م", "لا تدفئة إذا الداخل > المستهدف زائد هذا (Aviagen ص 65 و77)"),
    ("HOT_ABOVE_C", S.HOT_ABOVE_C, "°م", "الداخل ≥ المستهدف زائد هذا = حر: لا تخفيض للمراوح"),
    ("ESP32_ALL_FANS_C", S.ESP32_ALL_FANS_C, "°م", "من هنا ESP32 يشغّل كل المراوح: لا تخفيض"),
    ("NH3_MAX_PPM", ref.NH3_MAX_PPM, "ppm", "Aviagen الجدول 6.1: فوقها لا تخفيض للمراوح"),
    ("CO2_MAX_PPM", ref.CO2_MAX_PPM, "ppm", "Aviagen الجدول 6.1: فوقها لا تخفيض للمراوح"),
    ("MIN_REVERSAL_S", S.MIN_REVERSAL_S, "ث", "لا عكس اتجاه جهاز قبل هذه المدة من آخر تغيير"),
    ("MAX_CMDS_PER_HOUR", S.MAX_CMDS_PER_HOUR, "", "أقصى أوامر لكل جهاز وقسم في الساعة"),
    ("MAX_TASKS_PER_HOUR", S.MAX_TASKS_PER_HOUR, "", "أقصى مهام للعامل لكل قسم في الساعة"),
    ("DUPLICATE_TASK_S", S.DUPLICATE_TASK_S, "ث", "نفس نص المهمة خلال هذه المدة = مكررة"),
]


def _val(v) -> str:
    return str(v) if not isinstance(v, dict) else ", ".join(f"{k}={x}" for k, x in v.items())


def markdown() -> str:
    out = ["# قواعد الوكيل الثابتة (محرك القواعد)", "",
           "> **هذا الملف مولَّد آلياً** من `gateway/flockguard/rulebook.py` بالأمر "
           "`python -m flockguard.rulebook > ../docs/rules.md`. لا تعدّله يدوياً: الاختبار "
           "`test_rules_doc_is_up_to_date` يفشل إذا اختلف عن الكود.", "",
           "الوكيل (نموذج اللغة) **يقترح** فقط. محرك القواعد في `safety.py` هو الذي **يقرّر** الفئة، وهو كود ثابت "
           "لا يعتمد على النموذج:", "",
           "| الفئة | المعنى |", "|---|---|",
           "| **A** | يُنفَّذ فوراً ويُسجَّل مع السبب |",
           "| **B** | يُنفَّذ فقط إذا نجحت كل الفحوص المسبقة (عمر الطيور، الخارج مقابل الداخل، الرياح والمطر، الحساسات) |",
           "| **C** | ينتظر موافقة المالك على تيليجرام (30 دقيقة). عند الموافقة تُفحص القواعد **من جديد** بظروف تلك اللحظة |",
           "| **REJECT** | لا يُنفَّذ، ويرجع السبب للوكيل ليختار بديلاً |", "",
           "**ترتيب الفحص:**",
           "1. قبل الفئة: قراءة حالية وسليمة، ولا إجراء «بالاتجاه الخطأ» يبعد العنبر عن الأمان، وضمن حدود ESP32.",
           "2. الفئة حسب الجدول 7 في المقترح.",
           "3. بعد الفئة، لـ A وB فقط: حدود التكرار (حماية المرحّلات والسيرفو من وكيل يتذبذب). لا تُطبَّق في الحالة الحرجة.",
           "4. وضع جهاز غير معروف يُعامَل «غير معروف»، لا صفراً.", "",
           "**لغة الأسباب:** كل سبب يرجعه المحرك له نصّان: إنجليزي للوكيل والسجلات، وعربي لكل ما يقرؤه الناس "
           "(طلب الموافقة، ورسائل المالك، واللوحة عبر `reasons_ar` في الأحداث). الجدول أدناه يعرض العربي.", "",
           "![مسار قرار محرك القواعد](diagrams/rules-01-pipeline.png)", "",
           "كل صف أدناه مثال حقيقي: الإجراء والحالة أُعطيا للمحرك، و**النتيجة والسبب هما ما أرجعه فعلاً**. "
           f"في الأمثلة الحرارة المستهدفة {T:g} °م (إلا إذا ذُكر غير ذلك)، والطقس معتدل (22 °م، رياح 10 كم/س)، "
           "والطيور بعمر 21 يوماً.", ""]
    for g, title in GROUPS.items():
        out += [f"## {g}. {title}", "", "| القاعدة | الحالة | الإجراء | النتيجة | السبب (كما يرجعه المحرك) |",
                "|---|---|---|---|---|"]
        for c in (c for c in CASES if c.group == g):
            v = classify(c.action, c.context)
            reasons = "؛ ".join(v.reasons_ar).replace("|", "/")
            out.append(f"| {c.rule} | {c.situation} | {ar.action(c.action['device'], _val(c.action['value']))} | "
                       f"**{v.category}** | {reasons} |")
        out.append("")
    out += ["## الثوابت", "", "| الاسم | القيمة | المعنى |", "|---|---|---|"]
    for name, val, unit, meaning in CONSTANTS:
        out.append(f"| `{name}` | {val:g} {unit} | {meaning} |".replace("  |", " |"))
    out += ["", "## ما يحدث بعد القرار", "",
            "- **A وB:** يُرسل الأمر إلى ESP32، ولا يُحسب منفّذاً إلا بعد تأكيده (`ack`) خلال 5 ثوانٍ. "
            "ESP32 يطبّق حدوده الثابتة أيضاً ويمكنه الرفض.",
            "- **C:** طلب موافقة على تيليجرام فيه الحالة والإجراء والسبب والأثر المتوقع. موافقة واحدة لإجراء واحد. "
            "عند الموافقة تُعاد الفحوص؛ إذا تغيّرت الظروف وصار الإجراء مرفوضاً لا يُنفَّذ، ويُبلَّغ المالك.",
            "- **انتهاء المهلة في حالة حرجة:** لا يُنفَّذ الإجراء المطلوب أبداً؛ فقط خطوات آمنة قابلة للتراجع "
            "(الصفارة، ومهمة للعامل، وتهوية أكثر إذا العنبر ليس بارداً، ورفع الدفاية درجة واحدة إذا كان بارداً)، "
            "وكلها تمرّ على هذا المحرك.",
            "- **تثبيت الحرارة (hold_step):** البوابة نفسها تحرّك الدفاية درجة واحدة نحو المستهدف إذا ابتعد القسم "
            "عنه أكثر من 0.5 °م، مرة كل 10 دقائق على الأكثر، وكل خطوة تمرّ على هذا المحرك.",
            "- **إغلاق النوافذ في البرد (window_close):** إذا برد القسم أكثر من 1.5 °م تحت المستهدف والنوافذ مفتوحة والهواء جيد (الأمونيا 15 ppm أو أقل، وCO₂ 3000 ppm أو أقل)، تغلقها البوابة نفسها خطوة صغيرة (20 نقطة على الأكثر) كل 10 دقائق حتى 5%، وكل خطوة تمرّ على هذا المحرك.",
            "- **كل قرار** يُسجَّل في `actions` و`events` مع الفئة والسبب (انظر `docs/database.md`).", ""]
    return "\n".join(out)


if __name__ == "__main__":
    print(markdown(), end="")
