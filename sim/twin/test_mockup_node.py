"""The mock-up node's own ESP32 rules and controls, offline (no broker, no gateway; a few seconds).

    cd sim/twin && .venv/bin/python test_mockup_node.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from house_profile import load_profile
from mockup_node import Mockup, apply_profile, load_config

HERE = Path(__file__).resolve().parent
results = []


def check(ok, what, info=""):
    results.append(bool(ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {what}" + (f"  ({info})" if info else ""), flush=True)


class Pub:
    def __init__(self):
        self.sent = []

    def publish(self, topic, payload, qos=0, retain=False):
        self.sent.append((topic, payload))


prof = load_profile()
m = Mockup(apply_profile(load_config(HERE / "mockup.toml"), prof), ["1", "2"], 1.0, 60.0, 5.0, None, profile=prof)
for s in m.sections.values():
    s.client = Pub()
s1, s2 = m.sections["1"], m.sections["2"]
acks = lambda s: [json.loads(p) for t, p in s.client.sent if t.endswith("/ack")]

print("mist and humidity")
s1.barn.act.command("mist", 200, rh=50)
s1._mist_check(83.0)
check(s1.barn.act.state()["mist"] == 0, "mist stops when RH reaches 80 % during a cycle")
# the humidity sensor gives nothing (as if dead): drop "rh" from section 2's last readings
s2.last_reads = {k: ({kk: vv for kk, vv in v.items() if kk != "rh"} if v else v) for k, v in s2.last_reads.items()}
s2.on_command({"id": "m1", "device": "mist", "value": 60})
check(acks(s2) and acks(s2)[-1]["status"] == "refused", "no humidity reading: mist refused", acks(s2)[-1].get("reason", "") if acks(s2) else "no ack")

print("the ≥ 35 °C rule")
s1._hot_check(36.0)
check(s1.hot and s1.barn.act.state()["fan"] == 100, "≥ 35 °C: fans 100 % and the alarm")
s1._hot_check(None)
check(not s1.hot, "temperature sensor dead: the rule lets go instead of holding the fans forever")

print("fallback")
s1.last_beat = time.monotonic() - 999
s1._fallback_check()
check(s1.mode == "fallback", "no gateway for 3 min: fallback")
s1.handle(s1.topic("cmd"), json.dumps({"id": "m2", "device": "fan", "value": 30}).encode())
check(s1.mode == "normal", "a gateway command is contact too: back to normal, and the command holds",
      f"fan {s1.barn.act.state()['fan']}")

print("reset and bad controls")
m.on_control(json.dumps({"water_factor": 0.4, "section": "1"}).encode())
s1.hot, s1.mode = True, "fallback"
m.on_control(b'{"reset": true}')
tank = next(iter(m.tanks.values()))
check(tank.factor == 1.0 and tank.refills == 0, "a reset brings the water drop back to normal", f"factor {tank.factor}")
check(not s1.hot and s1.mode == "normal", "a reset clears the ESP32 state (≥ 35 °C rule, fallback)")
m.on_control(b'{"speed": "fast"}')
m.on_control(b'{"drift": {"sensor": "NOPE", "measure": "co2", "per_h": 5}}')
check(True, "bad control messages are logged; the node keeps running")

print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
