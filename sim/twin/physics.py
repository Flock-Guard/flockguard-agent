"""Barn physics: one section as a 2D grid seen from above.

Each cell holds air temperature (°C), water vapour (g/m3), CO2 (ppm) and NH3 (ppm).
Every time step:
  * an airflow field is solved from where air enters (curtains, leaks) and leaves
    (exhaust fans, the other curtain), as 2D potential flow on the grid;
  * every quantity is carried by that flow (upwind advection) and mixed with its
    neighbours (diffusion);
  * sources add heat, water, CO2 and ammonia (birds, litter, heater, mist);
  * walls and roof lose heat to the outside.

The goal is the right direction and a sensible time scale, not exact numbers.
Bird heat and CO2 follow CIGR (2002) broiler approximations:
    total heat ≈ 10.62 W × m^0.75 (m = live weight, kg)
    CO2 ≈ 0.185 m3/h per kW of total heat
"""
from __future__ import annotations

import importlib.util
import math
import os
from pathlib import Path

import numpy as np

from actuators import Actuators

RHO_CP = 1206.0          # J/(m3 K), air
LATENT = 2450.0          # J/g, water evaporation
NH3_MG_PER_PPM = 0.708   # mg/m3 per ppm at ~20 °C
CO2_GAS_KG_PER_KJ = 0.065e-3  # propane: kg CO2 per kJ burned
H2O_GAS_G_PER_KJ = 0.035      # propane: g water per kJ burned
CO2_KG_PER_M3 = 1.8

def reference_path() -> Path:
    """gateway/flockguard/reference.py, or FG_REFERENCE_PATH when the sim runs outside the repo
    (the team server, 15 Dec: a copied sim/twin needed a symlink to find it)."""
    p = os.environ.get("FG_REFERENCE_PATH")
    return Path(p) if p else Path(__file__).resolve().parents[2] / "gateway" / "flockguard" / "reference.py"


