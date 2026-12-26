"""Arabic wording for everything a person reads (owner, worker, dashboard).

The agent and the logs keep English; people get Arabic.  Rule reasons carry
both (safety.Reason), so nothing here translates free text."""
from __future__ import annotations

DEVICE = {
    "fan": "المراوح", "heater": "التدفئة", "mist": "الرذاذ", "curtain": "الستارة", "alarm": "الصفارة",
    "worker_task": "مهمة للعامل", "feed_schedule": "مواعيد العلف", "notify_vet": "إبلاغ الطبيب البيطري",
    "isolate_section": "عزل القسم", "set_target_temp": "الحرارة المستهدفة", "set_limits": "حدود الأمان",
}

# action status -> Arabic (same words as the dashboard's labels.js)
STATUS = {
    "done": "نُفّذ", "executing": "قيد التنفيذ", "waiting_approval": "ينتظر موافقتك",
    "rejected_by_rules": "رفضته القواعد", "rejected_by_owner": "رفضه المالك", "expired": "انتهت المهلة",
    "device_refused": "رفضه الجهاز", "device_no_ack": "لم يؤكّد الجهاز التنفيذ",
    "assigned": "بانتظار العامل", "replaced": "استُبدل بأمر أحدث", "cancelled": "أُلغي عند إعادة العرض",
}


def device(dev: str | None) -> str:
    return DEVICE.get(dev or "", dev or "—")


def status(st: str | None) -> str:
    return STATUS.get(st or "", st or "—")


def _n(v) -> str:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    return f"{x:g}"


def value(dev: str | None, v) -> str:
    """'fan', 60 -> '60%' ; 'heater', 1 -> 'تشغيل' ; 'mist', 90 -> '90 ثانية' ..."""
    on_off = {"1": "تشغيل", "0": "إيقاف"}
    if dev == "fan":
        return f"{_n(v)}%"
    if dev == "curtain":
        return f"فتح {_n(v)}%"
    if dev == "mist":
        return "إيقاف" if _n(v) == "0" else f"{_n(v)} ثانية"
    if dev == "heater":
        return "إيقاف" if _n(v) == "0" else f"تشغيل · المستوى {_n(v)}"
    if dev == "alarm":
        return on_off.get(_n(v), str(v))
    if dev == "isolate_section":
        return "إنهاء العزل" if _n(v) == "0" else "عزل"
    if dev == "set_target_temp":
        return "حسب دليل Aviagen" if v == "auto" else f"{_n(v)} °م"
    return str(v)


def action(dev: str | None, v) -> str:
    """'fan', 60 -> 'المراوح: 60%'"""
    return f"{device(dev)}: {value(dev, v)}"


def decision(code: str, **kw) -> str:
    """Answers to Approve / Reject (Telegram and the dashboard)."""
    return {
        "unknown": "طلب موافقة غير موجود.",
        "already": "قُرّر هذا الطلب من قبل ({now}).",
        "expired": "انتهت مهلة هذا الطلب ولم يُنفَّذ شيء. يلزم طلب جديد.",
        "rejected": "رُفض الطلب، ولم يُنفَّذ شيء.",
        "approved": "تمت الموافقة: {result}.",
        "blocked": "تمت الموافقة، لكن الظروف تغيّرت منذ الطلب، فلم يُنفَّذ شيء.",
        "error": "حدث خطأ أثناء تنفيذ القرار، ولم يُنفَّذ شيء.",
    }[code].format(**kw)


APPROVAL_STATUS = {"pending": "معلّق", "approved": "تمت الموافقة", "rejected": "مرفوض", "expired": "انتهت مهلته",
                   "cancelled": "أُلغي عند إعادة العرض"}


_NOUNS = {   # one, two (the -ين form: our texts use it after a verb or preposition), 3-10, 11+
    "minute": ("دقيقة واحدة", "دقيقتين", "دقائق", "دقيقة"),
    "day": ("يوم واحد", "يومين", "أيام", "يوماً"),
    "hour": ("ساعة واحدة", "ساعتين", "ساعات", "ساعة"),
    "command": ("أمر واحد", "أمرين", "أوامر", "أمراً"),
    "task": ("مهمة واحدة", "مهمتين", "مهام", "مهمة"),
    "second": ("ثانية واحدة", "ثانيتين", "ثوانٍ", "ثانية"),
    "call": ("استدعاء واحد", "استدعاءين", "استدعاءات", "استدعاءً"),
}


def count(n: float, noun: str) -> str:
    """Arabic number agreement: count(3, "minute") -> '3 دقائق', count(12, "command") -> '12 أمراً'."""
    one, two, few, many = _NOUNS[noun]
    n = int(round(n))
    if n == 0:
        return f"أقل من {one.split()[0]}"
    if n == 1:
        return one
    if n == 2:
        return two
    if 3 <= n % 100 <= 10:
        return f"{n} {few}"
    return f"{n} {many}"
