// Small shared pieces for a calmer, consistent dashboard: an info tip ("؟") that keeps
// long explanations out of the way, device icons, and one empty-state style.

import { esc } from "./format.js";

/** A small "؟" button; the explanation shows on hover or keyboard focus. */
export function tip(text) {
  return `<button type="button" class="tip" aria-label="${esc(text)}" data-tip="${esc(text)}">؟</button>`;
}

// One family of icons: 24 px grid, 2 px rounded strokes, no fills, so they sit with the text at
// the same weight. In headings and alert strips they sit in a soft tinted tile (style.css .ico-tile).
const PATHS = {
  fan: '<circle cx="12" cy="12" r="1.6"/><path d="M12 10.4c-.6-2.6-.1-5.6 2.2-6.9 2.3-1.2 4.4 1.3 2.9 3.5-1.1 1.6-3.1 2.6-5.1 3.4"/><path d="M13.6 12c2.6-.6 5.6-.1 6.9 2.2 1.2 2.3-1.3 4.4-3.5 2.9-1.6-1.1-2.6-3.1-3.4-5.1"/><path d="M12 13.6c.6 2.6.1 5.6-2.2 6.9-2.3 1.2-4.4-1.3-2.9-3.5 1.1-1.6 3.1-2.6 5.1-3.4"/><path d="M10.4 12c-2.6.6-5.6.1-6.9-2.2-1.2-2.3 1.3-4.4 3.5-2.9 1.6 1.1 2.6 3.1 3.4 5.1"/>',
  curtain: '<path d="M3 4h18"/><path d="M5 4v16M19 4v16"/><path d="M5 4c2.5 3 3.5 6 3.5 9S7.5 18 5 20"/><path d="M19 4c-2.5 3-3.5 6-3.5 9s1 5 3.5 7"/>',
  heater: '<path d="M12 21c-3.6 0-6-2.5-6-5.8 0-2.6 1.5-4.4 3-6 .4 1.6 1.3 2.6 2.4 3 .2-3.2 1.4-6.1 4-8.2.3 2.9 2.6 4.6 2.6 8.7C18 18.2 15.6 21 12 21Z"/><path d="M12 21c-1.4 0-2.4-1-2.4-2.4 0-1.6 1.3-2.5 2.4-3.8 1.1 1.3 2.4 2.2 2.4 3.8 0 1.4-1 2.4-2.4 2.4Z"/>',
  mist: '<path d="M8 4h5v4H8z"/><path d="M10.5 8v3"/><path d="M8 11h5a3 3 0 0 1 3 3v6H5v-6a3 3 0 0 1 3-3Z"/><path d="M17 5.5h1M19.5 4v.01M19.5 7v.01M21 5.5v.01"/>',
  alarm: '<path d="M7 18v-5a5 5 0 0 1 10 0v5"/><path d="M5 21h14v-3H5z"/><path d="M12 2v2M4.2 5.2l1.4 1.4M19.8 5.2l-1.4 1.4M2 11h2M20 11h2"/>',
  water: '<path d="M12 3.5c3 3.6 6 7 6 10.5a6 6 0 0 1-12 0c0-3.5 3-6.9 6-10.5Z"/><path d="M9 14.5a3 3 0 0 0 3 3"/>',
  task: '<rect x="5" y="4" width="14" height="17" rx="2.5"/><path d="M9 4V3h6v1"/><path d="M9 12l2 2 4-4.5"/><path d="M9 17.5h6"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 7.6v.4"/>',
  moon: '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
  check: '<circle cx="12" cy="12" r="9"/><path d="M8 12.3l2.7 2.7L16.2 9.5"/>',
  bell: '<path d="M6 16.5V11a6 6 0 1 1 12 0v5.5l1.5 2h-15Z"/><path d="M10 21h4"/>',
  wifi: '<path d="M2.5 8.8a14 14 0 0 1 19 0"/><path d="M5.5 12.3a9.5 9.5 0 0 1 13 0"/><path d="M8.7 15.7a5 5 0 0 1 6.6 0"/><path d="M12 19.5v.01"/><path d="M3 3l18 18"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',
  spark: '<path d="M12 3.5l1.7 4.6 4.6 1.7-4.6 1.7L12 16.1l-1.7-4.6-4.6-1.7 4.6-1.7Z"/><path d="M18.5 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8Z"/><path d="M5.5 15.5v3M4 17h3"/>',
  thermo: '<path d="M14 14.8V5a2 2 0 0 0-4 0v9.8a4 4 0 1 0 4 0Z"/><path d="M12 9v7"/>',
  wind: '<path d="M3 8h10.5a2.5 2.5 0 1 0-2.5-2.5"/><path d="M3 12h15a3 3 0 1 1-3 3"/><path d="M3 16h7"/>',
  scale: '<path d="M6.5 9h11l1.6 10.5a1 1 0 0 1-1 1.1H5.9a1 1 0 0 1-1-1.1z"/><circle cx="12" cy="5.2" r="2"/><path d="M12 7.2V9"/><path d="M12 15.5l2.2-2.2"/><path d="M9 15.5a3 3 0 0 1 6 0"/>',
  sliders: '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
  chat: '<path d="M4 5.5h16v10H9l-5 4v-14Z"/><path d="M8 9.5h8M8 12.5h5"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0"/><path d="M12 17.5V21M9 21h6"/>',
  chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  eye: '<path d="M2.5 12s3.5-6.5 9.5-6.5 9.5 6.5 9.5 6.5-3.5 6.5-9.5 6.5S2.5 12 2.5 12Z"/><circle cx="12" cy="12" r="3"/>',
  alert: '<path d="M10.3 4.2 2.6 18a2 2 0 0 0 1.7 3h15.4a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0Z"/><path d="M12 9.5v4"/><path d="M12 17.2v.01"/>',
};