def load_reference():
    """The gateway's Aviagen values (standard library only), without importing the gateway."""
    path = reference_path()
    if not path.exists():
        raise FileNotFoundError(f"reference.py not found at {path}: set FG_REFERENCE_PATH")
    spec = importlib.util.spec_from_file_location("fg_reference", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


REF = load_reference()


def target_temp(age: float) -> float:
    """The gateway's own target for the flock age (Aviagen Table 2.4 via Performance Objectives 2022).
    Until 15 Dec the sim had its own older table (day 3: 29.0 °C here vs 28.0 °C in the gateway),
    so the 3D page and the chicks' comfort disagreed with the gateway; one table now."""
    return REF.target_temp(age)


def sat_vapour(temp):
    """Saturation water vapour density, g/m3 (Magnus formula)."""
    es = 6.112 * np.exp(17.62 * temp / (243.12 + temp)) * 100.0  # Pa
    return es / (461.5 * (temp + 273.15)) * 1000.0


def rh_of(temp, vap):
    return np.clip(100.0 * vap / sat_vapour(temp), 0.0, 100.0)


class Barn:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        h = cfg["house"]
        self.dx = h["cell_m"]
        self.H = h["height_m"]
        self.nx = round(h["length_m"] / self.dx)
        self.ny = round(h["width_m"] / self.dx)
        self.V = self.dx * self.dx * self.H
        self.time_s = 0.0
        self.act = Actuators(cfg)
        self.outside = dict(cfg["outside"])
        self.wet_spot = bool(cfg["litter"]["wet_spot"])

        shape = (self.ny, self.nx)           # [row = y (south -> north), col = x (west -> east)]
        st = cfg["start"]
        t0 = target_temp(cfg["flock"]["age_days"])
        self.T = np.full(shape, t0)
        self.vap = np.full(shape, st["rh"] / 100 * float(sat_vapour(t0)))
        self.co2 = np.full(shape, float(st["co2_ppm"]))
        self.nh3 = np.full(shape, float(st["nh3_ppm"]))

        self._masks()
        self._laplacian()
        self._flow_key = None

    # -- geometry ---------------------------------------------------------------
    def cell(self, x: float, y: float) -> tuple[int, int]:
        """Grid index (row, col) of a point in metres."""
        i = min(self.nx - 1, max(0, int(x / self.dx)))
        j = min(self.ny - 1, max(0, int(y / self.dx)))
        return j, i

    def _masks(self):
        c, dx = self.cfg, self.dx
        xs = (np.arange(self.nx) + 0.5) * dx
        ys = (np.arange(self.ny) + 0.5) * dx
        X, Y = np.meshgrid(xs, ys)
        self.X, self.Y = X, Y

        hx, hy = c["heater"]["xy"]
        self.heater_mask = (X - hx) ** 2 + (Y - hy) ** 2 <= c["heater"]["radius_m"] ** 2
        m = c["mist"]
        self.mist_mask = (np.abs(Y - m["y_m"]) <= dx / 2 + 1e-9) & (X >= m["x_from_m"]) & (X <= m["x_to_m"])
        lt = c["litter"]
        wx, wy = lt["wet_spot_xy"]
        half = lt["wet_spot_size_m"] / 2
        self.wet_mask = (np.abs(X - wx) <= half) & (np.abs(Y - wy) <= half)

        # exhaust fan cells on the east wall
        self.fan_cells = []
        for fy in c["fans"]["y_m"]:
            rows = [j for j in range(self.ny) if abs(ys[j] - fy) <= c["fans"]["width_m"] / 2]
            self.fan_cells.append(rows)

        # heat-loss conductance per cell (W/K): roof everywhere, walls on the edges
        h = c["house"]
        ua = np.full((self.ny, self.nx), h["u_roof"] * dx * dx)
        side = dx * self.H
        ua[0, :] += h["u_curtain"] * side
        ua[-1, :] += h["u_curtain"] * side
        ua[:, 0] += h["u_wall"] * side
        ua[:, -1] += h["u_wall"] * side
        self.ua = ua

    def _laplacian(self):
        """Graph Laplacian of the grid (no flow through walls); pinned at cell 0."""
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
    def _solve_flow(self):
        """Boundary sources (m3/s, + in / - out) -> face fluxes between cells."""
        c = self.cfg
        a = self.act
        key = (round(a.fan, 3), round(a.curtain, 3), self.outside["wind_ms"])
        if key == self._flow_key:
            return
        self._flow_key = key
        ny, nx = self.ny, self.nx
        s = np.zeros((ny, nx))

        # 1) constant leak: in at the west wall, out at the east wall
        q = c["house"]["leak_m3s"]
        s[:, 0] += q / ny
        s[:, -1] -= q / ny

        # 2) exhaust fans pull air in through the curtains and the minimum-ventilation
        #    inlets (baffles); with everything shut the fans move less air
        inlet_open = a.curtain + c["house"]["baffle_open"]
        q_fan = a.fan * c["fans"]["count"] * c["fans"]["q_m3s"] * min(1.0, inlet_open / 0.4)
        if q_fan > 0:
            w = np.zeros((ny, nx))
            w[0, :] += a.curtain
            w[-1, :] += a.curtain
            w[:, 0] += c["house"]["baffle_open"] * 2 * nx / ny  # baffle inlets on the west wall
            s += q_fan * w / w.sum()
            per_fan = q_fan / len(self.fan_cells)
            for rows in self.fan_cells:
                for j in rows:
                    s[j, -1] -= per_fan / len(rows)

        # 3) natural cross flow through open curtains: wind in at the south, out at the north
        q_nat = a.curtain * c["curtains"]["q_natural_m3s"] * min(1.0, self.outside["wind_ms"] / 5.0)
        if q_nat > 0:
            s[0, :] += q_nat / nx
            s[-1, :] -= q_nat / nx

        flat = s.ravel().copy()
        flat[0] = 0.0
        phi = (self._Minv @ flat).reshape(ny, nx)
        self.src = s
        self.Fx = phi[:, :-1] - phi[:, 1:]   # m3/s from col i to i+1
        self.Fy = phi[:-1, :] - phi[1:, :]   # m3/s from row j to j+1
        out = np.maximum(-s, 0.0)
        out[:, :-1] += np.maximum(self.Fx, 0)
        out[:, 1:] += np.maximum(-self.Fx, 0)
        out[:-1, :] += np.maximum(self.Fy, 0)
        out[1:, :] += np.maximum(-self.Fy, 0)
        self._max_out = float(out.max())

    def total_airflow(self) -> float:
        """Air exchanged with the outside, m3/s."""
        return float(np.maximum(self.src, 0).sum())

    def velocity(self):
        """Cell-centre air velocity (u east, v north) in m/s, for drawing arrows."""
        area = self.dx * self.H
        u = np.zeros((self.ny, self.nx))
        v = np.zeros((self.ny, self.nx))
        u[:, :-1] += self.Fx / 2
        u[:, 1:] += self.Fx / 2
        v[:-1, :] += self.Fy / 2
        v[1:, :] += self.Fy / 2
        return u / area, v / area

    def _transport(self, f, f_out):
        """Rate of change (units·m3/s per cell) from advection and boundary exchange."""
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
        """Laplacian with no flux through the walls, per second (× mixing / dx²)."""
        p = np.pad(f, 1, mode="edge")
        lap = p[1:-1, :-2] + p[1:-1, 2:] + p[:-2, 1:-1] + p[2:, 1:-1] - 4 * f
        return self.cfg["house"]["mixing"] * lap / (self.dx * self.dx)

    # -- time stepping ------------------------------------------------------------
    def step(self, seconds: float) -> None:
        """Advance the simulation, with internal sub-steps for stability."""
        left = seconds
        while left > 1e-9:
            self._solve_flow()
            dt_adv = 0.5 * self.V / max(self._max_out, 1e-9)
            dt_mix = 0.2 * self.dx * self.dx / self.cfg["house"]["mixing"]
            dt = min(left, dt_adv, dt_mix, 1.0)
            self.act.step(dt)
            self._substep(dt)
            self.time_s += dt
            left -= dt

    def _substep(self, dt: float) -> None:
        c = self.cfg
        V = self.V
        n_cells = self.nx * self.ny
        out = self.outside
        out_vap = out["rh"] / 100 * float(sat_vapour(out["temp_c"]))

        # birds (uniform over the floor)
        fl = c["flock"]
        thp = fl["birds"] * 10.62 * fl["weight_kg"] ** 0.75          # W
        bird_heat = thp * fl["sensible_fraction"] / n_cells           # W per cell
        bird_water = (thp * (1 - fl["sensible_fraction"]) / LATENT + fl["extra_water_gs"]) / n_cells
        bird_co2 = 0.185 * thp / 1000 / 3600 / n_cells                # m3/s per cell

        # heater
        hk = c["heater"]
        n_heat = max(1, int(self.heater_mask.sum()))
        heat_w = self.heater_mask * (self.act.heater * hk["power_kw"] * 1000 / n_heat)
        gas_co2 = gas_h2o = 0.0
        if hk["direct_fired"]:
            kj_s = self.act.heater * hk["power_kw"] / n_heat
            gas_co2 = self.heater_mask * (kj_s * CO2_GAS_KG_PER_KJ / CO2_KG_PER_M3)   # m3/s
            gas_h2o = self.heater_mask * (kj_s * H2O_GAS_G_PER_KJ)                    # g/s

        # mist: evaporation cools the air and adds water
        evap = 0.0
        if self.act.mist_on:
            m = c["mist"]
            n_mist = max(1, int(self.mist_mask.sum()))
            rh = rh_of(self.T, self.vap)
            evap = self.mist_mask * (m["water_gs"] * m["efficiency"] / n_mist) * np.clip(1 - rh / 100, 0, 1)

        # litter ammonia (mg/s per cell)
        lt = c["litter"]
        nh3_mg = lt["nh3_mg_m2h"] * self.dx * self.dx / 3600 * np.exp(lt["nh3_temp_coef"] * (self.T - 25.0))
        if self.wet_spot:
            nh3_mg = nh3_mg * np.where(self.wet_mask, lt["wet_spot_factor"], 1.0)

        # heat (W per cell) -> temperature, slowed by thermal mass
        cap = V * RHO_CP * c["house"]["thermal_mass"]
        heat = (RHO_CP * self._transport(self.T, out["temp_c"])
                + V * RHO_CP * self._diffuse(self.T)
                + self.ua * (out["temp_c"] - self.T)
                + bird_heat + heat_w - LATENT * evap)
        # water vapour (g/s per cell), buffered by the litter
        water = (self._transport(self.vap, out_vap) + V * self._diffuse(self.vap)
                 + bird_water + gas_h2o + evap)
        co2 = (self._transport(self.co2, out["co2_ppm"]) + V * self._diffuse(self.co2)
               + (bird_co2 + gas_co2) * 1e6)
        nh3 = (self._transport(self.nh3, 0.0) + V * self._diffuse(self.nh3)
               + nh3_mg / NH3_MG_PER_PPM)

        self.T += dt * heat / cap
        self.vap += dt * water / (V * c["house"]["moisture_buffer"])
        self.vap = np.minimum(self.vap, sat_vapour(self.T))       # condense above 100 % RH
        self.co2 += dt * co2 / V
        self.nh3 = np.maximum(0.0, self.nh3 + dt * nh3 / V)

    # -- reading out ----------------------------------------------------------
    @property
    def rh(self):
        return rh_of(self.T, self.vap)

    def fields(self) -> dict:
        return {"temp": self.T, "rh": self.rh, "co2": self.co2, "nh3": self.nh3}

    def at(self, x: float, y: float) -> dict:
        """True values in the cell at (x, y) metres: what a perfect sensor there would read."""
        j, i = self.cell(x, y)
        return {k: float(v[j, i]) for k, v in self.fields().items()}

    def summary(self) -> dict:
        out = {"t_min": self.time_s / 60}
        for k, v in self.fields().items():
            out[k] = float(v.mean())
            out[k + "_min"] = float(v.min())
            out[k + "_max"] = float(v.max())
        out["airflow_m3s"] = self.total_airflow() if hasattr(self, "src") else 0.0
        out.update({"dev_" + k: v for k, v in self.act.actual.items()})
        return out
