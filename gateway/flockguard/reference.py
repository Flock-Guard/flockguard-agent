"""Poultry Reference Knowledge Base (a tool in proposal Table 6).

Every number below is copied from two Aviagen documents (both 2022 or later):

[H] Indian River Broiler Management Handbook 2025
    - Table 2.4, p. 28: house temperature by body weight; "after 27 days of age
      the temperature should remain at 20 °C".  Based on 60-70 % RH up to day 3
      and 50 % RH after that.
    - p. 57: water:feed ratio 1.6-1.8 L per kg at 21 °C; each 1 °C above 21 °C
      raises water needs by about 6.5 %.
    - Table 6.1, p. 68: NH3 ideal < 10 ppm, > 20 ppm raises respiratory disease
      risk; CO2 ideal < 3,000 ppm, > 3,500 ppm causes ascites; RH ideal 50-60 %
      after brooding; above 29 °C, RH > 70 % or < 50 % hurts performance.
    - p. 29 and p. 33: RH 60-70 % for the first 3 days and above 50 % until
      day 10 (dry air dehydrates chicks); RH above 70 % from day 7 wets the litter.
    - p. 65 and p. 77: heaters come on 0.5-2 °C below the house set-point and
      switch off at or slightly below it.
    - Checklists for the agent: chick arrival (p. 16, 20, 24, 35) and a drop in
      water intake (Table 2.2 p. 24, Table 5.5 p. 59, Table 5.7 p. 60, p. 57, p. 117).
[P] Indian River Broiler Performance Objectives 2022, as-hatched, p. 4:
    body weight (g) and daily feed intake (g per bird) for days 0-56.
    (Checked value by value against the PDF on 11 Dec 2026.)

The target temperature for an age is found through [P] (age -> weight) and
then [H] Table 2.4 (weight -> temperature, linear between rows).  Expected
water is [P] feed intake x [H] water:feed ratio, with the heat correction.
"""
from __future__ import annotations

VERIFIED = True

# [P] body weight (g) by day of age, as-hatched
BODY_WEIGHT_G: dict[int, int] = {
    0: 44, 1: 62, 2: 80, 3: 101, 4: 124, 5: 150, 6: 179, 7: 211, 8: 247, 9: 286, 10: 328, 11: 373,
    12: 422, 13: 475, 14: 531, 15: 590, 16: 652, 17: 718, 18: 786, 19: 858, 20: 933, 21: 1010,
    22: 1090, 23: 1172, 24: 1257, 25: 1344, 26: 1433, 27: 1524, 28: 1616, 29: 1710, 30: 1805,
    31: 1901, 32: 1999, 33: 2097, 34: 2196, 35: 2295, 36: 2395, 37: 2495, 38: 2595, 39: 2695,
    40: 2795, 41: 2895, 42: 2995, 43: 3093, 44: 3192, 45: 3289, 46: 3386, 47: 3482, 48: 3577,
    49: 3671, 50: 3764, 51: 3856, 52: 3947, 53: 4037, 54: 4125, 55: 4212, 56: 4297
}

# [P] daily feed intake (g per bird) by day of age, as-hatched
DAILY_FEED_G: dict[int, int] = {
    1: 13, 2: 17, 3: 20, 4: 24, 5: 27, 6: 31, 7: 35, 8: 39, 9: 43, 10: 47, 11: 52, 12: 57, 13: 61,
    14: 67, 15: 72, 16: 77, 17: 83, 18: 89, 19: 94, 20: 100, 21: 106, 22: 112, 23: 118, 24: 124,
    25: 130, 26: 136, 27: 141, 28: 147, 29: 153, 30: 158, 31: 163, 32: 169, 33: 174, 34: 179,
    35: 183, 36: 188, 37: 192, 38: 196, 39: 200, 40: 204, 41: 207, 42: 211, 43: 214, 44: 217,
    45: 219, 46: 222, 47: 224, 48: 226, 49: 228, 50: 230, 51: 231, 52: 233, 53: 234, 54: 235,
    55: 235, 56: 236
}

