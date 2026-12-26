// 24-hour charts on the overview page (#25). Two views:
//  - «كل الأقسام» (default): one small chart per measurement, every section a coloured
//    line on it, so all the sensors of all the sections are seen at once and compared;
//  - «قسم واحد»: the same charts, all the measurements, for the section picked.
// Data comes from state.history (GET /readings/{section}?hours=48,
// kept fresh by app.js); targets and limits from GET /guidance.
//
// The charts are created once and updated in place on every refresh, so they do
// not flicker or lose the selected tab.

import { serverNow } from "../api.js";
import { clock, esc, num } from "../format.js";

// storage can be blocked (private mode, cookies off): then the choices just aren't remembered
const ls = { get(k) { try { return localStorage.getItem(k); } catch { return null; } }, set(k, v) { try { localStorage.setItem(k, v); } catch { /* not kept */ } } };
let HOURS = [1, 6, 24].includes(+ls.get("fg.chartHours")) ? +ls.get("fg.chartHours") : 24;
const RANGE_LABEL = { 1: "آخر ساعة", 6: "آخر 6 ساعات", 24: "آخر 24 ساعة" };
const MAX_POINTS = 720;   // one point every 2 min over 24 h is plenty for a phone screen
const GAP_S = 180;        // no reading for longer than this (a silent node) leaves a gap in the line

const COLORS = {
  line: "#0f7c86",
  lineFill: "rgba(15, 124, 134, .08)",
  target: "#52514e",
  band: "rgba(12, 163, 12, .10)",
  bandEdge: "rgba(12, 163, 12, .35)",
  limit: "#eb6834",
  grid: "#e6e8e3",
  tick: "#7a7975",
};

// What each tab draws. refs() returns the reference lines for the current guidance.
const METRICS = {
  temp: {
    label: "الحرارة", unit: "°م", key: "temp", digits: 1,
    refs: g => g ? [
      { label: `نطاق الراحة ${num(g.normal_band_c[0])}–${num(g.normal_band_c[1])}`, band: g.normal_band_c },
      { label: `الهدف ${num(g.target_temp_c)} °م`, value: g.target_temp_c, color: COLORS.target },
    ] : [],
  },
  rh: {
    label: "الرطوبة", unit: "%", key: "rh", digits: 0,
    // 70 % is the limit for automatic misting (category A); the ESP32's hard limit is 80 %.
    refs: g => g ? [{ label: `لا رذاذ تلقائي فوق ${num(g.mist_allowed_below_rh, 0)}%`, value: g.mist_allowed_below_rh, color: COLORS.limit }] : [],
  },
  co2: {
    label: "CO₂", unit: "ppm", key: "co2", digits: 0,
    refs: g => g ? [{ label: `الحد ${num(g.co2_max_ppm, 0)} ppm`, value: g.co2_max_ppm, color: COLORS.limit }] : [],
  },
  nh3: {
    label: "الأمونيا", unit: "ppm", key: "nh3", digits: 1,
    refs: g => g ? [{ label: `الحد ${num(g.nh3_max_ppm, 0)} ppm`, value: g.nh3_max_ppm, color: COLORS.limit }] : [],
  },
  tank: {
    label: "الخزان", unit: "لتر", key: "tank_l", digits: 1,
    refs: () => [],
  },
};

// one colour per section, readable on white and different for colour-blind eyes
const SECTION_COLORS = ["#0f7c86", "#d9822b", "#7b4fb3", "#2a78d6", "#c2185b", "#5b8c00"];
const secColor = (ids, id) => SECTION_COLORS[ids.indexOf(id) % SECTION_COLORS.length];

let root = null;
let section = null;
let lastState = null;
let view = ls.get("fg.chartView") || "all";   // "all" | "one"
let focus = null;            // a section picked on a card: the other lines fade
const hiddenSecs = new Set(); // sections switched off in the legend
const small = {};            // metric -> Chart, for the all-measurements grid

