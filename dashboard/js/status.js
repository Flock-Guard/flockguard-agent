// Section status, water use and trends, computed in the browser from the
// readings and /guidance.
//
// classify() mirrors classify_state() in gateway/flockguard/reference.py, so the
// dashboard shows the same level that triggers the agent. If the gateway rules
// change, change them here too. Times are compared on the gateway's clock
// (serverNow), so a phone whose clock is off does not mark live sections stale.

import { serverNow } from "./api.js";
import { farmMidnight } from "./format.js";

export const LEVELS = {
  normal:   { label: "طبيعي",       tone: "ok" },
  warm:     { label: "دافئ",        tone: "warn" },
  hot:      { label: "حار",         tone: "hot" },
  critical: { label: "حرج",         tone: "crit" },
  cold:     { label: "بارد",        tone: "cold" },
  air:      { label: "هواء ثقيل",   tone: "warn" },
  fault:    { label: "عطل حساس",    tone: "crit" },
  stale:    { label: "لا قراءات",   tone: "muted" },
};

// Same as reference.py: CRITICAL_COLD_BELOW_C, RH_HOT_C, RH_BROODING_MIN (Table 6.1)
const CRITICAL_COLD_BELOW_C = 6;
const RH_HOT_C = 29;
const RH_HOT_MIN = 50;
const STALE_AFTER_S = 180;   // the nodes send every 60 s; 3 missed readings = offline
// Same as water_consumed() in gateway/flockguard/tools.py:
const TANK_DEADBAND_L = 0.2;  // smaller level changes are sensor noise
const TANK_REFILL_L = 0.5;    // a bigger rise is a refill

/**
 * @returns {{level: string, problems: string[], dt: number|null, temp: string, nh3: string, co2: string}}
 *          level is a key of LEVELS; temp/nh3/co2 are the tone of each value.
 */
export function classify(reading, guidance, now = serverNow()) {
  const out = { level: "normal", problems: [], dt: null, temp: "ok", nh3: "ok", co2: "ok", rh: "ok" };
  if (!reading) return { ...out, level: "stale", problems: ["لا توجد قراءات من هذا القسم"] };
  // The gateway marks a node silent for more than 3 min (ok: 0, stale_min); the
  // second test covers an older gateway and the time between two refreshes.
  if (reading.stale_min != null || (now - reading.time) / 1000 > STALE_AFTER_S) {
    const min = reading.stale_min ?? (now - reading.time) / 60000;
    return { ...out, level: "stale", problems: [`لا قراءات منذ ${Math.round(min)} دقيقة: انقطاع كهرباء أو اتصال`] };
  }
  if (!reading.ok) return { ...out, level: "fault", problems: ["عطل في حساس أو قيمة مستحيلة"] };
  if (!guidance) return out;

  const target = guidance.target_temp_c;
  const band = (guidance.normal_band_c[1] - guidance.normal_band_c[0]) / 2;
  if (reading.temp != null) {
    const dt = reading.temp - target;
    out.dt = dt;
    const msg = `الحرارة ${fmt(reading.temp)} °م، ${dt > 0 ? "أعلى" : "أقل"} من الهدف بـ ${fmt(Math.abs(dt))} °م`;
    if (dt >= 6)          set(out, "critical", "temp", "crit", msg);
    else if (dt >= 3)     set(out, "hot", "temp", "hot", msg);
    else if (dt > band)   set(out, "warm", "temp", "warn", msg);
    else if (dt <= -CRITICAL_COLD_BELOW_C) set(out, "critical", "temp", "crit", msg);
    else if (dt < -band)  set(out, "cold", "temp", "cold", msg);
  }

  const nh3Max = guidance.nh3_max_ppm;
  if (reading.nh3 != null && reading.nh3 > nh3Max) {
    const crit = reading.nh3 > 2 * nh3Max;
    out.nh3 = crit ? "crit" : "hot";
    out.problems.push(`الأمونيا ${fmt(reading.nh3)} ppm فوق الحد ${fmt(nh3Max, 0)}`);
    out.level = crit ? "critical" : out.level === "normal" ? "air" : out.level;
  }
  const co2Max = guidance.co2_max_ppm;
  if (reading.co2 != null && reading.co2 > co2Max) {
    out.co2 = "hot";
    out.problems.push(`CO₂ ${fmt(reading.co2, 0)} ppm فوق الحد ${fmt(co2Max, 0)}`);
    if (out.level === "normal") out.level = "air";
  }
  // humidity for the flock's age, like the gateway ([H] p. 29, p. 33, Table 6.1)
  const [lo, hi] = guidance.rh_acceptable_pct_for_age || [];
  if (reading.rh != null) {
    let msg = null;
    if (lo != null && reading.rh < lo) msg = `الرطوبة ${fmt(reading.rh, 0)}%، أقل من ${fmt(lo, 0)}% المناسبة لعمر الفوج`;
    else if (hi != null && reading.rh > hi) msg = `الرطوبة ${fmt(reading.rh, 0)}%، أعلى من ${fmt(hi, 0)}% المناسبة لعمر الفوج`;
    else if (reading.temp != null && reading.temp > RH_HOT_C && reading.rh < RH_HOT_MIN)
      msg = `الرطوبة ${fmt(reading.rh, 0)}% مع حرارة فوق ${RH_HOT_C} °م: الجو جاف جداً`;
    if (msg) {
      out.rh = "hot";
      out.problems.push(msg);
      if (out.level === "normal") out.level = "air";
    }
  }
  return out;
}