# [H] Table 2.4: (body weight g, house environment temperature °C)
HOUSE_TEMP_BY_WEIGHT: list[tuple[int, float]] = [
    (44, 30.0), (100, 28.0), (180, 27.0), (290, 26.0), (425, 25.0),
    (590, 24.0), (790, 23.0), (1015, 22.0), (1260, 21.0), (1530, 20.0),
]
TEMP_AFTER_DAY_27 = 20.0   # [H] Table 2.4 note

# [H] p. 57
WATER_FEED_RATIO = (1.6, 1.8)     # L water per kg feed at 21 °C
WATER_BASE_TEMP_C = 21.0
WATER_PER_DEG_C = 0.065           # +6.5 % per °C above 21 °C

# [H] Table 6.1
NH3_IDEAL_PPM = 10.0
CO2_IDEAL_PPM = 3000.0
RH_IDEAL = (50.0, 60.0)           # after brooding

NH3_MAX_PPM = 20.0      # [H] Table 6.1: above this, higher respiratory disease risk
CO2_MAX_PPM = 3500.0    # [H] Table 6.1: above this, ascites

# [H] relative humidity by age (p. 29, p. 33, Table 6.1)
RH_FIRST_DAYS = (60.0, 70.0)   # days 0-2
RH_FIRST_DAYS_UNTIL = 3
RH_BROODING_MIN = 50.0         # until day 10
RH_BROODING_UNTIL = 10
RH_WET_LITTER = 70.0           # above this from day 7: wet litter
RH_WET_LITTER_FROM = 7
RH_HOT_C = 29.0                # Table 6.1: above 29 °C, RH < 50 % or > 70 % hurts performance

# [H] chick arrival (goal 2: "a new flock arrives on Sunday").  Each line names its page.
NEW_FLOCK_CHECKLIST = [
    "Pre-heat the house and hold temperature and RH stable for at least 24 h before the chicks arrive; "
    "longer for a first flock in a new house or in cold weather (p. 24).",
    "Air temperature 30 °C at chick height for whole-house brooding (32 °C at the brooder edge for spot "
    "brooding); 1 °C higher for chicks from young parent flocks (< 30 weeks) (p. 16, p. 20).",
    "RH 60-70 % (p. 16).",
    "Floor 28-30 °C before the litter goes down; litter 28-32 °C, spread evenly 2-4 cm deep (p. 16, p. 24).",
    "Run minimum ventilation before arrival; CO2 below 3,000 ppm at placement (p. 16, p. 35).",
    "Flush the water lines 1-2 h before arrival; drinking water about 18-21 °C (p. 16, p. 24).",
    "Feed and water filled just before placement; no chick more than 2 m from feed and water (p. 16, p. 24).",
    "Light 23 h at 30-40 lux for the first days (p. 16).",
    "Check the chicks 1-2 h after placement: feed, water, behavior, temperature and RH (p. 29).",
]

# [H] a drop in water intake (goal 3).  Each line names its page.
WATER_DROP_CHECKS = [
    "Water intake changes are an early sign of health problems: check the birds and mortality (p. 57, p. 117).",
    "Drinker height and access: too high restricts drinking (p. 57, Table 5.7 p. 60).",
    "Water pressure and flow uniform along the lines, no airlocks or blocked nipples (Table 5.7 p. 60; "
    "flow by age in Table 5.5 p. 59).",
    "Leaks: tank level falls without the birds drinking (Table 5.7 p. 60).",
    "Water temperature: ideal 18-21 °C, intake falls above 30 °C, birds refuse above 44 °C; keep tanks and "
    "pipes out of the sun and flush lines in hot weather (Table 2.2 p. 24, p. 57).",
    "Feed: water intake follows feed intake (about 1.6-1.8 L per kg at 21 °C), so check feeders too (p. 57).",
]

