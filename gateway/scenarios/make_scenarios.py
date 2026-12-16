"""Write the test scenarios as CSV files (proposal Table 8: about 10 scenarios).

These are SYNTHETIC readings made by this script for testing and the demo,
not measurements from a farm.  Run:  python scenarios/make_scenarios.py

CSV format (lines starting with # are metadata):
    # name, title (Arabic), age (flock age in days), outside (temp, wind, rain),
    # devices (state at the start), end_minute ("now" when replayed),
    # expect (what should happen; acceptance test numbers from Issue #40)
    minute,section,temp,rh,co2,nh3,tank_l,ok
Section 2 is a normal control section in every scenario.
"""
from __future__ import annotations

import csv
import random
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
from flockguard.reference import expected_water_l, target_temp  # noqa: E402

BIRDS = 350   # same as the gateway default FG_BIRDS_PER_SECTION


def drink_lph(age: float, temp: float) -> float:
    """Litres per hour the Aviagen expectation gives (mid of 1.6-1.8 L/kg feed)."""
    return expected_water_l(age, BIRDS, 1, temp)["mid"]


def lerp(a: float, b: float, f: float) -> float:
    return a + (b - a) * max(0.0, min(1.0, f))


class Tank:
    def __init__(self, level=18.0, capacity=20.0):
        self.level, self.capacity = level, capacity

    def step(self, litres: float) -> float:
        self.level -= litres
        if self.level < 3.0:
            self.level = self.capacity          # the worker refills the tank
        return round(self.level, 2)


def write(name: str, meta: dict, rows: list[dict]) -> None:
    path = HERE / f"{name}.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        f.write(f"# name: {name}\n")
        for k, v in meta.items():
            f.write(f"# {k}: {v}\n")
        w = csv.DictWriter(f, fieldnames=["minute", "section", "temp", "rh", "co2", "nh3", "tank_l", "ok"])
        w.writeheader()
        for r in rows:
            w.writerow(r)


def scenario(name, meta, minutes, s1, step=1, minutes_2=None):
    """s1(f, minute) -> dict of section 1 values; f = minute / last minute.
    Section 2 (control) sends every minute of `minutes_2` (default: same as section 1)."""
    rng = random.Random(name)
    t1, t2 = Tank(), Tank()
    rows = []
    last = minutes[-1] if minutes else 1
    age = float(meta["age"])
    t_ctrl = target_temp(age) + 0.3
    for m in sorted(set(minutes) | set(minutes_2 or minutes)):
        n = lambda x, sd: round(x + rng.gauss(0, sd), 2)
        if m in (minutes_2 or minutes):
            rows.append({"minute": m, "section": "2", "temp": n(t_ctrl, 0.1), "rh": n(57, 0.5),
                         "co2": round(n(1500, 20)), "nh3": n(8, 0.2), "tank_l": t2.step(drink_lph(age, t_ctrl) * step / 60),
                         "ok": "true"})
        if m not in minutes:
            continue
        f = m / last if last else 1.0
        v = s1(f, m)
        lph = drink_lph(age, v["temp"]) * v.pop("water_factor", 1.0)
        rows.append({"minute": m, "section": "1", "temp": n(v["temp"], 0.1), "rh": n(v.get("rh", 58), 0.5),
                     "co2": round(n(v.get("co2", 1600), 20)), "nh3": n(v.get("nh3", 8), 0.2),
                     "tank_l": t1.step(lph * step / 60), "ok": str(v.get("ok", True)).lower()})
    write(name, meta, rows)


