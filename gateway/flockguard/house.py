"""The house profile: how THIS farmer's house is built and run, entered by the owner (setup wizard on
the dashboard) and used by the agent and the rules.

- house type (open-sided or closed), birds, breed;
- heating: fuel, automatic / by hand / none, levels, which sections;
- windows (curtains), fans, misting, cooling pads, water tank, alarm: automatic / by hand / none;
- a short free note (shown to the agent, so no names or phone numbers).

Stored in the settings table (key "house_profile"). Until the owner saves it, the profile is built from
the gateway's env settings (config.py), so an existing install keeps working unchanged; FG_HOUSE_PROFILE
can point to a JSON file that seeds it as already configured (the demo house).

A device in "manual" mode is not sent to the hardware: the gateway turns the command into a task for
the worker and waits for the worker's confirmation. A device in "none" mode is refused by the rules.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from .config import Config

KEY = "house_profile"
MODES = ("auto", "manual", "none")
FUELS = ("coal", "diesel", "gas", "wood", "electric", "other", "none")
NOTES_MAX = 300

FUEL_AR = {"coal": "فحم", "diesel": "مازوت", "gas": "غاز", "wood": "حطب", "electric": "كهرباء",
           "other": "وقود آخر", "none": "بلا تدفئة"}
MODE_AR = {"auto": "يشغّلها النظام", "manual": "يشغّلها العامل بيده", "none": "غير موجودة"}

# the profile part that controls each device of the MQTT contract
DEVICE_PART = {"heater": "heating", "curtain": "windows", "fan": "fans", "mist": "mist", "alarm": "alarm"}


class ProfileError(ValueError):
    """A value the owner entered is not allowed; .ar is the Arabic reason for the dashboard."""

    def __init__(self, ar: str):
        super().__init__(ar)
        self.ar = ar


def default_profile(cfg: Config) -> dict:
    """What the env settings say about the house (the simulator's defaults if nothing is set)."""
    sections = [s.strip() for s in cfg.sections if s.strip()]
    tanks = list(cfg.tank_map().keys()) or sections
    return {
        "house_type": "open",
        "birds": int(cfg.birds_per_section * max(1, len(sections))),
        "breed": "",
        "heating": {"fuel": "other", "mode": "auto", "levels": int(cfg.heater_levels),
                    "sections": cfg.heaters() or sections},
        "windows": {"mode": "auto"},
        "fans": {"mode": "none" if cfg.fan_role == "none" else "auto", "count": 0},
        "mist": {"mode": "auto"},
        "pads": {"mode": "none"},
        "water": {"mode": "sensor", "capacity_l": float(cfg.tank_capacity_l), "sections": tanks},
        "alarm": {"mode": "auto"},
        "notes": "",
    }


def _mode(v, allowed=MODES, what="") -> str:
    v = str(v or "").strip()
    if v not in allowed:
        raise ProfileError(f"قيمة غير معروفة لـ{what}: «{v}»")
    return v


def _sections(v, valid: list[str], what: str) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list):
        raise ProfileError(f"{what}: يجب أن تكون قائمة أقسام")
    out = [str(x).strip() for x in v if str(x).strip()]
    bad = [x for x in out if x not in valid]
    if bad:
        raise ProfileError(f"{what}: القسم {bad[0]} غير موجود في هذا العنبر (الأقسام: {'، '.join(valid)})")
    return sorted(set(out), key=valid.index)