# [H] what the birds are doing (the owner or worker reports it; no camera yet).  Each line names its page.
# Found 14 Dec: "the chicks are crowding under the heater" got mist, because the sensor average was in band.
CHICK_BEHAVIOUR = [
    "Chick behaviour is the best indicator of correct brooding temperature, better than the sensors' average (p. 33).",
    "Too cold: chicks crowd to the heat source, are noisy and distress-calling (Figure 2.10 p. 33); birds sitting "
    "down and/or huddling are cold (p. 79). Warm the house (heater on, close curtains, reduce or stop the last fan "
    "that came on), never mist or add ventilation; check for drafts. Observe again after 15-20 minutes (p. 79).",
    "Too hot: chicks make no noise, pant, heads and wings droop, they move away from the heat source "
    "(Figure 2.10 p. 33). Cool the house (heater off, more ventilation).",
    "Uneven distribution can also be drafts or poor air quality (p. 33); CO2 above 3,000 ppm makes chicks "
    "lethargic and stop eating (p. 33).",
    "Correct: chicks evenly spread, noise level signifies contentment (Figure 2.10 p. 33); in whole-house "
    "brooding, social groups of 20-30 with movement between them and continuous feeding and drinking (p. 33).",
]

# Our own rules from the proposal (not handbook values):
RH_MIST_MAX = 70.0      # automatic misting only below this RH (Table 7, category A)
RH_HARD_MAX = 80.0      # never mist at or above this (ESP32 safety layer)
TEMP_BAND = 1.5         # +/- °C treated as "normal" around the target
# Our design choice, not a handbook value: as far below the target as "critical" heat is above it
# (6 °C). Chilled chicks crowd and pile up, so a very cold house must not wait like a mild problem.
CRITICAL_COLD_BELOW_C = 6.0
WATER_DROP_ALERT = 0.10  # >10 % below expected or yesterday -> early warning

# Sanity bounds for an owner-approved target override (set_target_temp, category C).
# These are our own engineering bounds, not handbook values.
TARGET_OVERRIDE_MIN = 18.0
# Our design choice, not a handbook value: an owner target may go above the handbook value (pre-heating for a
# new flock, proposal goal 2) but never more than this far BELOW the handbook target for the flock's real age
# (found 26 Dec: the agent believed an owner who said «the flock is 21 days, not 7» and asked for 22 °C).
TARGET_BELOW_HANDBOOK_MAX_C = 3.0
TARGET_OVERRIDE_MAX = 34.0


def _interp(pts, x):
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


def _by_day(table: dict[int, int], age_days: float) -> float:
    pts = sorted(table.items())
    return _interp(pts, max(pts[0][0], min(age_days, pts[-1][0])))


def cumulative_feed_kg(age_days: float) -> float:
    """[P] feed eaten per bird from day 1 up to and including `age_days` (kg): the sum of the daily intakes."""
    last = max(0, min(int(age_days), max(DAILY_FEED_G)))
    return sum(DAILY_FEED_G[d] for d in range(1, last + 1)) / 1000


def body_weight_g(age_days: float) -> float:
    """[P] expected body weight for the flock age (linear between days)."""
    return _by_day(BODY_WEIGHT_G, age_days)


def target_temp(age_days: float) -> float:
    """House temperature target: [P] age -> weight, then [H] Table 2.4."""
    if age_days > 27:
        return TEMP_AFTER_DAY_27
    return round(_interp(HOUSE_TEMP_BY_WEIGHT, body_weight_g(age_days)), 1)


def _water_ml(age_days: float, inside_temp_c: float | None) -> tuple[float, float, float, float]:
    feed_g = _by_day(DAILY_FEED_G, max(1.0, age_days))
    heat = 1.0
    if inside_temp_c is not None and inside_temp_c > WATER_BASE_TEMP_C:
        heat += WATER_PER_DEG_C * (inside_temp_c - WATER_BASE_TEMP_C)
    lo, hi = (feed_g * r * heat for r in WATER_FEED_RATIO)
    return feed_g, heat, lo, hi


