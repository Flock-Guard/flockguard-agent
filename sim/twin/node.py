"""Simulated ESP32 node: the barn section speaking the gateway's MQTT contract.

    .venv\\Scripts\\python node.py                    # section 1, real time
    .venv\\Scripts\\python node.py --speed 30         # 30 simulated seconds per real second

Gateway topics (gateway/flockguard/bus.py), the gateway cannot tell this from hardware:
    flockguard/<section>/readings  node -> gateway, every --every simulated seconds
        {"temp":..,"rh":..,"co2":..,"nh3":..,"tank_l":null,"ok":true}
    flockguard/<section>/cmd       gateway -> node  {"id":"..","device":"fan","value":60}
    flockguard/<section>/ack       node -> gateway  {"id":"..","status":"done"|"refused","state":{..},"reason":".."}

Simulation-only topics (the gateway never sees them):
    flockguard/sim/state     node -> viewer, full picture a few times per second
                             (true fields, airflow, devices, every sensor, events)
    flockguard/sim/control   anyone -> node, JSON, one of:
        {"scenario": "normal"|"heatwave"|"cold"|"ammonia"|"sensor_fault"|"winter"}
        {"outside": {"temp_c": 35, "rh": 40, "wind_ms": 2}}
        {"wet_spot": true}
        {"speed": 60}            {"pause": true}           {"reset": true}
        {"fault": {"target": "fan"|"curtain"|"heater"|"mist"|<sensor id>,
                   "mode": "stuck"|"unresponsive"|"dead"|null}}
        {"drift": {"sensor": "C1", "measure": "co2", "per_h": 50}}

Manual mode (no gateway): publish commands on flockguard/<section>/cmd yourself;
the node answers exactly as it would answer the gateway.
"""
from __future__ import annotations

import argparse
import json
import queue
import sys
import time
import uuid
from pathlib import Path

import paho.mqtt.client as mqtt

from physics import Barn, target_temp
from run_offline import load_config, run
from sensors import SensorSet

HERE = Path(__file__).parent

SCENARIOS = {
    # name: (outside overrides, wet spot, sensor faults)
    "normal": ({}, False, {}),
    "heatwave": ({"temp_c": 38.0, "rh": 35.0}, False, {}),
    "cold": ({"temp_c": 5.0, "rh": 80.0}, False, {}),
    "winter": ({"temp_c": 2.0, "rh": 85.0, "wind_ms": 1.0}, True, {}),
    "ammonia": ({}, True, {}),
    "sensor_fault": ({}, False, {"A1": "dead"}),
}


