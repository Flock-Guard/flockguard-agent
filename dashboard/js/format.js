// Small formatting helpers shared by all pages.

import { serverNow } from "./api.js";

const timeFmt = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });

/** 14:05 */
export function clock(date) {
  return date ? timeFmt.format(date) : "—";
}

/** "قبل 12 ث" / "قبل 3 د" / "قبل 2 س". Measured on the gateway's clock. */
export function ago(date, now = serverNow()) {
  if (!date) return "—";
  const s = Math.max(0, Math.round((now - date) / 1000));
  if (s < 60) return `قبل ${s} ث`;
  if (s < 3600) return `قبل ${Math.round(s / 60)} د`;
  return `قبل ${Math.round(s / 3600)} س`;
}

/** Number with fixed decimals, or a dash when missing. Western digits, like the design. */
export function num(v, digits = 1) {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return Number(v).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

/** Escape text before putting it into innerHTML. */
export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
