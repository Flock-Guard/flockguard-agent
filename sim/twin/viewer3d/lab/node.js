// One private house for one visitor: physics, chicks, sensors, tanks, and the plain control that keeps the
// temperature between two visits of the agent. Nothing here reaches the main simulation or the server.
import { House, clamp } from "./house.js";
import { Flock } from "./chicks.js";

// What can happen, and any of them can be on together. `out` changes only what it is about, so a cold night,
// wind and a leak add up; `not` is the one pair that can't be true at once.
export const EVENTS = {
  cold:    { ar: "ليلة باردة",        out: { temp_c: 2 }, not: "heat" },
  heat:    { ar: "موجة حر",           out: { temp_c: 33, rh: 40 }, not: "cold" },
  humid:   { ar: "رطوبة عالية",       out: { rh: 97 } },
  wind:    { ar: "ريح قوية",          out: { wind_ms: 9 } },
  leak:    { ar: "تسريب ماء",         where: 2 },
  water:   { ar: "خط الشرب مسدود",    fault: true },
  stove:   { ar: "الدفاية معطّلة",     fault: true },
  windows: { ar: "النوافذ عالقة",     fault: true },
  sensor:  { ar: "حساس معطّل",        fault: true },
};
const HOLD_S = 600, SAFE_HOT = 35, WINDOW_MIN = 5;
const LAG = { temp: 10, rh: 8, co2: 60, nh3: 90 }, NOISE = { temp: 0.2, rh: 1, co2: 40, nh3: 0.5 };
const RANGE = { temp: [-40, 80], rh: [0, 100], co2: [400, 5000], nh3: [0, 100] };             // what the sensors can say
let count = 0;                                            // events are told apart by their number
const noise = () => Math.random() + Math.random() + Math.random() + Math.random() - 2;      // about ±0.6

export class Lab {
  /** info: GET /api/lab, house.toml and the Aviagen numbers of every age. */
  constructor(info, age, birds) {
    this.info = info; this.cfg = structuredClone(info.house);
    this.cfg.flock.birds = birds ?? this.cfg.flock.birds;
    this.on = {}; this.events = []; this.speed = 30; this.paused = false; this.targetC = null;
    this.setAge(age ?? this.cfg.flock.age_days);
    const h = this.h = new House(this.cfg, this.target);
    this.sec = Array.from({ length: h.ns }, (_, s) => ({ hot: false, moved: -1e9, closed: -1e9, tank: this.cfg.tank.capacity_l * (0.55 + 0.1 * s), read: null, hist: [], lag: null }));
    this.apply();
    h.step(3 * 3600); h.time = 0;
    this.flock = new Flock(h, this.target);
    this.flock.step(30);
    this.next = 0; this.nextHist = 0;
    this.readAll();
  }

  get target() { return this.targetC ?? this.info.ages[this.age].target; }
  setAge(age) {
    this.age = clamp(Math.round(age), 0, this.info.ages.length - 1);
    this.cfg.flock.age_days = this.age;
    this.cfg.flock.weight_kg = this.info.ages[this.age].weight_g / 1000;
    if (this.flock) this.flock.comfort = this.target;
  }
  setTarget(c) { this.targetC = c; if (this.flock) this.flock.comfort = this.target; }
  say(text, who = "", section = null) { this.events.push({ t: this.h.time, kind: "lab", n: ++count, text, say: text, who, section }); this.events.splice(0, this.events.length - 30); }

  // -- what happens -----------------------------------------------------------------------------
  /** Turn one thing on or off; the others stay as they are. */
  toggle(id, section, on = !this.on[id]) {
    const e = EVENTS[id], s = e.where || section;
    if (on) this.on[id] = s; else delete this.on[id];
    if (on && e.not) delete this.on[e.not];
    this.apply();
    this.say(on ? e.ar : `انتهى: ${e.ar}`, "manual", e.fault || e.where ? s : null);
    this.readAll();
  }
  apply() {
    const h = this.h, on = this.on, base = this.info.house.outside;
    h.outside = { ...base, ...(this.weather || {}) };
    for (const id in EVENTS) if (on[id] && EVENTS[id].out) Object.assign(h.outside, EVENTS[id].out);
    if (on.heat && on.humid) h.outside.rh = 75;            // 33 °C at 97 % does not exist outdoors
    this.season = on.heat ? "summer" : "winter";           // summer: no stoves; winter: the misting line is drained
    h.wetSpot = !!on.leak;
    h.dev.forEach((d, s) => {
      d.faults = {};
      if (on.windows === s + 1) d.faults.curtain = "stuck";
      if (on.stove === s + 1) d.faults.heater = "dead";
      if (this.season === "summer") d.target.heater = 0; else d.mistLeft = 0;
    });
  }
  /** The worker goes to a section: repairs what is broken there and changes the wet litter. */
  repair(section) {
    const done = [];
    for (const id in this.on) if (this.on[id] === section && (EVENTS[id].fault || EVENTS[id].where)) { done.push(EVENTS[id].ar); delete this.on[id]; }
    const wet = this.h.sector.some((q, k) => q === section - 1 && this.h.litter[k] > 0.1);
    if (wet) { this.h.sector.forEach((q, k) => { if (q === section - 1) this.h.litter[k] = 0; }); done.push("فرشة مبلولة"); }
    this.apply();
    this.say(done.length ? `أصلح: ${done.join("، ")}` : "تفقّد القسم: لا عطل", "worker", section);
    this.readAll();
    return done;
  }