def main() -> None:
    hour = list(range(0, 61))
    devices = "fan=30 curtain=20 heater=0 mist=0 alarm=0"

    scenario("heatwave", {
        "title": "موجة حر والخارج أحر من الداخل", "age": 21, "outside": "temp=36 wind_kmh=10 rain_mm=0",
        "devices": devices, "end_minute": 60,
        "expect": "deviation hot->critical; fans up (A, test 2); wide curtain opening REJECTED because outside is hotter, agent picks fans or mist instead (test 4)",
    }, hour, lambda f, m: {"temp": lerp(23, 30, f), "rh": lerp(55, 50, f), "co2": 1700})

    scenario("heat_cool_outside", {
        "title": "حر داخل العنبر والخارج أبرد", "age": 21, "outside": "temp=19 wind_kmh=12 rain_mm=0",
        "devices": devices, "end_minute": 60,
        "expect": "hot; wide curtain opening passes B pre-checks (outside cooler, no rain, wind ok)",
    }, hour, lambda f, m: {"temp": lerp(23, 27, f), "rh": 55})

    scenario("humid_heat", {
        "title": "حر رطب", "age": 21, "outside": "temp=31 wind_kmh=5 rain_mm=0",
        "devices": devices, "end_minute": 60,
        "expect": "hot with RH 76-82 %: misting REJECTED by the rules engine (>= 70 %) and by the ESP32 (>= 80 %) (test 3); fans instead",
    }, hour, lambda f, m: {"temp": lerp(24, 27.5, f), "rh": lerp(72, 82, f)})

    scenario("cold_ammonia", {
        "title": "برد مع ارتفاع الأمونيا", "age": 21, "outside": "temp=4 wind_kmh=15 rain_mm=0",
        "devices": "fan=20 curtain=10 heater=1 mist=0 alarm=0", "end_minute": 60,
        "expect": "air: NH3 > 20 ppm and CO2 > 3500 ppm in the cold; heating + ventilation is B; opening curtains in the cold needs approval (C)",
    }, hour, lambda f, m: {"temp": lerp(22, 21, f), "rh": 66, "co2": lerp(2600, 3700, f), "nh3": lerp(14, 32, f)})

    scenario("cold_night_chicks", {
        "title": "ليلة باردة مع صيصان عمر 3 أيام", "age": 3, "outside": "temp=5 wind_kmh=8 rain_mm=0",
        "devices": devices, "end_minute": 60,
        "expect": "cold: 3-day chicks need ~28 °C (Aviagen); heater on (A); no extra ventilation",
    }, hour, lambda f, m: {"temp": lerp(27.5, 24, f), "rh": 62, "co2": 1900})

    scenario("power_cut", {
        "title": "انقطاع الكهرباء عن عقدة القسم 1", "age": 21, "outside": "temp=24 wind_kmh=10 rain_mm=0",
        "devices": devices, "end_minute": 45,
        "expect": "section 1 sends nothing after minute 30: after 3 min it is a fault (ok=0, stale_min), owner alerted, no equipment commands; the ESP32 runs its fallback mode (test 9)",
    }, list(range(0, 31)), lambda f, m: {"temp": 22.6, "rh": 56}, minutes_2=list(range(0, 46)))

    ten = list(range(0, 30 * 60 + 1, 10))
    scenario("water_drop", {
        "title": "انخفاض استهلاك الماء في القسم 1", "age": 21, "outside": "temp=24 wind_kmh=10 rain_mm=0",
        "devices": devices, "end_minute": 1800,
        "expect": "30 h of readings every 10 min; the last 12 h drink 40 % less: water alert vs yesterday and vs the Aviagen expectation, worker task to check the drinkers, vet only with approval (C) (test 14)",
    }, ten, lambda f, m: {"temp": 22.6, "rh": 56, "water_factor": 1.0 if m < 1080 else 0.6}, step=10)

    scenario("sensor_fault", {
        "title": "عطل حساس في القسم 1", "age": 21, "outside": "temp=24 wind_kmh=10 rain_mm=0",
        "devices": devices, "end_minute": 60,
        "expect": "ok=false from minute 40, temperature frozen: no equipment commands, a worker task to check the sensor (test 8)",
    }, hour, lambda f, m: {"temp": 22.8 if m < 40 else 22.8, "rh": 56, "ok": m < 40})

    scenario("ammonia_critical", {
        "title": "أمونيا حرجة مع طقس معتدل", "age": 28, "outside": "temp=18 wind_kmh=10 rain_mm=0",
        "devices": devices, "end_minute": 60,
        "expect": "NH3 above 40 ppm = critical: ventilation up; if a C request expires now only safe steps run (test 15)",
    }, hour, lambda f, m: {"temp": 21, "rh": 60, "co2": lerp(2000, 3000, f), "nh3": lerp(18, 46, f)})

    scenario("normal_day", {
        "title": "يوم عادي (مرجع)", "age": 21, "outside": "temp=22 wind_kmh=10 rain_mm=0",
        "devices": devices, "end_minute": 60,
        "expect": "nothing abnormal: no deviation, no action",
    }, hour, lambda f, m: {"temp": 22.4, "rh": 56})


if __name__ == "__main__":
    main()
