"""The gateway's house profile (gateway/profiles/mockup.env), read by the simulation.

One source of truth: the simulated mock-up and the gateway that runs against it take the house
layout, the flock age, the tank and the "outside" (the room) from the same file the real mock-up
uses on demo day. Standard library only, so both the simulation's venv and the gateway's can use it.

    from house_profile import load_profile
    p = load_profile()            # gateway/profiles/mockup.env
    p.age_days, p.heaters, p.tank_map, p.shared_air, p.fan_role, p.tank_capacity_l ...
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PROFILE = HERE.parents[1] / "gateway" / "profiles" / "mockup.env"

# the keys the gateway_link copies into the gateway, so both sides agree on the house
LAYOUT_KEYS = ("FG_SHARED_AIR", "FG_FAN_ROLE", "FG_HEATER_LEVELS", "FG_HEATER_SECTIONS", "FG_TANK_SECTIONS",
               "FG_TANK_CAPACITY_L", "FG_BIRDS_PER_SECTION", "FG_TANK_LOW_FRACTION")


def read_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


@dataclass
class Profile:
    path: Path
    env: dict[str, str]
    age_days: int | None = None
    shared_air: bool = False
    fan_role: str = "ventilation"
    heaters: list[str] = field(default_factory=list)            # empty = every section
    tank_map: dict[str, list[str]] = field(default_factory=dict)  # {reading section: [fed sections]}
    tank_capacity_l: float | None = None
    birds_per_section: int | None = None
    tank_low_fraction: float = 0.25
    room_temp_c: float | None = None
    room_wind_kmh: float | None = None

    def tank_of(self, section: str) -> str:
        """The section whose node reads the tank that feeds `section` (itself if it has its own)."""
        for src, fed in self.tank_map.items():
            if section in fed:
                return src
        return section

    def has_heater(self, section: str) -> bool:
        return not self.heaters or section in self.heaters

    def layout_env(self) -> dict[str, str]:
        return {k: self.env[k] for k in LAYOUT_KEYS if k in self.env}


def load_profile(path: str | Path | None = None, today: dt.date | None = None) -> Profile:
    path = Path(path) if path else DEFAULT_PROFILE
    env = read_env(path)
    p = Profile(path=path, env=env)
    if env.get("FG_FLOCK_START"):
        start = dt.date.fromisoformat(env["FG_FLOCK_START"])
        p.age_days = max(0, ((today or dt.date.today()) - start).days)
    p.shared_air = env.get("FG_SHARED_AIR", "0").lower() in ("1", "true", "yes")
    p.fan_role = env.get("FG_FAN_ROLE", "ventilation")
    p.heaters = [x.strip() for x in env.get("FG_HEATER_SECTIONS", "").split(",") if x.strip()]
    for part in filter(None, (x.strip() for x in env.get("FG_TANK_SECTIONS", "").split(";"))):
        src, _, fed = part.partition(":")
        p.tank_map[src.strip()] = [f.strip() for f in fed.split(",") if f.strip()] or [src.strip()]
    if env.get("FG_TANK_CAPACITY_L"):
        p.tank_capacity_l = float(env["FG_TANK_CAPACITY_L"])
    if env.get("FG_BIRDS_PER_SECTION"):
        p.birds_per_section = int(env["FG_BIRDS_PER_SECTION"])
    if env.get("FG_TANK_LOW_FRACTION"):
        p.tank_low_fraction = float(env["FG_TANK_LOW_FRACTION"])
    if env.get("FG_FIXED_WEATHER"):
        parts = [x.strip() for x in env["FG_FIXED_WEATHER"].split(",")]
        p.room_temp_c = float(parts[0])
        if len(parts) > 1 and parts[1]:
            p.room_wind_kmh = float(parts[1])
    return p
