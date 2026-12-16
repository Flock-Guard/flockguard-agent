"""Whole-house physics (v2): the Blender house as a 2D grid seen from above.

Same method as physics.py (potential airflow, upwind transport, mixing, sources), but:
  * 60 x 12 m, 3 software sectors (house.toml) on one open floor (air moves freely between them);
  * ventilation is natural, through high hopper windows on both long walls: wind pushes
    air in on the windward wall and out on the leeward wall, plus a little stack effect;
    each sector opens its own windows (gateway device "curtain");
  * a coal heater with a flue in every sector (heat only, no CO2 into the house);
  * exhaust fans on the south wall of every sector ([fans], device "fan" 0..100 %): they pull
    air out there and in through that sector's open windows, and cool the chicks near them
    with moving air; and a misting line in every sector ([mist], device "mist" = cycle
    seconds): water evaporates, cooling the air and raising its humidity. The Blender model
    has neither; the 3D viewer draws them (an extra, so every device the agent can command
    exists here). Set [fans] count = 0 or [mist] water_gs = 0 to go back to a house without.
"""
from __future__ import annotations

import math

import numpy as np

from physics import LATENT, NH3_MG_PER_PPM, RHO_CP, rh_of, sat_vapour, target_temp

RH_HARD_MAX = 80.0
MIST_MAX_S = 300          # the ESP32 never runs a longer mist cycle (Issue #1 limits)


