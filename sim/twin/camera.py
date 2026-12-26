"""Simulated top-view camera: what an OAK-D Lite looking straight down at one section would detect.

observer.py reads the simulator's perfect knowledge (every chick of the section, the wet-litter map).
A real camera can't: it sees a patch of floor, misses some birds, counts a tight huddle as fewer
birds and gets positions slightly wrong. This module plays that camera, so the rules that read the
chicks' layout (step 2, in the gateway) can be built and tested on what a real camera would give.

The camera (OAK-D Lite, Luxonis spec sheet): stereo pair OV7251 640 × 480, HFOV 73°, VFOV 58°;
colour IMX214 HFOV 69°, VFOV 54°. Detection runs on the camera itself, so only these numbers leave
it, never an image: that keeps people (a worker walking past) out of everything we store or send.
Its long side lies along the house (x). Mounted at height H above the litter it sees
2·H·tan(36.5°) × 2·H·tan(29°): about 4.1 × 3.1 m at the 3 m eave of the 3D house (H = 2.85 m above
the chicks), i.e. about a tenth of a 10 × 12 m section. Default aim: the stove, where cold chicks go.

What it gets wrong, on purpose (assumptions, to be replaced by numbers measured on the real camera):
  miss_rate      a share of the birds in view is not detected at all (default 5 %)
  merge_m        two birds closer than this are seen as one (huddles are undercounted; 0.12 m)
  noise_m        detected positions are off by this much (standard deviation, 0.03 m)
One simulated chick may stand for several birds (house.toml [chicks] birds_per_agent): the camera
sees it once and the frame's `per_detection` says how many birds that is (1 on a real camera).

    frame = cams[s].frame()          # dict, sent on flockguard/<s>/camera (house_node.py --camera)
"""
from __future__ import annotations

import math
import struct
import zlib

import numpy as np

from chicks import FEED_LINES, WATER_LINES

DEFAULTS = {
    "enabled": False,
    "mount_h_m": 2.95,       # lens height above the floor (just under the 3 m eave)
    "chick_h_m": 0.10,       # the birds' backs are this far up: the view is measured there
    "hfov_deg": 73.0,        # OAK-D Lite stereo pair (detection + depth)
    "vfov_deg": 58.0,
    "px": [640, 480],
    "aim": "stove",          # "stove" = centred on the section's stove, or [x_in_sector_m, y_m]
    "miss_rate": 0.05,
    "merge_m": 0.12,
    "noise_m": 0.03,
    "every_s": 60.0,         # house seconds between frames (the readings' period)
}


