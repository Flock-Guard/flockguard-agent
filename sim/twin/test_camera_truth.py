"""Does the camera's word match how the simulated chicks feel? (camera branch, offline, a few minutes)

    cd sim/twin
    .venv/bin/python test_camera_truth.py      (the gateway reader needs no extra packages)

Four houses, each settled for 3 house hours, then the chicks move for 60 minutes while each section's
simulated OAK-D Lite (camera.py) sends a frame a minute to the gateway's reader (vision.FlockView).
The truth is the chicks' own felt temperature (air minus wind chill where they stand) against the
comfort temperature for their age: a section is cold when its chicks feel 1.5 °C or more below it.

  normal           12 °C outside, stoves at 1, windows 5 %    the camera must never say cold
  cold, stoves on   2 °C outside, stoves at 1, windows 5 %    cold sections: «huddled» (or «few»), never «even»
  cold, stoves off  2 °C outside, stoves off                  the chicks flee to one warm spot: never «even»
  hot              33 °C outside, stoves off, windows 100 %   the camera must never say cold
  section comparison (vision.sensor_doubt), 4 °C outside:
    section 2's thermometer reads 9 °C too high (above target), stove off  its thermometer is doubted, no other
    the same with +6 °C (reads below target: the gateway would add heat)   nothing doubted
    section 2 really hot (stove stuck at 3, others at 1)                nothing doubted (more heat explains it)
    a normal house                                                       nothing doubted

One simulated chick is one bird here (house.toml uses 4 per chick; their bodies would sit at fixed
11 cm offsets and fake a spacing). 600 birds keep it quick. The simulation is our own model, so this
checks the rule against the model, not against real chicks: the real check is the OAK-D Lite on a farm.
"""
from __future__ import annotations

import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parent.parent / "gateway"))

from camera import SimCamera            # noqa: E402
from chicks import Flock                # noqa: E402
from house import House                 # noqa: E402
from flockguard.vision import FlockView  # noqa: E402

BIRDS = 600
COLD_BY = -1.5
ok = bad = 0


def check(cond, what, extra=""):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print(("  ok   " if cond else "  FAIL ") + what + (f"  ({extra})" if extra else ""), flush=True)


def run(outside_c, heater, curtain, minutes=60, offset=None, doubts=None):
    """heater: one level for every section, or a list per section; offset: {section: °C} added to that
    section's thermometer (a wrong sensor); doubts: a list that gets every section-comparison doubt."""
    cfg = tomllib.loads((HERE / "house.toml").read_text(encoding="utf-8"))
    cfg["camera"] = {**cfg.get("camera", {}), "enabled": True}
    cfg["chicks"]["birds_per_agent"] = 1.0
    cfg["flock"]["birds"] = BIRDS
    h = House(cfg)
    h.outside["temp_c"] = outside_c
    heaters = heater if isinstance(heater, list) else [heater] * h.ns
    for s in range(h.ns):
        h.act[s].target["heater"] = heaters[s]
        h.act[s].target["curtain"] = curtain
    h.step(3 * 3600)
    f = Flock(h, cfg)
    cams = [SimCamera(h, f, s, cfg["camera"]) for s in range(h.ns)]
    view = FlockView(lambda: BIRDS / h.ns)
    samples = []                                   # (section, felt below comfort, reading) every 10 min
    for m in range(minutes):
        h.step(60)
        f.step(60)
        for s, c in enumerate(cams):
            view.add(str(s + 1), c.frame(), now=float(m))
        if doubts is not None and m >= 30:
            means = h.sector_means()
            temps = {str(s + 1): means[s]["temp"] + (offset or {}).get(s + 1, 0.0) for s in range(h.ns)}
            lv = {str(s + 1): heaters[s] for s in range(h.ns)}
            for s in range(h.ns):
                d = view.sensor_doubt(str(s + 1), float(m), 20.0, temps, lv, f.comfort)   # frames a minute apart: window 20 min
                if d:
                    doubts.append((m, d))
        if m >= 30 and m % 10 == 9:
            for s in range(h.ns):
                mine = f.sector == s
                felt = float(f.felt[mine].mean() - f.comfort) if mine.any() else None
                samples.append((s + 1, felt, view.reading(str(s + 1), now=float(m))))
    return samples


def show(samples):
    return "; ".join(f"S{s} felt {'—' if d is None else f'{d:+.1f}'} → {r['layout']}"
                     f"{'/cold' if r['sign'] == 'cold' else ''} ({r['nn_m']} m, {r['seen']:g} seen)"
                     for s, d, r in samples[-3:])


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    print("normal house")
    sm = run(12, 1, 5)
    check(all(r["sign"] != "cold" for _, _, r in sm), "never a cold sign", show(sm))
    check(all(d is None or d > COLD_BY for _, d, _ in sm), "(the chicks really are comfortable)")

    print("cold night, stoves on")
    sm = run(2, 1, 5)
    cold = [(s, d, r) for s, d, r in sm if d is not None and d <= COLD_BY]
    check(len(cold) >= len(sm) // 2, "(most sections really are cold)", f"{len(cold)}/{len(sm)}")
    check(all(r["layout"] != "even" for _, _, r in cold), "a cold section never reads «منتشرة»", show(sm))
    last = sm[-3:]
    check(sum(1 for _, d, r in last if r["sign"] == "cold" and r["confirmed"]) >= 2,
          "at the end at least 2 of 3 sections read huddled = cold, confirmed", show(last))

    print("cold night, stoves off")
    sm = run(2, 0, 5)
    cold = [(s, d, r) for s, d, r in sm if d is not None and d <= COLD_BY]
    check(all(r["layout"] != "even" for _, _, r in cold), "a cold section never reads «منتشرة»", show(sm))

    print("hot day")
    sm = run(33, 0, 100)
    check(all(r["sign"] != "cold" for _, _, r in sm), "never a cold sign", show(sm))

    print("section comparison: section 2's thermometer reads 9 °C too high (above the target while its air is "
          "cold), so its stove is off (cold night)")
    dz = []
    sm = run(4, [2, 0, 2], 5, minutes=75, offset={2: 9.0}, doubts=dz)
    s2 = [d for d in sm if d[0] == 2]
    check(s2 and all(x is None or x <= COLD_BY for _, x, _ in s2[-2:]), "(section 2's chicks are cold or have all left it)",
          f"felt {[None if x is None else round(x, 1) for _, x, _ in s2]}")
    check(any(d["section"] == "2" for _, d in dz), "the thermometer of section 2 is doubted",
          dz[-1][1] if dz else "no doubt")
    check(all(d["section"] == "2" for _, d in dz), "and no other section", {d["section"] for _, d in dz})

    print("section comparison: the same, but the wrong reading stays below the target (the gateway would add heat)")
    dz = []
    run(4, [2, 0, 2], 5, minutes=75, offset={2: 6.0}, doubts=dz)
    check(not dz, "nothing doubted: a low reading doesn't make the gateway cut the heat", dz[:1])

    print("section comparison: section 2 really is hot (its stove stuck at 3), the thermometer is right")
    dz = []
    run(4, [1, 3, 1], 5, minutes=75, doubts=dz)
    check(not dz, "no thermometer doubted (more heat explains it)", dz[:1])

    print("section comparison: a normal house, thermometers right")
    dz = []
    run(12, 1, 5, minutes=75, doubts=dz)
    check(not dz, "no thermometer doubted", dz[:1])

    print(f"\n{ok}/{ok + bad} checks passed")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
