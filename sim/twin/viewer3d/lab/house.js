// The open house's physics in the browser: the same model as sim/twin/house.py, line for line
// (test_lab.py runs both on the same weather and compares them). The numbers come from house.toml through /api/lab.
const RHO_CP = 1206, LATENT = 2450, NH3_MG_PER_PPM = 0.708;

export const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
export const satVapour = (t) => 6.112 * Math.exp((17.62 * t) / (243.12 + t)) * 100 / (461.5 * (t + 273.15)) * 1000;

/** Inverse of the grid's Laplacian (cell 0 pinned): one product with it gives the airflow. */
function laplacianInverse(nx, ny) {
  const n = nx * ny, a = Array.from({ length: n }, () => new Float64Array(2 * n));
  for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
    const k = j * nx + i;
    for (const [dj, di] of [[0, 1], [0, -1], [1, 0], [-1, 0]]) {
      const jj = j + dj, ii = i + di;
      if (jj < 0 || jj >= ny || ii < 0 || ii >= nx) continue;
      a[k][k] += 1; a[k][jj * nx + ii] -= 1;
    }
  }
  a[0].fill(0); a[0][0] = 1;
  for (let k = 0; k < n; k++) a[k][n + k] = 1;
  for (let c = 0; c < n; c++) {
    let p = c;
    for (let r = c + 1; r < n; r++) if (Math.abs(a[r][c]) > Math.abs(a[p][c])) p = r;
    [a[c], a[p]] = [a[p], a[c]];
    const row = a[c], d = 1 / row[c];
    for (let k = c; k < 2 * n; k++) row[k] *= d;
    for (let r = 0; r < n; r++) {
      const f = a[r][c];
      if (r === c || f === 0) continue;
      const o = a[r];
      for (let k = c; k < 2 * n; k++) o[k] -= f * row[k];
    }
  }
  return a.map((r) => r.slice(n));
}

export class House {
  constructor(cfg, targetC) {
    this.cfg = cfg;
    const h = cfg.house, st = cfg.start;
    this.dx = h.cell_m; this.H = h.height_m;
    this.nx = Math.round(h.length_m / this.dx); this.ny = Math.round(h.width_m / this.dx);
    this.ns = h.sectors; this.secLen = h.length_m / this.ns;
    this.V = this.dx * this.dx * this.H; this.n = this.nx * this.ny;
    this.time = 0;
    this.outside = { ...cfg.outside };
    this.wetSpot = !!cfg.litter.wet_spot; this.wetXy = [...cfg.litter.wet_spot_xy];
    this.levels = cfg.heater.levels;
    this.dev = Array.from({ length: this.ns }, () => ({
      target: { curtain: st.curtain, heater: st.heater, alarm: 0 }, actual: { curtain: st.curtain, heater: st.heater, alarm: 0, mist: 0 },
      mistLeft: 0, faults: {} }));
    const fill = (v) => new Float64Array(this.n).fill(v);
    this.T = fill(targetC); this.vap = fill(st.rh / 100 * satVapour(targetC));
    this.co2 = fill(st.co2_ppm); this.nh3 = fill(st.nh3_ppm); this.litter = fill(0);
    this.birdGrid = null;
    this._geometry();
    this.inv = laplacianInverse(this.nx, this.ny);
    this.src = fill(0); this.Fx = fill(0); this.Fy = fill(0); this.maxOut = 1e-9; this.key = "";
  }

  heaterXy(s) { return [s * this.secLen + this.cfg.heater.x_in_sector_m, this.cfg.heater.y_m]; }
  sectorOf(x) { return clamp(Math.floor(x / this.secLen), 0, this.ns - 1); }
  cell(x, y) { return clamp(Math.floor(y / this.dx), 0, this.ny - 1) * this.nx + clamp(Math.floor(x / this.dx), 0, this.nx - 1); }

