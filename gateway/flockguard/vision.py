"""What the top-view camera says about the chicks (camera step 2, branch camera/sim-view).

Each section's camera (an OAK-D Lite, or sim/twin/camera.py) sends a frame on
flockguard/<section>/camera: the floor patch it sees and the position of every bird it detected,
never an image. This module keeps the last frames per section and reads them like a farmer
looking through the camera:

  layout   how close the birds under the camera stand to each other (`nn_m`, the mean distance to
           the nearest neighbour), measured on 4 simulated houses on 22 Dec (sim/twin/test_camera_truth.py):
           cold chicks huddle 11-12 cm apart (the camera merges closer birds), comfortable ones stand
           22-46 cm apart, hot ones 54 cm. So:
             huddled   at least 10 birds seen and nn <= 16 cm: a sign of cold (Handbook p. 33 Figure 2.10,
                       p. 79, p. 82; see below), wherever it happens
             even      at least 10 birds seen, farther apart
             few       fewer than 10 birds under the camera: they are elsewhere; no sign
             unknown   fewer than 5 birds would be in view even when spread (can't tell)
           How many birds are in view against an even spread (`ratio`) is only a description: in the
           simulation comfortable chicks gather (0.3-2.7x) and cold ones huddle out of view, so a count is
           no sign of anything. There is no "hot" sign: hot chicks (54 cm) look like calm ones in a quiet
           corner (45 cm), and heat shows at the walls and windows, outside a camera over the stove; the
           sensors cover heat. The median of the last 5 frames is used, and a layout counts as confirmed
           once the last 3 frames agree.
  still    a spot where the nearest detection stayed within 10 cm of its average position for at
           least `still_min` minutes (missing from at most 2 frames in a row, seen in 80 % of them:
           the camera's noise and misses); one flag per spot: a bird
           that hasn't moved and needs a look (it may be sick, hurt or dead). Never a diagnosis.

  sensor doubt (section comparison, `sensor_doubt`): the chicks left a section for its neighbours for 20
           house minutes while its thermometer reads >= 2 °C warmer than every neighbour although a neighbour's
           stove is higher. Less heat can't make it warmer, and the birds voted with their feet: the gateway asks
           the worker to check that thermometer by hand. Found on 22 Dec with the real agent: a drifting
           thermometer made the gateway turn the stove off; the air fell to 14 °C, the chicks walked out of view
           and the per-section reading saw nothing wrong.

Handbook basis (Indian River Broiler Management Handbook 2025, Aviagen-IR-Broiler-Handbook-EN.pdf; checked
against the PDF on 23 Dec, printed page = PDF page):
  p. 33 "by far, the best indicator of correct brooding temperatures is frequent and careful observation of
        chick behavior"; Figure 2.10: temperature too low "Chicks crowd to brooder", draft "Chicks huddle in one
        area of the surround", correct "Chicks are evenly spread", too high "Chicks move away from brooder"
        (and pant: a top-view camera can't see panting, so we give no hot sign); "Uneven chick distribution is a
        sign of incorrect temperature, drafts, or air quality issues."
  p. 33 whole-house brooding: "birds will congregate in areas with the temperature closest to their
        requirements" and, when conditions are correct, "form social groups of 20-30" (so a count under one
        camera is no sign); key point: "check automatic equipment with manual measurements at chick level"
        (the sensor-doubt task).
  p. 13 "Are specific areas of the house being avoided, suggesting an environmental issue (drafty, cold, hot,
        or unevenly lit)?" (the section comparison).
  p. 79 and p. 82 "If birds sit down and huddle, they may feel cold."
  p. 14 "pick up any birds that do not move away. Are they sick or injured?" (still birds: a worker looks;
        we never diagnose).
The numbers (16 cm, 10 birds, 0.25 / 0.8 of the even count, 2 °C, 1 °C above target, 30 minutes) are NOT from
the handbook: they are our assumptions, measured on the simulation, to be set with a vet and checked on the real
camera. A reading
is only a sign for the agent and the owner: the camera never moves equipment by itself.
"""
from __future__ import annotations

import math
import statistics
import threading
import time
from collections import deque

