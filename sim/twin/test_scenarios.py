"""The 3D house's six scenarios (house_node.py SCENARIOS), checked offline: about 1 minute.

    cd sim/twin && .venv/bin/python test_scenarios.py

For each scenario: the house settles (normal), the scenario is applied, 90 simulated minutes run
with the devices left as they were, and the gateway's own classifier (reference.classify_state)
judges the sensor readings. A scenario is right when the house drifts the way its name says, and,
where it needs an answer, the 15 Dec design (stoves 0-3, windows, no fans) can bring it back.
No broker, no gateway, no LLM. The live check with the real agent is house_scenarios.py.
"""
from __future__ import annotations

import copy
import sys
import tomllib
from pathlib import Path

from house_node import HouseNode, REF

HERE = Path(__file__).resolve().parent
CFG = tomllib.loads((HERE / "house.toml").read_text(encoding="utf-8"))
results = []


def check(ok, what, info=""):
    results.append(bool(ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {what}" + (f"  ({info})" if info else ""), flush=True)


class _Pub:
    def publish(self, *a, **k):
        pass


def node():
    n = HouseNode(copy.deepcopy(CFG), 1.0, 60.0, 180.0, 2.0)
    n.client = _Pub()
    n.links = [n.client] * n.h.ns
    return n


def run(n, minutes, esp32=True):
    """Advance minute by minute; the sensors read and the ESP32 layer runs like on the boards."""
    for _ in range(int(minutes)):
        n.advance(60.0)
        for s in range(n.h.ns):
            n.last_reads[s] = n.sensors[s].read_all()
            if esp32:
                n._esp32(s, n.sensors[s].gateway_reading(n.last_reads[s]))


def judge(n):
    """What the gateway would see: (level, temp, rh, nh3) per section, from the sensor readings."""
    age, tgt = n.cfg["flock"]["age_days"], REF.target_temp(n.cfg["flock"]["age_days"])
    out = []
    for s in range(n.h.ns):
        r = n.sensors[s].gateway_reading(n.last_reads[s]) or {}
        lvl = REF.classify_state(r, age, tgt)[0] if r else "fault"
        out.append((lvl, round(r.get("temp", 0), 1), round(r.get("rh", 0)), round(r.get("nh3", 0), 1)))
    return out


def show(j):
    return " | ".join(f"S{i + 1} {l} {t}° {rh}% NH₃{nh}" for i, (l, t, rh, nh) in enumerate(j))


def node_heat_open():
    n = node(); n.on_control({"scenario": "heat"}); set_all(n, heater=0, curtain=100); run(n, 30)
    return n


def set_all(n, **dev):
    for s in range(n.h.ns):
        for d, v in dev.items():
            n.h.act[s].command(d, v)


def main(CFG_=None):
    global CFG
    if CFG_ is not None:
        CFG = CFG_
    TGT = REF.target_temp(CFG["flock"]["age_days"])
    print(f"flock {CFG['flock']['age_days']} days, target {TGT:.1f} °C, outside {CFG['outside']['temp_c']} °C\n")

    print("normal")
    n = node(); run(n, 90); j = judge(n)
    # A closed winter house (windows at the 5 % minimum) holds the target but keeps its moisture: RH above
    # 70 % (Aviagen, from day 7) is the winter problem the gateway's humidity purge handles (16 Dec).
    check(all(abs(t - TGT) <= 1.5 and rh > 70 for _, t, rh, _ in j),
          "the settled house holds the target and is too humid, as winter houses are (stoves at 1, windows 5 %)", show(j))

    print("cold_night (2 °C, RH 85 %, north wind 4 m/s)")
    n = node(); n.on_control({"scenario": "cold_night"}); run(n, 90); j = judge(n)
    # 6 °C or more below the target is "critical" cold since 15 Dec (reference.CRITICAL_COLD_BELOW_C)
    check(all(l in ("cold", "critical") and t < TGT - 1.5 for l, t, *_ in j),
          "left alone, every section turns cold (or critically cold)", show(j))
    n = node(); n.on_control({"scenario": "cold_night"}); set_all(n, heater=3, curtain=5); run(n, 120); j = judge(n)
    check(all(t >= TGT - 1.5 for _, t, *_ in j), "stoves at level 3, windows at 5 %: the house holds the target band", show(j))

    print("humid (a humid warm day: 24 °C, RH 97 %)")
    n = node(); base = judge(n); n.on_control({"scenario": "humid"}); run(n, 90); j = judge(n)
    check(all(l != "normal" for l, *_ in j), "left alone (stove at level 1), every section has a problem", show(j))
    n = node(); n.on_control({"scenario": "humid"}); set_all(n, heater=0); run(n, 90); j = judge(n)
    check(all(rh > 70 and l == "air" for l, _, rh, _ in j),
          "stoves off (the right answer to the heat): the air is too humid, above 70 % (Aviagen) and flagged", show(j))
    a = n.h.act[0].command("mist", 60, rh=j[0][2])
    check(a["status"] == "refused", "the ESP32 refuses mist in this humid air", a.get("reason", ""))

    print("wet_spot (leaking drinker in section 2)")
    n = node(); base = judge(n); tank0 = list(n.tank_l)
    n.on_control({"scenario": "wet_spot"}); run(n, 120); j = judge(n)
    used = [t0 - t for t0, t in zip(tank0, n.tank_l)]
    # the chicks leave the wet patch, so whole tanks mislead: the leak shows as water per chick
    birds = [float(n.h.bird_grid[n.h.sector_map == s].sum()) for s in range(n.h.ns)]
    per = [u / max(1.0, c) for u, c in zip(used, birds)]
    check(per[1] > 2.0 * max(per[0], per[2]), "section 2 loses far more water per chick (the leak, goal 3's signal)",
          " / ".join(f"S{i + 1} {u:.1f} L" for i, u in enumerate(used)))
    check(j[1][3] == max(x[3] for x in j) and j[1][3] > base[1][3] + 3,
          "section 2's ammonia rises, the highest in the house (wet litter)", show(j))
    check(j[1][2] == max(x[2] for x in j), "section 2 is the most humid section", show(j))
    # the worker's two jobs: fix the drinker, then swap the soaked litter (a closed humid house dries it slowly)
    n.on_control({"scenario": "normal"}); n.on_control({"litter_replace": {"section": 2}}); run(n, 120); j2 = judge(n)
    check(j2[1][3] < j[1][3], "drinker fixed and wet litter replaced: section 2's ammonia falls again", f"{j[1][3]} → {j2[1][3]} ppm")

    print("draft (8 °C, north wind 9 m/s)")
    n = node(); base = judge(n); n.on_control({"scenario": "draft"}); run(n, 90); j = judge(n)
    check(all(t < b[1] - 1.0 for (_, t, *_), b in zip(j, base)), "the wind chills every section", show(j))
    check(any(l in ("cold", "critical") and t < TGT - 1.5 for l, t, *_ in j),
          "at least one section turns cold (or critically cold)", show(j))
    n = node(); n.on_control({"scenario": "draft"}); set_all(n, heater=3, curtain=5); run(n, 120); j = judge(n)
    check(all(t >= TGT - 1.5 for _, t, *_ in j), "stoves at 3 and windows at 5 %: the house holds the target band", show(j))

    print("heat (31 °C, RH 40 %)")
    # summer: no stove lit, so the heat comes only from outside and the birds; it takes ~3 h, not 90 min
    n = node(); n.on_control({"scenario": "heat"}); run(n, 180, esp32=False); j = judge(n)
    check(all(l in ("hot", "critical", "warm") for l, *_ in j), "left alone 3 h (no stove in summer), every section turns hot", show(j))
    n = node(); n.on_control({"scenario": "heat"}); set_all(n, heater=0, curtain=100); run(n, 90); j_open = judge(n)
    check(all(t <= 31.0 + 1.5 and nh < 10 for _, t, _, nh in j_open),
          "stoves off and windows wide open: the house stays near the outside air (31 °C), the air stays clean", show(j_open))
    n2 = node(); n2.on_control({"scenario": "heat"}); set_all(n2, heater=0, curtain=100)
    for _ in range(10):                      # mist cycles of 120 s, like the agent would send them
        set_all(n2, mist=120); run(n2, 3)
    check(sum(x[1] for x in judge(n2)) < sum(x[1] for x in judge(node_heat_open())) - 0.3,
          "mist on top of open windows cools further (dry outside air, RH 40 %)",
          f"mist: {show(judge(n2))}  /  no mist: {show(judge(node_heat_open()))}")
    n = node(); n.on_control({"scenario": "heat"}); set_all(n, heater=3, curtain=5)
    n.on_control({"inside_temp_c": 37.0, "section": 1})
    run(n, 2)
    a = n.h.act[0].target
    check(a["curtain"] == 100 and a["heater"] == 0 and a["alarm"] == 1,
          "≥ 35 °C in section 1: the ESP32 opens the windows, puts the stove out and sounds the alarm by itself", str(a))

    print(f"\n{sum(results)}/{len(results)} checks passed")
    return all(results)


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
