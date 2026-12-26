"""Offline checks of the simulated top-view camera (camera.py). No MQTT, no gateway.

    .venv/bin/python test_camera.py
"""
from __future__ import annotations

import json
import math
import sys
import tomllib
from pathlib import Path

import numpy as np

from camera import SimCamera, make_cameras, render_png
from chicks import Flock
from house import House

HERE = Path(__file__).parent
ok = bad = 0


def check(cond, what, extra=""):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print(("  ok   " if cond else "  FAIL ") + what + (f"  ({extra})" if extra else ""))


def setup(**cam):
    cfg = tomllib.loads((HERE / "house.toml").read_text())
    cfg["camera"] = {**cfg.get("camera", {}), "enabled": True, **cam}
    h = House(cfg)
    f = Flock(h, cfg)
    return cfg, h, f


def place(f, xs, ys):
    f.x, f.y = np.array(xs, float), np.array(ys, float)
    for a in ("vx", "vy", "felt", "lines"):
        setattr(f, a, np.zeros(len(f.x)))


def main():
    print("off by default")
    cfg = tomllib.loads((HERE / "house.toml").read_text())
    h = House(cfg)
    check(make_cameras(h, Flock(h, cfg), cfg) == [], "house.toml as shipped: no cameras")

    print("field of view (OAK-D Lite stereo 73° × 58°)")
    cfg, h, f = setup()
    cams = make_cameras(h, f, cfg)
    check(len(cams) == h.ns, "one camera per section", len(cams))
    c = cams[0]
    d = cfg["camera"]["mount_h_m"] - 0.10
    check(abs(c.w - 2 * d * math.tan(math.radians(36.5))) < 1e-6 and abs(c.l - 2 * d * math.tan(math.radians(29))) < 1e-6,
          "view size = 2·H·tan(FOV/2)", f"{c.w:.2f} × {c.l:.2f} m")
    fp = c.footprint()
    check(0.05 < fp["share"] < 0.2, "at the eave one camera sees about a tenth of its section", fp["share"])
    hx, hy = h.heater_xy(0)
    check(fp["x0"] <= hx <= fp["x1"] and fp["y0"] <= hy <= fp["y1"], "aimed at the stove by default")
    for cam in cams:
        x0, _, x1, _ = cam.box
        check(cam.s * h.sec_len - 1e-6 <= x0 and x1 <= (cam.s + 1) * h.sec_len + 1e-6,
              f"section {cam.s + 1}'s view stays inside its own section")

    print("what it detects")
    cfg, h, f = setup(miss_rate=0.0, noise_m=0.0)
    f.per_agent = 1.0
    c = SimCamera(h, f, 0, cfg["camera"])
    x0, y0, x1, y1 = c.box
    place(f, [x0 + 0.5, x0 + 1.5, x1 + 0.5, 25.0], [y0 + 0.5, y0 + 1.0, y0 + 1.0, 6.0])
    fr = c.frame()
    check(fr["n"] == 2, "only the birds under the camera are seen (2 of 4)", fr["n"])
    check(all(x0 <= b[0] < x1 and y0 <= b[1] < y1 for b in fr["birds"]), "every detection lies inside the view")

    # a tight huddle of 40 birds 5 cm apart is seen as far fewer
    gx, gy = np.meshgrid(np.arange(8) * 0.05, np.arange(5) * 0.05)
    place(f, (hx + 0.6 + gx).ravel(), (hy + gy).ravel())
    fr = c.frame()
    check(fr["sim_truth_n"] == 40 and fr["n"] < 20, "a tight huddle is undercounted", f"40 birds → {fr['n']} seen")
    # the same 40 birds spread 30 cm apart are all seen
    place(f, (hx - 1.0 + gx.ravel() * 6), (hy - 0.6 + gy.ravel() * 6))
    fr = c.frame()
    check(fr["n"] == 40, "spread out, every bird is seen", fr["n"])

    print("errors a real camera makes")
    cfg, h, f = setup(miss_rate=0.2, merge_m=0.0, noise_m=0.03)
    f.per_agent = 1.0
    c = SimCamera(h, f, 1, cfg["camera"])
    x0, y0, x1, y1 = c.box
    rng = np.random.default_rng(5)
    place(f, rng.uniform(x0 + 0.1, x1 - 0.1, 400), rng.uniform(y0 + 0.1, y1 - 0.1, 400))
    seen = [c.frame()["n"] for _ in range(20)]
    check(0.74 < np.mean(seen) / 400 < 0.86, "a 20 % miss rate misses about a fifth", f"{np.mean(seen) / 4:.1f} % seen")

    print("several birds per simulated chick")
    cfg, h, f = setup(miss_rate=0.0, noise_m=0.0, merge_m=0.0)
    f.per_agent = 4.0
    c = SimCamera(h, f, 0, cfg["camera"])
    place(f, [hx + 0.8], [hy + 0.5])
    fr = c.frame()
    check(fr["n"] == 1 and fr["per_detection"] == 4,
          "one simulated chick standing for 4 birds is seen once, marked as 4 birds (no made-up bodies)")

    print("the frame")
    cfg = tomllib.loads((HERE / "house.toml").read_text())
    cfg["camera"] = {**cfg.get("camera", {}), "enabled": True}
    h = House(cfg)
    h.step(30 * 60)                    # settle the air first, as house_node.py does
    f = Flock(h, cfg)
    for _ in range(10):
        h.step(30.0)
        f.step(30.0)
    c = make_cameras(h, f, cfg)[0]
    fr = c.frame()
    msg = json.dumps(fr, separators=(",", ":"))
    check(len(msg) < 40_000, "a frame is small enough for MQTT", f"{len(msg)} bytes, {fr['n']} birds")
    check(not any(k in fr for k in ("image", "jpeg", "png")), "no picture in the frame: only numbers leave the camera")
    png = render_png(fr)
    check(png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 1000, "a frame renders to a PNG for people checking it",
          f"{len(png) // 1024} KB")
    if "--png" in sys.argv:
        out = HERE / "out" / "camera_s1.png"
        out.parent.mkdir(exist_ok=True)
        out.write_bytes(png)
        print("  wrote", out)

    print(f"\n{ok}/{ok + bad} checks passed")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