HUDDLE_NN_M = 0.16      # halfway between huddled (11-12 cm) and comfortable (22 cm and more) in the simulation
MIN_SEEN = 10           # birds needed under the camera to judge their spacing
AT_STOVE_RATIO = 1.5    # only for the wording «عند الدفاية»
MIN_EXPECTED = 5.0
DOUBT_LEFT = 0.25       # section comparison: the chicks have left a section (share of the even count) ...
DOUBT_THERE = 0.8       # ... and a neighbour holds at least this share
DOUBT_WARMER_C = 2.0    # its thermometer reads this much warmer than every neighbour, with less heat
DOUBT_MIN_FRAMES = 10   # frames needed in the window
DOUBT_ABOVE_TARGET_C = 1.0  # only a reading this far above the target (one that makes the gateway cut the heat)
MEDIAN_OF = 5
CONFIRM_OF = 3
STILL_R_M = 0.10        # around the average of its earlier positions (that average cancels the ~3 cm noise)
STILL_MAX_GAP = 2       # frames in a row without that bird (missed, hidden) before we call it gone
STILL_MIN_HITS = 0.8    # share of the frames in which it was seen
STILL_CROWD = 1.5       # average neighbours 12-30 cm away: more = in a crowd, where other birds take turns on
                        # the same spot (a line against a wall or a draft); positions alone can't tell, so it is
                        # counted in still_unsure, not flagged (the OAK-D's depth may tell it later); so is a
                        # spot within 30 cm of the picture's edge, whose neighbours are partly out of view

LAYOUT_AR = {
    "huddled": "متلاصقة",
    "even": "منتشرة بشكل طبيعي",
    "few": "قليلة تحت الكاميرا",
    "unknown": "لا يمكن الحكم",
}


def layout_of(n: float, expected: float, nn: float | None) -> str:
    if expected < MIN_EXPECTED:
        return "unknown"
    if n < MIN_SEEN or nn is None:
        return "few"
    return "huddled" if nn <= HUDDLE_NN_M else "even"