// Tooltip for the grid: the nearest reading of EVERY section at the pointer's time
// (sections report at slightly different seconds, so Chart.js' "index" mode can't line them up).
function registerMode() {
  if (!window.Chart || Chart.Interaction.modes.everySection) return;
  Chart.Interaction.modes.everySection = (ch, e) => {
    const pos = Chart.helpers.getRelativePosition(e, ch);
    const items = [];
    ch.data.datasets.forEach((ds, i) => {
      if (!ds.section) return;
      const meta = ch.getDatasetMeta(i);
      if (meta.hidden || !ch.isDatasetVisible(i)) return;
      let best = null, bd = Infinity;
      meta.data.forEach((el, j) => {
        if (ds.data[j].y == null) return;
        const d = Math.abs(el.x - pos.x);
        if (d < bd) { bd = d; best = { element: el, datasetIndex: i, index: j }; }
      });
      if (best && bd < 24) items.push(best);
    });
    return items;
  };
}

/** Build the card once. */
export function mount(el) {
  root = el;
  root.innerHTML = `
    <article class="card chart-card">
      <header class="chart-head">
        <div>
          <h2 id="chTitle">آخر 24 ساعة</h2>
          <p class="hint" id="chHint"></p>
        </div>
        <div class="chart-tools">
          <div class="seg" id="chRange" role="tablist" aria-label="المدة">
            <button type="button" role="tab" data-hours="1">ساعة</button>
            <button type="button" role="tab" data-hours="6">6 ساعات</button>
            <button type="button" role="tab" data-hours="24">24 ساعة</button>
          </div>
          <div class="seg" id="chView" role="tablist" aria-label="طريقة العرض">
            <button type="button" role="tab" data-view="all">كل الأقسام</button>
            <button type="button" role="tab" data-view="one">قسم واحد</button>
          </div>
          <div class="seg" id="chSections" role="tablist" aria-label="القسم"></div>
        </div>
      </header>
      <div id="chAll" class="chart-grid">
        <ul class="legend sec-legend" id="chSecLegend"></ul>
        ${Object.entries(METRICS).map(([k, m]) => `
          <section class="mini-chart" data-mini="${k}">
            <header><h3>${m.label} <small>${m.unit}</small></h3><span class="mini-now" data-now="${k}"></span></header>
            <div class="mini-box"><canvas data-canvas="${k}" aria-label="${m.label}، كل الأقسام"></canvas></div>
            <ul class="legend mini-refs" data-refs="${k}"></ul>
          </section>`).join("")}
      </div>
    </article>`;

  root.querySelector("#chView").addEventListener("click", e => {
    const b = e.target.closest("[data-view]");
    if (!b) return;
    view = b.dataset.view;
    ls.set("fg.chartView", view);
    redraw();
  });
  root.querySelector("#chRange").addEventListener("click", e => {
    const b = e.target.closest("[data-hours]");
    if (!b) return;
    HOURS = +b.dataset.hours;
    ls.set("fg.chartHours", HOURS);
    redraw();
  });
  root.querySelector("#chSecLegend").addEventListener("click", e => {
    const b = e.target.closest("[data-sec]");
    if (!b) return;
    const id = b.dataset.sec;
    if (hiddenSecs.has(id)) hiddenSecs.delete(id); else hiddenSecs.add(id);
    redraw();
  });

  root.querySelector("#chSections").addEventListener("click", e => {
    const b = e.target.closest("[data-section]");
    if (b) select(b.dataset.section);
  });

  if (!window.Chart) {
    root.querySelector("#chAll").innerHTML = `<div class="chart-empty">تعذّر تحميل Chart.js (vendor/chart.umd.min.js).</div>`;
    return;
  }
  Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
  Chart.defaults.color = COLORS.tick;
  registerMode();
  for (const k of Object.keys(METRICS)) { small[k]?.destroy(); small[k] = makeSmall(k); }   // a re-mount frees the old charts

}