  _geometry() {
    const { cfg: c, nx, ny, dx } = this, w = c.windows, mid = (i) => (i + 0.5) * dx;
    const spacing = c.house.length_m / w.per_wall;
    this.windows = Array.from({ length: w.per_wall }, (_, i) => {
      const x = spacing * (i + 0.5), cols = [];
      for (let k = 0; k < nx; k++) if (Math.abs(mid(k) - x) < w.width_m / 2 + 1e-9) cols.push(k);
      return { x, sector: this.sectorOf(x), cols: cols.length ? cols : [Math.floor(x / dx)] };
    });
    this.sector = new Int32Array(this.n);
    this.ua = new Float64Array(this.n);
    this.heat = Array.from({ length: this.ns }, () => []); this.mistCells = Array.from({ length: this.ns }, () => []); this.wetCells = [];
    const side = c.house.u_wall * dx * this.H, half = c.litter.wet_spot_size_m / 2, mk = c.mist;
    for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
      const k = j * nx + i, x = mid(i), y = mid(j);
      this.sector[k] = this.sectorOf(x);
      this.ua[k] = c.house.u_roof * dx * dx + side * ((j === 0) + (j === ny - 1) + (i === 0) + (i === nx - 1));
      for (let s = 0; s < this.ns; s++) {
        const [hx, hy] = this.heaterXy(s);
        if ((x - hx) ** 2 + (y - hy) ** 2 <= c.heater.radius_m ** 2) this.heat[s].push(k);
        if (Math.abs(y - mk.y_m) <= dx / 2 + 1e-9 && x >= s * this.secLen + mk.margin_m && x <= (s + 1) * this.secLen - mk.margin_m) this.mistCells[s].push(k);
      }
      if (Math.abs(x - this.wetXy[0]) <= half && Math.abs(y - this.wetXy[1]) <= half) this.wetCells.push(k);
    }
  }

  // -- airflow --------------------------------------------------------------------------
  windowOpen(s) {
    const w = this.cfg.windows, op = Math.max(w.leak_open, this.dev[s].actual.curtain / 100), knee = w.knee_open || 0;
    return knee > 0 ? op * Math.min(1, op / knee) : op;
  }

  _flow() {
    const { nx, ny, n, outside: out, cfg: c } = this;
    let mean = 0; for (const t of this.T) mean += t;
    const dT = mean / n - out.temp_c, opens = this.dev.map((_, s) => +this.windowOpen(s).toFixed(3));
    const key = `${opens}|${out.wind_ms}|${out.wind_from}|${Math.round(dT)}`;
    if (key === this.key) return;
    this.key = key;
    const s = this.src.fill(0), q = c.house.leak_m3s;
    for (let j = 0; j < ny; j++) { s[j * nx] += q / ny; s[j * nx + nx - 1] -= q / ny; }
    const north = out.wind_from !== "south", inRow = north ? ny - 1 : 0, outRow = north ? 0 : ny - 1;
    const wind = Math.min(1.5, out.wind_ms / 5), w = c.windows;
    for (const win of this.windows) {
      const op = opens[win.sector];
      const qq = (w.q_m3s_at_5ms * wind * op + w.stack_m3s * op * Math.sqrt(Math.max(dT, 0))) / win.cols.length;
      for (const k of win.cols) { s[inRow * nx + k] += qq; s[outRow * nx + k] -= qq; }
    }
    const phi = new Float64Array(n);
    for (let k = 0; k < n; k++) { const r = this.inv[k]; let v = 0; for (let m = 1; m < n; m++) v += r[m] * s[m]; phi[k] = v; }
    // Fx[k]: from cell k to its eastern neighbour; Fy[k]: to its northern one
    const o = Float64Array.from(s, (v) => Math.max(-v, 0));
    for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
      const k = j * nx + i, fx = i < nx - 1 ? phi[k] - phi[k + 1] : 0, fy = j < ny - 1 ? phi[k] - phi[k + nx] : 0;
      this.Fx[k] = fx; this.Fy[k] = fy;
      if (fx > 0) o[k] += fx; else if (fx < 0) o[k + 1] -= fx;
      if (fy > 0) o[k] += fy; else if (fy < 0) o[k + nx] -= fy;
    }
    this.maxOut = Math.max(...o);
  }

  /** Air speed (m/s) on every cell, with the jet that falls from each window. */
  airSpeed() {
    const { nx, ny, n } = this, area = this.dx * this.H, sp = new Float64Array(n), jet = new Float64Array(n);
    for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
      const k = j * nx + i;
      const u = (this.Fx[k] + (i ? this.Fx[k - 1] : 0)) / 2, v = (this.Fy[k] + (j ? this.Fy[k - nx] : 0)) / 2;
      sp[k] = Math.hypot(u, v) / area;
    }
    const row = this.outside.wind_from !== "south" ? ny - 1 : 0;
    for (const win of this.windows) {
      const op = this.windowOpen(win.sector);
      for (const c of win.cols) for (let d = 0; d < 4; d++) {
        const k = (row ? row - d : d) * nx + c;
        jet[k] = Math.max(jet[k], 0.35 * this.outside.wind_ms * op * (1 - d / 4));
      }
    }
    for (let k = 0; k < n; k++) sp[k] += jet[k];
    return sp;
  }

  // -- time ---------------------------------------------------------------------------------
  step(seconds) {
    let left = seconds;
    while (left > 1e-9) {
      this._flow();
      const dt = Math.min(left, 0.5 * this.V / Math.max(this.maxOut, 1e-9), 0.2 * this.dx ** 2 / this.cfg.house.mixing, 2);
      for (const d of this.dev) this._devices(d, dt);
      this._substep(dt);
      this.time += dt; left -= dt;
    }
  }

  _devices(d, dt) {
    const c = this.cfg, a = d.actual, t = d.target;
    a.mist = d.mistLeft > 0 ? 1 : 0;
    d.mistLeft = Math.max(0, d.mistLeft - dt);
    if (d.faults.curtain !== "stuck") { const mv = c.windows.speed_pct_s * dt; a.curtain += clamp(t.curtain - a.curtain, -mv, mv); }
    const lit = d.faults.heater === "dead" ? 0 : t.heater;     // broken: gives no heat whatever it is told
    a.heater += (lit - a.heater) * (1 - Math.exp(-dt / c.heater.tau_s));
    a.alarm = t.alarm;
  }

  /** What the air carries into each cell (x m3 per second), plus the mixing with its neighbours. */
  _carry(f, fOut) {
    const { nx, ny, Fx, Fy, src } = this, d = new Float64Array(this.n), mix = this.V * this.cfg.house.mixing / this.dx ** 2;
    for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
      const k = j * nx + i;
      if (i < nx - 1) { const x = Fx[k] * (Fx[k] > 0 ? f[k] : f[k + 1]) - mix * (f[k + 1] - f[k]); d[k] -= x; d[k + 1] += x; }
      if (j < ny - 1) { const y = Fy[k] * (Fy[k] > 0 ? f[k] : f[k + nx]) - mix * (f[k + nx] - f[k]); d[k] -= y; d[k + nx] += y; }
      d[k] += src[k] > 0 ? src[k] * fOut : src[k] * f[k];
    }
    return d;
  }

  _substep(dt) {
    const { cfg: c, V, n, outside: out, T, vap, co2, nh3, litter } = this, fl = c.flock, lt = c.litter, mk = c.mist;
    const watts = 10.62 * fl.weight_kg ** 0.75, heatW = new Float64Array(n), mist = new Float64Array(n);
    let birds = 0;
    if (this.birdGrid) for (const b of this.birdGrid) birds += b; else birds = fl.birds;
    this.heat.forEach((cells, s) => { for (const k of cells) heatW[k] += this.dev[s].actual.heater / this.levels * c.heater.power_kw * 1000 / cells.length; });
    this.mistCells.forEach((cells, s) => { if (this.dev[s].actual.mist > 0) for (const k of cells) mist[k] += mk.water_gs * mk.efficiency / cells.length; });
    if (this.wetSpot) for (const k of this.wetCells) litter[k] = Math.min(1, litter[k] + dt / (lt.wet_fill_min * 60));
    const nh3Base = lt.nh3_mg_m2h * this.dx ** 2 / 3600 * birds / lt.nh3_ref_birds * (fl.weight_kg / 0.18) ** 0.75;
    const dT = this._carry(T, out.temp_c), dW = this._carry(vap, out.rh / 100 * satVapour(out.temp_c)), dC = this._carry(co2, out.co2_ppm), dN = this._carry(nh3, 0);
    const cap = V * RHO_CP * c.house.thermal_mass, buf = V * c.house.moisture_buffer;
    for (let k = 0; k < n; k++) {
      const rh = clamp(100 * vap[k] / satVapour(T[k]), 0, 100);
      litter[k] = Math.max(0, litter[k] - litter[k] * dt / (lt.dry_hours * 3600) * clamp((100 - rh) / 50, 0.1, 2));
      const thp = (this.birdGrid ? this.birdGrid[k] : birds / n) * watts;
      const water = litter[k] * lt.wet_evap_gs_m2 * this.dx ** 2 + mist[k] * clamp(1 - rh / 100, 0, 1);
      const amm = nh3Base * Math.exp(lt.nh3_temp_coef * (T[k] - 25)) * (1 + (lt.wet_spot_factor - 1) * litter[k]);
      const heat = RHO_CP * dT[k] + this.ua[k] * (out.temp_c - T[k]) + thp * fl.sensible_fraction + heatW[k] - LATENT * water;
      const wat = dW[k] + thp * (1 - fl.sensible_fraction) / LATENT + fl.extra_water_gs / n + water;
      T[k] += dt * heat / cap;
      vap[k] = Math.min(vap[k] + dt * wat / buf, satVapour(T[k]));
      co2[k] += dt * (dC[k] + 0.185 * thp / 1000 / 3600 * 1e6) / V;
      nh3[k] = Math.max(0, nh3[k] + dt * (dN[k] + amm / NH3_MG_PER_PPM) / V);
    }
  }

  rh() { return this.vap.map((v, k) => clamp(100 * v / satVapour(this.T[k]), 0, 100)); }
  at(x, y) { const k = this.cell(x, y); return { temp: this.T[k], rh: clamp(100 * this.vap[k] / satVapour(this.T[k]), 0, 100), co2: this.co2[k], nh3: this.nh3[k] }; }
  mean(s, f = this.T) { let a = 0, m = 0; for (let k = 0; k < this.n; k++) if (this.sector[k] === s) { a += f[k]; m++; } return a / m; }
}
