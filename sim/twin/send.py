"""Manual mode: send a command or a simulation control without writing JSON.

    .venv\\Scripts\\python send.py fan 80              # device command, waits for the ack
    .venv\\Scripts\\python send.py curtain 100
    .venv\\Scripts\\python send.py heater 1
    .venv\\Scripts\\python send.py mist 120
    .venv\\Scripts\\python send.py scenario heatwave   # normal|heatwave|cold|winter|ammonia|sensor_fault
    .venv\\Scripts\\python send.py outside temp_c=35 rh=40
    .venv\\Scripts\\python send.py wet_spot on
    .venv\\Scripts\\python send.py fault fan unresponsive      # stuck|unresponsive (devices), stuck|dead (sensors)
    .venv\\Scripts\\python send.py fault A1 clear
    .venv\\Scripts\\python send.py drift C1 co2 50
    .venv\\Scripts\\python send.py speed 60 | pause | resume | reset
    .venv\\Scripts\\python send.py watch                  # print readings and acks as they come

Options: --section 1 --host 127.0.0.1 --port 1883
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid

import paho.mqtt.client as mqtt

DEVICES = {"fan", "curtain", "heater", "mist", "alarm"}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(usage=__doc__)
    ap.add_argument("what")
    ap.add_argument("args", nargs="*")
    ap.add_argument("--section", default="1")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1883)
    a = ap.parse_args()

    acks = {}
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"send-{uuid.uuid4().hex[:6]}")

    def on_message(_c, _u, msg):
        data = json.loads(msg.payload)
        if a.what == "watch":
            print(f"{time.strftime('%H:%M:%S')} {msg.topic}: {json.dumps(data, ensure_ascii=False)}", flush=True)
        elif msg.topic.endswith("/ack"):
            acks[data.get("id")] = data

    c.on_message = on_message
    c.connect(a.host, a.port)
    c.subscribe(f"flockguard/{a.section}/ack")
    c.loop_start()

    if a.what == "watch":
        c.subscribe(f"flockguard/{a.section}/readings")
        c.subscribe(f"flockguard/{a.section}/cmd")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return

    if a.what in DEVICES:
        cid = str(uuid.uuid4())
        value = float(a.args[0]) if a.args else 0
        c.publish(f"flockguard/{a.section}/cmd", json.dumps({"id": cid, "device": a.what, "value": value}), qos=1)
        end = time.time() + 5
        while time.time() < end and cid not in acks:
            time.sleep(0.05)
        print(json.dumps(acks.get(cid, {"status": "no_ack", "reason": "no confirmation within 5 s"}),
                         ensure_ascii=False))
    else:
        w, args = a.what, a.args
        if w == "scenario":
            ctl = {"scenario": args[0]}
        elif w == "outside":
            ctl = {"outside": {k: float(v) for k, v in (x.split("=") for x in args)}}
        elif w == "wet_spot":
            ctl = {"wet_spot": args[0].lower() in ("on", "1", "true", "yes")}
        elif w == "fault":
            ctl = {"fault": {"target": args[0], "mode": None if args[1] in ("clear", "none") else args[1]}}
        elif w == "drift":
            ctl = {"drift": {"sensor": args[0], "measure": args[1], "per_h": float(args[2])}}
        elif w == "speed":
            ctl = {"speed": float(args[0])}
        elif w in ("pause", "resume"):
            ctl = {"pause": w == "pause"}
        elif w == "reset":
            ctl = {"reset": True}
        else:
            raise SystemExit(f"unknown: {w}\n{__doc__}")
        c.publish("flockguard/sim/control", json.dumps(ctl), qos=1).wait_for_publish(3)
        print("sent", json.dumps(ctl))
    c.loop_stop()
    c.disconnect()


if __name__ == "__main__":
    main()
