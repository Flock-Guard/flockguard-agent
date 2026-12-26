"""Simulated house v2: four ESP32 nodes (gateway sections 1..4) plus the chick flock.

    .venv\\Scripts\\python house_node.py --speed 10

Gateway topics, the same contract as node.py, one set per sector (section = sector number):
    flockguard/<s>/readings   every --every simulated seconds
    flockguard/<s>/cmd        {"id","device","value"}: curtain (= window opening %), heater, alarm,
                              fan (exhaust fans 0..100 %) and mist (cycle seconds; refused above
                              300 s or at RH >= 80 %, like the ESP32). Fans and mist are a
                              simulation extra: the Blender house has neither (house.toml).
    flockguard/<s>/ack
Simulation-only topics:
    flockguard/house/state    node -> 3D viewer, a few times per second
    flockguard/house/control  JSON, one of:
        {"scenario": "normal"|"cold_night"|"humid"|"wet_spot"|"draft"|"heat"}
        {"outside": {"temp_c": 5, "rh": 80, "wind_ms": 4, "wind_from": "north"}}
        {"wet_spot": true} or {"wet_spot": {"on": true, "xy": [22, 3]}}
        {"birds": 1200}                  grow or shrink the flock now (kept after a reset)
        {"season": "summer"|"winter"}    summer: the coal stoves are out (heater refused, off);
                                         winter: the misting line is drained (mist refused). The
                                         scenarios set it too: heat = summer; normal, cold_night,
                                         draft = winter (house.toml [season] name, default winter)
        {"spread": {"seconds": 300}}     worker.py: the worker walks through and the chicks spread
                                         between the stoves that are on
        {"speed": 20}  {"pause": true}  {"reset": true}
        {"fault": {"section": 2, "target": "curtain"|"heater"|"fan"|"mist"|"alarm"|<sensor id>, "mode": "stuck"|"unresponsive"|"dead"|null}}
    The same controls as the mock-up (mockup_node.py), per sector with "section": 2 (no section = every sector):
        {"offline": true, "section": 2}       the node loses power: no readings, no acks, its Last Will
                                              sets flockguard/2/status "offline"; false = power back
        {"water_factor": 0.5, "section": 3}   the birds drink 50 % of normal (water drop, goal 3: a
                                              clogged drinker line or a half-closed valve)
        {"refill": true, "section": 1}        fill the tank now (the worker does it after a task)
        {"inside_temp_c": 33, "section": 2}   set the sector's air now (also inside_rh, inside_nh3_ppm,
                                              inside_co2_ppm); the sensors see it at once
        {"drift": {"section": 2, "sensor": "S2-T1", "measure": "temp", "per_h": 2}}
        {"clear_faults": true}                every device and sensor fault cleared, every node online
Each sector also publishes flockguard/<s>/status ("online" retained, "offline" by Last Will), like
every real board (contracts #1). Water: the birds in each sector drink what the gateway expects for
their age and temperature (gateway/flockguard/reference.py, Aviagen), on real time, so goal 3 and
GET /water judge this house correctly.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import queue
import sys
import time
import tomllib
import uuid
from pathlib import Path

import numpy as np
import paho.mqtt.client as mqtt

from chicks import Flock
from camera import make_cameras
from house import House, RH_HARD_MAX
from physics import sat_vapour, target_temp
from sensors import SensorSet

HERE = Path(__file__).resolve().parent


from physics import REF        # gateway/flockguard/reference.py, or FG_REFERENCE_PATH

SCENARIOS = {
    # name: (outside overrides, wet spot on)
    "normal": ({}, False),
    "cold_night": ({"temp_c": 2.0, "rh": 85.0, "wind_ms": 4.0, "wind_from": "north"}, False),
    "humid": ({"temp_c": 24.0, "rh": 97.0, "wind_ms": 0.8}, False),     # a humid warm day: heating can't dry it
    "wet_spot": ({}, True),
    "draft": ({"temp_c": 8.0, "rh": 70.0, "wind_ms": 9.0, "wind_from": "north"}, False),
    "heat": ({"temp_c": 33.0, "rh": 40.0, "wind_ms": 1.5}, False),
}
# The season each scenario happens in (None = keeps the current one). Summer: no stoves; winter:
# no misting (house.py House.SEASON_OFF).
SCENARIO_SEASON = {"normal": "winter", "cold_night": "winter", "draft": "winter",
                   "heat": "summer", "humid": None, "wet_spot": None}   # humid 24 °C: spring or autumn


class HouseNode:
    def __init__(self, cfg: dict, speed: float, every_s: float, warmup_min: float, state_hz: float):
        self.cfg = cfg
        self.speed = speed
        self.every_s = every_s
        self.warmup_min = warmup_min
        self.state_period = 1.0 / state_hz
        self.paused = False
        self.inbox: queue.Queue = queue.Queue()
        self.mode = "normal"                     # normal | fallback (no gateway for 3 min)
        self.last_beat = time.monotonic()        # grace period at start, like a board after boot
        self.events: list[dict] = []
        self.node_id = uuid.uuid4().hex[:8]
        self.links: list = []                    # one MQTT client per sector (its own Last Will)
        self.offline: list[bool] = []
        self._reset()

    def _reset(self):
        h = House(self.cfg)
        h.step(self.warmup_min * 60)
        h.time_s = 0.0
        self.h = h
        self.flock = Flock(h, self.cfg)
        wx = float(self.cfg["litter"]["wet_spot_xy"][0])          # the leaking drinker's sector
        self.wet_sector = min(h.ns - 1, int(wx // h.sec_len))
        self.flock.step(1.0)
        self.cams = make_cameras(h, self.flock, self.cfg)     # [] unless [camera] enabled (--camera)
        self.next_frame = 0.0
        self.sensors = []
        for s in range(h.ns):
            sub = {"sensors": [x for x in self.cfg["sensors"] if int(x["sector"]) == s + 1]}
            self.sensors.append(SensorSet(sub, h, seed=s + 1))
        self.last_reads = [ss.read_all() for ss in self.sensors]
        self.last_readings = [None] * h.ns
        self.hot = [False] * h.ns               # the >= 35 °C rule, per sector
        self.mode = "normal"
        self.last_beat = time.monotonic()
        tk = self.cfg.get("tank", {})
        self.tank_cap = float(tk.get("capacity_l", 200.0))
        self.tank_refill_at = float(tk.get("refill_below_l", 40.0))   # the float valve; 0 = none
        self.tank_l = [self.tank_cap * (0.55 + 0.1 * s) for s in range(h.ns)]
        self.water_factor = [1.0] * h.ns
        self.refills = [0] * h.ns
        if len(self.offline) != h.ns:
            self.offline = [False] * h.ns
        elif any(self.offline):                  # a reset brings power back to every node
            for s in range(h.ns):
                if self.offline[s]:
                    self.go_offline(s, False)
        self.next_publish = 0.0
        self.events.clear()
        self.behaviour = self.flock.behaviour()
        self._event("reset", f"settled {self.warmup_min:.0f} min, target {target_temp(self.cfg['flock']['age_days']):.1f} °C")

    def _event(self, kind, text, **extra):
        e = {"t": round(self.h.time_s, 1), "kind": kind, "text": text, **extra}
        self.events.append(e)
        del self.events[:-60]
        print(f"[{self.h.time_s / 60:7.1f} min] {kind:8s} {text}", flush=True)

    def _drink(self, real_s: float):
        """Water tank per sector: the birds in it drink what the gateway expects (reference.py: Aviagen
        feed × 1.6–1.8 L/kg, more above 21 °C), times water_factor (a water problem, goal 3).

        On real time, not simulated time (like mockup_node.py): the gateway measures water
        per real hour, so at --speed 10 a simulated clock would look like birds drinking 10x."""
        per_sector = np.bincount(self.flock.sector, minlength=self.h.ns) * self.flock.per_agent
        age = self.cfg["flock"]["age_days"]
        for s, m in enumerate(self.h.sector_means()):
            per_h = REF.expected_water_l(age, int(per_sector[s]), 1.0, float(m["temp"]))["mid"]
            leak = float(self.cfg["litter"].get("leak_lph", 0.0)) if self.h.wet_spot and s == self.wet_sector else 0.0
            self.tank_l[s] = max(0.0, self.tank_l[s] - (per_h * self.water_factor[s] + leak) * real_s / 3600.0)
            if self.tank_refill_at > 0 and self.tank_l[s] < self.tank_refill_at:
                self.refill(s, "float valve")

    def refill(self, s: int, who: str):
        self.tank_l[s] = self.tank_cap
        self.refills[s] += 1
        self._event("refill", f"sector {s + 1} water tank refilled to {self.tank_cap:.0f} L ({who})", section=s + 1)

    def reading(self, s: int) -> dict | None:
        r = self.sensors[s].gateway_reading(self.last_reads[s])
        if r is not None:
            r = {**r, "tank_l": round(self.tank_l[s], 1),
                 "state": self.h.act[s].state()}     # device state in every reading (contracts #1)
        return r

    def advance(self, sim_s: float, real_s: float | None = None):
        """sim_s of climate and chicks; the tanks drink real_s (default: the same)."""
        self._drink(sim_s if real_s is None else real_s)
        self.h.step(sim_s)
        for ss in self.sensors:
            ss.step(sim_s)
        self.flock.step(sim_s)

    # -- MQTT -------------------------------------------------------------------
    def connect(self, host, port):
        """One client for the simulation topics, and one per sector like a real board (its own
        Last Will, so a power cut in one sector shows as that section "offline")."""
        self.host, self.port = host, port
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"flockguard-house-{self.node_id}")

        def on_connect(cl, *_a):
            cl.subscribe("flockguard/house/control", qos=1)
            cl.subscribe("flockguard/house/state")
            cl.subscribe("flockguard/gateway/heartbeat")

        c.on_connect = on_connect
        c.on_message = lambda cl, u, msg: self.inbox.put((msg.topic, msg.payload))
        c.connect(host, port)
        c.loop_start()
        self.client = c
        self.links = [self._link(s) for s in range(self.h.ns)]

    def _link(self, s: int):
        sec = s + 1
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"flockguard-house-{self.node_id}-s{sec}")
        c.will_set(f"flockguard/{sec}/status", "offline", qos=1, retain=True)

        def on_connect(cl, *_a):
            cl.subscribe(f"flockguard/{sec}/cmd", qos=1)
            cl.publish(f"flockguard/{sec}/status", "online", qos=1, retain=True)

        c.on_connect = on_connect
        c.on_message = lambda cl, u, msg: self.inbox.put((msg.topic, msg.payload))
        c.connect(self.host, self.port)
        c.loop_start()
        return c

    def go_offline(self, s: int, off: bool):
        if not 0 <= s < self.h.ns or off == self.offline[s]:
            return
        if off:
            # a power cut: the board just stops, no clean DISCONNECT, so the broker sends the Last Will
            link = self.links[s] if s < len(self.links) else None
            if link is not None:
                link.loop_stop()
                try:
                    link.socket().close()
                except Exception:  # noqa: BLE001
                    pass
                self.links[s] = None
            self.offline[s] = True
            self._event("offline", f"S{s + 1} node lost power: no readings, no acks", section=s + 1)
        else:
            self.offline[s] = False
            if s < len(self.links):
                self.links[s] = self._link(s)
            self._event("online", f"S{s + 1} node back", section=s + 1)

    def publish(self, topic, data, qos=0):
        self.client.publish(topic, json.dumps(data, separators=(",", ":")), qos=qos)

    def publish_section(self, s: int, kind: str, data, qos=0):
        """Through sector s's own board; nothing while it has no power."""
        link = self.links[s] if s < len(self.links) else None
        if link is None or self.offline[s]:
            return
        link.publish(f"flockguard/{s + 1}/{kind}", json.dumps(data, separators=(",", ":")), qos=qos)

    def handle(self, topic, payload):
        if topic == "flockguard/gateway/heartbeat":
            self._contact("heartbeat")
            return
        try:
            data = json.loads(payload)
        except ValueError:
            return
        parts = topic.split("/")
        try:
            self._dispatch(parts, data)
        except Exception as e:  # noqa: BLE001  a bad message must not stop the simulation
            self._event("error", f"message on {topic} ignored: {e!r}"[:300])

    def _dispatch(self, parts, data):
        if parts[1] == "house":
            if parts[2] == "control":
                self.on_control(data)
            elif parts[2] == "state" and data.get("node_id") not in (None, self.node_id):
                self._event("error", f"another house node ({data['node_id']}) is running: stop one of them")
        elif parts[2] == "cmd":
            if self.offline[int(parts[1]) - 1]:
                return                                   # no power: the command is lost
            self._contact("command")
            self.on_command(int(parts[1]), data)

    # -- the ESP32 safety layer, as on every real node (contracts #1, mockup_node.py) ----------
    HOT_C, CURTAIN_MIN, FALLBACK_S = 35.0, 5.0, 180.0

    def _contact(self, how: str):
        self.last_beat = time.monotonic()
        if self.mode == "fallback":
            self.mode = "normal"
            self._event("fallback", f"gateway {how}: the gateway decides again")

    def _force(self, s: int, device: str, value: float, why: str):
        a = self.h.act[s]
        if a.faults.get(device) in ("stuck", "unresponsive"):
            return
        if device == "mist":
            if a.mist_left_s > 0 and value == 0:
                a.mist_left_s = 0.0
                self._event("local", f"S{s + 1} mist stopped: {why}", section=s + 1)
            return
        if device == "fan" and not a.has_fans:
            return
        if device in a.season_off:
            return
        if a.target[device] != value:
            a.target[device] = value
            self._event("local", f"S{s + 1} {device} → {value:g}: {why}", section=s + 1, device=device, value=value)

    def _esp32(self, s: int, reading: dict | None):
        """After each reading: the ≥ 35 °C rule, the humidity limit during a mist cycle."""
        t = (reading or {}).get("temp")
        rh = (reading or {}).get("rh")
        if t is not None and t >= self.HOT_C:
            if not self.hot[s]:
                self.hot[s] = True
                self._event("hot", f"S{s + 1} {t:.1f} °C ≥ {self.HOT_C:g} °C: "
                                   f"{'all fans' if self.h.act[s].has_fans else 'windows fully open'} and the alarm", section=s + 1)
            self._force(s, "fan" if self.h.act[s].has_fans else "curtain", 100, f"≥ {self.HOT_C:g} °C")
            self._force(s, "heater", 0, f"≥ {self.HOT_C:g} °C")
            self._force(s, "alarm", 1, f"≥ {self.HOT_C:g} °C")
        elif self.hot[s] and (t is None or t < self.HOT_C - 1):
            self.hot[s] = False
            self._event("hot", f"S{s + 1}: the ≥ {self.HOT_C:g} °C rule is released, the gateway decides", section=s + 1)
        if self.h.act[s].mist_left_s > 0 and (rh is None or rh >= RH_HARD_MAX):
            self._force(s, "mist", 0, "RH unknown" if rh is None else f"RH {rh:.0f}% ≥ {RH_HARD_MAX:g}%")

    def set_age(self, age: int):
        """Make the flock `age` days old: target temperature, body weight (heat, moisture, CO2 and
        ammonia from the birds), chick comfort and drawn size, and the water they drink all follow
        the age. The gateway reads the new age from the state and uses that age's rules."""
        fl = self.cfg["flock"]
        fl["age_days"] = age
        fl["weight_kg"] = round(REF.body_weight_g(age) / 1000.0, 3)
        self.flock.comfort = target_temp(age)
        self.behaviour = self.flock.behaviour()
        self._event("control", f"flock age {age} days: {fl['weight_kg']:g} kg a bird, "
                               f"target {target_temp(age):.1f} °C")

    def _fallback(self):
        silent = time.monotonic() - self.last_beat
        if self.mode == "normal" and silent > self.FALLBACK_S:
            self.mode = "fallback"
            self._event("fallback", f"no gateway heartbeat for {silent:.0f} s: local thermostat in every sector")
        if self.mode != "fallback":
            return
        tgt = target_temp(self.cfg["flock"]["age_days"])
        for s, r in enumerate(self.last_readings):
            t = (r or {}).get("temp")
            if t is None or self.offline[s]:          # a board with no power does nothing
                continue
            a = self.h.act[s]
            if t < tgt - 1:
                self._force(s, "heater", a.heater_levels, f"fallback: {t:.1f} °C < target {tgt:.1f} − 1")
            elif t > tgt:
                self._force(s, "heater", 0, f"fallback: {t:.1f} °C > target {tgt:.1f}")
            if not self.hot[s]:
                vent = max(10, min(100, round((t - tgt) * 2) * 10))
                if a.has_fans:
                    self._force(s, "fan", vent, f"fallback: {t:.1f} °C")
                else:                                   # no fans: the local thermostat opens the windows
                    self._force(s, "curtain", max(self.CURTAIN_MIN, vent), f"fallback: {t:.1f} °C")

    def on_command(self, section: int, cmd: dict):
        if not 1 <= section <= self.h.ns:
            return
        cid, dev, val = cmd.get("id", ""), cmd.get("device"), cmd.get("value")
        rh = (self.reading(section - 1) or {}).get("rh")
        ack = None
        try:
            v = float(val)
        except (TypeError, ValueError):
            v = None
        vent = "fan" if self.h.act[section - 1].has_fans else "curtain"
        if v is not None and self.hot[section - 1] and ((dev == vent and v < 100) or (dev == "alarm" and v < 0.5)
                                                         or (dev == "heater" and v > 0)):
            ack = {"status": "refused", "reason": f"ESP32 safety layer: ≥ {self.HOT_C:g} °C, "
                                                  f"{'fans stay 100 %' if vent == 'fan' else 'windows stay fully open'}, "
                                                  f"the stove off and the alarm on"}
        elif v is not None and dev == "mist" and v > 0 and rh is None:
            ack = {"status": "refused", "reason": "ESP32 safety layer: no humidity reading, no mist"}
        else:
            if dev == "curtain" and v is not None:
                val = max(v, self.CURTAIN_MIN)          # the ESP32 never closes a curtain below 5 %
            ack = self.h.act[section - 1].command(dev, val, rh=rh)
        extra = {"section": section, "device": dev, "value": val, "id": cid}
        if ack is None:
            self._event("no_ack", f"S{section} {dev} → {val}: device unresponsive", **extra)
            return
        self.publish_section(section - 1, "ack", {"id": cid, **ack}, qos=1)
        if ack["status"] == "done":
            self._event("cmd", f"S{section} {dev} → {val}", **extra)
        else:
            self._event("refused", f"S{section} {dev} → {val}: {ack['reason']}", **extra)

    def _sectors(self, c: dict) -> list[int]:
        """0-based sectors a control is for: "section": 2 → [1]; none → all."""
        sec = c.get("section")
        if sec in (None, "", "all"):
            return list(range(self.h.ns))
        try:
            s = int(sec) - 1
        except (TypeError, ValueError):
            return []
        return [s] if 0 <= s < self.h.ns else []

    def _set_air(self, sectors: list[int], field: str, value: float):
        h = self.h
        m = np.isin(h.sector_map, sectors)
        if field == "temp":
            rh = h.rh.copy()
            h.T[m] = value
            h.vap[m] = (rh / 100 * sat_vapour(h.T))[m]
        elif field == "rh":
            h.vap[m] = (max(0.0, min(100.0, value)) / 100 * sat_vapour(h.T))[m]
        else:
            getattr(h, field)[m] = max(0.0, value)
        for s in sectors:                        # the sensors see it at once (a step, not a drift)
            for x in self.sensors[s].sensors:
                x.lagged = None
            self.sensors[s].step(0.0)
            self.last_reads[s] = self.sensors[s].read_all()

    def on_control(self, c: dict):
        h = self.h
        if c.get("reset"):
            self._reset()
            return
        secs = self._sectors(c)
        names = ", ".join(f"S{s + 1}" for s in secs) or "?"
        if "offline" in c:
            for s in secs:
                self.go_offline(s, bool(c["offline"]))
        if c.get("down"):                       # one bird goes down (camera tests): in the camera's view if any
            for s in secs:
                box = self.cams[s].box if self.cams else None
                k = self.flock.put_down(box=box, section=None if box else s)
                self._event("control", f"S{s + 1}: a bird is down and stops moving"
                            + (" (under the camera)" if box else "") if k is not None else f"S{s + 1}: no bird to put down",
                            section=s + 1)
        if "water_factor" in c:
            for s in secs:
                self.water_factor[s] = max(0.0, float(c["water_factor"]))
            self._event("control", f"{names}: birds drink ×{float(c['water_factor']):g} of normal", section=c.get("section"))
        if c.get("refill"):
            for s in secs:
                self.refill(s, c.get("who", "control"))
        for key, field, unit in (("inside_temp_c", "temp", "°C"), ("inside_rh", "rh", "% RH"),
                                 ("inside_nh3_ppm", "nh3", "ppm NH3"), ("inside_co2_ppm", "co2", "ppm CO2")):
            if key in c:
                self._set_air(secs, field, float(c[key]))
                self._event("control", f"{names}: inside air set to {float(c[key]):g} {unit}", section=c.get("section"))
        if "drift" in c:
            d = c["drift"]
            for s in self._sectors(d):
                x = next((x for x in self.sensors[s].sensors if x.id == d.get("sensor")), None)
                if x is not None and d.get("measure") in x.drift_per_h:
                    x.drift_per_h[d["measure"]] = float(d.get("per_h", 0.0))
                    self._event("fault", f"S{s + 1} {x.id} {d['measure']} drifts {float(d.get('per_h', 0)):+g}/h", section=s + 1)
                else:
                    self._event("error", f"S{s + 1}: no sensor {d.get('sensor')} measuring {d.get('measure')}")
        if c.get("clear_faults"):
            for s in range(h.ns):
                h.act[s].faults.clear()
                for x in self.sensors[s].sensors:
                    x.fault = None
                    x.drift_per_h = {m: 0.0 for m in x.drift_per_h}
                    x.offset = {m: 0.0 for m in x.offset}
                self.water_factor[s] = 1.0
                self.go_offline(s, False)
            self._event("fault", "every fault cleared, every node online")
        if "note" in c:                      # from observer.py: what the camera reported to the agent
            self._event(str(c.get("kind", "vision"))[:12], str(c["note"])[:400], section=c.get("section"))
        if "season" in c:                    # {"season": "summer"|"winter"}
            self._event("control", f"season: {h.set_season(str(c['season']))}")
        if "spread" in c:                    # worker.py: the worker walks through and spreads the chicks
            sp = c["spread"] if isinstance(c["spread"], dict) else {}
            n = self.flock.spread(float(sp.get("seconds", 300)))
            self._event("worker", f"S{sp.get('section') or ''}: worker walks through the house; "
                                  f"{n} chick groups spread between the stoves that are on", section=sp.get("section"))
        if "speed" in c:
            self.speed = max(0.1, min(60.0, float(c["speed"])))
            self._event("control", f"speed ×{self.speed:g}")
        if "pause" in c:
            self.paused = bool(c["pause"])
            self._event("control", "paused" if self.paused else "running")
        if "scenario" in c:
            name = c["scenario"]
            if name in SCENARIOS:
                out, wet = SCENARIOS[name]
                h.outside = {**self.cfg["outside"], **out}
                h.wet_spot = wet
                if SCENARIO_SEASON.get(name) and SCENARIO_SEASON[name] != h.season:
                    self._event("scenario", f"season: {h.set_season(SCENARIO_SEASON[name])}")
                self._event("scenario", f"{name}: outside {h.outside['temp_c']:g} °C, RH {h.outside['rh']:g} %, "
                                        f"wind {h.outside['wind_ms']:g} m/s from {h.outside.get('wind_from', 'north')}")
            else:
                self._event("error", f"unknown scenario '{name}'")
        if "outside" in c:
            for k, v in c["outside"].items():
                if k in h.outside:
                    h.outside[k] = v if k == "wind_from" else float(v)
            self._event("control", f"outside: {h.outside['temp_c']:g} °C, RH {h.outside['rh']:g} %, "
                                   f"wind {h.outside['wind_ms']:g} m/s from {h.outside.get('wind_from', 'north')}")
        if "wet_spot" in c:
            w = c["wet_spot"]
            if isinstance(w, dict):
                h.wet_spot = bool(w.get("on", True))
                if "xy" in w:
                    h.wet_xy = [float(w["xy"][0]), float(w["xy"][1])]
            else:
                h.wet_spot = bool(w)
            self._event("control", f"wet spot {'on' if h.wet_spot else 'off'}")
        if "age_days" in c:                      # the viewer's age slider: the whole flock is now this old
            try:
                age = max(0, min(56, int(round(float(c["age_days"])))))
            except (TypeError, ValueError):
                age = None
            if age is not None:
                self.set_age(age)
        if "birds" in c:
            try:
                n = self.flock.set_birds(int(c["birds"]))
            except (TypeError, ValueError):
                n = None
            if n is not None:
                self.cfg["flock"]["birds"] = n
                self.behaviour = self.flock.behaviour()
                self._event("control", f"flock: {n} birds ({self.flock.n} simulated chicks)")
        if "litter_replace" in c:                # worker.py: wet litter in a sector swapped for dry
            s = int(c["litter_replace"].get("section", 0)) - 1
            if 0 <= s < h.ns:
                m = (h.sector_map == s) & (h.litter > float(c["litter_replace"].get("above", 0.1)))
                h.litter[m] = 0.0
                self._event("worker", f"S{s + 1}: {m.sum() * h.dx * h.dx:g} m² of wet litter replaced",
                            section=s + 1)
        if "fault" in c:
            f = c["fault"]
            s = int(f.get("section", 1)) - 1
            target, mode = f.get("target"), f.get("mode")
            sensor = next((x for x in self.sensors[s].sensors if x.id == target), None) if 0 <= s < h.ns else None
            if sensor:
                sensor.fault = mode
                if not mode:                     # repaired: recalibrated too (no drift, no offset)
                    sensor.drift_per_h = {m: 0.0 for m in sensor.drift_per_h}
                    sensor.offset = {m: 0.0 for m in sensor.offset}
            elif target in ("curtain", "heater", "fan", "mist", "alarm") and 0 <= s < h.ns:
                if mode:
                    h.act[s].faults[target] = mode
                else:
                    h.act[s].faults.pop(target, None)
            else:
                self._event("error", f"unknown fault target '{target}'")
                return
            self._event("fault", f"S{s + 1} {target}: {mode or 'cleared'}")

    def state_message(self) -> dict:
        h = self.h
        f = h.fields()
        air = h.air_speed()
        r1 = lambda a: [[round(float(v), 1) for v in row] for row in a]
        sectors = []
        means = h.sector_means()
        for s in range(h.ns):
            a = h.act[s]
            sensors = []
            for x in self.sensors[s].sensors:
                sensors.append({"id": x.id, "type": x.kind, "x": x.x, "y": x.y, "fault": x.fault,
                                "drift": {m: round(v, 2) for m, v in x.offset.items() if abs(v) >= 0.05 or x.drift_per_h[m]},
                                "read": self.last_reads[s].get(x.id),
                                "true": {m: round(v, 2) for m, v in h.at(x.x, x.y).items() if m in x.measures}})
            sectors.append({
                "id": s + 1,
                "devices": {"target": a.state(), "actual": {k: round(v, 2) for k, v in a.actual.items()},
                            "faults": a.faults},
                "reading": self.reading(s),
                "sensors": sensors,
                "behaviour": self.behaviour[s],
                "mean": {k: round(v, 2) for k, v in means[s].items()},
                "heater_xy": list(h.heater_xy(s)),
                "node": {"online": not self.offline[s], "mode": self.mode, "hot": self.hot[s]},
                "tank": {"level_l": round(self.tank_l[s], 4), "capacity_l": self.tank_cap,
                         "factor": self.water_factor[s], "refills": self.refills[s]},
            })
        return {
            "node_id": self.node_id,
            "t": round(h.time_s, 1), "speed": self.speed, "paused": self.paused,
            "target_temp": round(target_temp(self.cfg["flock"]["age_days"]), 1),
            "age_days": self.cfg["flock"]["age_days"],
            "heater_levels": max(1, int(self.cfg.get("heater", {}).get("levels", 1))),
            "outside": h.outside,
            "season": h.season,
            "wet_spot": {"on": h.wet_spot, "xy": h.wet_xy, "size": self.cfg["litter"]["wet_spot_size_m"]},
            "grid": {"nx": h.nx, "ny": h.ny, "cell_m": h.dx, "length": h.nx * h.dx, "width": h.ny * h.dx,
                     "sectors": h.ns},
            "fields": {"temp": r1(f["temp"]), "rh": r1(f["rh"]), "co2": [[round(float(v)) for v in row] for row in f["co2"]],
                       "nh3": r1(f["nh3"]), "litter": [[round(float(v), 2) for v in row] for row in f["litter"]], "air": [[round(float(v), 2) for v in row] for row in air]},
            "fans": [{"x": f["x"], "y": f["y"], "sector": f["sector"] + 1,
                      "speed": round(h.act[f["sector"]].actual["fan"] / 100, 3)} for f in h.fans],
            "mist": [{"sector": s + 1, "on": bool(h.act[s].actual["mist"] > 0), "left_s": round(h.act[s].mist_left_s),
                      "y": self.cfg.get("mist", {}).get("y_m", 6.0),
                      "x0": s * h.sec_len + self.cfg.get("mist", {}).get("margin_m", 1.0),
                      "x1": (s + 1) * h.sec_len - self.cfg.get("mist", {}).get("margin_m", 1.0)} for s in range(h.ns)]
                    if self.cfg.get("mist", {}).get("water_gs", 0) > 0 else [],
            "windows": [{"x": w["x"], "sector": w["sector"] + 1, "open": round(h.act[w["sector"]].actual["curtain"] / 100, 3)}
                        for w in h.windows],
            "chicks": {"x": [round(float(v), 2) for v in self.flock.x], "y": [round(float(v), 2) for v in self.flock.y],
                       "sector": [int(v) + 1 for v in self.flock.sector]},
            "birds": self.flock.birds, "birds_per_agent": self.flock.per_agent,
            "airflow_m3s": round(h.total_airflow(), 2),
            "sectors": sectors,
            "cameras": [cam.footprint() for cam in self.cams],
            "events": self.events[-30:],
        }

    def loop(self, tick=0.05):
        last_state = 0.0
        last = time.monotonic()
        while True:
            now = time.monotonic()
            real_dt, last = now - last, now
            while not self.inbox.empty():
                self.handle(*self.inbox.get_nowait())
            if not self.paused:
                step = min(real_dt, 0.5)
                self.advance(step * self.speed, step)
            if self.h.time_s >= self.next_publish:
                self.behaviour = self.flock.behaviour()
                for s, ss in enumerate(self.sensors):
                    self.last_reads[s] = ss.read_all()
                    r = self.reading(s)
                    self.last_readings[s] = r
                    if self.offline[s]:
                        continue                             # no power: no reading, no safety layer
                    self._esp32(s, r)
                    if r is not None:
                        r["state"] = self.h.act[s].state()      # after the ESP32's own rules
                    if not self.offline[s]:
                        self.publish_section(s, "readings", r, qos=1)
                self._fallback()
                self.next_publish = self.h.time_s + self.every_s
            if self.cams and self.h.time_s >= self.next_frame:
                for s, cam in enumerate(self.cams):
                    if not self.offline[s]:                 # the camera hangs on the section's power
                        fr = cam.frame()
                        fr.pop("sim_truth_n", None)
                        self.publish_section(s, "camera", fr, qos=0)
                self.next_frame = self.h.time_s + float(self.cams[0].c["every_s"])
            if now - last_state >= self.state_period:
                self.publish("flockguard/house/state", self.state_message())
                last_state = now
            time.sleep(max(0.0, tick - (time.monotonic() - now)))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Simulated FlockGuard house (sectors from house.toml, 3 by default) with chicks")
    ap.add_argument("--config", default=str(HERE / "house.toml"))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--every", type=float, default=60.0)
    ap.add_argument("--warmup", type=float, default=180.0)
    ap.add_argument("--state-hz", type=float, default=2.0)
    ap.add_argument("--fallback-s", type=float, default=HouseNode.FALLBACK_S,
                    help="seconds without a gateway heartbeat before the local thermostat (ESP32: 180)")
    ap.add_argument("--camera", action="store_true",
                    help="a simulated top-view camera per section (camera.py): frames on flockguard/<s>/camera")
    a = ap.parse_args()
    HouseNode.FALLBACK_S = a.fallback_s
    with open(a.config, "rb") as f:
        cfg = tomllib.load(f)
    if a.camera:
        cfg.setdefault("camera", {})["enabled"] = True
    node = HouseNode(cfg, a.speed, a.every, a.warmup, a.state_hz)
    node.connect(a.host, a.port)
    print(f"house node: {node.h.ns} sections on {a.host}:{a.port}, speed ×{a.speed:g}", flush=True)
    try:
        node.loop()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