def expected_water_ml(age_days: float, inside_temp_c: float | None = None) -> dict:
    """Expected water per bird per day (mL): [P] feed x [H] water:feed ratio,
    +6.5 % per °C above 21 °C.  Returns low / mid / high for the ratio range."""
    feed_g, heat, lo, hi = _water_ml(age_days, inside_temp_c)
    return {"feed_g": round(feed_g, 1), "low": round(lo), "mid": round((lo + hi) / 2), "high": round(hi),
            "heat_factor": round(heat, 3)}


def expected_water_l(age_days: float, birds: int, hours: float, inside_temp_c: float | None = None) -> dict:
    """Expected water for `birds` over `hours` (litres), same low / mid / high."""
    _, _, lo, hi = _water_ml(age_days, inside_temp_c)
    f = birds * hours / 24 / 1000
    return {"low": round(lo * f, 2), "mid": round((lo + hi) / 2 * f, 2), "high": round(hi * f, 2)}


def rh_range(age_days: float) -> tuple[float | None, float | None]:
    """[H] acceptable RH for the age (None = no limit on that side)."""
    lo = RH_FIRST_DAYS[0] if age_days < RH_FIRST_DAYS_UNTIL else (
        RH_BROODING_MIN if age_days < RH_BROODING_UNTIL else None)
    hi = RH_FIRST_DAYS[1] if age_days < RH_FIRST_DAYS_UNTIL else (
        RH_WET_LITTER if age_days >= RH_WET_LITTER_FROM else None)
    return lo, hi


def guidance(age_days: float, target: float | None = None) -> dict:
    """What the agent receives from the knowledge-base tool.

    `target` is an owner-approved override of the handbook target (or None)."""
    t = target if target is not None else target_temp(age_days)
    return {
        "age_days": age_days,
        "target_temp_c": t,
        "target_source": "owner override" if target is not None else "handbook",
        "handbook_target_temp_c": target_temp(age_days),
        "normal_band_c": [round(t - TEMP_BAND, 1), round(t + TEMP_BAND, 1)],
        # the monitor's levels (classify_state): above the band = warm, +3 °C = hot, +6 °C = critical
        "levels_c": {"cold_below": round(t - TEMP_BAND, 1), "warm_above": round(t + TEMP_BAND, 1),
                     "hot_from": round(t + 3, 1), "critical_from": round(t + 6, 1)},
        "body_weight_g": round(body_weight_g(age_days)),
        "nh3_ideal_ppm": NH3_IDEAL_PPM,
        "nh3_max_ppm": NH3_MAX_PPM,
        "co2_ideal_ppm": CO2_IDEAL_PPM,
        "co2_max_ppm": CO2_MAX_PPM,
        "rh_ideal_pct": list(RH_IDEAL),
        "rh_ideal_note": "Table 6.1: ideal 50-60 % after brooding; during brooding use rh_acceptable_pct_for_age",
        "rh_acceptable_pct_for_age": list(rh_range(age_days)),
        "new_flock_checklist": NEW_FLOCK_CHECKLIST,
        "water_drop_checks": WATER_DROP_CHECKS,
        "chick_behaviour": CHICK_BEHAVIOUR,
        "expected_water_ml_per_bird_day": expected_water_ml(age_days),
        "daily_feed_g_per_bird": round(_by_day(DAILY_FEED_G, max(1.0, age_days))),
        "cumulative_feed_kg_per_bird": round(cumulative_feed_kg(age_days), 2),
        "feed_note": ("Broiler Performance Objectives 2022 (as-hatched): the handbook expectation per bird, not this "
                      "flock's measured feed; cumulative = days 1..age. For another age call get_guidance(age)."),
        "mist_allowed_below_rh": RH_MIST_MAX,
        "water_drop_alert_fraction": WATER_DROP_ALERT,
        "source": "Aviagen Indian River Broiler Management Handbook 2025 (Tables 2.4, 6.1; pp. 16-35, 57-60) "
                  "and Broiler Performance Objectives 2022 (as-hatched, p. 4)",
        "verified_values": VERIFIED,
    }