  // -- devices, with the limits of the ESP32 ------------------------------------------------------
  /** Returns what the device answers: null = done, else why not. */
  command(section, device, value, who = "manual") {
    const d = this.h.dev[section - 1], v = Number(value), rh = this.sec[section - 1].read.rh;
    if (!d || !Number.isFinite(v)) return "أمر غير مفهوم";
    if (device === "heater") {
      if (this.season === "summer" && v > 0) return "الدفايات خارج العنبر في الصيف";
      if (this.sec[section - 1].hot && v > 0) return "حر شديد: الدفاية تبقى مطفأة";
      d.target.heater = clamp(Math.round(v), 0, this.h.levels); this.sec[section - 1].moved = this.h.time;
    } else if (device === "curtain") {
      if (this.sec[section - 1].hot && v < 100) return "حر شديد: النوافذ تبقى مفتوحة";
      d.target.curtain = clamp(v, WINDOW_MIN, 100); this.sec[section - 1].closed = this.h.time;
    } else if (device === "mist") {
      if (v > 0 && this.season === "winter") return "خط الرذاذ مفرّغ في الشتاء";
      if (v > 300 || (v > 0 && !(rh < 80))) return "الرطوبة عالية: لا رذاذ";
      d.mistLeft = Math.max(0, v);
    } else if (device === "alarm") {
      if (this.sec[section - 1].hot && !v) return "حر شديد: الإنذار يبقى يعمل";
      d.target.alarm = v ? 1 : 0;
    }
    else return "جهاز غير معروف";
    const name = { heater: "الدفاية", curtain: "النوافذ", mist: "الرذاذ", alarm: "الإنذار" }[device];
    const now = { heater: d.target.heater ? `المستوى ${d.target.heater}` : "إطفاء", curtain: `${d.target.curtain}%`, mist: `${v} ث`, alarm: v ? "تشغيل" : "إطفاء" }[device];
    this.say(`${name} ← ${now}`, who, section);
    return null;
  }

  // -- time ------------------------------------------------------------------------------------------
  advance(seconds) {
    for (let left = seconds; left > 1e-9;) {
      const dt = Math.min(left, 10);
      this.h.step(dt); this.flock.step(dt);
      this.sec.forEach((q, s) => {
        const true_ = this.probe(s), a = this.info.ages[this.age], t = this.h.mean(s);
        for (const m in LAG) q.lag[m] += (true_[m] - q.lag[m]) * (1 - Math.exp(-dt / LAG[m]));
        const birds = this.flock.b.filter((b) => this.h.sectorOf(b.x) === s).length;
        const drink = birds * a.water_ml / 1000 * (1 + this.info.water_per_c * Math.max(0, t - this.info.water_base_c)) * (this.on.water === s + 1 ? 0.5 : 1);
        q.tank -= (drink / 24 + (this.on.leak === s + 1 ? this.cfg.litter.leak_lph : 0)) * dt / 3600;
        if (q.tank < this.cfg.tank.refill_below_l) q.tank = this.cfg.tank.capacity_l;
      });
      if (this.h.time >= this.next) { this.readAll(); this.control(); this.next = this.h.time + 60; }
      left -= dt;
    }
  }
  probe(s) { const p = this.cfg.sensors.find((x) => x.sector === s + 1); return this.h.at(p.x, p.y); }
  readAll() {
    this.sec.forEach((q, s) => {
      q.lag ??= this.probe(s);
      const r = {};
      for (const m in LAG) r[m] = clamp(q.lag[m] + NOISE[m] * noise(), ...RANGE[m]);
      const dead = this.on.sensor === s + 1;               // the CO2 sensor gives nothing: the reading is not ok
      q.read = { temp: +r.temp.toFixed(1), rh: +r.rh.toFixed(1), co2: dead ? null : Math.round(r.co2), nh3: +r.nh3.toFixed(1), tank_l: +q.tank.toFixed(2), ok: !dead };
      if (this.h.time >= this.nextHist) { q.hist.push([this.h.time, q.read]); if (q.hist.length > 72) q.hist.shift(); }
    });
    if (this.h.time >= this.nextHist) this.nextHist = this.h.time + 300;
    this.look = this.flock.behaviour();
  }
  /** As in the real system without the agent: the board's own rule at 35 °C, one stove level at a time toward
   *  the target (hold_step), and closing the windows of a cold section with good air (close_step). */
  control() {
    this.sec.forEach((q, s) => {
      const r = q.read, d = this.h.dev[s], T = this.h.time;
      if (d.mistLeft > 0 && r.rh >= 80) d.mistLeft = 0;      // the board's limit, also in the middle of a cycle
      if (r.temp >= SAFE_HOT && !q.hot) {
        q.hot = true; d.target.curtain = 100; d.target.heater = 0; d.target.alarm = 1;
        this.say("حر شديد: فُتحت النوافذ وعمل الإنذار", "auto", s + 1);
      } else if (q.hot && r.temp < SAFE_HOT - 1) { q.hot = false; d.target.alarm = 0; }
      if (!r.ok || q.hot) return;
      const off = r.temp - this.target, lvl = d.target.heater;
      if (this.season === "winter" && T - q.moved >= HOLD_S && (off < -0.5 ? lvl < this.h.levels : off > 0.5 && lvl > 0)) this.command(s + 1, "heater", lvl + (off < 0 ? 1 : -1), "auto");
      if (off < -1.5 && r.nh3 <= 15 && r.co2 <= 3000 && d.target.curtain > WINDOW_MIN && this.h.outside.temp_c < r.temp && T - q.closed >= HOLD_S)
        this.command(s + 1, "curtain", d.target.curtain - 20, "auto");
    });
  }

