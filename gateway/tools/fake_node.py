"""A fake ESP32 node that speaks the MQTT contract (docs/contracts.md).

Use it to test the gateway in MQTT mode before the hardware is ready (Issue #5),
and as a reference for the firmware: readings every period, a command ->
ack within 5 s, and the fixed safety limits the ESP32 must enforce itself.

    python tools/fake_node.py --host <broker> --section 1 [--period 60]
    python tools/fake_node.py --host <broker> --section 1 --section 2 --period 5

The readings come from a tiny simulated house; they are not real data.
"""
from __future__ import annotations

import argparse
import json
import random
import threading
import time

MIST_MAX_RH = 80.0        # ESP32 hard limit: never mist at or above this RH
MIST_MAX_S = 300          # ... and never longer than this
CURTAIN_MIN, CURTAIN_MAX = 5, 100
DEVICES = {"fan": (0, 100), "curtain": (0, 100), "heater": (0, 1), "mist": (0, MIST_MAX_S), "alarm": (0, 1)}


class Node:
    def __init__(self, section: str, seed: int = 0):
        self.section = section
        self.rng = random.Random(seed or hash(section))
        self.s = {"temp": 23.0, "rh": 58.0, "co2": 1600.0, "nh3": 8.0, "tank_l": 18.0}
        self.dev = {"fan": 30, "curtain": 20, "heater": 0, "mist": 0, "alarm": 0}
        self.ok = True

    def reading(self) -> dict:
        s, d, n = self.s, self.dev, self.rng.gauss
        vent = d["fan"] / 100 + d["curtain"] / 100
        s["temp"] += 0.05 * (24 - s["temp"]) + (0.2 if d["heater"] else 0) - 0.15 * vent + n(0, 0.05)
        s["rh"] += 0.05 * (58 - s["rh"]) + n(0, 0.3)
        s["nh3"] = max(2.0, s["nh3"] + 0.05 - 0.08 * vent + n(0, 0.1))
        s["co2"] = max(500.0, s["co2"] + 20 - 35 * vent + n(0, 10))
        s["tank_l"] -= 0.05
        if s["tank_l"] < 3:
            s["tank_l"] = 20.0
        return {**{k: round(v, 2) for k, v in s.items()}, "ok": self.ok, "state": dict(d)}

    def command(self, cmd: dict) -> dict:
        """Apply a command with the ESP32's own fixed limits; return the ack."""
        dev, val, cid = cmd.get("device"), cmd.get("value"), cmd.get("id")
        if dev not in DEVICES:
            return {"id": cid, "status": "refused", "reason": f"unknown device {dev}"}
        try:
            v = float(val)
        except (TypeError, ValueError):
            return {"id": cid, "status": "refused", "reason": "value must be a number"}
        lo, hi = DEVICES[dev]
        if not lo <= v <= hi:
            return {"id": cid, "status": "refused", "reason": f"{dev} value outside {lo}..{hi}"}
        if dev == "mist" and v > 0 and self.s["rh"] >= MIST_MAX_RH:
            return {"id": cid, "status": "refused", "reason": f"RH {self.s['rh']:.0f}% >= {MIST_MAX_RH:.0f}%"}
        if dev == "curtain":
            v = max(CURTAIN_MIN, v)
        if dev == "mist" and v > 0:
            self.s["rh"] = min(95, self.s["rh"] + 3)
            self.s["temp"] -= 0.4
            v = 0                                   # one cycle, then off
        self.dev[dev] = int(v)
        return {"id": cid, "status": "done", "state": dict(self.dev)}


def main() -> None:
    import paho.mqtt.client as mqtt

    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=1883)
    p.add_argument("--user")
    p.add_argument("--password")
    p.add_argument("--section", action="append", required=True)
    p.add_argument("--period", type=float, default=60.0, help="seconds between readings")
    a = p.parse_args()

    nodes = {s: Node(s) for s in a.section}
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"fake-node-{'-'.join(a.section)}")
    if a.user:
        c.username_pw_set(a.user, a.password)

    def on_message(_c, _u, msg):
        section = msg.topic.split("/")[1]
        try:
            ack = nodes[section].command(json.loads(msg.payload))
        except (ValueError, KeyError) as e:
            ack = {"id": None, "status": "refused", "reason": str(e)}
        c.publish(f"flockguard/{section}/ack", json.dumps(ack), qos=1)
        print(f"cmd s{section} {msg.payload.decode()} -> {ack['status']}", flush=True)

    def on_connect(_c, _u, _f, _rc, _p=None):
        for s in nodes:
            c.subscribe(f"flockguard/{s}/cmd", qos=1)

    c.on_message, c.on_connect = on_message, on_connect
    c.connect(a.host, a.port)
    c.loop_start()
    stop = threading.Event()
    try:
        while not stop.is_set():
            for s, node in nodes.items():
                r = node.reading()
                c.publish(f"flockguard/{s}/readings", json.dumps(r), qos=0)
                print(f"readings s{s} {r}", flush=True)
            stop.wait(a.period)
    except KeyboardInterrupt:
        pass
    c.loop_stop()


if __name__ == "__main__":
    main()