class SimCamera:
    def __init__(self, house, flock, section: int, cfg: dict | None = None, seed: int = 11):
        c = {**DEFAULTS, **(cfg or {})}
        self.h, self.f, self.s, self.c = house, flock, section, c
        self.rng = np.random.default_rng(seed + section)
        d = c["mount_h_m"] - c["chick_h_m"]
        self.w = 2 * d * math.tan(math.radians(c["hfov_deg"] / 2))    # along the house (x)
        self.l = 2 * d * math.tan(math.radians(c["vfov_deg"] / 2))    # across (y)
        if c["aim"] == "stove":
            cx, cy = house.heater_xy(section)
        else:
            cx, cy = section * house.sec_len + float(c["aim"][0]), float(c["aim"][1])
        width = house.ny * house.dx
        # keep the view on the floor and inside its own section
        x0 = section * house.sec_len
        self.cx = min(max(cx, x0 + self.w / 2), x0 + house.sec_len - self.w / 2)
        self.cy = min(max(cy, self.l / 2), width - self.l / 2)
        self._offsets: np.ndarray | None = None

    # -- geometry --------------------------------------------------------------------------
    @property
    def box(self) -> tuple[float, float, float, float]:
        """x0, y0, x1, y1 of the floor patch in view (metres)."""
        return self.cx - self.w / 2, self.cy - self.l / 2, self.cx + self.w / 2, self.cy + self.l / 2

    def footprint(self) -> dict:
        x0, y0, x1, y1 = self.box
        return {"section": self.s + 1, "x0": round(x0, 2), "y0": round(y0, 2), "x1": round(x1, 2), "y1": round(y1, 2),
                "area_m2": round(self.w * self.l, 1), "share": round(self.w * self.l / (self.h.sec_len * self.h.ny * self.h.dx), 3)}

    def _bodies(self) -> tuple[np.ndarray, np.ndarray]:
        """Where the camera sees a bird: each simulated chick once. When one simulated chick stands for
        several birds (house.toml [chicks] birds_per_agent), the frame says so (`per_detection`) and the
        gateway multiplies only its counts by it: drawing the extra birds at made-up places would fake
        their spacing, and spacing is what the reading uses."""
        return self.f.x.copy(), self.f.y.copy()

    # -- one frame ---------------------------------------------------------------------------
    def frame(self) -> dict:
        c = self.c
        x0, y0, x1, y1 = self.box
        bx, by = self._bodies()
        inside = (bx >= x0) & (bx < x1) & (by >= y0) & (by < y1)
        x, y = bx[inside], by[inside]
        truth = int(inside.sum())
        keep = self.rng.random(len(x)) >= c["miss_rate"]
        x, y = x[keep], y[keep]
        # a tight group looks like fewer birds: greedy merge of detections closer than merge_m
        if len(x) > 1 and c["merge_m"] > 0:
            order = np.lexsort((y, x))
            x, y = x[order], y[order]
            kept_x: list[float] = []
            kept_y: list[float] = []
            cell = c["merge_m"]
            grid: dict[tuple[int, int], list[int]] = {}
            for xi, yi in zip(x, y):
                gi, gj = int(xi // cell), int(yi // cell)
                near = False
                for di in (-1, 0, 1):
                    for dj in (-1, 0, 1):
                        for k in grid.get((gi + di, gj + dj), ()):
                            if (kept_x[k] - xi) ** 2 + (kept_y[k] - yi) ** 2 < cell * cell:
                                near = True
                                break
                        if near:
                            break
                    if near:
                        break
                if not near:
                    grid.setdefault((gi, gj), []).append(len(kept_x))
                    kept_x.append(float(xi))
                    kept_y.append(float(yi))
            x, y = np.array(kept_x), np.array(kept_y)
        if len(x):
            x = np.clip(x + self.rng.normal(0, c["noise_m"], len(x)), x0, x1 - 1e-3)
            y = np.clip(y + self.rng.normal(0, c["noise_m"], len(y)), y0, y1 - 1e-3)
        hx, hy = self.h.heater_xy(self.s)
        scene = {
            "stove": [round(hx, 2), round(hy, 2)] if x0 <= hx < x1 and y0 <= hy < y1 else None,
            "feed_y": [v for v in FEED_LINES if y0 <= v < y1],
            "water_y": [v for v in WATER_LINES if y0 <= v < y1],
        }
        return {
            "t": round(float(self.h.time_s), 1),
            "section": self.s + 1,
            "camera": {"model": "OAK-D Lite (simulated)", "mount_h_m": c["mount_h_m"],
                       "fov_deg": [c["hfov_deg"], c["vfov_deg"]], "px": c["px"]},
            "view": self.footprint(),
            "scene": scene,
            "n": int(len(x)),
            "per_detection": max(1, int(round(self.f.per_agent))),   # birds per detection (1 on a real camera)
            "birds": [[round(float(a), 2), round(float(b), 2)] for a, b in zip(x, y)],
            "sim_truth_n": truth,        # for tests and tuning only; a real camera has no such field
        }


def make_cameras(house, flock, cfg: dict) -> list[SimCamera]:
    """One camera per section from house.toml [camera], or none when it isn't enabled."""
    c = {**DEFAULTS, **(cfg.get("camera") or {})}
    if not c.get("enabled"):
        return []
    return [SimCamera(house, flock, s, c) for s in range(house.ns)]


# -- a picture of a frame (for people checking the simulation; the camera never sends one) -----
def render_png(frame: dict) -> bytes:
    """The frame as a top-view PNG: litter, feeder/drinker lines, the stove, one dot per detected bird.
    North (y up) is at the top of the picture, the house's west end on the left."""
    W, H = frame["camera"]["px"]
    v = frame["view"]
    sx, sy = W / (v["x1"] - v["x0"]), H / (v["y1"] - v["y0"])
    img = np.empty((H, W, 3), np.uint8)
    img[:] = (196, 170, 128)                                      # wood-shavings litter
    noise = np.random.default_rng(1).integers(-10, 10, (H, W, 1))
    img[:] = np.clip(img.astype(int) + noise, 0, 255).astype(np.uint8)

    def py(y):  # floor y → picture row (north at the top)
        return int(round(H - (y - v["y0"]) * sy))

    for y in frame["scene"]["feed_y"]:
        r = py(y)
        img[max(0, r - 6):min(H, r + 6)] = (150, 150, 150)
    for y in frame["scene"]["water_y"]:
        r = py(y)
        img[max(0, r - 2):min(H, r + 2)] = (90, 120, 200)
    yy, xx = np.mgrid[0:H, 0:W]
    if frame["scene"]["stove"]:
        cx = (frame["scene"]["stove"][0] - v["x0"]) * sx
        cy = py(frame["scene"]["stove"][1])
        img[(xx - cx) ** 2 + (yy - cy) ** 2 < (0.35 * sx) ** 2] = (60, 60, 60)
    rad = 0.06 * sx                                                # a 12 cm chick
    for bx, by in frame["birds"]:
        cx, cy = (bx - v["x0"]) * sx, py(by)
        a, b = max(0, int(cx - rad - 1)), min(W, int(cx + rad + 2))
        c0, c1 = max(0, int(cy - rad - 1)), min(H, int(cy + rad + 2))
        sub = (xx[c0:c1, a:b] - cx) ** 2 + (yy[c0:c1, a:b] - cy) ** 2 < rad * rad
        img[c0:c1, a:b][sub] = (245, 215, 80)
    raw = b"".join(b"\x00" + img[r].tobytes() for r in range(H))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
