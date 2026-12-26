"""Device bus: how the gateway talks to the ESP32 nodes.

SimBus  - a simple simulated house, so the whole system runs without hardware.
MqttBus - the real link to Member 2's ESP32 firmware.

MQTT contract (share this with the ESP32 firmware owner):
    flockguard/<section>/readings  ESP32 -> gateway, JSON every 60 s:
        {"temp":24.1,"rh":62,"co2":1800,"nh3":9.5,"tank_l":14.2,"ok":true}
        tank_l = litres currently in the water tank (null if the section has no tank)
    flockguard/<section>/cmd       gateway -> ESP32, JSON:
        {"id":"<uuid>","device":"fan","value":60}
    flockguard/<section>/ack       ESP32 -> gateway, JSON:
        {"id":"<uuid>","status":"done"|"refused","state":{...},"reason":"..."}
The ESP32 must refuse any command that breaks its own fixed safety limits.
"""
from __future__ import annotations

import json
import random
import threading
import time
import uuid
from typing import Callable

ReadingHandler = Callable[[str, dict], None]


class SimBus:
    """Very small physical model, good enough for demos and tests."""

    def __init__(self, sections: list[str], outside_temp: float = 24.0, seed: int = 1):
        self.rng = random.Random(seed)
        self.outside_temp = outside_temp
        self.state = {
            s: {"temp": 23.0, "rh": 60.0, "co2": 1500.0, "nh3": 8.0, "tank_l": 20.0, "ok": True,
                "devices": {"fan": 30, "heater": 0, "mist": 0, "curtain": 20, "alarm": 0},
                "scenario": None}
            for s in sections
        }
        self.handlers: list[ReadingHandler] = []
        self.commands: list[dict] = []

    def on_reading(self, handler: ReadingHandler) -> None:
        self.handlers.append(handler)

    def set_scenario(self, section: str, scenario: str | None) -> None:
        """heatwave | ammonia | cold | sensor_fault | water_drop | None"""
        self.state[section]["scenario"] = scenario

    def tick(self, minutes: float = 1.0) -> None:
        for s, st in self.state.items():
            d = st["devices"]
            vent = d["fan"] / 100 + d["curtain"] / 100
            sc = st["scenario"]
            outside = self.outside_temp + (12 if sc == "heatwave" else 0) - (14 if sc == "cold" else 0)
            # temperature relaxes towards outside, heater adds heat, ventilation speeds exchange
            k = 0.02 + 0.06 * vent
            st["temp"] += k * (outside - st["temp"]) * minutes + (0.25 * minutes if d["heater"] else 0)
            st["temp"] += 0.03 * minutes  # bird body heat
            if d["mist"]:
                st["temp"] -= 0.4; st["rh"] = min(95, st["rh"] + 3); d["mist"] = 0
            st["rh"] += (60 - st["rh"]) * 0.05 * minutes
            # gases build up when ventilation is low
            gas_in = 0.25 if sc == "ammonia" else 0.05
            st["nh3"] = max(2.0, st["nh3"] + (gas_in - 0.12 * vent) * minutes)
            st["co2"] = max(500.0, st["co2"] + (25 - 40 * vent) * minutes)
            rate = 0.35 if sc == "water_drop" else 0.5
            st["tank_l"] -= rate * minutes / 10      # small mock-up tank
            if st["tank_l"] < 3.0:
                st["tank_l"] = 20.0                  # worker refills the tank
            st["ok"] = sc != "sensor_fault"
            reading = {k2: round(st[k2], 2) for k2 in ("temp", "rh", "co2", "nh3", "tank_l")}
            reading["ok"] = st["ok"]
            reading["state"] = dict(d)              # like the ESP32 (#1, point 5)
            for h in self.handlers:
                h(s, reading)

    def send_command(self, section: str, device: str, value) -> dict:
        cmd = {"id": str(uuid.uuid4()), "section": section, "device": device, "value": value}
        self.commands.append(cmd)
        st = self.state.get(section)
        if st is None:
            return {"id": cmd["id"], "status": "refused", "reason": "unknown section"}
        if device == "mist" and st["rh"] >= 80:
            return {"id": cmd["id"], "status": "refused", "reason": "ESP32 safety layer: RH >= 80%"}
        if device in st["devices"]:
            st["devices"][device] = value
        return {"id": cmd["id"], "status": "done", "state": dict(st["devices"])}

    def device_state(self, section: str) -> dict:
        return dict(self.state[section]["devices"])

    def restore_state(self, saved: dict[str, dict]) -> None:
        """Last known device positions from the database (after a restart)."""
        for section, devices in saved.items():
            if section in self.state:
                self.state[section]["devices"].update(devices)