def validate(new: dict, current: dict, sections: list[str]) -> dict:
    """Merge `new` over `current` (missing keys keep their value) and check every value."""
    if not isinstance(new, dict):
        raise ProfileError("بيانات العنبر غير صالحة")
    p = copy.deepcopy(current)
    for k, v in new.items():
        if k not in p:
            continue                                     # unknown keys are ignored
        if isinstance(p[k], dict):
            if not isinstance(v, dict):
                raise ProfileError(f"بيانات «{k}» غير صالحة")
            p[k].update(v)
        else:
            p[k] = v
    p["house_type"] = _mode(p["house_type"], ("open", "closed"), "نوع العنبر")
    try:
        p["birds"] = int(p["birds"])
    except (TypeError, ValueError):
        raise ProfileError("عدد الطيور يجب أن يكون رقماً") from None
    if not 1 <= p["birds"] <= 200000:
        raise ProfileError("عدد الطيور يجب أن يكون بين 1 و200,000")
    p["breed"] = str(p.get("breed") or "").strip()[:60]
    h = p["heating"]
    h["fuel"] = _mode(h.get("fuel"), FUELS, "نوع الوقود")
    h["mode"] = _mode(h.get("mode"), MODES, "طريقة التدفئة")
    if h["fuel"] == "none":
        h["mode"] = "none"
    if h["mode"] == "none":
        h["fuel"] = "none"
    try:
        h["levels"] = int(h.get("levels") or 1)
    except (TypeError, ValueError):
        raise ProfileError("درجات الدفاية يجب أن تكون 1 أو 2 أو 3") from None
    if h["levels"] not in (1, 2, 3):
        raise ProfileError("درجات الدفاية يجب أن تكون 1 (تشغيل وإطفاء) أو 2 أو 3")
    h["sections"] = _sections(h.get("sections"), sections, "أقسام الدفايات") if h["mode"] != "none" else []
    if h["mode"] != "none" and not h["sections"]:
        raise ProfileError("اختر قسماً واحداً على الأقل فيه دفاية، أو اختر «بلا تدفئة»")
    for part, label in (("windows", "الشبابيك والستائر"), ("fans", "المراوح"), ("mist", "الرذاذ"),
                        ("pads", "خلايا التبريد")):
        p[part]["mode"] = _mode(p[part].get("mode"), MODES, label)
    try:
        p["fans"]["count"] = max(0, int(p["fans"].get("count") or 0))
    except (TypeError, ValueError):
        raise ProfileError("عدد المراوح يجب أن يكون رقماً") from None
    if p["fans"]["mode"] == "none":
        p["fans"]["count"] = 0
    w = p["water"]
    w["mode"] = _mode(w.get("mode"), ("sensor", "manual", "none"), "خزان الماء")
    try:
        w["capacity_l"] = float(w.get("capacity_l") or 0)
    except (TypeError, ValueError):
        raise ProfileError("سعة الخزان يجب أن تكون رقماً باللتر") from None
    if w["mode"] != "none" and not 1 <= w["capacity_l"] <= 100000:
        raise ProfileError("سعة الخزان يجب أن تكون بين 1 و100,000 لتر")
    w["sections"] = _sections(w.get("sections"), sections, "أقسام الخزانات") if w["mode"] != "none" else []
    p["alarm"]["mode"] = _mode(p["alarm"].get("mode"), ("auto", "none"), "الإنذار")
    p["notes"] = str(p.get("notes") or "").strip()
    if len(p["notes"]) > NOTES_MAX:
        raise ProfileError(f"الملاحظات أطول من {NOTES_MAX} حرف")
    return p


def apply(cfg: Config, p: dict) -> None:
    """Make the running config follow the profile (the rules and tools read these fields)."""
    n = max(1, len([s for s in cfg.sections if s.strip()]))
    cfg.birds_per_section = max(1, round(p["birds"] / n))
    h = p["heating"]
    if h["mode"] != "none":
        cfg.heater_levels = h["levels"]
        all_secs = [s.strip() for s in cfg.sections if s.strip()]
        cfg.heater_sections = "" if h["sections"] == all_secs else ",".join(h["sections"])
    if p["water"]["mode"] != "none" and p["water"]["capacity_l"]:
        cfg.tank_capacity_l = float(p["water"]["capacity_l"])
    if p["fans"]["mode"] == "none":
        cfg.fan_role = "none"
    elif cfg.fan_role == "none":
        cfg.fan_role = "ventilation" if p["house_type"] == "closed" else "mixing"


