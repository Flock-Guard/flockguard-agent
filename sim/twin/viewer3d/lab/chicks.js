// The chicks in the browser: the same behaviour as sim/twin/chicks.py (warmth, stoves, drafts, ammonia,
// wet litter, spacing, huddling, feed and water lines), and the same reading of how they lie.
import { clamp } from "./house.js";

const LINES = [1.5, 4.5, 9.0, 3.0, 7.5, 10.5];           // feed lines, then drinker lines (y, m)
const rnd = (a = 0, b = 1) => a + Math.random() * (b - a);
const gauss = () => Math.sqrt(-2 * Math.log(1 - Math.random())) * Math.cos(2 * Math.PI * Math.random());
const sig = (z) => 1 / (1 + Math.exp(-z));

export class Flock {
  constructor(house, comfort) {
    this.h = house; this.comfort = comfort; this.b = []; this.acc = 0;
    this.setBirds(house.cfg.flock.birds);
  }

  setBirds(n) {
    const h = this.h, L = h.nx * h.dx, W = h.ny * h.dx;
    n = clamp(Math.round(n), 0, h.cfg.chicks.max_agents);
    while (this.b.length > n) this.b.splice(Math.floor(rnd(0, this.b.length)), 1);
    while (this.b.length < n) {                           // new ones around the stoves, as when they are placed
      const [hx, hy] = h.heaterXy(Math.floor(rnd(0, h.ns))), a = rnd(0, 2 * Math.PI), d = Math.abs(3 + 1.6 * gauss()) + 0.5;
      this.b.push({ x: clamp(hx + Math.cos(a) * d * 1.3, 0.3, L - 0.3), y: clamp(hy + Math.sin(a) * d, 0.3, W - 0.3),
                    vx: 0, vy: 0, line: LINES[Math.floor(rnd(0, 6))], felt: this.comfort });
    }
    h.cfg.flock.birds = n;
    this.share();
  }