class MqttBus:
    def __init__(self, host: str, port: int, sections: list[str], ack_timeout_s: float = 5.0,
                 user: str = "", password: str = ""):
        import paho.mqtt.client as mqtt  # imported lazily: optional dependency for sim mode

        self.sections = sections
        self.ack_timeout_s = ack_timeout_s
        self.handlers: list[ReadingHandler] = []
        self.camera_handlers: list = []
        self._acks: dict[str, dict] = {}
        self._cv = threading.Condition()
        self._devices: dict[str, dict] = {s: {} for s in sections}
        self.status: dict[str, str] = {}             # online/offline per section (proposed in #1)
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="flockguard-gateway")
        if user:
            self.client.username_pw_set(user, password)
        self.client.on_message = self._on_message
        self.client.on_connect = self._on_connect
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)
        self.connected = False
        self.client.on_disconnect = lambda *a: setattr(self, "connected", False)
        # connect in the background: the gateway starts even if the broker is not up yet,
        # and reconnects on its own after a broker restart
        self.client.connect_async(host, port)
        self.client.loop_start()

    def _on_connect(self, _c, _u, _flags, rc, _props=None) -> None:
        self.connected = not getattr(rc, "is_failure", False)
        self.client.subscribe("flockguard/+/readings", qos=0)
        self.client.subscribe("flockguard/+/ack", qos=1)
        self.client.subscribe("flockguard/+/status", qos=1)
        self.client.subscribe("flockguard/+/camera", qos=0)     # top-view camera frames (proposed, camera branch)

    def on_reading(self, handler: ReadingHandler) -> None:
        self.handlers.append(handler)

    def on_camera(self, handler) -> None:
        self.__dict__.setdefault("camera_handlers", []).append(handler)

    def _on_message(self, _c, _u, msg) -> None:
        try:
            _, section, kind = msg.topic.split("/")
        except ValueError:
            return
        if kind == "status":
            self.status[section] = msg.payload.decode(errors="replace").strip()
            return
        try:
            data = json.loads(msg.payload)
        except ValueError:
            return
        if kind == "readings":
            if isinstance(data.get("state"), dict):      # proposed in #1: device state in every reading
                self._devices.setdefault(section, {}).update(data["state"])
            for h in self.handlers:
                h(section, data)
        elif kind == "camera":
            if isinstance(data, dict):
                for h in getattr(self, "camera_handlers", ()):
                    h(section, data)
        elif kind == "ack":
            if "state" in data:
                self._devices.setdefault(section, {}).update(data["state"])
            with self._cv:
                self._acks[data.get("id", "")] = data
                self._cv.notify_all()

    def send_command(self, section: str, device: str, value) -> dict:
        cid = str(uuid.uuid4())
        self.client.publish(f"flockguard/{section}/cmd",
                            json.dumps({"id": cid, "device": device, "value": value}), qos=1)
        deadline = time.time() + self.ack_timeout_s
        with self._cv:
            while cid not in self._acks and time.time() < deadline:
                self._cv.wait(timeout=deadline - time.time())
            return self._acks.pop(cid, {"id": cid, "status": "no_ack",
                                        "reason": f"no confirmation within {self.ack_timeout_s}s"})

    def device_state(self, section: str) -> dict:
        return dict(self._devices.get(section, {}))

    def restore_state(self, saved: dict[str, dict]) -> None:
        """Last known device positions from the database, so a restart does not
        mean "curtain 0 %".  Anything the node has already reported wins."""
        for section, devices in saved.items():
            known = self._devices.setdefault(section, {})
            for dev, val in devices.items():
                known.setdefault(dev, val)

    def heartbeat(self) -> None:
        """Proposed in #1: the ESP32 goes to fallback mode after 3 minutes without it."""
        self.client.publish("flockguard/gateway/heartbeat", json.dumps({"ts": round(time.time())}), qos=0)

    def tick(self, minutes: float = 1.0) -> None:  # real devices push on their own
        pass