class Node:
    def __init__(self, cfg: dict, section: str, speed: float, every_s: float, warmup_min: float,
                 state_hz: float):
        self.cfg = cfg
        self.section = section
        self.speed = speed
        self.every_s = every_s
        self.warmup_min = warmup_min
        self.state_period = 1.0 / state_hz
        self.paused = False
        self.inbox: queue.Queue = queue.Queue()
        self.node_id = uuid.uuid4().hex[:8]
        self._warned: set[str] = set()
        self.events: list[dict] = []
        self._reset()

    # -- simulation -------------------------------------------------------------
    def _reset(self):
        barn = Barn(self.cfg)
        run(barn, self.warmup_min, every_s=60)          # settle before going live
        barn.time_s = 0.0
        self.barn = barn
        self.sensors = SensorSet(self.cfg, barn)
        self.last_reads = self.sensors.read_all()
        self.next_publish = 0.0
        self.events.clear()
        self._event("reset", f"settled {self.warmup_min:.0f} min, target {target_temp(self.cfg['flock']['age_days']):.1f} °C")

    def _event(self, kind: str, text: str, **extra):
        e = {"t": round(self.barn.time_s, 1), "kind": kind, "text": text, **extra}
        self.events.append(e)
        del self.events[:-50]
        print(f"[{self.barn.time_s / 60:7.1f} min] {kind:8s} {text}", flush=True)

    def advance(self, sim_seconds: float):
        self.barn.step(sim_seconds)
        self.sensors.step(sim_seconds)

    # -- MQTT -------------------------------------------------------------------
    def topic(self, kind: str) -> str:
        return f"flockguard/{self.section}/{kind}"

    def connect(self, host: str, port: int):
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"flockguard-sim-{self.section}-{uuid.uuid4().hex[:6]}")
        c.on_connect = lambda cl, u, f, rc, p=None: (cl.subscribe(self.topic("cmd"), qos=1),
                                                     cl.subscribe("flockguard/sim/control", qos=1),
                                                     cl.subscribe("flockguard/sim/state"))
        c.on_message = lambda cl, u, msg: self.inbox.put((msg.topic, msg.payload))
        c.connect(host, port)
        c.loop_start()
        self.client = c

    def publish(self, topic: str, data: dict, qos: int = 0):
        self.client.publish(topic, json.dumps(data, separators=(",", ":")), qos=qos)

    def handle(self, topic: str, payload: bytes):
        try:
            data = json.loads(payload)
        except ValueError:
            self._event("error", f"bad JSON on {topic}")
            return
        if topic == self.topic("cmd"):
            self.on_command(data)
        elif topic == "flockguard/sim/control":
            self.on_control(data)
        elif topic == "flockguard/sim/state":
            other = data.get("node_id")
            if data.get("section") == self.section and other and other != self.node_id and other not in self._warned:
                self._warned.add(other)
                self._event("error", f"another node ({other}) is publishing section {self.section}: "
                                     "the gateway gets mixed readings, stop one of them")

    def on_command(self, cmd: dict):
        cid, dev, val = cmd.get("id", ""), cmd.get("device"), cmd.get("value")
        # the node decides on its own sensor reading, like the ESP32 would
        rh = (self.sensors.gateway_reading(self.last_reads) or {}).get("rh")
        ack = self.barn.act.command(dev, val, rh=rh)
        if ack is None:
            self._event("no_ack", f"{dev} → {val}: device unresponsive, no ack sent", device=dev, value=val)
            return
        self.publish(self.topic("ack"), {"id": cid, **ack}, qos=1)
        if ack["status"] == "done":
            self._event("cmd", f"{dev} → {val}", device=dev, value=val, id=cid)
        else:
            self._event("refused", f"{dev} → {val}: {ack['reason']}", device=dev, value=val, id=cid)

    def on_control(self, c: dict):
        b = self.barn
        if c.get("reset"):
            self._reset()
            return
        if "speed" in c:
            self.speed = max(0.1, min(600.0, float(c["speed"])))
            self._event("control", f"speed ×{self.speed:g}")
        if "pause" in c:
            self.paused = bool(c["pause"])
            self._event("control", "paused" if self.paused else "running")
        if "scenario" in c:
            name = c["scenario"]
            if name not in SCENARIOS:
                self._event("error", f"unknown scenario '{name}'")
            else:
                out, wet, sfaults = SCENARIOS[name]
                b.outside = {**self.cfg["outside"], **out}
                b.wet_spot = wet
                b.act.faults.clear()
                for s in self.sensors.sensors:
                    s.fault = sfaults.get(s.id)
                self._event("scenario", f"{name}: outside {b.outside['temp_c']:g} °C, wet spot {'on' if wet else 'off'}")
        if "outside" in c:
            b.outside.update({k: float(v) for k, v in c["outside"].items() if k in b.outside})
            self._event("control", f"outside {b.outside}")
        if "wet_spot" in c:
            b.wet_spot = bool(c["wet_spot"])
            self._event("control", f"wet spot {'on' if b.wet_spot else 'off'}")
        if "fault" in c:
            target, mode = c["fault"].get("target"), c["fault"].get("mode")
            sensor = next((s for s in self.sensors.sensors if s.id == target), None)
            if sensor:
                sensor.fault = mode
            elif target in ("fan", "curtain", "heater", "mist", "alarm"):
                if mode:
                    b.act.faults[target] = mode
                else:
                    b.act.faults.pop(target, None)
            else:
                self._event("error", f"unknown fault target '{target}'")
                return
            self._event("fault", f"{target}: {mode or 'cleared'}")
        if "drift" in c:
            d = c["drift"]
            self.sensors.get(d["sensor"]).drift_per_h[d["measure"]] = float(d["per_h"])
            self._event("fault", f"{d['sensor']} {d['measure']} drift {d['per_h']}/h")

    def state_message(self) -> dict:
        """Everything the viewer draws. Fields are rounded to keep the message small."""
        b = self.barn
        u, v = b.velocity()
        fields = {k: [[round(float(x), 2) for x in row] for row in f] for k, f in b.fields().items()}
        sensors = []
        for s in self.sensors.sensors:
            sensors.append({"id": s.id, "type": s.kind, "x": s.x, "y": s.y, "fault": s.fault,
                            "read": self.last_reads.get(s.id),
                            "true": {m: round(val, 2) for m, val in b.at(s.x, s.y).items() if m in s.measures}})
        a = b.act
        return {
            "section": self.section,
            "node_id": self.node_id,
            "t": round(b.time_s, 1),
            "speed": self.speed,
            "paused": self.paused,
            "grid": {"nx": b.nx, "ny": b.ny, "cell_m": b.dx},
            "target_temp": round(target_temp(self.cfg["flock"]["age_days"]), 1),
            "outside": b.outside,
            "wet_spot": b.wet_spot,
            "fields": fields,
            "flow": {"u": [[round(float(x), 3) for x in r] for r in u],
                     "v": [[round(float(x), 3) for x in r] for r in v],
                     "m3s": round(b.total_airflow(), 3)},
            "devices": {"target": a.state(), "actual": {k: round(x, 1) for k, x in a.actual.items()},
                        "faults": a.faults},
            "layout": self._layout(),
            "sensors": sensors,
            "gateway_reading": self.sensors.gateway_reading(self.last_reads),
            "events": self.events[-20:],
        }

    def _layout(self) -> dict:
        c = self.cfg
        return {"fans_y": c["fans"]["y_m"], "fan_width": c["fans"]["width_m"],
                "heater": {"xy": c["heater"]["xy"], "r": c["heater"]["radius_m"]},
                "mist": {"y": c["mist"]["y_m"], "x0": c["mist"]["x_from_m"], "x1": c["mist"]["x_to_m"]},
                "wet_spot": {"xy": c["litter"]["wet_spot_xy"], "size": c["litter"]["wet_spot_size_m"]},
                "size": [c["house"]["length_m"], c["house"]["width_m"]]}

    # -- main loop ----------------------------------------------------------------
    def loop(self, tick: float = 0.05):
        last_state = 0.0
        last = time.monotonic()
        while True:
            now = time.monotonic()
            real_dt, last = now - last, now
            while not self.inbox.empty():
                self.handle(*self.inbox.get_nowait())
            if not self.paused:
                self.advance(min(real_dt, 0.5) * self.speed)
            if self.barn.time_s >= self.next_publish:
                self.last_reads = self.sensors.read_all()
                reading = self.sensors.gateway_reading(self.last_reads)
                self.publish(self.topic("readings"), reading, qos=1)
                self.next_publish = self.barn.time_s + self.every_s
            if now - last_state >= self.state_period:
                self.publish("flockguard/sim/state", self.state_message())
                last_state = now
            time.sleep(max(0.0, tick - (time.monotonic() - now)))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Simulated FlockGuard node (one section)")
    ap.add_argument("--config", default=str(HERE / "config.toml"))
    ap.add_argument("--section", default="1")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--speed", type=float, default=1.0, help="simulated seconds per real second")
    ap.add_argument("--every", type=float, default=60.0, help="simulated seconds between readings")
    ap.add_argument("--warmup", type=float, default=120.0, help="minutes to settle before going live")
    ap.add_argument("--state-hz", type=float, default=2.0, help="viewer updates per real second")
    args = ap.parse_args()

    node = Node(load_config(Path(args.config)), args.section, args.speed, args.every, args.warmup, args.state_hz)
    node.connect(args.host, args.port)
    print(f"node for section {args.section} on {args.host}:{args.port}, speed ×{args.speed:g}, "
          f"reading every {args.every:g} simulated s", flush=True)
    try:
        node.loop()
    except KeyboardInterrupt:
        pass
    finally:
        node.client.loop_stop()
        node.client.disconnect()


if __name__ == "__main__":
    main()