class SectorActuators:
    """Devices of one sector: windows (curtain %), heater, alarm, exhaust fans (%), mist (s)."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        st = cfg["start"]
        self.has_fans = int(cfg.get("fans", {}).get("count", 0)) > 0
        self.has_mist = float(cfg.get("mist", {}).get("water_gs", 0)) > 0
        self.heater_levels = max(1, int(cfg.get("heater", {}).get("levels", 1)))   # 1 = on/off
        self.target = {"curtain": float(st["curtain"]), "heater": float(st["heater"]), "alarm": 0.0,
                       "fan": float(st.get("fan", 0)), "mist": 0.0}
        self.actual = dict(self.target)
        self.mist_left_s = 0.0
        self.faults: dict[str, str] = {}
        self.season_off: dict[str, str] = {}     # device -> why it is out of use this season

    def set_season(self, off: dict[str, str]):
        """Take devices out of use for the season (summer: no stoves; winter: no misting): off now,
        and every command for them refused with the reason."""
        self.season_off = dict(off)
        for dev in off:
            if dev == "mist":
                self.mist_left_s = 0.0
            if dev in self.target:
                self.target[dev] = self.actual[dev] = 0.0

    def command(self, device: str, value, rh: float | None = None) -> dict | None:
        if self.faults.get(device) == "unresponsive":
            return None
        if (device == "fan" and not self.has_fans) or (device == "mist" and not self.has_mist):
            return {"status": "refused", "reason": f"this house has no {'fans' if device == 'fan' else 'misting system'}"}
        if device not in self.target:
            return {"status": "refused", "reason": f"unknown device '{device}'"}
        try:
            v = float(value)
        except (TypeError, ValueError):
            return {"status": "refused", "reason": f"bad value {value!r} for {device}"}
        lo, hi = {"curtain": (0, 100), "fan": (0, 100), "mist": (0, 600), "heater": (0, self.heater_levels)}.get(device, (0, 1))
        if not lo <= v <= hi:
            return {"status": "refused", "reason": f"{device} value {v:g} outside {lo}..{hi}"}
        if device == "mist" and v > MIST_MAX_S:
            return {"status": "refused", "reason": f"ESP32 safety layer: mist {v:g} s > {MIST_MAX_S} s"}
        if device == "mist" and v > 0 and rh is not None and rh >= RH_HARD_MAX:
            return {"status": "refused", "reason": f"ESP32 safety layer: RH {rh:.0f}% >= {RH_HARD_MAX:g}%"}
        if device in self.season_off and v > 0:   # after the ESP32 limits, like the real firmware
            return {"status": "refused", "reason": self.season_off[device]}
        if device == "heater":
            v = float(round(v))                       # a stove level: 0 off .. heater_levels full
        if device == "alarm":
            v = 1.0 if v >= 0.5 else 0.0
        if device == "mist":
            if self.faults.get("mist") != "stuck":
                self.mist_left_s = v
        else:
            self.target[device] = v
        return {"status": "done", "state": self.state()}

    def state(self) -> dict:
        return {"curtain": round(self.target["curtain"]), "heater": round(self.target["heater"]),
                "alarm": round(self.target["alarm"]), "fan": round(self.target["fan"]),
                "mist": round(self.mist_left_s)}

    def step(self, dt: float):
        c = self.cfg
        if self.has_fans and self.faults.get("fan") != "stuck":
            a = 1 - math.exp(-dt / c["fans"]["spin_tau_s"])
            self.actual["fan"] += (self.target["fan"] - self.actual["fan"]) * a
        self.actual["mist"] = 1.0 if self.mist_left_s > 0 else 0.0
        self.mist_left_s = max(0.0, self.mist_left_s - dt)
        if self.faults.get("curtain") != "stuck":
            gap = self.target["curtain"] - self.actual["curtain"]
            mv = c["windows"]["speed_pct_s"] * dt
            self.actual["curtain"] += max(-mv, min(mv, gap))
        if self.faults.get("heater") != "stuck":
            a = 1 - math.exp(-dt / c["heater"]["tau_s"])
            self.actual["heater"] += (self.target["heater"] - self.actual["heater"]) * a
        self.actual["alarm"] = self.target["alarm"]


class House:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        h = cfg["house"]
        self.dx = h["cell_m"]
        self.H = h["height_m"]
        self.nx = round(h["length_m"] / self.dx)
        self.ny = round(h["width_m"] / self.dx)
        self.ns = h["sectors"]
        self.sec_len = h["length_m"] / self.ns
        self.V = self.dx * self.dx * self.H
        self.time_s = 0.0
        self.outside = dict(cfg["outside"])
        self.wet_spot = bool(cfg["litter"]["wet_spot"])
        self.wet_xy = list(cfg["litter"]["wet_spot_xy"])
        self.act = [SectorActuators(cfg) for _ in range(self.ns)]
        self.set_season(str(cfg.get("season", {}).get("name", "winter")))
        st = cfg["start"]
        t0 = target_temp(cfg["flock"]["age_days"])
        shape = (self.ny, self.nx)
        self.T = np.full(shape, t0)
        self.vap = np.full(shape, st["rh"] / 100 * float(sat_vapour(t0)))
        self.co2 = np.full(shape, float(st["co2_ppm"]))
        self.nh3 = np.full(shape, float(st["nh3_ppm"]))
        self.bird_grid = None     # birds per cell, from chicks.py; None = spread evenly
        self.litter = np.zeros(shape)      # litter wetness 0 (dry) .. 1 (soaked)
        self._geometry()
        self._laplacian()
        self._flow_key = None

    # -- geometry ---------------------------------------------------------------

    # In summer the coal stoves are taken out and in winter the misting line is drained, as on a
    # real farm: a heat wave never runs with a stove lit, a cold night never with cooling (15 Dec).
    SEASON_OFF = {
        "summer": {"heater": "summer: the coal stoves are out of the house in summer (no heating)"},
        "winter": {"mist": "winter: the misting line is drained in winter (no cooling)"},
    }

    def set_season(self, name: str) -> str:
        name = name if name in self.SEASON_OFF else "winter"
        self.season = name
        for a in self.act:
            a.set_season(self.SEASON_OFF[name])
        return name
    def sector_of(self, x: float) -> int:
        return min(self.ns - 1, max(0, int(x // self.sec_len)))

    def heater_xy(self, s: int) -> tuple[float, float]:
        hk = self.cfg["heater"]
        return s * self.sec_len + hk["x_in_sector_m"], hk["y_m"]

    def cell(self, x, y):
        return min(self.ny - 1, max(0, int(y / self.dx))), min(self.nx - 1, max(0, int(x / self.dx)))

    def _geometry(self):
        c, dx = self.cfg, self.dx
        xs = (np.arange(self.nx) + 0.5) * dx
        ys = (np.arange(self.ny) + 0.5) * dx
        self.X, self.Y = np.meshgrid(xs, ys)
        self.sector_map = np.minimum(self.ns - 1, (self.X // self.sec_len).astype(int))
        # windows: list of (sector, columns) on each long wall
        w = c["windows"]
        L = c["house"]["length_m"]
        spacing = L / w["per_wall"]
        self.windows = []
        for i in range(w["per_wall"]):
            xc = spacing * (i + 0.5)
            cols = [k for k in range(self.nx) if abs(xs[k] - xc) < w["width_m"] / 2 + 1e-9] or [int(xc / dx)]
            self.windows.append({"x": xc, "sector": self.sector_of(xc), "cols": cols})
        self.heater_masks = []
        for s in range(self.ns):
            hx, hy = self.heater_xy(s)
            self.heater_masks.append((self.X - hx) ** 2 + (self.Y - hy) ** 2 <= c["heater"]["radius_m"] ** 2)
        # exhaust fans: on the south wall (row 0), spread along each sector
        fk = c.get("fans", {})
        self.fans = []
        for s in range(self.ns):
            n = int(fk.get("count", 0))
            for i in range(n):
                x = s * self.sec_len + self.sec_len * (i + 0.5) / n
                self.fans.append({"sector": s, "x": x, "y": 0.0, "col": min(self.nx - 1, int(x / dx))})
        # misting line along each sector at y_m
        mk = c.get("mist", {})
        self.mist_masks = []
        for s in range(self.ns):
            m = (np.abs(self.Y - mk.get("y_m", 6.0)) <= dx / 2 + 1e-9) & (self.X >= s * self.sec_len + mk.get("margin_m", 1.0)) \
                & (self.X <= (s + 1) * self.sec_len - mk.get("margin_m", 1.0))
            self.mist_masks.append(m)
        h = c["house"]
        ua = np.full((self.ny, self.nx), h["u_roof"] * dx * dx)
        side = dx * self.H
        ua[0, :] += h["u_wall"] * side
        ua[-1, :] += h["u_wall"] * side
        ua[:, 0] += h["u_wall"] * side
        ua[:, -1] += h["u_wall"] * side
        self.ua = ua

    def _wet_mask(self):
        lt = self.cfg["litter"]
        half = lt["wet_spot_size_m"] / 2
        return (np.abs(self.X - self.wet_xy[0]) <= half) & (np.abs(self.Y - self.wet_xy[1]) <= half)

    def _laplacian(self):
        ny, nx = self.ny, self.nx
        n = ny * nx
        M = np.zeros((n, n))
        for j in range(ny):
            for i in range(nx):
                k = j * nx + i
                for dj, di in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                    jj, ii = j + dj, i + di
                    if 0 <= jj < ny and 0 <= ii < nx:
                        M[k, k] += 1
                        M[k, jj * nx + ii] -= 1
        M[0, :] = 0
        M[0, 0] = 1
        self._Minv = np.linalg.inv(M)

    # -- airflow ----------------------------------------------------------------
    def window_open(self, s: int) -> float:
        """Effective opening (0..1) for the airflow. A hopper window opened only a little passes much
        less air than its share of the area: the narrow side gaps throttle it. Below knee_open the
        flow falls with the square of the opening (5 % open passes what 1 % did before); above it
        the flow follows the opening as before, so the heat-wave calibration (wide windows) stays.
        With 5 % (the ESP32 minimum) a closed winter house now keeps its moisture and runs at
        70-85 % RH, as real winter houses do, not 50 % (16 Dec: the old leak dried the house)."""
        w = self.cfg["windows"]
        op = max(w["leak_open"], self.act[s].actual["curtain"] / 100)
        knee = float(w.get("knee_open", 0.0))
        return op * min(1.0, op / knee) if knee > 0 else op

    def _solve_flow(self):
        c, out = self.cfg, self.outside
        opens = [round(self.window_open(s), 3) for s in range(self.ns)]
        fans = [round(self.act[s].actual["fan"]) for s in range(self.ns)]
        dT = float(np.mean(self.T)) - out["temp_c"]
        key = (tuple(opens), tuple(fans), out["wind_ms"], out.get("wind_from", "north"), round(dT))
        if key == self._flow_key:
            return
        self._flow_key = key
        ny, nx = self.ny, self.nx
        s = np.zeros((ny, nx))
        q = c["house"]["leak_m3s"]
        s[:, 0] += q / ny
        s[:, -1] -= q / ny
        north_in = out.get("wind_from", "north") == "north"
        win_row, lee_row = (ny - 1, 0) if north_in else (0, ny - 1)
        wind = min(1.5, out["wind_ms"] / 5.0)
        w = c["windows"]
        for win in self.windows:
            op = opens[win["sector"]]
            # cross flow through the pair of windows at this position (both walls open alike)
            q_cross = w["q_m3s_at_5ms"] * wind * op
            q_stack = w["stack_m3s"] * op * math.sqrt(max(dT, 0.0))
            qq = (q_cross + q_stack) / len(win["cols"])
            for k in win["cols"]:
                s[win_row, k] += qq
                s[lee_row, k] -= qq
        # exhaust fans: out at the fan, in through that sector's windows on both walls (by opening)
        fk = c.get("fans", {})
        for sec in range(self.ns):
            q_fan = fans[sec] / 100 * int(fk.get("count", 0)) * float(fk.get("q_m3s", 0.0))
            # with the windows nearly closed the fans pull against the house (leaks, the open floor):
            # much less air. Assumption: 30 % of the rated flow at 0 % open, all of it fully open.
            q_fan *= 0.3 + 0.7 * opens[sec]
            if q_fan <= 0:
                continue
            inlets = [(row, k) for win in self.windows if win["sector"] == sec for k in win["cols"]
                      for row in (0, ny - 1)]
            for row, k in inlets:
                s[row, k] += q_fan / len(inlets)
            mine = [f for f in self.fans if f["sector"] == sec]
            for f in mine:
                s[0, f["col"]] -= q_fan / len(mine)
        flat = s.ravel().copy()
        flat[0] = 0.0
        phi = (self._Minv @ flat).reshape(ny, nx)
        self.src = s
        self.Fx = phi[:, :-1] - phi[:, 1:]
        self.Fy = phi[:-1, :] - phi[1:, :]
        o = np.maximum(-s, 0.0)
        o[:, :-1] += np.maximum(self.Fx, 0)
        o[:, 1:] += np.maximum(-self.Fx, 0)
        o[:-1, :] += np.maximum(self.Fy, 0)
        o[1:, :] += np.maximum(-self.Fy, 0)
        self._max_out = float(o.max())

    def velocity(self):
        area = self.dx * self.H
        u = np.zeros((self.ny, self.nx))
        v = np.zeros((self.ny, self.nx))
        u[:, :-1] += self.Fx / 2
        u[:, 1:] += self.Fx / 2
        v[:-1, :] += self.Fy / 2
        v[1:, :] += self.Fy / 2
        return u / area, v / area

    def air_speed(self):
        """Air speed (m/s) per cell, plus the jet right under open windows (drafts)."""
        u, v = self.velocity()
        sp = np.hypot(u, v)
        jet = np.zeros_like(sp)
        wind = self.outside["wind_ms"]
        row = self.ny - 1 if self.outside.get("wind_from", "north") == "north" else 0
        for win in self.windows:
            op = self.window_open(win["sector"])
            for k in win["cols"]:
                # cold air falls from the windward window and spreads ~3 m into the house
                for d in range(4):
                    r = row - d if row else d
                    jet[r, k] = max(jet[r, k], 0.35 * wind * op * (1 - d / 4))
        # moving air in front of a running fan (it cools the chicks there: wind chill)
        fk = self.cfg.get("fans", {})
        for f in self.fans:
            lvl = self.act[f["sector"]].actual["fan"] / 100
            if lvl <= 0.01:
                continue
            for d in range(int(fk.get("jet_cells", 4))):
                for dk in (-1, 0, 1):
                    k = f["col"] + dk
                    if 0 <= k < self.nx:
                        jet[d, k] = max(jet[d, k], float(fk.get("jet_ms", 1.5)) * lvl * (1 - d / fk.get("jet_cells", 4)))
        return sp + jet

    def total_airflow(self) -> float:
        return float(np.maximum(self.src, 0).sum()) if hasattr(self, "src") else 0.0

    def _transport(self, f, f_out):
        d = np.zeros_like(f)
        fx = np.where(self.Fx > 0, self.Fx * f[:, :-1], self.Fx * f[:, 1:])
        d[:, :-1] -= fx
        d[:, 1:] += fx
        fy = np.where(self.Fy > 0, self.Fy * f[:-1, :], self.Fy * f[1:, :])
        d[:-1, :] -= fy
        d[1:, :] += fy
        d += np.maximum(self.src, 0) * f_out - np.maximum(-self.src, 0) * f
        return d

    def _diffuse(self, f):
        p = np.pad(f, 1, mode="edge")
        lap = p[1:-1, :-2] + p[1:-1, 2:] + p[:-2, 1:-1] + p[2:, 1:-1] - 4 * f
        return self.cfg["house"]["mixing"] * lap / (self.dx * self.dx)

    # -- time ---------------------------------------------------------------------
    def step(self, seconds: float):
        left = seconds
        while left > 1e-9:
            self._solve_flow()
            dt_adv = 0.5 * self.V / max(self._max_out, 1e-9)
            dt_mix = 0.2 * self.dx * self.dx / self.cfg["house"]["mixing"]
            dt = min(left, dt_adv, dt_mix, 2.0)
            for a in self.act:
                a.step(dt)
            self._substep(dt)
            self.time_s += dt
            left -= dt

    def _substep(self, dt):
        c, V, out = self.cfg, self.V, self.outside
        n_cells = self.nx * self.ny
        out_vap = out["rh"] / 100 * float(sat_vapour(out["temp_c"]))
        fl = c["flock"]
        # total heat production per bird (W), placed where the chicks stand
        birds = self.bird_grid if self.bird_grid is not None else np.full((self.ny, self.nx), fl["birds"] / n_cells)
        thp = birds * 10.62 * fl["weight_kg"] ** 0.75
        bird_heat = thp * fl["sensible_fraction"]
        bird_water = thp * (1 - fl["sensible_fraction"]) / LATENT + fl["extra_water_gs"] / n_cells
        bird_co2 = 0.185 * thp / 1000 / 3600
        hk = c["heater"]
        heat_w = np.zeros((self.ny, self.nx))
        for s, m in enumerate(self.heater_masks):
            frac = self.act[s].actual["heater"] / max(1, int(hk.get("levels", 1)))    # level / top level
            heat_w += m * (frac * hk["power_kw"] * 1000 / max(1, int(m.sum())))
        lt = c["litter"]
        nh3_mg = lt["nh3_mg_m2h"] * self.dx * self.dx / 3600 * np.exp(lt["nh3_temp_coef"] * (self.T - 25.0))
        # droppings in the litter: scales with the flock size (rate given for nh3_ref_birds)
        nh3_mg = nh3_mg * float(birds.sum()) / lt.get("nh3_ref_birds", 1800.0)
        # heavier birds make more droppings: scale like metabolic weight, from the 0.18 kg (day 7) reference
        nh3_mg = nh3_mg * (fl["weight_kg"] / 0.18) ** 0.75
        # litter wetness: a leaking drinker soaks its patch in ~wet_fill_min, and it dries over
        # hours (faster in dry air). Wet litter gives off more NH3 and evaporates water.
        if self.wet_spot:
            self.litter = np.minimum(1.0, self.litter + self._wet_mask() * dt / (lt["wet_fill_min"] * 60))
        dry = dt / (lt["dry_hours"] * 3600) * np.clip((100 - self.rh) / 50, 0.1, 2.0)
        self.litter = np.maximum(0.0, self.litter - self.litter * dry)
        nh3_mg = nh3_mg * (1 + (lt["wet_spot_factor"] - 1) * self.litter)
        water = self.litter * lt["wet_evap_gs_m2"] * self.dx * self.dx
        mk = c.get("mist", {})
        for sec, m in enumerate(self.mist_masks):        # evaporating mist: cooler, more humid air
            if self.act[sec].actual["mist"] > 0 and mk.get("water_gs", 0) > 0:
                n = max(1, int(m.sum()))
                water = water + m * (mk["water_gs"] * mk.get("efficiency", 0.7) / n) * np.clip(1 - self.rh / 100, 0, 1)
        cap = V * RHO_CP * c["house"]["thermal_mass"]
        heat = (RHO_CP * self._transport(self.T, out["temp_c"]) + V * RHO_CP * self._diffuse(self.T)
                + self.ua * (out["temp_c"] - self.T) + bird_heat + heat_w - LATENT * water)
        wat = self._transport(self.vap, out_vap) + V * self._diffuse(self.vap) + bird_water + water
        co2 = self._transport(self.co2, out["co2_ppm"]) + V * self._diffuse(self.co2) + bird_co2 * 1e6
        nh3 = self._transport(self.nh3, 0.0) + V * self._diffuse(self.nh3) + nh3_mg / NH3_MG_PER_PPM
        self.T += dt * heat / cap
        self.vap += dt * wat / (V * c["house"]["moisture_buffer"])
        self.vap = np.minimum(self.vap, sat_vapour(self.T))
        self.co2 += dt * co2 / V
        self.nh3 = np.maximum(0.0, self.nh3 + dt * nh3 / V)

    # -- reading out ----------------------------------------------------------------
    @property
    def rh(self):
        return rh_of(self.T, self.vap)

    def fields(self) -> dict:
        return {"temp": self.T, "rh": self.rh, "co2": self.co2, "nh3": self.nh3, "litter": self.litter}

    def at(self, x, y) -> dict:
        j, i = self.cell(x, y)
        return {k: float(v[j, i]) for k, v in self.fields().items()}

    def sector_means(self) -> list[dict]:
        f = self.fields()
        return [{k: float(v[self.sector_map == s].mean()) for k, v in f.items()} for s in range(self.ns)]
