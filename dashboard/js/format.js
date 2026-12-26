// Small formatting helpers shared by all pages.

import { serverNow, farmOffset } from "./api.js";

const DAY_MS = 86_400_000;
/** The farm's local date and time parts of a moment (the gateway's time zone; the phone's until known). */
export function farmParts(d) {
  const off = farmOffset();
  if (off == null) return { y: d.getFullYear(), mo: d.getMonth() + 1, d: d.getDate(), h: d.getHours(), mi: d.getMinutes() };
  const s = new Date(d.getTime() + off * 60_000);
  return { y: s.getUTCFullYear(), mo: s.getUTCMonth() + 1, d: s.getUTCDate(), h: s.getUTCHours(), mi: s.getUTCMinutes() };
}
/** Midnight at the farm, as a moment, for the day `now` is in (plus `days`). */
export function farmMidnight(now = serverNow(), days = 0) {
  const off = farmOffset();
  if (off == null) { const m = new Date(now); m.setHours(0, 0, 0, 0); m.setDate(m.getDate() + days); return m; }
  const s = now.getTime() + off * 60_000;
  return new Date(Math.floor(s / DAY_MS) * DAY_MS - off * 60_000 + days * DAY_MS);
}
/** "2026-12-22" at the farm. */
export function farmDay(d = serverNow()) {
  const p = farmParts(d), z = n => String(n).padStart(2, "0");
  return `${p.y}-${z(p.mo)}-${z(p.d)}`;
}

/** One date format on every page: "22/12/2026 16:22" (day/month/year, 24-hour), from a Date or seconds. */
export function stamp(t, withTime = true) {
  if (t == null || t === "") return "—";
  const d = t instanceof Date ? t : new Date(typeof t === "number" ? t * 1000 : t);
  if (Number.isNaN(d.getTime())) return "—";
  const p = n => String(n).padStart(2, "0"), f = farmParts(d);
  const day = `${p(f.d)}/${p(f.mo)}/${f.y}`;
  return withTime ? `${day} ${p(f.h)}:${p(f.mi)}` : day;
}

/** "16:05" at the farm. */
export function clock(date) {
  if (!date || Number.isNaN(date.getTime?.())) return "—";
  const f = farmParts(date), p = n => String(n).padStart(2, "0");
  return `${p(f.h)}:${p(f.mi)}`;
}

/** "قبل 12 ث" / "قبل 3 د" / "قبل 2 س". Measured on the gateway's clock. */
export function ago(date, now = serverNow()) {
  if (!date) return "—";
  const s = Math.max(0, Math.round((now - date) / 1000));
  if (s < 10) return "الآن";
  if (s < 60) return `قبل ${s} ث`;
  if (s < 3600) return `قبل ${Math.round(s / 60)} د`;
  return `قبل ${Math.round(s / 3600)} س`;
}

/** Number with fixed decimals, or a dash when missing. Western digits, like the design. */
export function num(v, digits = 1) {
  const n = Number(v);
  if (v === null || v === undefined || v === "" || !Number.isFinite(n)) return "—";
  return n.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

/** Escape text before putting it into innerHTML. */
export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