_MSG = {
    "en": {"fault": "sensor fault or no data",
           "above": "temperature {temp}°C is {dt:+.1f}°C above target {t}°C",
           "below": "temperature {temp}°C is {dt:+.1f}°C below target {t}°C",
           "nh3": "ammonia {v} ppm > {lim} ppm", "co2": "CO2 {v} ppm > {lim} ppm",
           "dry": "RH {v}% is below {lim:g}% for the flock age (dry air dehydrates the birds)",
           "humid": "RH {v}% is above {lim:g}% for the flock age (wet litter)",
           "hot_dry": "RH {v}% is below {lim:g}% at {temp}°C (hurts performance)"},
    "ar": {"fault": "عطل في الحساس أو لا توجد قراءات",
           "above": "الحرارة {temp} °م، أعلى من المستهدف {t} °م بـ {adt:.1f} °م",
           "below": "الحرارة {temp} °م، أقل من المستهدف {t} °م بـ {adt:.1f} °م",
           "nh3": "الأمونيا {v} ppm فوق الحد {lim:g} ppm", "co2": "CO₂ {v} ppm فوق الحد {lim:g} ppm",
           "dry": "الرطوبة {v}%، أقل من {lim:g}% المناسبة لعمر الفوج (الهواء الجاف يجفّف الطيور)",
           "humid": "الرطوبة {v}%، أعلى من {lim:g}% المناسبة لعمر الفوج (تبلّل الفرشة)",
           "hot_dry": "الرطوبة {v}%، أقل من {lim:g}% والحرارة {temp} °م (تضر بالأداء)"},
}


def classify_state(reading: dict, age_days: float, target: float | None = None,
                   lang: str = "en") -> tuple[str, list[str]]:
    """Return (level, problems) for one section reading.

    level is one of: normal, warm, hot, critical, cold, air, fault.
    lang="ar" gives the problems in Arabic for messages to people; the agent
    gets English.
    """
    m = _MSG[lang]
    if not reading or not reading.get("ok", True):
        return "fault", [m["fault"]]
    t = target if target is not None else target_temp(age_days)
    problems: list[str] = []
    level = "normal"
    temp = reading.get("temp")
    if temp is not None:
        dt = temp - t
        f = dict(temp=temp, dt=dt, adt=abs(dt), t=t)
        if dt >= 6:
            level = "critical"; problems.append(m["above"].format(**f))
        elif dt >= 3:
            level = "hot"; problems.append(m["above"].format(**f))
        elif dt > TEMP_BAND:
            level = "warm"; problems.append(m["above"].format(**f))
        elif dt <= -CRITICAL_COLD_BELOW_C:
            level = "critical"; problems.append(m["below"].format(**f))
        elif dt < -TEMP_BAND:
            level = "cold"; problems.append(m["below"].format(**f))
    nh3, co2 = reading.get("nh3"), reading.get("co2")
    if nh3 is not None and nh3 > NH3_MAX_PPM:
        problems.append(m["nh3"].format(v=nh3, lim=NH3_MAX_PPM))
        level = "critical" if nh3 > 2 * NH3_MAX_PPM else (level if level != "normal" else "air")
    if co2 is not None and co2 > CO2_MAX_PPM:
        problems.append(m["co2"].format(v=co2, lim=CO2_MAX_PPM))
        level = level if level != "normal" else "air"
    rh = reading.get("rh")
    if rh is not None:                       # [H] p. 29, p. 33, Table 6.1 (humidity is an air row there)
        lo, hi = rh_range(age_days)
        msg = None
        if lo is not None and rh < lo:
            msg = m["dry"].format(v=rh, lim=lo)
        elif hi is not None and rh > hi:
            msg = m["humid"].format(v=rh, lim=hi)
        elif temp is not None and temp > RH_HOT_C and rh < RH_BROODING_MIN:
            msg = m["hot_dry"].format(v=rh, lim=RH_BROODING_MIN, temp=temp)
        if msg:
            problems.append(msg)
            level = level if level != "normal" else "air"
    return level, problems