/** A section card was clicked: in the grid, bring its lines forward; in «قسم واحد», show it. */
export function select(id) {
  section = String(id);
  focus = view === "all" ? (focus === section ? null : section) : null;
  hiddenSecs.delete(section);
  redraw();
  root?.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function makeSmall(k) {
  const m = METRICS[k];
  return new Chart(root.querySelector(`[data-canvas="${k}"]`), {
    type: "line",
    data: { datasets: [] },
    options: {
      animation: false,
      maintainAspectRatio: false,
      parsing: false,
      normalized: true,
      interaction: { mode: "everySection", intersect: false },
      scales: {
        x: {
          type: "linear",
          grid: { color: COLORS.grid },
          ticks: { stepSize: 6 * 3600_000, maxRotation: 0, callback: v => clock(new Date(v)), font: { size: 11 } },
        },
        y: { grid: { color: COLORS.grid }, grace: "8%", ticks: { font: { size: 11 }, maxTicksLimit: 5 } },
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          rtl: true,
          callbacks: {
            title: items => items.length ? clock(new Date(items[0].parsed.x)) : "",
            label: item => view === "one" ? `${m.label}: ${num(item.parsed.y, m.digits)} ${m.unit}`
              : `القسم ${item.dataset.section}: ${num(item.parsed.y, m.digits)} ${m.unit}`,
            labelColor: item => ({ borderColor: item.dataset.borderColor, backgroundColor: item.dataset.borderColor }),
          },
        },
      },
    },
  });
}

/** Called on every refresh with the shared app state. */
export function update(state) {
  lastState = state;
  const ids = Object.keys(state.history);
  if (!section || !ids.includes(section)) section = ids[0] ?? null;
  redraw();
}

function redraw() {
  if (!root || !lastState) return;
  const state = lastState;
  root.querySelectorAll("#chView [data-view]").forEach(b => b.setAttribute("aria-selected", b.dataset.view === view));
  root.querySelectorAll("#chRange [data-hours]").forEach(b => b.setAttribute("aria-selected", +b.dataset.hours === HOURS));
  for (const ch of Object.values(small)) ch.options.scales.x.ticks.stepSize = HOURS === 24 ? 6 * 3600_000 : HOURS === 6 ? 2 * 3600_000 : 15 * 60_000;
  root.querySelector("#chSections").hidden = view !== "one";
  redrawAll(state);
}

/** Keep at most MAX_POINTS points, evenly spaced, always including the last one. */
/** Points for one measurement. A faulty reading (ok=false) can carry an
 *  impossible value (0, −40) that would stretch the axis, so it becomes a gap
 *  (y: null); so does a stretch with no readings at all. */
function withGaps(rows, key) {
  const out = [];
  let prev = null;
  for (const r of rows) {
    if (prev && r.ts - prev.ts > GAP_S) out.push({ x: (prev.ts + 60) * 1000, y: null });
    out.push({ x: r.ts * 1000, y: r.ok ? r[key] : null });
    prev = r;
  }
  return out;
}

/** At most MAX_POINTS points; a gap anywhere in a thinned stretch is kept. */
function thin(points) {
  if (points.length <= MAX_POINTS) return points;
  const step = points.length / MAX_POINTS;
  const out = [];
  for (let i = 0; i < MAX_POINTS - 1; i++) {
    const a = Math.floor(i * step), b = Math.floor((i + 1) * step);
    const gap = points.slice(a, b).find(p => p.y == null);
    out.push(gap || points[a]);
  }
  out.push(points[points.length - 1]);
  return out;
}


