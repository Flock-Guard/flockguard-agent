"""The owner's «الإعدادات» page: start a new flock, and how the alerts and the daily report go out.

The flock's age (and so the handbook target, the expected water and the weights) is counted from the
start date. Until the owner sets one here it comes from FG_FLOCK_START; once set it is stored in the
`settings` table (`flock_start_date`, the same key the 3D house's link uses) and wins over the env.
Starting a new flock keeps the old one's entries under its own id (its start date), lists it among
the past flocks, and returns the target to the handbook. Nothing about safety limits is set here.
"""
from __future__ import annotations

import datetime as dt

FLOCK_KEY = "flock_start_date"
FINISHED_KEY = "finished_flocks"      # [{"id", "start", "end", "birds"}], newest last, at most KEEP
ALERTS_KEY = "alerts"                 # {"report_on": bool, "report_hour": int}
KEEP = 10
MAX_AGE_DAYS = 56                     # the handbook's table ends at day 56
OFF_HOUR = 99                         # report_hour no clock reaches: no daily report


class SettingsError(ValueError):
    """A value the owner entered is not valid; .ar is the Arabic reason for the page."""

    def __init__(self, ar: str):
        super().__init__(ar)
        self.ar = ar


def parse_start(value, today: dt.date | None = None) -> str:
    today = today or dt.date.today()
    try:
        d = dt.date.fromisoformat(str(value or "").strip()[:10])
    except ValueError:
        raise SettingsError("اكتب تاريخ وصول الصيصان (اليوم أو قبله)") from None
    if d > today:
        raise SettingsError("سجّل الفوج يوم وصول الصيصان، لا قبله")
    if (today - d).days > MAX_AGE_DAYS:
        raise SettingsError(f"هذا التاريخ أقدم من {MAX_AGE_DAYS} يوماً: عمر الفوج لا يتجاوز ذلك")
    return d.isoformat()


def load_alerts(db, cfg) -> dict:
    a = db.get_setting(ALERTS_KEY) or {}
    hour = a.get("report_hour", cfg.report_hour if cfg.report_hour != OFF_HOUR else 7)
    return {"report_on": bool(a.get("report_on", cfg.report_hour != OFF_HOUR)), "report_hour": int(hour)}


def validate_alerts(new: dict, cur: dict) -> dict:
    out = dict(cur)
    if "report_on" in new:
        out["report_on"] = bool(new["report_on"])
    if "report_hour" in new:
        try:
            h = int(new["report_hour"])
        except (TypeError, ValueError):
            raise SettingsError("اختر ساعة التقرير من 0 إلى 23") from None
        if not 0 <= h <= 23:
            raise SettingsError("اختر ساعة التقرير من 0 إلى 23")
        out["report_hour"] = h
    return out


def apply_alerts(cfg, alerts: dict) -> None:
    cfg.report_hour = alerts["report_hour"] if alerts["report_on"] else OFF_HOUR
