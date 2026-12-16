"""Simulated camera module: tells the AI agent what the sensors cannot see.

The gateway's readings carry only temp, rh, co2, nh3 and tank level, so the agent cannot see
how the chicks lie or a wet patch of litter. A camera over each sector can. This process plays
that camera: it watches flockguard/house/state and, when something is wrong, sends the
gateway a goal in plain words through its existing API (POST /goals), exactly as the owner
would type it. The gateway is not changed and its safety rules still decide every command.

What the camera reports, per sector:
  wet litter   cells with litter wetness > --wet-threshold, at least --wet-min-m2: area, centre,
               how many chicks stand in it against how many would if they ignored it
  chicks       the behaviour rules (chicks.py) give cold, hot or draft with probability
               >= --prob for at least --persist-min simulated minutes
Each (sector, kind) is reported again only after --repeat-min, unless it got worse.
Every report is also written to the house event log (shown in the 3D viewer).

    .venv\\Scripts\\python observer.py                      (house on 1884, gateway on 8002)
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.request

import numpy as np
from worker import _headers          # X-FG-Token when the gateway has FG_API_TOKEN
import paho.mqtt.client as mqtt

DEVICES = ("Devices in this house, per section: curtain (side windows, 0-100 %), heater (on/off), alarm, "
           "fan (exhaust fans on the south wall, 0-100 %), mist (misting line, cycle seconds, at most 300).")


class Observer:
    def __init__(self, args):
        self.a = args
        self.state = None
        self.lock = threading.Lock()
        self.since: dict[tuple[int, str], float] = {}     # behaviour first seen (sim s)
        self.last: dict[tuple[int, str], tuple[float, float]] = {}   # (sim s, severity) of last report
        self.reports: list[dict] = []
        self.busy = threading.Lock()
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"flockguard-observer-{int(time.time())}")
        c.on_connect = lambda cl, *_: cl.subscribe("flockguard/house/state")
        c.on_message = self._msg
        c.connect(args.host, args.port)
        c.loop_start()
        self.c = c

    def _msg(self, _c, _u, m):
        try:
            d = json.loads(m.payload)
        except ValueError:
            return
        with self.lock:
            self.state = d

    # -- what the camera sees ---------------------------------------------------------
    def wet_patches(self, st) -> list[dict]:
        W = np.array(st["fields"].get("litter") or [[0]])
        if W.size < 2:
            return []
        g = st["grid"]
        cell = g["cell_m"]
        sec_len = g["length"] / g["sectors"]
        xs, ys = np.array(st["chicks"]["x"]), np.array(st["chicks"]["y"])
        where = np.array(st["chicks"]["sector"])   # the sector each chick stands in now
        out = []
        for s in range(g["sectors"]):
            c0, c1 = round(s * sec_len / cell), round((s + 1) * sec_len / cell)
            sub = W[:, c0:c1]
            mask = sub > self.a.wet_threshold
            area = float(mask.sum() * cell * cell)
            if area < self.a.wet_min_m2:
                continue
            jj, ii = np.nonzero(mask)
            cx = float((ii.mean() + c0 + 0.5) * cell)
            cy = float((jj.mean() + 0.5) * cell)
            mine = where == s + 1
            ci = np.clip((xs[mine] / cell).astype(int), 0, W.shape[1] - 1)
            cj = np.clip((ys[mine] / cell).astype(int), 0, W.shape[0] - 1)
            inside = int((W[cj, ci] > self.a.wet_threshold).sum())
            expected = mine.sum() * area / (sec_len * g["width"])
            out.append({"section": s + 1, "area_m2": round(area, 1), "x": round(cx, 1), "y": round(cy, 1),
                        "wetness": round(float(sub[mask].mean()), 2), "chicks_inside": inside,
                        "chicks_expected": round(float(expected), 1)})
        return out

    def behaviour_alerts(self, st) -> list[dict]:
        t = st["t"]
        out = []
        for sec in st["sectors"]:
            b = sec["behaviour"]
            for kind in ("cold", "hot", "draft"):
                key = (sec["id"], kind)
                p = (b.get("probs") or {}).get(kind, 0.0)
                if p >= self.a.prob:
                    self.since.setdefault(key, t)
                    if t - self.since[key] >= self.a.persist_min * 60:
                        out.append({"section": sec["id"], "kind": kind, "prob": p, "b": b,
                                    "for_min": round((t - self.since[key]) / 60, 1)})
                else:
                    self.since.pop(key, None)
        return out

    # -- telling the agent -------------------------------------------------------------
    def due(self, key, t, severity) -> bool:
        last = self.last.get(key)
        if last is None or t - last[0] >= self.a.repeat_min * 60 or severity >= last[1] * 1.5:
            self.last[key] = (t, severity)
            return True
        return False

    def wet_text(self, w, sec) -> str:
        r = sec.get("reading") or {}
        side = "south" if w["y"] < 6 else "north"
        return (f"Camera observation, section {w['section']}: a wet litter patch of about {w['area_m2']:g} m2 "
                f"(wetness {w['wetness']:.0%}) at x={w['x']:g} m along the house, y={w['y']:g} m ({side} side), "
                f"next to the drinker line. The chicks avoid it: {w['chicks_inside']} of the section's chicks stand "
                f"in it where about {w['chicks_expected']:.0f} would otherwise. The section sensor, a few metres "
                f"away, reads NH3 {r.get('nh3')} ppm and RH {r.get('rh')} %, so it does not show this yet. "
                f"Wet litter raises ammonia and chills the chicks. {DEVICES} "
                f"Decide what to do now and what the worker should do.")

    def chick_text(self, al, sec) -> str:
        b, r = al["b"], sec.get("reading") or {}
        return (f"Camera observation, section {al['section']}: the chicks look {al['kind'].upper()} "
                f"(probability {al['prob']:.0%}, for {al['for_min']:g} min). Layout: {b.get('near_heater', 0):.0%} "
                f"within 2 m of the heater, mean distance to the nearest chick {b.get('nn_m')} m, "
                f"lean toward a wall {b.get('lean')}, {b.get('walls', 0):.0%} near the walls, activity "
                f"{b.get('activity', 0):.0%}. Sensor reading: {r.get('temp')} C, RH {r.get('rh')} %. "
                f"The birds feel the house differently from the sensor. {DEVICES} "
                f"Decide what to do.")

    def send(self, section, kind, text):
        note = f"S{section} camera → agent: {kind}"
        self.c.publish("flockguard/house/control",
                       json.dumps({"note": note, "kind": "vision", "section": section}), qos=1)
        rep = {"t_min": round(self.state["t"] / 60, 1), "section": section, "kind": kind, "text": text}
        print(f"[{rep['t_min']:6.1f} min] {note}\n    {text}", flush=True)
        try:
            req = urllib.request.Request(self.a.api + "/goals", method="POST",
                                         data=json.dumps({"goal": text}).encode(),
                                         headers=_headers())
            with urllib.request.urlopen(req, timeout=180) as r:
                ans = json.loads(r.read())
            rep["answer"] = ans.get("answer")
            print(f"    agent: {str(ans.get('answer'))[:400]}", flush=True)
        except Exception as e:  # noqa: BLE001
            rep["error"] = str(e)
            print(f"    gateway error: {e}", flush=True)
        self.reports.append(rep)

    def check(self):
        with self.lock:
            st = self.state
        if not st or self.busy.locked():
            return
        secs = {s["id"]: s for s in st["sectors"]}
        todo = []
        for w in self.wet_patches(st):
            if self.due((w["section"], "wet"), st["t"], w["area_m2"]):
                todo.append((w["section"], "wet litter", self.wet_text(w, secs[w["section"]])))
        for al in self.behaviour_alerts(st):
            if self.due((al["section"], al["kind"]), st["t"], al["prob"]):
                todo.append((al["section"], f"chicks {al['kind']}", self.chick_text(al, secs[al["section"]])))
        if todo:
            def run():
                with self.busy:
                    for t in todo:
                        self.send(*t)
            threading.Thread(target=run, daemon=True).start()

    def reset(self):
        self.since.clear()
        self.last.clear()

    def run(self, stop: threading.Event | None = None):
        stop = stop or threading.Event()
        while not stop.is_set():
            self.check()
            stop.wait(self.a.every_s)


def add_args(ap):
    ap.add_argument("--wet-threshold", type=float, default=0.3)
    ap.add_argument("--wet-min-m2", type=float, default=2.0)
    ap.add_argument("--prob", type=float, default=0.5, help="behaviour probability to report")
    ap.add_argument("--persist-min", type=float, default=3.0, help="simulated minutes before reporting")
    ap.add_argument("--repeat-min", type=float, default=15.0, help="simulated minutes before repeating")
    ap.add_argument("--every-s", type=float, default=2.0, help="real seconds between checks")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Simulated camera: chick layout and wet litter → AI agent")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1884)
    ap.add_argument("--api", default="http://127.0.0.1:8002")
    add_args(ap)
    a = ap.parse_args()
    print(f"observer: MQTT {a.host}:{a.port} → gateway {a.api}", flush=True)
    try:
        Observer(a).run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