class FlockView:
    def __init__(self, birds_per_section, still_min: float = 30.0, keep: int = 120):
        """birds_per_section: a function returning the current birds in one section (the house profile)."""
        self.birds = birds_per_section
        self.still_s = still_min * 60.0
        self.keep = keep
        self.frames: dict[str, deque] = {}
        self.lock = threading.Lock()

    # -- input -----------------------------------------------------------------------------
    def add(self, section: str, frame: dict, now: float | None = None) -> bool:
        """Store one frame; returns False (and ignores it) when it isn't a valid frame."""
        try:
            v = frame["view"]
            box = (float(v["x0"]), float(v["y0"]), float(v["x1"]), float(v["y1"]))
            birds = [(float(b[0]), float(b[1])) for b in frame.get("birds") or []]
            share = float(v.get("share") or 0)
        except (KeyError, TypeError, ValueError, IndexError):
            return False
        if box[2] <= box[0] or box[3] <= box[1] or not 0 < share <= 1:
            return False
        scene = frame.get("scene") or {}
        stove = scene.get("stove")
        try:
            per = max(1, int(frame.get("per_detection") or 1))
        except (TypeError, ValueError):
            per = 1
        rec = {"t": float(frame.get("t") or 0.0), "at": now if now is not None else time.time(), "per": per,
               "box": box, "share": share, "birds": birds,
               "stove": (float(stove[0]), float(stove[1])) if stove else None}
        with self.lock:
            q = self.frames.setdefault(str(section), deque(maxlen=self.keep))
            if q and rec["t"] < q[-1]["t"]:          # the camera restarted (or the house was reset)
                q.clear()
            q.append(rec)
        return True

    @property
    def enabled(self) -> bool:
        return bool(self.frames)

    def latest(self, section: str) -> dict | None:
        with self.lock:
            q = self.frames.get(str(section))
            return dict(q[-1]) if q else None

    def occupancy(self, section: str, now: float, window_s: float) -> float | None:
        """Median share of the even count seen in the last `window_s` (1 = as many birds as if the section's birds
        were spread evenly). None with fewer than DOUBT_MIN_FRAMES frames in that time or too few birds to judge."""
        with self.lock:
            q = [f for f in self.frames.get(str(section), ()) if now - f["at"] <= window_s]
        if len(q) < DOUBT_MIN_FRAMES:
            return None
        rs = [r["n"] / r["expected"] for r in (self._one(f) for f in q) if r["expected"] >= MIN_EXPECTED]
        return statistics.median(rs) if len(rs) >= DOUBT_MIN_FRAMES else None

    def sensor_doubt(self, section: str, now: float, window_s: float, temps: dict, heaters: dict,
                     target: float | None = None) -> dict | None:
        """Section comparison (sections in a row, neighbours s-1 and s+1): the chicks have left this section for
        its neighbours (occupancy <= DOUBT_LEFT for the whole window while the neighbours have >= DOUBT_THERE),
        yet its thermometer reads at least DOUBT_WARMER_C warmer than every neighbour although its stove is lower
        than a neighbour's. Less heat can't make it warmer: the thermometer may be wrong (drifting, in the sun,
        next to the stove). Returns the facts for a worker task (check with a hand thermometer), or None.
        A real hot spot (its stove higher, or no neighbour with more heat) is never doubted, and neither is a
        reading below target + DOUBT_ABOVE_TARGET_C: only a warm reading makes the gateway cut the heat (on 22 Dec
        a section that was warm for a moment while its neighbour warmed back up was doubted without it)."""
        s = str(section)
        try:
            k = int(s)
        except ValueError:
            return None
        nbrs = [str(k - 1), str(k + 1)]
        nbrs = [n for n in nbrs if n in temps and temps.get(n) is not None]
        t, h = temps.get(s), heaters.get(s)
        if not nbrs or t is None or h is None:
            return None
        here = self.occupancy(s, now, window_s)
        there = [o for o in (self.occupancy(n, now, window_s) for n in nbrs) if o is not None]
        if here is None or not there or here > DOUBT_LEFT or max(there) < DOUBT_THERE:
            return None
        warmest = max(float(temps[n]) for n in nbrs)
        more_heat = [n for n in nbrs if heaters.get(n) is not None and float(heaters[n]) > float(h)]
        if float(t) < warmest + DOUBT_WARMER_C or not more_heat:
            return None
        if target is not None and float(t) < float(target) + DOUBT_ABOVE_TARGET_C:
            return None
        return {"section": s, "temp": float(t), "neighbours": {n: float(temps[n]) for n in nbrs},
                "heater": h, "neighbour_heaters": {n: heaters.get(n) for n in nbrs},
                "occupancy": round(here, 2), "neighbour_occupancy": round(max(there), 2)}

    # -- reading ------------------------------------------------------------------------------
    @staticmethod
    def _nn(birds) -> float | None:
        if len(birds) < 2:
            return None
        best = []
        for i, (x, y) in enumerate(birds):
            d = min(math.hypot(x - a, y - b) for j, (a, b) in enumerate(birds) if j != i)
            best.append(d)
        return statistics.mean(best)

    def _one(self, f: dict) -> dict:
        x0, y0, x1, y1 = f["box"]
        area = (x1 - x0) * (y1 - y0)
        expected = max(0.0, float(self.birds())) * f["share"] / f.get("per", 1)   # in detections
        nn = self._nn(f["birds"])
        n = len(f["birds"])
        return {"n": n, "expected": expected, "nn": nn, "area": area, "layout": layout_of(n, expected, nn)}

    def _still(self, q: list[dict]) -> list[dict]:
        last = q[-1]
        found = []
        for (x, y) in last["birds"]:
            # follow this spot back in time: each frame's nearest detection must be within STILL_R_M of
            # the average of the positions matched so far (so a neighbour passing by doesn't count)
            sx, sy, m = x, y, 1
            since, hits, total, gap, seen_total = last["t"], 0, 0, 0, 0
            crowd = [sum(1 for a, b in last["birds"] if 0.12 < math.hypot(x - a, y - b) <= 0.3)]
            for f in reversed(q[:-1]):
                total += 1
                cx, cy = sx / m, sy / m
                best = min(((math.hypot(cx - a, cy - b), a, b) for a, b in f["birds"]), default=None)
                if best and best[0] <= STILL_R_M:
                    crowd.append(sum(1 for a, b in f["birds"] if 0.12 < math.hypot(best[1] - a, best[2] - b) <= 0.3))
                    sx, sy, m = sx + best[1], sy + best[2], m + 1
                    hits, gap, since, seen_total = hits + 1, 0, f["t"], total
                else:
                    gap += 1
                    if gap > STILL_MAX_GAP:
                        break
            if last["t"] - since >= self.still_s and seen_total and hits / seen_total >= STILL_MIN_HITS:
                found.append((hits, sx / m, sy / m, last["t"] - since, statistics.mean(crowd)))
        out = []
        for hits, x, y, span, near in sorted(found, reverse=True):   # one flag per spot
            if any(math.hypot(x - o["x"], y - o["y"]) < 2 * STILL_R_M for o in out):
                continue
            x0, y0, x1, y1 = last["box"]
            edge = min(x - x0, x1 - x, y - y0, y1 - y) < 0.3       # half its neighbours are out of the picture
            out.append({"x": round(x, 2), "y": round(y, 2), "still_min": round(span / 60),
                        "neighbours": round(near, 1), "unsure": near > STILL_CROWD or edge,
                        "why_unsure": "crowd" if near > STILL_CROWD else "edge" if edge else None})
        return out

    def reading(self, section: str, now: float | None = None) -> dict:
        now = now if now is not None else time.time()
        with self.lock:
            q = list(self.frames.get(str(section)) or [])
        if not q:
            return {"section": str(section), "frames": 0, "layout": "unknown",
                    "layout_ar": "لا توجد صور من الكاميرا", "sign": None, "sign_ar": None, "still": []}
        last = q[-1]
        recent = [self._one(f) for f in q[-MEDIAN_OF:]]
        n = statistics.median(r["n"] for r in recent)
        expected = statistics.median(r["expected"] for r in recent)
        nns = [r["nn"] for r in recent if r["nn"] is not None]
        nn = statistics.median(nns) if nns else None
        layout = layout_of(n, expected, nn)
        tail = [r["layout"] for r in recent[-CONFIRM_OF:]]
        confirmed = len(tail) == CONFIRM_OF and all(t == layout for t in tail)
        stove = last["stove"] is not None
        sign = sign_ar = None
        if layout == "huddled":
            at_stove = stove and expected and n / expected >= AT_STOVE_RATIO
            sign, sign_ar = "cold", ("متلاصقة عند الدفاية: علامة برد" if at_stove else "متلاصقة: علامة برد")
        spots = self._still(q)
        still = [x for x in spots if not x["unsure"]]
        gaps = [b["at"] - a["at"] for a, b in zip(q[-6:], q[-5:])]
        period = statistics.median(gaps) if gaps else 60.0
        return {
            "section": str(section),
            "frames": len(q),
            "age_s": round(now - last["at"], 1),
            "stale": now - last["at"] > max(180.0, 3 * period),
            "view": {"x0": last["box"][0], "y0": last["box"][1], "x1": last["box"][2], "y1": last["box"][3],
                     "area_m2": round((last["box"][2] - last["box"][0]) * (last["box"][3] - last["box"][1]), 1), "share": last["share"], "stove_in_view": stove},
            "seen": round(n * last.get("per", 1), 1),                 # birds (a sim detection may be several)
            "expected_if_even": round(expected * last.get("per", 1), 1),
            "ratio": round(n / expected, 2) if expected else None,
            "nn_m": round(nn, 3) if nn is not None else None,
            "layout": layout,
            "layout_ar": LAYOUT_AR[layout],
            "confirmed": confirmed,
            "sign": sign,
            "sign_ar": sign_ar,
            "still": still,
            "still_unsure": sum(1 for x in spots if x["unsure"]),
            "still_ar": [f"طير لم يتحرّك منذ {s['still_min']} دقيقة: يحتاج نظرة" for s in still],
        }

    def readings(self, sections, now: float | None = None) -> dict:
        return {s: self.reading(s, now) for s in sections}
