"""The two-section mock-up as a simulation: what the gateway will meet on integration day.

    cd sim/twin
    .venv/bin/python mockup_node.py --port 1884                  # sections 1 and 2, real time
    .venv/bin/python mockup_node.py --port 1884 --speed 10       # climate 10x faster

Each section is one ESP32 node, as in the proposal (section 5): the v1 physics of one section
(physics.py: fans, curtain, heater, mist, ammonia, CO2), its sensors (sensors.py), and the fixed
safety layer the firmware must have. Each node has its own MQTT connection, like a real board,
so one can go offline while the other keeps working.

House layout = the real mock-up (hardware/mockup, PR #83), read from the same file the gateway
uses on demo day, gateway/profiles/mockup.env (--profile; --profile none = the older layout,
each section with its own exhaust fans, heater and 200 L tank):
    FG_SHARED_AIR=1        one open space: the two zones exchange air (faster with the fans on)
    FG_FAN_ROLE=mixing     the hanging fans only stir the air; the curtains ventilate
    FG_HEATER_SECTIONS=1   one stove, on section 1's relay; section 2's node refuses "heater"
    FG_TANK_SECTIONS=1:1,2 one tank, read by section 1 (section 2 sends "tank_l": null), feeding
                           both drinkers through a drip; no float valve: someone refills it
    FG_TANK_CAPACITY_L, FG_BIRDS_PER_SECTION   the tank and the drip rate (Aviagen, top of range)
    FG_FLOCK_START         the flock age, so the target temperature matches the gateway's
    FG_FIXED_WEATHER       the room the mock-up stands in = "outside"
The climate physics stays house-sized (a stand-in for the box's dynamics); only the layout,
the tank and the water follow the real mock-up.

MQTT contract (docs/contracts.md, with the Issue #1 additions):
    flockguard/<s>/readings   node -> gateway  {"temp","rh","co2","nh3","tank_l","ok","state":{devices}}
    flockguard/<s>/cmd        gateway -> node  {"id","device","value"}
    flockguard/<s>/ack        node -> gateway  {"id","status":"done"|"refused","state":{..},"reason"}
    flockguard/<s>/status     node, retained: "online", and "offline" by MQTT Last Will
    flockguard/gateway/heartbeat   gateway -> nodes; none for [esp32] fallback_after_s = fallback

ESP32 safety layer ([esp32] in mockup.toml), applied whatever the gateway asks:
    * no mist at RH >= 80 %, no mist cycle longer than 300 s
    * the curtain never closes below 5 %
    * at >= 35 °C: all fans 100 % and the alarm, and commands that lower them are refused
    * no heartbeat for 3 minutes: fallback thermostat (heater and fans from the target temperature)

Simulation only (the gateway never sees these):
    flockguard/mockup/state    one message a second: outside air, every section (true and read
                               values, devices, faults, mode, tank) and recent events
    flockguard/sim/state       the v1 picture of --viewer-section, for viewer/server.py
    flockguard/mockup/control  (and flockguard/sim/control) JSON; add "section": "1" to target one:
        {"scenario": "normal"|"heatwave"|"cold"|"winter"|"ammonia"|"sensor_fault"}
        {"outside": {"temp_c": 35, "rh": 40, "wind_ms": 2}}
        {"inside_temp_c": 36}          set the air temperature of the section now
        {"inside_rh": 85}              set the air humidity of the section now
        {"inside_nh3_ppm": 45}         set the ammonia of the section now (also inside_co2_ppm)
        {"wet_spot": true}             wet litter: more ammonia
        {"water_factor": 0.6}          the birds drink 60 % of normal (water drop, goal 3;
                                       on the real mock-up: close the drip halfway)
        {"refill": true}               fill the tank (the worker does it after a "refill" task)
        {"offline": true}              the node loses power: no readings, no acks, Last Will fires
        {"fault": {"target": "fan"|"curtain"|"heater"|"mist"|"alarm"|"T1"|"C1"|"A1",
                   "mode": "stuck"|"unresponsive"|"dead"|null}}
        {"drift": {"sensor": "C1", "measure": "co2", "per_h": 50}}
        {"speed": 60}   {"pause": true}   {"reset": true}

The target temperature and the expected water come from the gateway's own reference.py
(Aviagen), so the house and the gateway agree. The tank drinks on real time (see mockup.toml).
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import importlib.util
import json
import math
import queue
import random
import sys
import time
import uuid
from pathlib import Path

import paho.mqtt.client as mqtt

from house_profile import Profile, load_profile
from node import Node
from physics import Barn, sat_vapour
from run_offline import load_config, run
from sensors import SensorSet

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def load_reference():
    """gateway/flockguard/reference.py (standard library only), without importing the gateway."""
    path = REPO / "gateway" / "flockguard" / "reference.py"
    spec = importlib.util.spec_from_file_location("fg_reference", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


REF = load_reference()


def apply_profile(cfg: dict, prof: Profile) -> dict:
    """The real mock-up's layout, flock age, tank and room from the gateway profile, on top of
    mockup.toml (which keeps the physics constants)."""
    cfg = copy.deepcopy(cfg)
    for table, values in cfg.get("profile", {}).items():    # [profile.flock], [profile.litter], [profile.tank]
        cfg.setdefault(table, {}).update(values)
    fl = cfg["flock"]
    if prof.age_days is not None:
        fl["age_days"] = prof.age_days
        fl["weight_kg"] = round(REF.body_weight_g(prof.age_days) / 1000, 3)
    lay = cfg.setdefault("layout", {})
    lay["shared_air"] = prof.shared_air
    lay["fan_role"] = prof.fan_role
    lay["heater_sections"] = list(prof.heaters)
    lay["tank_sections"] = {k: list(v) for k, v in prof.tank_map.items()}
    if prof.fan_role == "mixing":
        cfg["fans"]["q_m3s"] = 0.0            # no exhaust fans: they only stir the air (mix_air)
    t = cfg["tank"]
    if prof.tank_capacity_l:
        t["capacity_l"] = prof.tank_capacity_l
    if prof.birds_per_section:
        t["birds_per_section"] = prof.birds_per_section
    if prof.room_temp_c is not None:
        cfg["outside"]["temp_c"] = prof.room_temp_c
    if prof.room_wind_kmh is not None:
        cfg["outside"]["wind_ms"] = round(prof.room_wind_kmh / 3.6, 2)
    return cfg


class Tank:
    """One water tank. It drinks on real time (the gateway judges water by the clock), at the
    gateway's Aviagen expectation for the birds it feeds, times a factor (a water drop)."""

    def __init__(self, cfg: dict, name: str, fed: list[str], birds: int, level_frac: float):
        t = cfg["tank"]
        self.name, self.fed, self.birds = name, fed, birds
        self.capacity = float(t["capacity_l"])
        self.refill_below = float(t.get("refill_below_l", 0.0))   # 0 = no float valve
        self.rate = t.get("rate", "mid")                          # low | mid | high of Aviagen
        self.noise = float(t.get("noise_l", 0.0))
        self.level = self.capacity * level_frac
        self.factor = float(t.get("factor", 1.0))
        self.refills = 0
        self._start = (self.level, self.factor)

    def reset(self):
        self.level, self.factor = self._start
        self.refills = 0

    def drink(self, age: float, inside_c: float, real_dt: float) -> str | None:
        per_h = REF.expected_water_l(age, self.birds, 1.0, inside_c)[self.rate]
        self.level = max(0.0, self.level - per_h * self.factor * real_dt / 3600)
        if self.refill_below > 0 and self.level < self.refill_below:
            return self.refill("float valve")
        return None

    def refill(self, who: str) -> str:
        self.level = self.capacity
        self.refills += 1
        return f"tank refilled to {self.capacity:g} L ({who})"

    def summary(self) -> dict:
        return {"level_l": round(self.level, 3), "capacity_l": self.capacity, "fed": self.fed,
                "birds": self.birds, "factor": self.factor, "refills": self.refills}