/** An inline line icon: icon("fan"). */
export function icon(name, cls = "") {
  return `<svg class="ico ${cls}" viewBox="0 0 24 24" aria-hidden="true">${PATHS[name] || PATHS.alert}</svg>`;
}

/** The icon for a section's first problem: temperature, air, humidity or a sensor. */
export function problemIcon(text = "", level = "") {
  if (level === "stale" || level === "fault") return "wifi";
  if (/الحرارة|°|حار|بارد|برد/.test(text)) return "thermo";
  if (/الأمونيا|CO|NH|هواء|التهوية/.test(text)) return "wind";
  if (/الرطوبة/.test(text)) return "water";
  return "alert";
}

/** One empty state: an icon, a short line, and an optional quieter line. */
export function empty(name, text, sub = "") {
  return `<div class="empty">${icon(name)}<div><b>${esc(text)}</b>${sub ? `<small>${esc(sub)}</small>` : ""}</div></div>`;
}

/** Grey placeholder shapes while a part loads (instead of «جارٍ التحميل…»).
 *  kind: hero | tiles | list | table | card */
export function skeleton(kind = "card", n = 3) {
  const bar = (w, h = 14) => `<i class="sk-line" style="width:${w}%;height:${h}px"></i>`;
  const box = inner => `<div class="sk-card" aria-hidden="true">${inner}</div>`;
  const label = `<span class="sr-only">جارٍ التحميل</span>`;
  if (kind === "hero") return box(`${bar(55, 22)}${bar(85)}${bar(70)}`) + label;
  if (kind === "tiles") return `<div class="grid tiles">${Array.from({ length: n }, () => box(`${bar(40, 18)}${bar(30, 40)}${bar(90)}${bar(90)}${bar(90)}`)).join("")}</div>`;
  if (kind === "list") return Array.from({ length: n }, () => box(`${bar(75, 18)}${bar(45)}`)).join("") + label;
  if (kind === "table") return box(Array.from({ length: n * 2 }, (_, i) => bar(i % 2 ? 60 : 92)).join("")) + label;
  return box(`${bar(50, 18)}${bar(90)}${bar(80)}`) + label;
}
