"""Season and the worker spreading the chicks (15 Dec): offline checks.

Summer: the coal stoves are out (heater refused and off); winter: the misting line is drained
(mist refused). The scenarios carry their season. When the chicks crowd at one stove while the
others are on, the worker walks through the house and spreads them between the stoves.

    cd sim/twin && .venv/bin/python test_season_spread.py

No broker, no gateway (about 30 s).
"""
from __future__ import annotations

import copy
import json
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from chicks import Flock
from house import House
from house_node import HouseNode

HERE = Path(__file__).resolve().parent
CFG = tomllib.loads((HERE / "house.toml").read_text(encoding="utf-8"))
results = []


def check(ok, what, info=""):
    results.append(bool(ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {what}" + (f"  ({info})" if info else ""), flush=True)


print("season")
h = House(copy.deepcopy(CFG))
check(h.season == "winter" and h.act[0].actual["heater"] == 1, "house.toml: winter, the stoves lit at the start")
r = h.act[0].command("mist", 60)
check(r["status"] == "refused" and "winter" in r["reason"], "winter: mist refused", r["reason"])
check(h.act[0].command("heater", 3)["status"] == "done", "winter: the stove works")
h.set_season("summer")
check(all(a.actual["heater"] == 0 and a.target["heater"] == 0 for a in h.act), "summer: every stove off at once")
r = h.act[0].command("heater", 2)
check(r["status"] == "refused" and "summer" in r["reason"], "summer: heater refused", r["reason"])
check(h.act[0].command("heater", 0)["status"] == "done", "summer: 'heater off' is still accepted")
check(h.act[0].command("mist", 60)["status"] == "done", "summer: mist works")
cfg_s = copy.deepcopy(CFG)
cfg_s["season"] = {"name": "summer"}
check(House(cfg_s).act[1].actual["heater"] == 0, "[season] name = \"summer\" in the config: no stove lit at the start")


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
node.links = [node.client] * node.h.ns
node.on_control({"scenario": "heat"})
check(node.h.season == "summer" and all(a.actual["heater"] == 0 for a in node.h.act),
      "scenario heat: summer, the stoves go out")
node.on_command(1, {"id": "h1", "device": "heater", "value": 2})
ack = [json.loads(p) for t, p in node.client.sent if t.endswith("/ack")][-1]
check(ack["status"] == "refused" and "summer" in ack["reason"], "the node refuses the agent's stove in summer", ack["reason"])
node.on_control({"scenario": "cold_night"})
check(node.h.season == "winter" and node.state_message()["season"] == "winter", "scenario cold_night: winter again")
node.on_control({"season": "summer"})
check(node.h.season == "summer", "{\"season\": \"summer\"} control")
node._force(0, "heater", 3, "test")
check(node.h.act[0].target["heater"] == 0, "the ESP32 fallback does not light a stove that is out for the summer")

print("the worker spreads the chicks")
cfg = copy.deepcopy(CFG)
cfg["start"]["heater"] = 0
h = House(cfg)
h.step(600)
f = Flock(h, cfg)
hx, hy = h.heater_xy(0)
rng = np.random.default_rng(1)
f.x = np.clip(hx + rng.normal(0, 1.0, f.n), 0.3, 29.7)            # every chick at stove 1
f.y = np.clip(hy + rng.normal(0, 1.0, f.n), 0.3, 11.7)
for a in h.act:                                                    # then the three stoves come on
    a.target["heater"] = a.actual["heater"] = 1.0
for _ in range(10):
    f.step(30)
    h.step(30)
share = lambda: np.bincount(f.sector, minlength=h.ns) / f.n
before = share()
check(before[0] > 0.8, "without the worker they stay at the first stove", f"{np.round(before, 2)}")
f.spread(300)
for _ in range(20):
    f.step(30)
    h.step(30)
after = share()
check(after.min() > 0.25, "after his walk: about a third at each stove", f"{np.round(after, 2)}")
for _ in range(20):                                                # 10 more minutes without him
    f.step(30)
    h.step(30)
later = share()
check(later.min() > 0.2, "they stay spread after he leaves", f"{np.round(later, 2)}")

import worker as wk

a = SimpleNamespace(walk_min=5, fix_min=10, litter_min=20, check_min=5, spread_min=5, rounds=True,
                    no_report=True)
w = wk.Worker.__new__(wk.Worker)
w.a, w.queue, w.log, w.busy, w.crowd_since, w.last_round = a, [], [], None, None, -1e9
sent = []
w.control = sent.append
w.report = lambda *_: None


def state(t, sectors_of_chicks, heaters=(1, 1, 1)):
    return {"t": t, "chicks": {"sector": sectors_of_chicks},
            "sectors": [{"id": i + 1, "devices": {"actual": {"heater": hv}}} for i, hv in enumerate(heaters)]}


crowd = [1] * 80 + [2] * 10 + [3] * 10
w.state = state(0, crowd)
w.step()
check(not w.queue, "crowded for less than 5 minutes: he waits")
w.state = state(301, crowd)
w.step()                                   # he notices (queued)...
w.state = state(303, crowd)
w.step()                                   # ...and starts walking
check(w.busy and w.busy[1] == "spread" and any("spread" in c for c in sent),
      "crowded 5 minutes with 3 stoves on: he walks through and spreads them")
w.busy, w.queue, sent[:] = None, [], []
w.last_round = -1e9
w.state = state(400, crowd, heaters=(1, 0, 0))
w.step()
check(not w.queue and not w.busy, "one stove on: chicks at it are right, no round")
check(wk.jobs_for("وزّع الصيصان على المدافئ الثلاث") == ["spread"] and wk.jobs_for("spread the chicks") == ["spread"],
      "an agent task to spread the chicks is the same job")

print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