class Section(Node):
    """One ESP32 node: one v1 section plus tank, safety layer, heartbeat and status."""

    def __init__(self, cfg: dict, section: str, every_s: float, warmup_min: float, rng_seed: int,
                 tank: Tank, reads_tank: bool, has_heater: bool, heater_where: str = ""):
        self.esp = cfg["esp32"]
        self.rng = random.Random(rng_seed)
        self.tank = tank                 # shared with the other sections it feeds
        self.reads_tank = reads_tank     # this node has the level sensor
        self.has_heater = has_heater
        self.heater_where = heater_where
        if not has_heater:
            cfg["heater"]["power_kw"] = 0.0
        self.mode = "normal"            # normal | fallback (no heartbeat)
        self.hot = False                # the >= 35 °C rule is active
        self.offline = False
        self.last_beat = time.monotonic()   # grace period at start, like a board after boot
        self.client = None
        super().__init__(cfg, section, speed=1.0, every_s=every_s, warmup_min=warmup_min, state_hz=1.0)

    # -- simulation -----------------------------------------------------------------
    def target(self) -> float:
        return float(REF.target_temp(self.cfg["flock"]["age_days"]))

    def _reset(self):
        barn = Barn(self.cfg)
        t0 = self.target()                       # start at the gateway's (Aviagen) target
        barn.T[:] = t0
        barn.vap[:] = self.cfg["start"]["rh"] / 100 * float(sat_vapour(t0))
        run(barn, self.warmup_min, every_s=60)
        barn.time_s = 0.0
        self.barn = barn
        self.sensors = SensorSet(self.cfg, barn, seed=int(self.section))
        self.last_reads = self.sensors.read_all()
        self.next_publish = 0.0
        self.hot = False                         # the ESP32 starts again too
        self.mode = "normal"
        self.last_beat = time.monotonic()
        self.events.clear()
        self._event("reset", f"settled {self.warmup_min:.0f} min, target {self.target():.1f} °C")

    def _event(self, kind: str, text: str, **extra):
        e = {"t": round(self.barn.time_s, 1) if hasattr(self, "barn") else 0.0, "section": self.section,
             "kind": kind, "text": text, **extra}
        self.events.append(e)
        del self.events[:-50]
        print(f"[S{self.section} {e['t'] / 60:7.1f} min] {kind:9s} {text}", flush=True)

    def tick(self, sim_dt: float, real_dt: float):
        self.advance(sim_dt)             # the house goes on when the node loses power
        if self.offline:
            return
        self._fallback_check()
        if self.barn.time_s >= self.next_publish:
            self.last_reads = self.sensors.read_all()
            reading = self.reading()
            self._hot_check(reading.get("temp"))
            self._mist_check(reading.get("rh"))
            reading["state"] = self.barn.act.state()     # after the ESP32's own rules
            self.publish(self.topic("readings"), reading, qos=0)
            self.next_publish = self.barn.time_s + self.every_s

    def reading(self) -> dict:
        r = self.sensors.gateway_reading(self.last_reads)
        if self.reads_tank:
            noise = self.rng.gauss(0.0, self.tank.noise)
            r["tank_l"] = round(max(0.0, self.tank.level + noise), 3)
        else:
            r["tank_l"] = None           # no level sensor on this node (the tank is read elsewhere)
        r["state"] = self.barn.act.state()
        return r

    # -- the ESP32's own rules ----------------------------------------------------------
    def _force(self, device: str, value: float, why: str):
        a = self.barn.act
        if a.faults.get(device) in ("stuck", "unresponsive"):
            return
        if a.target[device] != value:
            a.command(device, value)
            self._event("local", f"{device} → {value:g}: {why}", device=device, value=value)

    def _mist_check(self, rh: float | None):
        """The RH limit holds during a cycle too, not only when the command arrives."""
        if self.barn.act.target.get("mist", 0) > 0 and (rh is None or rh >= self.esp["mist_max_rh"]):
            self._force("mist", 0, "RH unknown" if rh is None else f"RH {rh:.0f}% ≥ {self.esp['mist_max_rh']:g}%")

    def _hot_check(self, temp: float | None):
        if temp is None:
            if self.hot:                         # no reading: do not hold the fans at 100 % forever
                self.hot = False
                self._event("hot", "no temperature reading: the ≥ 35 °C rule is released, the gateway decides")
            return
        if temp >= self.esp["hot_c"]:
            if not self.hot:
                self.hot = True
                self._event("hot", f"{temp:.1f} °C ≥ {self.esp['hot_c']:g} °C: all fans and the alarm")
            self._force("fan", 100, f"≥ {self.esp['hot_c']:g} °C")
            self._force("alarm", 1, f"≥ {self.esp['hot_c']:g} °C")
        elif self.hot and temp < self.esp["hot_c"] - 1.0:
            self.hot = False
            self._event("hot", f"{temp:.1f} °C: back under {self.esp['hot_c']:g} °C, the gateway decides again")

    def _fallback_check(self):
        silent = time.monotonic() - self.last_beat
        if self.mode == "normal" and silent > self.esp["fallback_after_s"]:
            self.mode = "fallback"
            self._event("fallback", f"no gateway heartbeat for {silent:.0f} s: local thermostat")
        if self.mode != "fallback":
            return
        r = self.sensors.gateway_reading(self.last_reads)
        t = r.get("temp")
        if t is None:
            return
        target = self.target()
        if not self.has_heater:
            pass
        elif t < target - 1.0:
            self._force("heater", 1, f"fallback: {t:.1f} °C < target {target:.1f} − 1")
        elif t > target:
            self._force("heater", 0, f"fallback: {t:.1f} °C > target {target:.1f}")
        fan = max(10, min(100, round((t - target) * 20 / 10) * 10))
        if not self.hot:
            self._force("fan", fan, f"fallback: {t:.1f} °C vs target {target:.1f}")

    def on_command(self, cmd: dict):
        cid, dev, val = cmd.get("id", ""), cmd.get("device"), cmd.get("value")
        rh = (self.sensors.gateway_reading(self.last_reads) or {}).get("rh")
        ack = self._esp32_check(dev, val)
        if ack is None and dev == "mist" and rh is None:
            try:
                if float(val) > 0:
                    ack = {"status": "refused", "reason": "ESP32 safety layer: no humidity reading, no mist"}
            except (TypeError, ValueError):
                pass
        if ack is None:
            if dev == "curtain":
                try:
                    val = max(float(val), float(self.esp["curtain_min"]))
                except (TypeError, ValueError):
                    pass
            ack = self.barn.act.command(dev, val, rh=rh)
        if ack is not None and "reason" in ack and ack["status"] == "refused" and "RH" in ack["reason"]:
            ack["reason"] = f"ESP32 safety layer: RH {rh:.0f}% >= {self.esp['mist_max_rh']:g}%"
        if ack is None:
            self._event("no_ack", f"{dev} → {val}: device unresponsive, no ack sent", device=dev, value=val)
            return
        self.publish(self.topic("ack"), {"id": cid, **ack}, qos=1)
        if ack["status"] == "done":
            self._event("cmd", f"{dev} → {val}", device=dev, value=val, id=cid)
        else:
            self._event("refused", f"{dev} → {val}: {ack['reason']}", device=dev, value=val, id=cid)

    def _esp32_check(self, dev, val) -> dict | None:
        """The firmware's fixed limits that come before the device itself. None = go on."""
        if dev == "heater" and not self.has_heater:
            return {"status": "refused",
                    "reason": f"no heater on this node (the stove is on section {self.heater_where}'s relay)"}
        try:
            v = float(val)
        except (TypeError, ValueError):
            return None                          # the actuator layer refuses bad values
        if dev == "mist" and v > self.esp["mist_max_s"]:
            return {"status": "refused",
                    "reason": f"ESP32 safety layer: mist {v:g} s > {self.esp['mist_max_s']} s"}
        if self.hot and ((dev == "fan" and v < 100) or (dev == "alarm" and v < 0.5)):
            return {"status": "refused",
                    "reason": f"ESP32 safety layer: ≥ {self.esp['hot_c']:g} °C, fans stay 100 % and the alarm on"}
        return None

    # -- MQTT -------------------------------------------------------------------------
    def connect(self, host: str, port: int):
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                        client_id=f"flockguard-node-{self.section}-{uuid.uuid4().hex[:6]}")
        c.will_set(self.topic("status"), "offline", qos=1, retain=True)

        def on_connect(cl, _u, _f, _rc, _p=None):
            cl.subscribe(self.topic("cmd"), qos=1)
            cl.subscribe("flockguard/gateway/heartbeat")
            cl.publish(self.topic("status"), "online", qos=1, retain=True)

        c.on_connect = on_connect
        c.on_message = lambda cl, u, msg: self.inbox.put((msg.topic, msg.payload))
        c.connect(host, port)
        c.loop_start()
        self.client = c
        self.host, self.port = host, port

    def publish(self, topic: str, data: dict, qos: int = 0):
        if self.client is not None and not self.offline:
            self.client.publish(topic, json.dumps(data, separators=(",", ":")), qos=qos)

    def handle(self, topic: str, payload: bytes):
        if topic == "flockguard/gateway/heartbeat":
            self.last_beat = time.monotonic()
            if self.mode == "fallback":
                self.mode = "normal"
                self._event("fallback", "gateway heartbeat back: the gateway decides again")
            return
        if self.offline or topic != self.topic("cmd"):
            return        # (some brokers, e.g. amqtt, also deliver retained messages of other topics)
        self.last_beat = time.monotonic()        # a command is contact with the gateway too
        if self.mode == "fallback":
            self.mode = "normal"
            self._event("fallback", "a gateway command arrived: the gateway decides again")
        try:
            data = json.loads(payload)
        except ValueError:
            self._event("error", f"bad JSON on {topic}")
            return
        self.on_command(data)

    def go_offline(self, off: bool):
        if off == self.offline:
            return
        if off:
            # a power cut: the board just stops, no clean DISCONNECT, so the broker sends the Last Will
            self.client.loop_stop()
            try:
                self.client.socket().close()
            except Exception:
                pass
            self.client = None
            self.offline = True
            self._event("offline", "node lost power: no readings, no acks")
        else:
            self.offline = False
            self.last_beat = time.monotonic()
            self.connect(self.host, self.port)
            self.next_publish = self.barn.time_s
            self._event("online", "node back")

    def on_control(self, c: dict):
        if "offline" in c:
            self.go_offline(bool(c["offline"]))
        if "water_factor" in c:
            self.tank.factor = max(0.0, float(c["water_factor"]))
            self._event("control", f"tank {self.tank.name}: birds drink ×{self.tank.factor:g} of normal")
        if c.get("refill") and self.reads_tank:
            self._event("refill", self.tank.refill(c.get("who", "control")))
        if "inside_temp_c" in c:
            t = float(c["inside_temp_c"])
            rh = self.barn.rh.copy()
            self.barn.T[:] = t
            self.barn.vap[:] = rh / 100 * sat_vapour(self.barn.T)
            for s in self.sensors.sensors:          # the sensors see it at once (a step, not a drift)
                s.lagged = None
            self.sensors.step(0.0)
            self._event("control", f"inside air set to {t:g} °C")
        if "inside_rh" in c:
            rh = max(0.0, min(100.0, float(c["inside_rh"])))
            self.barn.vap[:] = rh / 100 * sat_vapour(self.barn.T)
            for s in self.sensors.sensors:
                s.lagged = None
            self.sensors.step(0.0)
            self._event("control", f"inside humidity set to {rh:g} %")
        for key, field, unit in (("inside_nh3_ppm", "nh3", "ppm NH3"), ("inside_co2_ppm", "co2", "ppm CO2")):
            if key in c:
                v = max(0.0, float(c[key]))
                getattr(self.barn, field)[:] = v
                for s in self.sensors.sensors:
                    s.lagged = None
                self.sensors.step(0.0)
                self._event("control", f"inside air set to {v:g} {unit}")
        rest = {k: v for k, v in c.items() if k not in ("speed", "pause", "section", "inside_rh",
                                                         "inside_nh3_ppm", "inside_co2_ppm",
                                                         "inside_temp_c", "water_factor", "offline",
                                                         "refill", "who")}
        if rest:
            super().on_control(rest)

    def summary(self) -> dict:
        a = self.barn.act
        return {"online": not self.offline, "mode": self.mode, "hot": self.hot,
                "target_temp": round(self.target(), 1),
                "reading": self.sensors.gateway_reading(self.last_reads),
                "true": {k: round(float(v.mean()), 2) for k, v in self.barn.fields().items()},
                "devices": {"target": a.state(), "actual": {k: round(x, 1) for k, x in a.actual.items()},
                            "faults": dict(a.faults)},
                "sensor_faults": {x.id: x.fault for x in self.sensors.sensors if x.fault},
                "wet_spot": bool(self.barn.wet_spot),
                "tank_l": round(self.tank.level, 3) if self.reads_tank else None, "tank": self.tank.name,
                "refills": self.tank.refills, "water_factor": self.tank.factor, "has_heater": self.has_heater,
                "airflow_m3s": round(self.barn.total_airflow(), 3)}


