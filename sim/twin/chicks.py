"""Chick behaviour: how each simulated chick moves, and how the flock's layout is read.

Part 1, movement (agent-based). Every step each chick moves by the sum of:
  warmth     toward its comfortable "felt" temperature for its age, where felt
             temperature = air temperature - wind chill × air speed
  heater     cold chicks head for the nearest heater that is on, in any sector
  draft      away from moving air (open windows) when cold
  ammonia    away from cells above ~15 ppm
  wet litter away from wet, cold litter (a leaking drinker)
  spacing    keep a preferred distance from neighbours: small when cold (huddling),
             large when hot (spreading)
  feeding    a slow pull toward an assigned feeder or drinker line, weaker when uncomfortable
  wander     a little randomness, less when cold or hot (lower activity)
The sectors are virtual (four ESP32 nodes on one open floor), so a chick goes wherever it likes;
it counts toward the sector it stands in. Each simulated chick stands for --birds-per-agent birds,
and the flock can grow or shrink while the house runs (set_birds).

Part 2, reading the layout (the same rules will later run on camera detections).
Per sector: share of chicks within 2 m of the heater, mean distance to the nearest
chick, lean toward the north or south wall, activity. Rules turn them into
probabilities for: cold (huddled), normal, hot (spread), draft. Thresholds are
assumptions for a vet to set.
"""
from __future__ import annotations

import math

import numpy as np

from physics import target_temp

FEED_LINES = (1.5, 4.5, 9.0)  # y of the 3 feeder lines (Blender build_house.py FEED_Y + 6)
WATER_LINES = (3.0, 7.5, 10.5) # y of the 3 drinker lines (WATER_Y + 6)


def sigmoid(z):
    return 1 / (1 + math.exp(-z))