  /** Tell the house where the birds are: each warms the 3 x 3 cells around it. */
  share() {
    const { nx, ny, dx } = this.h, one = new Float64Array(nx * ny), g = new Float64Array(nx * ny);
    for (const b of this.b) one[this.h.cell(b.x, b.y)]++;
    let sum = 0;
    for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
      let v = 0;
      for (let a = -1; a < 2; a++) for (let c = -1; c < 2; c++) v += one[clamp(j + a, 0, ny - 1) * nx + clamp(i + c, 0, nx - 1)];
      g[j * nx + i] = v; sum += v;
    }
    if (sum) for (let k = 0; k < g.length; k++) g[k] *= this.b.length / sum;
    this.h.birdGrid = g;
  }

  step(seconds) {
    this.acc += seconds;
    const steps = Math.floor(this.acc);
    if (!steps) return;
    this.acc -= steps;
    if (!this.b.length) return;
    const h = this.h, air = h.airSpeed(), felt = h.T.map((t, k) => t - h.cfg.chicks.wind_chill_c_per_ms * air[k]);
    const F = { felt, gFelt: this.grad(felt), gAir: this.grad(air), gNh3: this.grad(h.nh3), gWet: this.grad(h.litter) };
    for (let i = 0; i < Math.min(steps, 30); i++) this.move(1, F);
    this.share();
  }

  grad(f) {
    const { nx, ny, dx } = this.h, gx = new Float64Array(f.length), gy = new Float64Array(f.length);
    for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
      const k = j * nx + i, e = i < nx - 1 ? 1 : 0, w = i ? 1 : 0, n = j < ny - 1 ? nx : 0, s = j ? nx : 0;
      gx[k] = (f[k + e] - f[k - w]) / ((e + w) * dx);
      gy[k] = (f[k + n] - f[k - s]) / ((n + s) / nx * dx);
    }
    return [gx, gy];
  }

  move(dt, F) {
    const h = this.h, B = this.b, L = h.nx * h.dx, W = h.ny * h.dx, vmax = h.cfg.chicks.max_speed_ms;
    const stoves = h.dev.map((d, s) => [...h.heaterXy(s), d.actual.heater]);
    // neighbours through 1.2 m buckets: a big flock would be too slow pair by pair
    const S = 1.2, bw = Math.ceil(L / S) + 2, bh = Math.ceil(W / S) + 2, box = Array.from({ length: bw * bh }, () => []);
    const X = Float64Array.from(B, (b) => b.x), Y = Float64Array.from(B, (b) => b.y);
    for (let i = 0; i < B.length; i++) box[(Math.floor(Y[i] / S) + 1) * bw + Math.floor(X[i] / S) + 1].push(i);
    const relane = Math.random() < 0.02, next = [];
    for (let i = 0; i < B.length; i++) {
      const b = B[i], k = h.cell(b.x, b.y), d = F.felt[k] - this.comfort, cold = clamp(-d / 4, 0, 1), hot = clamp(d / 4, 0, 1);
      b.felt = F.felt[k];
      const kg = clamp(-d, -4, 4) * 0.5;
      let fx = kg * F.gFelt[0][k], fy = kg * F.gFelt[1][k];
      let best = Infinity, st = stoves[0];                // the stove that is near and on
      for (const s of stoves) { const q = Math.hypot(s[0] - b.x, s[1] - b.y) / Math.max(s[2], 0.05); if (q < best) { best = q; st = s; } }
      const sx = st[0] - b.x, sy = st[1] - b.y, sd = Math.hypot(sx, sy) + 1e-6;
      const go = cold * st[2] * clamp((sd - 0.7) / 2, 0, 1) - hot * st[2] * clamp((3.5 - sd) / 3.5, 0, 1);
      fx += go * sx / sd; fy += go * sy / sd;
      const wa = -(0.3 + cold) * 3, wn = -clamp((h.nh3[k] - 12) / 10, 0, 1) * 0.4, wl = -1.2 * (0.3 + h.litter[k]);
      fx += wa * F.gAir[0][k] + wn * F.gNh3[0][k] + wl * F.gWet[0][k];
      fy += wa * F.gAir[1][k] + wn * F.gNh3[1][k] + wl * F.gWet[1][k];
      const r0 = clamp(0.45 - 0.25 * cold + 0.6 * hot, 0.15, 1.1), by = Math.floor(b.y / S) + 1, bx = Math.floor(b.x / S) + 1;
      let hx = 0, hy = 0, cnt = 0;
      for (let q = by - 1; q <= by + 1; q++) for (let p = bx - 1; p <= bx + 1; p++) {
        const l = box[q * bw + p];
        for (let z = 0; z < l.length; z++) {
          const m = l[z], ex = X[i] - X[m], ey = Y[i] - Y[m], r2 = ex * ex + ey * ey;
          if (m === i || r2 >= 1.44) continue;
          const r = Math.sqrt(r2);
          if (r < r0) { const a = 3 * (r0 - r) / Math.max(r, 0.05); fx += a * ex; fy += a * ey; }
          else { hx -= ex; hy -= ey; cnt++; }
        }
      }
      if (cnt) { fx += cold * 0.4 * hx / cnt; fy += cold * 0.4 * hy / cnt; }
      if (relane && Math.random() < 0.1) b.line = LINES[Math.floor(rnd(0, 6))];
      const worst = Math.max(cold, hot), act = clamp(1 - 0.7 * worst, 0.2, 1);
      fy += (1 - worst) * clamp(b.line - b.y, -1, 1) * 0.25 + 0.35 * gauss() * act;
      fx += 0.35 * gauss() * act;
      let vx = 0.6 * b.vx + 0.4 * fx * vmax, vy = 0.6 * b.vy + 0.4 * fy * vmax;
      const v = Math.hypot(vx, vy); if (v > vmax) { vx *= vmax / v; vy *= vmax / v; }
      let x = clamp(b.x + vx * dt, 0.25, L - 0.25), y = clamp(b.y + vy * dt, 0.25, W - 0.25);
      const ox = x - st[0], oy = y - st[1], od = Math.hypot(ox, oy) + 1e-9;       // not inside the stove
      if (od < 0.5) { x = st[0] + ox / od * 0.5; y = st[1] + oy / od * 0.5; }
      next.push([x, y, vx, vy]);
    }
    next.forEach((q, i) => { [B[i].x, B[i].y, B[i].vx, B[i].vy] = q; });
  }

  /** Per section: what the way they lie says (cold and huddled, normal, hot and spread, away from a draft). */
  behaviour() {
    const h = this.h, mid = h.ny * h.dx / 2;
    return Array.from({ length: h.ns }, (_, s) => {
      const m = this.b.filter((b) => h.sectorOf(b.x) === s), n = m.length;
      if (n < 5) return { n, state: "unknown" };
      const [hx, hy] = h.heaterXy(s);
      let near = 0, walls = 0, y = 0, nn = 0;
      for (const b of m) {
        if (Math.hypot(b.x - hx, b.y - hy) < 2) near++;
        if (b.y < 1.5 || b.y > 2 * mid - 1.5) walls++;
        y += b.y;
        let d = 1e3; for (const o of m) if (o !== b) d = Math.min(d, Math.hypot(o.x - b.x, o.y - b.y));
        nn += d;
      }
      near /= n; walls /= n; nn /= n;
      const p = { cold: sig((0.16 - nn) / 0.012) * (0.45 + 0.55 * sig((near - 0.45) / 0.07)),
                  hot: sig((0.15 - near) / 0.05) * sig((walls - 0.25) / 0.07), draft: sig((Math.abs((y / n - mid) / mid) - 0.35) / 0.06) };
      p.normal = (1 - p.cold) * (1 - p.hot) * (1 - p.draft);
      return { n, state: Object.keys(p).reduce((a, k) => (p[k] > p[a] ? k : a), "normal") };
    });
  }
}