function set(out, level, key, tone, msg) {
  out.level = level;
  out[key] = tone;
  out.problems.push(msg);
}

/** Levels that need someone to look: everything except normal. */
export function needsAttention(level) {
  return level !== "normal";
}

/**
 * Water drunk between two times, from the tank level, computed exactly like
 * water_consumed() in the gateway: consumption = start + refills − end. A fall of
 * at least 0.2 L below the last accepted level counts, a rise above 0.5 L is a
 * refill, anything smaller is sensor noise. Faulty readings (ok=false) are skipped.
 * The overview uses the gateway's own figure from /water; this is for the tank
 * rate and for an older gateway without /water.
 */
export function waterUsed(history, from, to = serverNow()) {
  let used = 0, ref = null, n = 0;
  for (const r of history) {
    if (!r.ok || r.time < from || r.time > to || r.tank_l == null) continue;
    n++;
    if (ref == null) ref = r.tank_l;
    else if (r.tank_l > ref + TANK_REFILL_L) ref = r.tank_l;
    else if (ref - r.tank_l >= TANK_DEADBAND_L) { used += ref - r.tank_l; ref = r.tank_l; }
  }
  return n >= 2 ? used : null;
}

/**
 * Water today, and the same hours yesterday for comparison. Only used when the
 * gateway has no /water. drop is the fraction less than yesterday (0.14 = 14 %
 * less); alert is true when it passes guidance.water_drop_alert_fraction.
 */
export function waterToday(history, guidance, now = serverNow()) {
  const midnight = farmMidnight(now);
  const today = waterUsed(history, midnight, now);
  const day = 24 * 3600 * 1000;
  const yesterday = waterUsed(history, new Date(midnight - day), new Date(now - day));
  let drop = null;
  if (today != null && yesterday) drop = (yesterday - today) / yesterday;
  const limit = guidance ? guidance.water_drop_alert_fraction : 0.1;
  return { today, yesterday, drop, alert: drop != null && drop > limit };
}

/** Hours of water left in the tank at the rate of the last 2 hours, or null. */
export function tankHoursLeft(history, now = serverNow()) {
  const last = history[history.length - 1];
  if (!last || last.tank_l == null) return null;
  // divide by the hours the readings really cover (after a start, a reset or a gap that is
  // less than 2 h; dividing by 2 h made «يكفي ≈ 46 يوم» out of 6 minutes of data)
  const since = new Date(now - 2 * 3600 * 1000);
  const first = history.find(r => r.time >= since && r.tank_l != null);
  if (!first) return null;
  const hours = (last.time - first.time) / 3600000;
  if (hours < 0.5) return null;          // too little data to judge
  const used = waterUsed(history, since, now);
  if (!used) return null;
  return last.tank_l / (used / hours);
}

/** ↑ / ↓ / → comparing a value with about an hour ago. */
export function trend(history, key, now = serverNow(), threshold = 0.5) {
  const last = history[history.length - 1];
  const hourAgo = new Date(now - 3600 * 1000);
  const then = [...history].reverse().find(r => r.ok && r.time <= hourAgo && r[key] != null);
  if (!last || !last.ok || !then || last[key] == null) return "";
  const d = last[key] - then[key];
  return d > threshold ? "↑" : d < -threshold ? "↓" : "→";
}

function fmt(v, digits = 1) {
  return Number(v).toLocaleString("en-US", { maximumFractionDigits: digits, minimumFractionDigits: digits });
}
