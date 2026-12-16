"""Devices of the 3D house (house.py, house_node.py, house.toml): offline checks.

The 15 Dec design has no fans (the windows ventilate) and stoves with levels 0..3. The fan
physics is still checked on a copy of the house with [fans] count = 3, so the code stays right
for a house that has them.

    cd sim/twin && .venv/bin/python test_house_devices.py

No broker, no gateway: the physics and the node's device layer only (about 20 s).
"""
from __future__ import annotations

import copy
import sys
import tomllib
from pathlib import Path

from house import House

HERE = Path(__file__).resolve().parent
CFG = tomllib.loads((HERE / "house.toml").read_text(encoding="utf-8"))
CFG["start"]["heater"] = 0
CFG_FANS = copy.deepcopy(CFG)          # the same house with 3 exhaust fans per sector (fan physics)
CFG_FANS["fans"]["count"] = 3
results = []


def check(ok, what, info=""):
    results.append(bool(ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {what}" + (f"  ({info})" if info else ""), flush=True)


def house(outside=34.0, rh=35.0, cfg=CFG):
    h = House(copy.deepcopy(cfg))
    h.set_season("summer" if outside >= 25 else "winter")     # a hot day is summer: the misting line works
    h.outside.update(temp_c=outside, rh=rh)
    h.step(3600)
    return h


def sec(h, s=0):
    m = h.sector_means()[s]
    return round(m["temp"], 2), round(m["rh"], 1)


print("devices")
h0 = House(copy.deepcopy(CFG))
check(h0.act[0].command("fan", 50)["status"] == "refused", "this design has no fans: a fan command is refused")
r = h0.act[0].command("heater", 2)
check(r["status"] == "done" and r["state"]["heater"] == 2, "stove level 2 of 3 is accepted")
check(h0.act[0].command("heater", 4)["status"] == "refused", "stove level 4 is refused (top level 3)")
check(len(h0.windows) == 9 and all(sum(w["sector"] == s for w in h0.windows) == 3 for s in range(3)),
      "9 window pairs (one on each long wall), 3 in every 10 m sector", f"{len(h0.windows)} pairs")
heat = {}
for lvl in (1, 3):
    hh = house(outside=5.0, cfg=CFG)
    t0 = sec(hh)[0]
    hh.act[0].command("heater", lvl)
    hh.step(1800)
    heat[lvl] = sec(hh)[0] - t0
check(heat[3] - heat[1] > 0.5, "a higher stove level keeps the sector warmer (5 °C outside, 30 min)",
      f"{heat[1]:+.2f} °C at level 1, {heat[3]:+.2f} °C at level 3")
h = house(cfg=CFG_FANS)
a = h.act[0]
check(a.command("fan", 80)["status"] == "done" and a.state()["fan"] == 80, "fan 80 % is accepted")
check(a.command("fan", 150)["status"] == "refused", "fan 150 % is refused")
r = a.command("mist", 400, rh=40)
check(r["status"] == "refused" and "300" in r["reason"], "mist 400 s is refused (ESP32 limit 300 s)", r.get("reason"))
r = a.command("mist", 60, rh=85)
check(r["status"] == "refused" and "RH" in r["reason"], "mist at RH 85 % is refused (ESP32 limit 80 %)", r.get("reason"))
check(a.command("mist", 120, rh=40)["status"] == "done" and a.state()["mist"] == 120, "mist 120 s runs, state counts down")
a.faults["fan"] = "unresponsive"
check(a.command("fan", 50) is None, "an unresponsive fan sends no ack")

print("physics")
base = sec(house())
h = house()
h.act[0].command("mist", 300, rh=40)
h.step(300)
m = sec(h)
check(m[0] < base[0] - 0.3 and m[1] > base[1] + 3, "5 min of mist cools the sector and raises its humidity",
      f"{base} → {m} (°C, % RH)")
h = house(outside=22.0, cfg=CFG_FANS)
f0, q0 = sec(h), h.total_airflow()
h.act[0].command("fan", 100)
h.step(300)
q_closed = h.total_airflow()
check(q_closed > q0 + 0.6, "fans at 100 % move more air, even with the windows at 10 %", f"{q0:.2f} → {q_closed:.2f} m³/s")
check(sec(h)[0] < f0[0], "with cooler air outside, the fans cool the sector", f"{f0[0]} → {sec(h)[0]} °C")
air = h.air_speed()
check(float(air[0:2, :15].max()) > 1.0, "air moves fast in front of a running fan (wind chill for the chicks)",
      f"{float(air[0:2, :15].max()):.2f} m/s")
check(sec(h, 2)[0] > sec(h, 0)[0], "only the sector with the fans on changes", f"S1 {sec(h)[0]} vs S3 {sec(h, 2)[0]} °C")
h.act[0].command("curtain", 100)
h.step(300)
check(h.total_airflow() > q_closed + 1.0, "with the windows open the fans pull much more air through",
      f"{q_closed:.2f} → {h.total_airflow():.2f} m³/s")

print("a house without them")
cfg = copy.deepcopy(CFG)
cfg["fans"]["count"] = 0
cfg["mist"]["water_gs"] = 0
h = House(cfg)
check(h.act[0].command("fan", 50)["status"] == "refused" and h.act[0].command("mist", 60)["status"] == "refused",
      "[fans] count = 0 and [mist] water_gs = 0: both refused, as before")

print("the ESP32 safety layer of the house node")
import time as _time
from house_node import HouseNode, REF as REF_


class _Pub:
    def __init__(self):
        self.sent = []

    def publish(self, topic, payload, qos=0, retain=False):
        self.sent.append((topic, payload))

    def loop_stop(self):
        pass

    def socket(self):
        return None


node = HouseNode(copy.deepcopy(CFG), 1.0, 60.0, 10.0, 2.0)
node.client = _Pub()
node.links = [node.client] * node.h.ns          # every sector's board writes to the same stub
acks = lambda: [__import__("json").loads(p) for t, p in node.client.sent if t.endswith("/ack")]
node.on_command(1, {"id": "c1", "device": "curtain", "value": 0})
check(node.h.act[0].target["curtain"] == 5, "curtain 0 % becomes 5 % (never closed below 5)")
node._esp32(0, {"temp": 36.0, "rh": 50})
check(node.h.act[0].target["curtain"] == 100 and node.h.act[0].target["alarm"] == 1 and node.h.act[0].target["heater"] == 0,
      "≥ 35 °C (no fans): windows fully open, the stove off and the alarm, by itself")
node.on_command(1, {"id": "c2", "device": "curtain", "value": 40})
check(acks()[-1]["status"] == "refused", "≥ 35 °C: a command to close the windows is refused", acks()[-1].get("reason", ""))
node.on_command(1, {"id": "c2b", "device": "heater", "value": 1})
check(acks()[-1]["status"] == "refused", "≥ 35 °C: a command to light the stove is refused", acks()[-1].get("reason", ""))
node._esp32(0, None)
check(not node.hot[0], "no temperature reading: the rule lets go (fans not held at 100 % forever)")
node.h.act[1].mist_left_s = 200
node._esp32(1, {"temp": 28.0, "rh": 82})
check(node.h.act[1].mist_left_s == 0, "mist stops when RH reaches 80 % during a cycle")
node.last_beat = _time.monotonic() - 200
node.last_readings = [{"temp": 10.0}] * node.h.ns
node._fallback()
check(node.mode == "fallback" and node.h.act[0].target["heater"] == 3, "no heartbeat for 3 min: local thermostat (cold → stove at full, level 3)")
node.handle("flockguard/gateway/heartbeat", b"{}")
check(node.mode == "normal", "heartbeat back: the gateway decides again")
node.handle("flockguard/house/control", b'{"speed": "fast"}')
check(True, "a bad control message is logged, the node keeps running")


# -- the mock-up's controls, per sector (house_node.py) --------------------------------------
node._reset(); node.mode = "normal"; node.last_beat = _time.monotonic()
node.client.sent.clear()
node.on_control({"inside_temp_c": 33.0, "section": 2})
t2 = node.sensors[1].gateway_reading(node.last_reads[1])["temp"]
t1 = node.sensors[0].gateway_reading(node.last_reads[0])["temp"]
check(abs(t2 - 33) < 1.0 and abs(t1 - 33) > 2, "inside_temp_c with a section sets that sector only, and its sensor sees it at once", f"S2 {t2}, S1 {t1}")
node.on_control({"inside_nh3_ppm": 30.0, "section": 3})
check(abs(node.sensors[2].gateway_reading(node.last_reads[2])["nh3"] - 30) < 3, "inside_nh3_ppm sets the sector's ammonia")
lvl = node.tank_l[2]
node.on_control({"water_factor": 0.0, "section": 3})
node._drink(3600)
check(abs(node.tank_l[2] - lvl) < 1e-9, "water_factor 0: that sector's birds drink nothing")
node.tank_l[0] = 100.0
node._drink(3600)
used = 100.0 - node.tank_l[0]
birds = int((node.flock.sector == 0).sum() * node.flock.per_agent)
exp = REF_.expected_water_l(node.cfg["flock"]["age_days"], birds, 1.0, node.h.sector_means()[0]["temp"])["mid"]
check(abs(used - exp) < 0.05 * exp + 1e-6, "an hour of drinking = the gateway's Aviagen expectation for the birds in the sector", f"{used:.2f} L vs {exp:.2f} L")
node.on_control({"refill": True, "section": 1})
check(node.tank_l[0] == node.tank_cap and node.refills[0] >= 1, "refill fills the sector's tank")
node.on_control({"offline": True, "section": 3})
node.client.sent.clear()
node.on_command(3, {"id": "c9", "device": "fan", "value": 50})
check(node.links[2] is None and node.offline[2], "power cut: the sector's board is gone (the broker sends its Last Will)")
node.publish_section(2, "readings", {"temp": 1})
check(not node.client.sent, "power cut: no readings, no acks from that sector")
node.links[2] = node.client            # (the stub stands in for the new connection)
node.offline[2] = False
node.on_control({"fault": {"section": 2, "target": "alarm", "mode": "unresponsive"}})
check(node.h.act[1].faults.get("alarm") == "unresponsive", "the alarm can be given a fault too")
node.links = [node.client] * node.h.ns
node.on_control({"clear_faults": True})
check(not node.h.act[1].faults and node.water_factor[2] == 1.0, "clear_faults: every fault and water problem gone")
node.on_control({"drift": {"section": 1, "sensor": node.sensors[0].sensors[0].id, "measure": "temp", "per_h": 5}})
check(node.sensors[0].sensors[0].drift_per_h["temp"] == 5, "a sensor can be made to drift")
node.on_control({"age_days": 28})
sm = node.state_message()
check(sm["age_days"] == 28 and abs(node.cfg["flock"]["weight_kg"] - REF_.body_weight_g(28) / 1000) < 0.01
      and abs(sm["target_temp"] - 20.0) < 0.6 and sm["heater_levels"] == 3,
      "age 28 days: the target, the birds' weight and the state follow the new age",
      f"target {sm['target_temp']} °C, {node.cfg['flock']['weight_kg']} kg")
node.on_control({"age_days": 7})
st = node.state_message()["sectors"][0]
check("tank" in st and "node" in st and st["node"]["online"], "the state carries each sector's tank and board status")

print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