class Mockup:
    """All sections, one simulation loop, and the simulation-only control and state topics."""

    def __init__(self, cfg: dict, sections: list[str], speed: float, every_s: float, warmup_min: float,
                 viewer_section: str | None, profile: Profile | None = None):
        n = len(sections)
        self.profile = profile
        lay = cfg.get("layout", {})
        self.shared_air = bool(lay.get("shared_air"))
        self.mix_tau_s = float(lay.get("mix_tau_s", 120.0))
        water_birds = int(cfg["tank"].get("birds_per_section") or round(cfg["flock"]["birds"] / n))
        heaters = [str(x) for x in lay.get("heater_sections", [])]
        tank_map = {str(k): [str(x) for x in v] for k, v in lay.get("tank_sections", {}).items()}
        # tanks: one per entry of the tank map; every other section has its own
        self.tanks: dict[str, Tank] = {}
        owner: dict[str, str] = {}
        for k, s in enumerate(sections):
            src = next((t for t, fed in tank_map.items() if s in fed), s)
            owner[s] = src
            if src not in self.tanks:
                fed = tank_map.get(src, [s])
                self.tanks[src] = Tank(cfg, src, fed, water_birds * len(fed),
                                       level_frac=float(cfg["tank"].get("start_frac", 0.6 + 0.1 * (k + 1))))
        self.sections: dict[str, Section] = {}
        for k, s in enumerate(sections):
            c = copy.deepcopy(cfg)
            c["flock"]["birds"] = round(cfg["flock"]["birds"] / n)
            self.sections[s] = Section(c, s, every_s, warmup_min, rng_seed=k + 1, tank=self.tanks[owner[s]],
                                       reads_tank=(owner[s] == s), has_heater=(not heaters or s in heaters),
                                       heater_where=",".join(heaters))
        self.outside = dict(cfg["outside"])
        self.speed = speed
        self.paused = False
        self.viewer_section = viewer_section
        self.control: queue.Queue = queue.Queue()

    def connect(self, host: str, port: int):
        for s in self.sections.values():
            s.connect(host, port)
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"flockguard-mockup-{uuid.uuid4().hex[:6]}")
        c.on_connect = lambda cl, *a: (cl.subscribe("flockguard/mockup/control", qos=1),
                                       cl.subscribe("flockguard/sim/control", qos=1))
        c.on_message = lambda cl, u, msg: (self.control.put(msg.payload)
                                           if msg.topic in ("flockguard/mockup/control", "flockguard/sim/control")
                                           else None)   # amqtt also delivers retained messages of other topics
        c.connect(host, port)
        c.loop_start()
        self.client = c

    def on_control(self, payload: bytes):
        try:
            c = json.loads(payload)
        except ValueError:
            print("bad JSON on the control topic", flush=True)
            return
        if not isinstance(c, dict):
            return
        try:
            self._control(c)
        except Exception as e:  # noqa: BLE001  a bad control message must not stop the simulation
            print(f"control {c!r} ignored: {e!r}", flush=True)

    def _control(self, c: dict):
        if "speed" in c:
            self.speed = max(0.1, min(600.0, float(c["speed"])))
            print(f"speed ×{self.speed:g}", flush=True)
        if "pause" in c:
            self.paused = bool(c["pause"])
            print("paused" if self.paused else "running", flush=True)
        target = c.get("section")
        if target is not None and str(target) not in self.sections:
            print(f"unknown section {target!r}", flush=True)
            return
        for s in ([self.sections[str(target)]] if target is not None else self.sections.values()):
            s.on_control(c)
        if c.get("reset") and target is None:
            for t in self.tanks.values():
                t.reset()

    def mix_air(self, sim_dt: float):
        """One open space: each zone moves toward the house average. The hanging fans only stir
        the air (FG_FAN_ROLE=mixing), so they speed this up; the curtains do the ventilating."""
        secs = list(self.sections.values())
        fan = sum(s.barn.act.fan for s in secs) / len(secs)          # 0..1
        tau = self.mix_tau_s / (1.0 + 3.0 * fan)
        frac = 1.0 - math.exp(-sim_dt / tau)
        for name in ("T", "vap", "co2", "nh3"):
            means = [float(getattr(s.barn, name).mean()) for s in secs]
            avg = sum(means) / len(means)
            for s, m in zip(secs, means):
                setattr(s.barn, name, getattr(s.barn, name) + (avg - m) * frac)

    def drink(self, real_dt: float):
        age = next(iter(self.sections.values())).cfg["flock"]["age_days"]
        for name, tank in self.tanks.items():
            inside = sum(float(self.sections[f].barn.T.mean()) for f in tank.fed if f in self.sections)
            inside /= max(1, sum(1 for f in tank.fed if f in self.sections))
            msg = tank.drink(age, inside, real_dt)
            if msg and name in self.sections:
                self.sections[name]._event("refill", msg)

    def state(self) -> dict:
        first = next(iter(self.sections.values()))
        events = sorted((e for s in self.sections.values() for e in s.events[-20:]), key=lambda e: e["t"])
        return {"t": round(first.barn.time_s, 1), "speed": self.speed, "paused": self.paused,
                "age_days": first.cfg["flock"]["age_days"],
                "outside": first.barn.outside,
                "layout": {"shared_air": self.shared_air, "fan_role": first.cfg.get("layout", {}).get("fan_role", "ventilation"),
                           "heaters": [k for k, s in self.sections.items() if s.has_heater],
                           "profile": str(self.profile.path) if self.profile else None},
                "tanks": {k: t.summary() for k, t in self.tanks.items()},
                "sections": {k: s.summary() for k, s in self.sections.items()},
                "events": events[-30:]}

    def loop(self, tick: float = 0.05):
        last = time.monotonic()
        last_state = 0.0
        while True:
            now = time.monotonic()
            real_dt, last = now - last, now
            while not self.control.empty():
                self.on_control(self.control.get_nowait())
            for s in self.sections.values():
                while not s.inbox.empty():
                    s.handle(*s.inbox.get_nowait())
            sim_dt = 0.0 if self.paused else min(real_dt, 0.5) * self.speed
            for s in self.sections.values():
                s.tick(sim_dt, real_dt)
            if self.shared_air and sim_dt > 0:
                self.mix_air(sim_dt)
            if not self.paused:
                self.drink(real_dt)
            if now - last_state >= 1.0:
                st = json.dumps(self.state(), separators=(",", ":"))
                self.client.publish("flockguard/mockup/state", st)
                v = self.sections.get(self.viewer_section or "")
                if v is not None and not v.offline:
                    msg = v.state_message()
                    msg["speed"], msg["paused"] = self.speed, self.paused
                    msg["target_temp"] = round(v.target(), 1)
                    self.client.publish("flockguard/sim/state", json.dumps(msg, separators=(",", ":")))
                last_state = now
            time.sleep(max(0.0, tick - (time.monotonic() - now)))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="The two-section FlockGuard mock-up as a simulation")
    ap.add_argument("--config", default=str(HERE / "mockup.toml"))
    ap.add_argument("--sections", default="1,2")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--speed", type=float, default=1.0, help="simulated climate seconds per real second")
    ap.add_argument("--every", type=float, default=60.0, help="simulated seconds between readings")
    ap.add_argument("--warmup", type=float, default=60.0, help="minutes to settle before going live")
    ap.add_argument("--fallback-s", type=float, default=None, help="override [esp32] fallback_after_s")
    ap.add_argument("--viewer-section", default="1", help="section drawn by viewer/server.py ('' = none)")
    ap.add_argument("--profile", default="", help="gateway house profile (default gateway/profiles/mockup.env); "
                                                  "'none' = the older layout (own fans, heater and 200 L tank per section)")
    a = ap.parse_args()

    cfg = load_config(Path(a.config))
    prof = None if a.profile == "none" else load_profile(a.profile or None)
    if prof is not None:
        cfg = apply_profile(cfg, prof)
    if a.fallback_s is not None:
        cfg["esp32"]["fallback_after_s"] = a.fallback_s
    sections = [s.strip() for s in a.sections.split(",") if s.strip()]
    m = Mockup(cfg, sections, a.speed, a.every, a.warmup, a.viewer_section or None, profile=prof)
    m.connect(a.host, a.port)
    print(f"mock-up: sections {','.join(sections)}, MQTT {a.host}:{a.port}, speed ×{a.speed:g}, "
          f"age {cfg['flock']['age_days']} d, target {REF.target_temp(cfg['flock']['age_days']):.1f} °C, "
          f"layout {'profile ' + prof.path.name if prof else 'older (own tank and heater per section)'}, "
          f"tanks {', '.join(f'{k}→{t.fed} {t.capacity:g} L' for k, t in m.tanks.items())}, "
          f"{dt.datetime.now():%H:%M:%S}", flush=True)
    try:
        m.loop()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
