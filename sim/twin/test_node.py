"""Step 3 check: the simulated node speaks the gateway's MQTT contract.

    .venv\\Scripts\\python test_node.py

Starts the broker (broker.yaml) and the node at 60× speed, then acts like the
gateway: reads readings, sends commands, waits for acks, and drives the
simulation-only control topic. Stops both when done.
"""
from __future__ import annotations

import json
import queue
import subprocess
import sys
import time
import uuid
from pathlib import Path

import paho.mqtt.client as mqtt

HERE = Path(__file__).parent
PY = sys.executable
SECTION = "1"
GATEWAY_KEYS = {"temp", "rh", "co2", "nh3", "tank_l", "ok"}


class Gateway:
    """A tiny stand-in for gateway/flockguard/bus.py MqttBus."""

    def __init__(self):
        self.readings: queue.Queue = queue.Queue()
        self.acks: dict[str, dict] = {}
        self.states: queue.Queue = queue.Queue(maxsize=5)
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="test-gateway")
        c.on_message = self._on_message
        c.connect("127.0.0.1", 1883)
        c.subscribe("flockguard/+/readings")
        c.subscribe("flockguard/+/ack")
        c.subscribe("flockguard/sim/state")
        c.loop_start()
        self.c = c

    def _on_message(self, _c, _u, msg):
        data = json.loads(msg.payload)
        kind = msg.topic.rsplit("/", 1)[1]
        if kind == "readings":
            self.readings.put(data)
        elif kind == "ack":
            self.acks[data["id"]] = data
        elif kind == "state":
            if self.states.full():
                self.states.get_nowait()
            self.states.put(data)

    def command(self, device, value, timeout=5.0):
        cid = str(uuid.uuid4())
        self.c.publish(f"flockguard/{SECTION}/cmd", json.dumps({"id": cid, "device": device, "value": value}), qos=1)
        end = time.time() + timeout
        while time.time() < end:
            if cid in self.acks:
                return self.acks.pop(cid)
            time.sleep(0.05)
        return {"status": "no_ack"}

    def control(self, data):
        self.c.publish("flockguard/sim/control", json.dumps(data), qos=1)
        time.sleep(0.3)

    def latest_reading(self, wait=3.0):
        r = self.readings.get(timeout=wait)
        while not self.readings.empty():
            r = self.readings.get_nowait()
        return r

    def latest_state(self, wait=3.0):
        s = self.states.get(timeout=wait)
        while not self.states.empty():
            s = self.states.get_nowait()
        return s


def stop_tree(proc):
    """Stop a process and its children (on Windows the venv python.exe is a launcher
    with a child process, so terminate() alone leaves the real node running)."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.terminate()


def wait_port(port, timeout=15):
    import socket
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.2)
    return False


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    # the venv's broker: Scripts\amqtt.exe on Windows, bin/amqtt on Linux and macOS
    win = HERE / ".venv" / "Scripts" / "amqtt.exe"
    amqtt = win if win.exists() else HERE / ".venv" / "bin" / "amqtt"
    broker = subprocess.Popen([str(amqtt), "-c", str(HERE / "broker.yaml")],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    node = None
    checks = []
    try:
        assert wait_port(1883), "broker did not start"
        node_log = open(HERE / "out" / "node_test.log", "w", encoding="utf-8")
        node = subprocess.Popen([PY, str(HERE / "node.py"), "--speed", "60", "--warmup", "120"],
                                stdout=node_log, stderr=subprocess.STDOUT, cwd=HERE)
        gw = Gateway()

        r = gw.latest_reading(wait=30)
        checks.append(("readings arrive with the contract's keys", set(r) == GATEWAY_KEYS, json.dumps(r)))
        checks.append(("reading is normal at start", r["ok"] and 20 < r["temp"] < 26 and r["nh3"] < 20,
                       f"temp {r['temp']}, nh3 {r['nh3']}"))

        ack = gw.command("fan", 80)
        checks.append(("fan 80 → ack done with state", ack.get("status") == "done" and ack.get("state", {}).get("fan") == 80,
                       json.dumps(ack)))
        co2_before = r["co2"]
        time.sleep(6)                      # 6 real s = 6 simulated min
        r = gw.latest_reading()
        checks.append(("CO2 falls after the fan command", r["co2"] < co2_before - 300,
                       f"{co2_before:.0f} → {r['co2']:.0f} ppm"))

        ack = gw.command("blender", 1)
        checks.append(("unknown device → refused", ack.get("status") == "refused", ack.get("reason", "")))

        gw.control({"outside": {"rh": 100.0, "temp_c": 18.0}})
        gw.command("fan", 100)
        time.sleep(8)
        r = gw.latest_reading()
        ack = gw.command("mist", 60)
        checks.append(("mist refused by the node when its RH reads ≥ 80 %",
                       ack.get("status") == "refused" if r["rh"] >= 80 else True,
                       f"rh {r['rh']}: {ack.get('status')} {ack.get('reason', '')}"))
        gw.control({"scenario": "normal"})
        gw.command("fan", 10)

        gw.control({"fault": {"target": "fan", "mode": "unresponsive"}})
        ack = gw.command("fan", 50, timeout=5)
        checks.append(("unresponsive fan → no ack (gateway sees no_ack)", ack.get("status") == "no_ack", ack.get("status")))
        gw.control({"fault": {"target": "fan", "mode": None}})
        ack = gw.command("fan", 50)
        checks.append(("fault cleared → ack again", ack.get("status") == "done", ack.get("status")))

        gw.control({"fault": {"target": "A1", "mode": "dead"}})
        time.sleep(2.5)
        r = gw.latest_reading()
        checks.append(("dead NH3 sensor → nh3 null, ok false", r["nh3"] is None and r["ok"] is False, json.dumps(r)))
        gw.control({"fault": {"target": "A1", "mode": None}})

        gw.control({"scenario": "heatwave"})
        gw.command("fan", 10)
        t0 = gw.latest_reading()["temp"]
        time.sleep(10)
        t1 = gw.latest_reading()["temp"]
        checks.append(("heatwave scenario warms the section", t1 > t0 + 1, f"{t0} → {t1} °C"))

        s = gw.latest_state()
        ok = (s["grid"]["nx"] == 24 and len(s["fields"]["temp"]) == 24 // 2 and len(s["sensors"]) == 3
              and "actual" in s["devices"] and s["events"])
        size = len(json.dumps(s))
        checks.append(("viewer state has grid, fields, sensors, devices, events", ok,
                       f"{size / 1024:.1f} KB per message, sim time {s['t'] / 60:.0f} min"))

        gw.control({"pause": True})
        t_a = gw.latest_state()["t"]
        time.sleep(1.5)
        t_b = gw.latest_state()["t"]
        checks.append(("pause stops simulated time", t_a == t_b, f"{t_a} → {t_b} s"))
        gw.control({"pause": False})
    finally:
        for proc in (node, broker):
            if proc:
                stop_tree(proc)

    print("node checks:")
    ok_all = True
    for name, ok, detail in checks:
        ok_all &= bool(ok)
        print(f"  [{'PASS' if ok else 'FAIL'}] {name:52s} {detail[:110]}")
    print(f"node log: {HERE / 'out' / 'node_test.log'}")
    raise SystemExit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