def device_mode(p: dict, device: str, section: str | None = None) -> str:
    """auto / manual / none for a contract device in a section (devices outside the list: auto)."""
    part = DEVICE_PART.get(device)
    if not part:
        return "auto"
    mode = p[part]["mode"]
    if device == "heater" and mode != "none" and section and section not in p["heating"]["sections"]:
        return "none"
    return mode


def facts(p: dict) -> list[str]:
    """Plain facts for the agent's first message and get_guidance."""
    out = []
    if p["house_type"] == "closed":
        out.append("This is a CLOSED house (solid walls): ventilation is by fans (and cooling pads if any), "
                   "not by opening the sides.")
    else:
        out.append("This is an OPEN-SIDED house: the curtains/windows are the main ventilation.")
    out.append(f"Birds placed: {p['birds']}" + (f" ({p['breed']})." if p["breed"] else "."))
    h = p["heating"]
    if h["mode"] == "none":
        out.append("There is NO heating in this house: never propose heater commands; in the cold, keep the "
                   "windows nearly closed and ask the owner.")
    else:
        out.append(f"Heating: {h['fuel']} stove(s) in section(s) {', '.join(h['sections'])}, "
                   + ("on/off only." if h["levels"] == 1 else f"levels 0 (off) to {h['levels']}."))
    manual = [d for d, part in DEVICE_PART.items() if p[part]["mode"] == "manual"]
    missing = [d for d, part in DEVICE_PART.items() if p[part]["mode"] == "none" and not (d == "heater")]
    if manual:
        out.append(f"Done BY HAND by the worker (no automatic control): {', '.join(manual)}. A command you propose "
                   "for these becomes a task for the worker; it counts as done only when the worker confirms, so "
                   "don't expect the reading to change at once, and don't repeat it while it's open.")
    if missing:
        out.append(f"This house has NO: {', '.join(missing)}. Never propose commands for them.")
    if p["pads"]["mode"] != "none":
        out.append("There are cooling pads (" + ("automatic" if p["pads"]["mode"] == "auto" else "worked by hand")
                   + "); there is no device command for them: ask the worker with a worker_task.")
    w = p["water"]
    if w["mode"] == "manual":
        out.append("The water tank has no level sensor: the worker reads it, so water use may be missing.")
    elif w["mode"] == "none":
        out.append("There is no water tank reading in this house.")
    if p["notes"]:
        out.append(f"Owner's note about the house: {p['notes']}")
    return out


def summary_ar(p: dict) -> list[str]:
    """Short Arabic lines for people (dashboard, report)."""
    h = p["heating"]
    lines = [f"العنبر {'مفتوح الجوانب' if p['house_type'] == 'open' else 'مغلق'}، فيه {int(p['birds']):,} طير"
             + (f" ({p['breed']})" if p["breed"] else "")]
    lines.append("التدفئة: بلا" if h["mode"] == "none" else
                 f"التدفئة: {FUEL_AR[h['fuel']]}، {MODE_AR[h['mode']]}، في الأقسام {'، '.join(h['sections'])}")
    # the verb agrees with the device (الرذاذ is masculine); an open house never had cooling pads to ask about
    masc = {"auto": "يشغّله النظام", "manual": "يشغّله العامل بيده", "none": "غير موجود"}
    parts = [("windows", "الشبابيك", MODE_AR), ("fans", "المراوح", MODE_AR), ("mist", "الرذاذ", masc)]
    if p["house_type"] != "open":
        parts.append(("pads", "خلايا التبريد", MODE_AR))
    for part, label, words in parts:
        lines.append(f"{label}: {words[p[part]['mode']]}")
    return lines


def load_seed(path: str) -> dict | None:
    """FG_HOUSE_PROFILE: a JSON file with a ready profile (the demo house)."""
    if not path:
        return None
    f = Path(path)
    if not f.is_absolute():
        f = Path(__file__).resolve().parent.parent / path
    return json.loads(f.read_text(encoding="utf-8"))


def seed_path() -> str:
    return os.environ.get("FG_HOUSE_PROFILE", "").strip()