  // -- for the page, and for the agent ------------------------------------------------------------------
  state() {
    const h = this.h, rows = (f, p) => Array.from({ length: h.ny }, (_, j) => Array.from(f.subarray(j * h.nx, (j + 1) * h.nx), (v) => +v.toFixed(p)));
    const B = this.flock.b, mk = this.cfg.mist;
    return {
      t: h.time, speed: this.speed, paused: this.paused, target_temp: this.target, age_days: this.age, heater_levels: h.levels,
      outside: h.outside, season: this.season || "winter", on: { ...this.on }, birds: B.length, birds_per_agent: 1,
      wet_spot: { on: h.wetSpot, xy: h.wetXy, size: this.cfg.litter.wet_spot_size_m },
      grid: { nx: h.nx, ny: h.ny, cell_m: h.dx, length: h.nx * h.dx, width: h.ny * h.dx, sectors: h.ns },
      fields: { temp: rows(h.T, 1), rh: rows(h.rh(), 1), nh3: rows(h.nh3, 1), litter: rows(h.litter, 2) },
      fans: [], windows: h.windows.map((w) => ({ x: w.x, sector: w.sector + 1, open: h.dev[w.sector].actual.curtain / 100 })),
      mist: h.dev.map((d, s) => ({ sector: s + 1, on: d.mistLeft > 0, left_s: Math.round(d.mistLeft), y: mk.y_m, x0: s * h.secLen + mk.margin_m, x1: (s + 1) * h.secLen - mk.margin_m })),
      chicks: { x: B.map((b) => b.x), y: B.map((b) => b.y), sector: B.map((b) => h.sectorOf(b.x) + 1) },
      sectors: h.dev.map((d, s) => ({
        id: s + 1, devices: { target: { ...d.target, mist: Math.round(d.mistLeft) }, actual: { ...d.actual }, faults: { ...d.faults } },
        reading: this.sec[s].read, behaviour: this.look[s], heater_xy: h.heaterXy(s), node: { online: true, mode: "normal" },
        sensors: this.cfg.sensors.filter((x) => x.sector === s + 1).map((x) => ({ id: x.id, type: x.type, x: x.x, y: x.y, fault: this.on.sensor === s + 1 && x.type === "scd41" ? "dead" : null })),
        tank: { level_l: this.sec[s].tank, capacity_l: this.cfg.tank.capacity_l, factor: this.on.water === s + 1 ? 0.5 : 1 } })),
      events: this.events,
    };
  }
  /** What the agent on the server is given: readings, devices and weather, as from a real house. */
  snapshot() {
    const h = this.h;
    return { age_days: this.age, birds: this.flock.b.length, target_temp: this.targetC, season: this.season || "winter",
      outside: { temp_c: h.outside.temp_c, rh: h.outside.rh, wind_ms: h.outside.wind_ms },
      sections: h.dev.map((d, s) => ({ reading: this.sec[s].read, hot: this.sec[s].hot, devices: { curtain: d.target.curtain, heater: d.target.heater, alarm: d.target.alarm, mist: Math.round(d.mistLeft) },
        history: this.sec[s].hist.map(([t, r]) => ({ min_ago: Math.round((h.time - t) / 60), ...r })) })) };
  }
}
