"""Sensor models: what a real sensor at one spot would report.

A sensor only sees the cell it sits in. Between the true value and the number it
reports there are:
    tau          response time: the reading follows the true value with a first-order lag
    noise        random error per reading: noise_abs + noise_rel × value (one std. dev.)
    resolution   the reading is rounded to this step
    range        values outside are clipped to the limits
    drift        a slowly growing offset (units per hour)
Faults (set at run time):
    "stuck"   the reading freezes at its last value
    "dead"    no value at all (the node reports ok:false)

The default numbers are assumptions taken from typical datasheets; check them
against the parts the team actually buys.
"""
from __future__ import annotations

import math
import random

# Typical parts. Per measure: tau (s), noise_abs, noise_rel, resolution, (min, max)
SENSOR_TYPES = {
    "dht22": {          # temperature + humidity
        "temp": {"tau": 10.0, "noise_abs": 0.2, "noise_rel": 0.0, "resolution": 0.1, "range": (-40, 80)},
        "rh":   {"tau": 8.0,  "noise_abs": 1.0, "noise_rel": 0.0, "resolution": 0.1, "range": (0, 100)},
    },
    "scd41": {          # photoacoustic CO2 (also gives T/RH, used here for CO2)
        "co2":  {"tau": 60.0, "noise_abs": 25.0, "noise_rel": 0.02, "resolution": 1.0, "range": (400, 5000)},
    },
    "nh3_ec": {         # electrochemical ammonia cell
        "nh3":  {"tau": 90.0, "noise_abs": 0.8, "noise_rel": 0.03, "resolution": 0.1, "range": (0, 100)},
    },
    "mq137": {          # cheap metal-oxide ammonia sensor: noisier and slower
        "nh3":  {"tau": 120.0, "noise_abs": 2.0, "noise_rel": 0.10, "resolution": 1.0, "range": (5, 200)},
    },
}


class Sensor:
    def __init__(self, sid: str, kind: str, x: float, y: float, overrides: dict | None = None,
                 seed: int = 0):
        if kind not in SENSOR_TYPES:
            raise ValueError(f"unknown sensor type '{kind}' (known: {', '.join(SENSOR_TYPES)})")
        self.id = sid
        self.kind = kind
        self.x, self.y = x, y
        self.spec = {m: dict(p) for m, p in SENSOR_TYPES[kind].items()}
        for key, val in (overrides or {}).items():        # e.g. {"nh3": {"tau": 30}}
            self.spec[key].update(val)
        self.rng = random.Random(seed)
        self.lagged: dict[str, float] | None = None      # what the sensing element "feels"
        self.drift_per_h = {m: 0.0 for m in self.spec}
        self.offset = {m: 0.0 for m in self.spec}
        self.fault: str | None = None                    # None | "stuck" | "dead"
        self.last: dict[str, float] | None = None

    @property
    def measures(self) -> tuple[str, ...]:
        return tuple(self.spec)

    def step(self, true: dict, dt: float) -> None:
        """Follow the true values at the sensor's cell for dt seconds."""
        if self.lagged is None:
            self.lagged = {m: true[m] for m in self.spec}
            return
        for m, p in self.spec.items():
            a = 1 - math.exp(-dt / p["tau"])
            self.lagged[m] += (true[m] - self.lagged[m]) * a
            self.offset[m] += self.drift_per_h[m] * dt / 3600

    def read(self) -> dict[str, float] | None:
        """One reading: lag + drift + noise, rounded and clipped. None if dead."""
        if self.fault == "dead" or self.lagged is None:
            return None
        if self.fault == "stuck" and self.last is not None:
            return dict(self.last)
        out = {}
        for m, p in self.spec.items():
            v = self.lagged[m] + self.offset[m]
            v += self.rng.gauss(0.0, p["noise_abs"] + p["noise_rel"] * abs(v))
            lo, hi = p["range"]
            v = min(hi, max(lo, v))
            v = round(v / p["resolution"]) * p["resolution"]
            out[m] = round(v, 3)
        self.last = out
        return dict(out)


class SensorSet:
    """All sensors of the section, plus the single reading the gateway receives."""

    COMBINE = {"temp": "mean", "rh": "mean", "co2": "max", "nh3": "max"}

    def __init__(self, cfg: dict, barn, seed: int = 1):
        self.barn = barn
        self.combine = dict(self.COMBINE)
        self.combine.update(cfg.get("gateway_reading", {}).get("combine", {}))
        self.sensors: list[Sensor] = []
        for k, s in enumerate(cfg.get("sensors", [])):
            self.add(s["id"], s["type"], s["x"], s["y"], s.get("overrides"), seed=seed * 1000 + k)

    def add(self, sid, kind, x, y, overrides=None, seed=0) -> Sensor:
        s = Sensor(sid, kind, x, y, overrides, seed)
        s.step(self.barn.at(x, y), 0.0)
        self.sensors.append(s)
        return s

    def get(self, sid: str) -> Sensor:
        return next(s for s in self.sensors if s.id == sid)

    def step(self, dt: float) -> None:
        for s in self.sensors:
            s.step(self.barn.at(s.x, s.y), dt)

    def read_all(self) -> dict[str, dict | None]:
        """Reading of every sensor (for the viewer and the logs)."""
        return {s.id: s.read() for s in self.sensors}

    def gateway_reading(self, per_sensor: dict[str, dict | None] | None = None) -> dict:
        """One message for flockguard/<section>/readings, in the gateway's format.

        Several sensors of the same measure are combined (mean or max). A measure with
        no working sensor is sent as null, and ok becomes false: the gateway then refuses
        equipment commands on that data, as it should.
        """
        per_sensor = per_sensor if per_sensor is not None else self.read_all()
        out: dict = {}
        ok = True
        for m, how in self.combine.items():
            vals = [r[m] for s in self.sensors if (r := per_sensor.get(s.id)) and m in r]
            has_sensor = any(m in s.measures for s in self.sensors)
            if not vals:
                out[m] = None
                ok = ok and not has_sensor
                continue
            v = max(vals) if how == "max" else sum(vals) / len(vals)
            out[m] = round(v, 2)
        out["tank_l"] = None          # no water tank in this experiment
        out["ok"] = ok
        return out