/** Every measurement at once. «كل الأقسام»: a line per section; «قسم واحد»: the chosen section. */
function redrawAll(state) {
  const g = state.guidance;
  const allIds = Object.keys(state.history);
  const one = view === "one";
  const ids = one ? (section ? [section] : []) : allIds;
  const now = serverNow().getTime();
  const from = now - HOURS * 3600_000;
  root.querySelector("#chSections").innerHTML = allIds.map(id =>
    `<button type="button" role="tab" data-section="${esc(id)}" aria-selected="${id === section}">القسم ${esc(id)}</button>`).join("");
  root.querySelector("#chSecLegend").hidden = one;
  root.querySelector("#chTitle").textContent = one ? `القسم ${section ?? ""} · ${RANGE_LABEL[HOURS]}` : `كل الأقسام · ${RANGE_LABEL[HOURS]}`;
  root.querySelector("#chHint").textContent = one
    ? "كل حساسات القسم معاً. اختر قسماً آخر من الأعلى، أو اضغط على بطاقته."
    : focus
      ? `القسم ${focus} في الواجهة. اضغط على بطاقته مرة أخرى لإظهار كل الأقسام.`
      : (matchMedia("(hover: hover)").matches ? "مرّر المؤشر على" : "المس") + " أي رسم لترى قيم كل الأقسام في الوقت نفسه. اضغط على اسم قسم لإخفائه أو إظهاره.";

  root.querySelector("#chSecLegend").innerHTML = ids.map(id => `
    <li><button type="button" class="sec-key ${hiddenSecs.has(id) ? "off" : ""}" data-sec="${esc(id)}" aria-pressed="${!hiddenSecs.has(id)}">
      <i style="--c:${secColor(allIds, id)}"></i>القسم ${esc(id)}</button></li>`).join("");

  for (const [k, m] of Object.entries(METRICS)) {
    const box = root.querySelector(`[data-mini="${k}"]`);
    const series = ids.map(id => ({
      id,
      points: thin(withGaps((state.history[id] || []).filter(r => r.ts * 1000 >= from && r[m.key] != null), m.key)),
    }));
    const any = series.some(s => s.points.some(p => p.y != null));
    box.classList.toggle("empty", !any);
    // the latest value of each section, side by side
    root.querySelector(`[data-now="${k}"]`).innerHTML = series.map(s => {
      const good = s.points.filter(p => p.y != null);
      const last = good[good.length - 1];
      if (!last || (!one && hiddenSecs.has(s.id))) return "";
      const now = `<b style="--c:${secColor(allIds, s.id)}" title="القسم ${esc(s.id)}">${num(last.y, m.digits)}</b>`;
      if (!one || good.length < 2) return now;
      const ys = good.map(p => p.y);
      return `<span class="muted small">أدنى ${num(Math.min(...ys), m.digits)} · أعلى ${num(Math.max(...ys), m.digits)}</span>${now}`;
    }).join("");
    const refs = m.refs(g);
    root.querySelector(`[data-refs="${k}"]`).innerHTML = refs.map(r => r.band
      ? `<li><i class="sw band"></i>${esc(r.label)}</li>`
      : `<li><i class="sw dash" style="--c:${r.color}"></i>${esc(r.label)}</li>`).join("");

    const ch = small[k];
    if (!ch) continue;
    const flat = v => [{ x: from, y: v }, { x: now, y: v }];
    const datasets = [];
    for (const r of refs) {
      if (r.band) {
        datasets.push(
          { data: flat(r.band[0]), borderColor: COLORS.bandEdge, borderWidth: 1, pointRadius: 0, fill: false },
          { data: flat(r.band[1]), borderColor: COLORS.bandEdge, borderWidth: 1, pointRadius: 0, fill: "-1", backgroundColor: COLORS.band },
        );
      } else {
        datasets.push({ data: flat(r.value), borderColor: r.color, borderWidth: 1.2, borderDash: [6, 5], pointRadius: 0, fill: false });
      }
    }
    for (const s of series) {
      const c = secColor(allIds, s.id);
      const faded = !one && focus && focus !== s.id;
      datasets.push({
        section: s.id,
        data: s.points,
        borderColor: faded ? c + "40" : c,
        borderWidth: focus === s.id ? 3 : 2,
        pointRadius: 0,
        pointHoverRadius: 4,
        pointHoverBackgroundColor: c,
        tension: 0.25,
        spanGaps: false,
        fill: one ? "origin" : false,
        backgroundColor: c + "14",
        hidden: !one && hiddenSecs.has(s.id),
        order: focus === s.id ? -1 : 0,
      });
    }
    ch.data.datasets = datasets;
    ch.options.scales.x.min = from;
    ch.options.scales.x.max = now;
    ch.options.scales.y.beginAtZero = k === "tank";
    ch.update("none");
  }
}