class Flock:
    def __init__(self, house, cfg: dict, seed: int = 3):
        self.h = house
        self.cfg = cfg
        c = cfg["chicks"]
        self.rng = np.random.default_rng(seed)
        self.per_agent = float(c.get("birds_per_agent", 4.0))
        self.max_agents = int(c.get("max_agents", 1500))
        self.x = np.zeros(0)
        self.y = np.zeros(0)
        self.lines = np.zeros(0)
        self.vx = np.zeros(0)
        self.vy = np.zeros(0)
        self.felt = np.zeros(0)
        self.down = np.zeros(0, bool)            # a bird that's down (sick, hurt or dead): it doesn't move
        self.comfort = target_temp(cfg["flock"]["age_days"])
        self._acc = 0.0
        self.herd_left = 0.0                     # seconds left of a worker's walk (spread)
        self.herd_x = np.zeros(0)
        self.herd_y = np.zeros(0)
        self.birds = 0
        self.set_birds(int(cfg["flock"]["birds"]))

    @property
    def n(self) -> int:
        return len(self.x)

    def _born(self, k: int):
        """k new chicks, spread around the heaters (as when chicks are placed in the house)."""
        h = self.h
        s = self.rng.integers(0, h.ns, k)
        hx = np.array([h.heater_xy(i)[0] for i in range(h.ns)])[s]
        hy = np.array([h.heater_xy(i)[1] for i in range(h.ns)])[s]
        a = self.rng.uniform(0, 2 * np.pi, k)
        d = np.abs(self.rng.normal(3.0, 1.6, k)) + 0.5
        x = np.clip(hx + np.cos(a) * d * 1.3, 0.3, h.nx * h.dx - 0.3)
        y = np.clip(hy + np.sin(a) * d, 0.3, h.ny * h.dx - 0.3)
        return x, y

    def set_birds(self, birds: int) -> int:
        """Grow or shrink the flock to about `birds` birds; returns the number actually set."""
        k = int(np.clip(round(birds / self.per_agent), 0, self.max_agents))
        if k > self.n:
            x, y = self._born(k - self.n)
            self.x, self.y = np.concatenate([self.x, x]), np.concatenate([self.y, y])
            self.lines = np.concatenate([self.lines, self.rng.choice(FEED_LINES + WATER_LINES, len(x))])
            z = np.zeros(len(x))
            self.vx, self.vy, self.felt = np.concatenate([self.vx, z]), np.concatenate([self.vy, z]),                 np.concatenate([self.felt, z + self.comfort])
            self.down = np.concatenate([self.down, np.zeros(len(x), bool)])
        elif k < self.n:
            keep = np.sort(self.rng.choice(self.n, k, replace=False))
            for a in ("x", "y", "lines", "vx", "vy", "felt", "down"):
                setattr(self, a, getattr(self, a)[keep])
        self.speed = np.hypot(self.vx, self.vy)
        self.birds = int(round(k * self.per_agent))
        self.share_birds()
        return self.birds

    def spread(self, seconds: float = 300.0) -> int:
        """The worker walks through the house and the chicks move ahead of him: each goes to one of
        the stoves that are on, the same share at every stove (chicks to the west go to the west
        stoves), and settles 1-3 m from it. With every stove off they spread over the whole floor.
        Real chicks crowd at the first stove lit and stay there when the others come on; a worker
        walking past them spreads them (15 Dec). Returns how many simulated chicks were moved."""
        h = self.h
        if self.n == 0:
            return 0
        on = [s for s in range(h.ns) if h.act[s].actual["heater"] > 0.05 or h.act[s].target["heater"] > 0]
        spots = on or list(range(h.ns))
        order = np.argsort(self.x)
        groups = np.array_split(order, len(spots))
        tx, ty = np.zeros(self.n), np.zeros(self.n)
        for s, idx in zip(spots, groups):
            cx, cy = h.heater_xy(s) if on else ((s + 0.5) * h.sec_len, h.ny * h.dx / 2)
            a = self.rng.uniform(0, 2 * np.pi, len(idx))
            d = self.rng.uniform(1.0, 3.0, len(idx)) if on else self.rng.uniform(0, 4.0, len(idx))
            tx[idx] = np.clip(cx + np.cos(a) * d * 1.3, 0.3, h.nx * h.dx - 0.3)
            ty[idx] = np.clip(cy + np.sin(a) * d, 0.3, h.ny * h.dx - 0.3)
        self.herd_x, self.herd_y, self.herd_left = tx, ty, float(seconds)
        return self.n

    @property
    def sector(self) -> np.ndarray:
        """0-based sector each chick stands in now."""
        return np.minimum(self.h.ns - 1, (self.x // self.h.sec_len).astype(int))

    def share_birds(self):
        """Tell the house where the birds are, for their heat, moisture and CO2."""
        h = self.h
        grid = np.zeros((h.ny, h.nx))
        if self.n:
            i = np.clip((self.x / h.dx).astype(int), 0, h.nx - 1)
            j = np.clip((self.y / h.dx).astype(int), 0, h.ny - 1)
            np.add.at(grid, (j, i), self.per_agent)
            # each bird warms the air around it, not one cell: spread over its 3 x 3 neighbourhood
            p = np.pad(grid, 1, mode="edge")
            grid = sum(p[a:a + h.ny, b:b + h.nx] for a in range(3) for b in range(3)) / 9
            grid *= self.birds / max(grid.sum(), 1e-9)
        h.bird_grid = grid

    # -- movement -------------------------------------------------------------------
    def step(self, seconds: float):
        self._acc += seconds
        dt = self.cfg["chicks"]["step_s"]
        if self._acc < dt:
            return
        n_steps = int(self._acc // dt)
        self._acc -= n_steps * dt
        n_steps = min(n_steps, 30)           # after a long jump, catch up only part of the way
        felt_field, grad_felt, grad_air, grad_nh3 = self._fields()
        ly, lx = np.gradient(self.h.litter, self.h.dx)
        self._grad_wet = (lx, ly)
        if self.n == 0:
            return
        dn = self.down if len(self.down) == self.n else np.zeros(self.n, bool)
        hold_x, hold_y = self.x[dn].copy(), self.y[dn].copy()
        for _ in range(n_steps):
            self._move(dt, felt_field, grad_felt, grad_air, grad_nh3)
            if dn.any():                         # a bird that's down stays where it fell
                self.x[dn], self.y[dn] = hold_x, hold_y
                self.vx[dn] = self.vy[dn] = 0.0
        self.share_birds()

    def put_down(self, box=None, section: int | None = None) -> int | None:
        """One bird goes down (stops moving): inside box (x0, y0, x1, y1) if given, else in the section.
        Returns its index, or None when no bird stands there."""
        if len(self.down) != self.n:
            self.down = np.zeros(self.n, bool)
        m = ~self.down
        if box is not None:
            x0, y0, x1, y1 = box
            m &= (self.x > x0 + 0.3) & (self.x < x1 - 0.3) & (self.y > y0 + 0.3) & (self.y < y1 - 0.3)
        elif section is not None:
            m &= self.sector == section
        idx = np.flatnonzero(m)
        if not len(idx) and box is not None:
            # nobody under the camera: the nearest bird walks into view and goes down there
            x0, y0, x1, y1 = box
            free = np.flatnonzero(~self.down)
            if not len(free):
                return None
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            k = int(free[np.argmin(np.hypot(self.x[free] - cx, self.y[free] - cy))])
            self.x[k] = self.rng.uniform(x0 + 0.5, x1 - 0.5)
            self.y[k] = self.rng.uniform(y0 + 0.5, y1 - 0.5)
            self.down[k] = True
            return k
        if not len(idx):
            return None
        k = int(self.rng.choice(idx))
        self.down[k] = True
        return k

    def _fields(self):
        h = self.h
        air = h.air_speed()
        felt = h.T - self.cfg["chicks"]["wind_chill_c_per_ms"] * air
        gy, gx = np.gradient(felt, h.dx)
        ay, ax = np.gradient(air, h.dx)
        ny_, nx_ = np.gradient(h.nh3, h.dx)
        return felt, (gx, gy), (ax, ay), (nx_, ny_)

    def _sample(self, field):
        h = self.h
        i = np.clip((self.x / h.dx).astype(int), 0, h.nx - 1)
        j = np.clip((self.y / h.dx).astype(int), 0, h.ny - 1)
        return field[j, i]

    def _move(self, dt, felt_field, grad_felt, grad_air, grad_nh3):
        h, c = self.h, self.cfg["chicks"]
        felt = self._sample(felt_field)
        self.felt = felt
        d = felt - self.comfort                       # <0 cold, >0 hot
        cold = np.clip(-d / 4, 0, 1)
        hot = np.clip(d / 4, 0, 1)
        fx = np.zeros(self.n)
        fy = np.zeros(self.n)
        # warmth: up the felt-temperature gradient when cold, down when hot
        gx, gy = self._sample(grad_felt[0]), self._sample(grad_felt[1])
        k = np.clip(-d, -4, 4) * 0.25                 # >0 cold: climb the gradient; <0 hot: go down it
        fx += k * gx * 2.0
        fy += k * gy * 2.0
        # heater: cold chicks go to the nearest heater that is on, in any sector (one open floor)
        hx = np.array([h.heater_xy(s)[0] for s in range(h.ns)])
        hy = np.array([h.heater_xy(s)[1] for s in range(h.ns)])
        on = np.array([h.act[s].actual["heater"] for s in range(h.ns)])
        dist = np.hypot(hx[None, :] - self.x[:, None], hy[None, :] - self.y[:, None]) + 1e-6
        k_near = np.argmin(dist / np.maximum(on, 0.05)[None, :], axis=1)
        dxh = hx[k_near] - self.x
        dyh = hy[k_near] - self.y
        dd = np.hypot(dxh, dyh) + 1e-6
        pull = cold * on[k_near] * np.clip((dd - 0.7) / 2.0, 0, 1)
        push = hot * on[k_near] * np.clip((3.5 - dd) / 3.5, 0, 1)
        fx += (pull - push) * dxh / dd
        fy += (pull - push) * dyh / dd
        # draft: away from moving air when cold
        ax, ay = self._sample(grad_air[0]), self._sample(grad_air[1])
        fx += -(0.3 + cold) * ax * 3.0
        fy += -(0.3 + cold) * ay * 3.0
        # ammonia: away from high concentrations
        nh3 = self._sample(h.nh3)
        nx_, ny_ = self._sample(grad_nh3[0]), self._sample(grad_nh3[1])
        wn = np.clip((nh3 - 12) / 10, 0, 1)
        fx += -wn * nx_ * 0.4
        fy += -wn * ny_ * 0.4
        # wet litter: away from it, and out of it if standing in it
        wet = self._sample(h.litter)
        lx, ly = self._sample(self._grad_wet[0]), self._sample(self._grad_wet[1])
        fx += -lx * 1.2 * (0.3 + wet)
        fy += -ly * 1.2 * (0.3 + wet)
        # spacing between chicks
        r0 = np.clip(0.45 - 0.25 * cold + 0.6 * hot, 0.15, 1.1)
        ddx = self.x[:, None] - self.x[None, :]
        ddy = self.y[:, None] - self.y[None, :]
        dist2 = np.hypot(ddx, ddy) + np.eye(self.n) * 1e3
        close = dist2 < r0[:, None]
        rep = np.where(close, (r0[:, None] - dist2) / np.maximum(dist2, 0.05), 0.0)
        fx += (rep * ddx).sum(axis=1) * 3.0
        fy += (rep * ddy).sum(axis=1) * 3.0
        # huddle: cold chicks are drawn to close neighbours too
        near = (dist2 < 1.2) & (dist2 > r0[:, None])
        cnt = near.sum(axis=1) + 1e-6
        fx += cold * (np.where(near, -ddx, 0).sum(axis=1) / cnt) * 0.4
        fy += cold * (np.where(near, -ddy, 0).sum(axis=1) / cnt) * 0.4
        # feeding and drinking: a slow pull toward an assigned line, when comfortable
        comfy = 1 - np.maximum(cold, hot)
        fy += comfy * np.clip(self.lines - self.y, -1, 1) * 0.25
        if self.rng.random() < 0.02:
            m = self.rng.random(self.n) < 0.1
            self.lines[m] = self.rng.choice(FEED_LINES + WATER_LINES, int(m.sum()))
        # the worker walking through: each chick heads for its spot until it is there or he is done
        if self.herd_left > 0 and len(self.herd_x) == self.n:
            self.herd_left -= dt
            ex, ey = self.herd_x - self.x, self.herd_y - self.y
            ed = np.hypot(ex, ey) + 1e-6
            w = 4.0 * np.clip(ed - 0.3, 0, 1)
            fx += w * ex / ed
            fy += w * ey / ed
        # wander
        act = np.clip(1 - 0.7 * np.maximum(cold, hot), 0.2, 1)
        fx += self.rng.normal(0, 0.35, self.n) * act
        fy += self.rng.normal(0, 0.35, self.n) * act
        # integrate with inertia and a speed limit
        vmax = c["max_speed_ms"]
        self.vx = 0.6 * self.vx + 0.4 * fx * vmax
        self.vy = 0.6 * self.vy + 0.4 * fy * vmax
        sp = np.hypot(self.vx, self.vy)
        lim = np.where(sp > vmax, vmax / np.maximum(sp, 1e-9), 1.0)
        self.vx *= lim
        self.vy *= lim
        self.x = np.clip(self.x + self.vx * dt, 0.25, h.nx * h.dx - 0.25)   # sectors are virtual
        self.y = np.clip(self.y + self.vy * dt, 0.25, h.ny * h.dx - 0.25)
        # keep clear of the heater body itself
        dx0 = self.x - hx[k_near]
        dy0 = self.y - hy[k_near]
        d0 = np.hypot(dx0, dy0) + 1e-9
        inside = d0 < 0.5
        self.x[inside] = hx[k_near][inside] + dx0[inside] / d0[inside] * 0.5
        self.y[inside] = hy[k_near][inside] + dy0[inside] / d0[inside] * 0.5
        self.speed = np.hypot(self.vx, self.vy)

    # -- reading the layout --------------------------------------------------------
    def behaviour(self) -> list[dict]:
        h = self.h
        out = []
        sec = self.sector
        speed = getattr(self, "speed", np.zeros(self.n))
        mid = h.ny * h.dx / 2
        for s in range(h.ns):
            m = sec == s
            n = int(m.sum())
            if n < 5:
                out.append({"n": n, "state": "unknown", "probs": {}, "near_heater": None})
                continue
            x, y = self.x[m], self.y[m]
            hx, hy = h.heater_xy(s)
            near = float((np.hypot(x - hx, y - hy) < 2.0).mean())
            d = np.hypot(x[:, None] - x[None, :], y[:, None] - y[None, :]) + np.eye(n) * 1e3
            nn = float(d.min(axis=1).mean())
            lean = float((y.mean() - mid) / mid)               # + north, - south
            walls = float(((y < 1.5) | (y > h.ny * h.dx - 1.5)).mean())
            activity = float((speed[m] > 0.03).mean())
            felt = float(self.felt[m].mean()) if hasattr(self, "felt") and len(self.felt) else 0.0
            # huddled (gaps under 16 cm, the gateway's vision.HUDDLE_NN_M: comfortable chicks keep
            # 19-32 cm here, cold ones 11-13 cm), more so around a heater
            cold = sigmoid((0.16 - nn) / 0.012) * (0.45 + 0.55 * sigmoid((near - 0.45) / 0.07))
            hot = sigmoid((0.15 - near) / 0.05) * sigmoid((walls - 0.25) / 0.07)
            draft = sigmoid((abs(lean) - 0.35) / 0.06)
            normal = (1 - cold) * (1 - hot) * (1 - draft)
            tot = cold + hot + draft + normal
            probs = {"cold": cold / tot, "normal": normal / tot, "hot": hot / tot, "draft": draft / tot}
            state = max(probs, key=probs.get)
            out.append({"n": n, "state": state, "probs": {k: round(v, 3) for k, v in probs.items()},
                        "near_heater": round(near, 3), "nn_m": round(nn, 3), "lean": round(lean, 3),
                        "walls": round(walls, 3), "activity": round(activity, 3),
                        "felt_c": round(felt, 1)})
        return out
