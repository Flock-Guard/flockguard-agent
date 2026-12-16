"""Actuator models: what happens between a command and its physical effect.

Commands use the gateway's device names and values (gateway/flockguard/safety.py):
    fan 0..100 %, curtain 0..100 % open, heater 0|1, mist = cycle seconds, alarm 0|1.

Each device has a *target* (what was commanded) and an *actual* level (what the
hardware is doing now): fans spin up, curtains move at motor speed, the heater
warms up and cools down, mist runs for its cycle and stops on its own.

Like the real ESP32 node, this layer refuses commands that break fixed safety
limits, and it can simulate faults:
    "stuck"        command is acknowledged but the device does not move
    "unresponsive" no acknowledgement at all (the gateway sees no_ack)
"""
from __future__ import annotations

import math

RH_HARD_MAX = 80.0  # the node never mists at or above this humidity (gateway reference.py)

DEVICES = ("fan", "curtain", "heater", "mist", "alarm")


class Actuators:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        start = cfg["start"]
        self.target = {"fan": float(start["fan"]), "curtain": float(start["curtain"]),
                       "heater": float(start["heater"]), "mist": 0.0, "alarm": 0.0}
        self.actual = dict(self.target)       # fan/curtain in %, heater 0..1 warm-up level
        self.mist_left_s = 0.0
        self.faults: dict[str, str] = {}      # device -> "stuck" | "unresponsive"

    # -- commands --------------------------------------------------------------
    def command(self, device: str, value, rh: float | None = None) -> dict | None:
        """Apply a command. Returns an ack dict, or None when the device is unresponsive."""
        if self.faults.get(device) == "unresponsive":
            return None
        if device not in DEVICES:
            return {"status": "refused", "reason": f"unknown device '{device}'"}
        try:
            v = float(value)
        except (TypeError, ValueError):
            return {"status": "refused", "reason": f"bad value {value!r} for {device}"}
        lo, hi = {"fan": (0, 100), "curtain": (0, 100), "heater": (0, 1),
                  "mist": (0, 600), "alarm": (0, 1)}[device]
        if not lo <= v <= hi:
            return {"status": "refused", "reason": f"{device} value {v:g} outside {lo}..{hi}"}
        if device == "mist" and v > 0 and rh is not None and rh >= RH_HARD_MAX:
            return {"status": "refused", "reason": f"node safety layer: RH {rh:.0f}% >= {RH_HARD_MAX:.0f}%"}
        if device in ("heater", "alarm"):
            v = 1.0 if v >= 0.5 else 0.0
        self.target[device] = v
        if device == "mist" and self.faults.get("mist") != "stuck":
            self.mist_left_s = v
        return {"status": "done", "state": self.state()}

    def state(self) -> dict:
        """Commanded state, as reported in the ack (same keys as the gateway's SimBus)."""
        s = {k: round(self.target[k]) for k in ("fan", "curtain", "heater", "alarm")}
        s["mist"] = round(self.mist_left_s)
        return s

    # -- dynamics --------------------------------------------------------------
    def step(self, dt: float) -> None:
        c = self.cfg
        if self.faults.get("fan") != "stuck":
            a = 1 - math.exp(-dt / c["fans"]["spin_tau_s"])
            self.actual["fan"] += (self.target["fan"] - self.actual["fan"]) * a
        if self.faults.get("curtain") != "stuck":
            gap = self.target["curtain"] - self.actual["curtain"]
            move = c["curtains"]["speed_pct_s"] * dt
            self.actual["curtain"] += max(-move, min(move, gap))
        if self.faults.get("heater") != "stuck":
            a = 1 - math.exp(-dt / c["heater"]["tau_s"])
            self.actual["heater"] += (self.target["heater"] - self.actual["heater"]) * a
        self.actual["alarm"] = self.target["alarm"]
        self.actual["mist"] = 1.0 if self.mist_left_s > 0 else 0.0
        self.mist_left_s = max(0.0, self.mist_left_s - dt)

    # levels the physics reads, 0..1
    @property
    def fan(self) -> float: return self.actual["fan"] / 100

    @property
    def curtain(self) -> float: return self.actual["curtain"] / 100

    @property
    def heater(self) -> float: return self.actual["heater"]

    @property
    def mist_on(self) -> bool: return self.actual["mist"] > 0
