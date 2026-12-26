// «الأثر»: the proposal's impact measures (Table 11) for this flock, exactly as GET /impact returns
// them. Nothing here is estimated or extrapolated: a measure the gateway has no data for says so
// and tells the person where to enter it. Owner and platform admin only (the portal gives the
// worker 404, like /llm).

import * as api from "../api.js";
import { esc, num } from "../format.js";
import { tip, icon, empty, skeleton } from "../bits.js";
import { CATEGORY, countAr, NOUN } from "../labels.js";

const RANGES = [7, 14, 30];
const FULL_DAY_H = 12;        // a day with fewer measured hours is «قياس ناقص»: few hours outside may mean few hours measured
const RELOAD_MS = 5 * 60_000;
const C = { primary: "#0f7c86", hot: "#d9622b", grey: "#c4cac2", ink: "#5b6266", past: "#8a8f88" };
const FUEL = { diesel_l: "لتر مازوت", coal_kg: "كغ فحم", gas_kg: "كغ غاز", wood_kg: "كغ حطب", other: "وقود آخر" };

// what the gateway could not measure yet, in plain words, with where to enter it
const MISSING = [
  [/^mortality/i, "النفوق: سجّل عدد الطيور النافقة كل يوم من «سجل الفوج»."],
  [/^night visits/i, "زيارات الليل: سجّلها من «سجل الفوج» (زر «زرت المدجنة الليلة»)، أو أرسل «زيارة» على تيليجرام."],
  [/^electricity and fuel/i, "الكهرباء والوقود: سجّلها من «سجل الفوج» تحت «طاقة الفوج»."],
  [/^body weight/i, "وزن عيّنة: زِن عيّنة من الطيور من «سجل الفوج» ← «وزن عيّنة»."],
];

let days = 14, data = null, err = "", loadedAt = 0, busy = false, drawnKey = "";
let root = null;
const charts = {};

export function render(el, state) {
  root = el;
  if (!busy && Date.now() - loadedAt > RELOAD_MS) load();
  draw();
}

/** «آخر 7 أيام» / «آخر 14 يوماً» / «آخر 30 يوماً» (Arabic counted nouns: 3–10 take the plural). */
const rangeName = n => `آخر ${n} ${n >= 3 && n <= 10 ? "أيام" : "يوماً"}`;

let loadSeq = 0;
async function load() {
  const my = ++loadSeq;
  busy = true; loadedAt = Date.now();
  try {
    const d = await api.getImpact(days);
    if (my !== loadSeq) return;       // the range changed while this was loading
    data = d;
    err = data ? "" : "نظام المدجنة نسخة أقدم لا تدعم صفحة الأثر.";
  } catch (e) {
    if (my !== loadSeq) return;
    err = e.message;
  } finally {
    if (my === loadSeq) { busy = false; draw(); }
  }
}

function draw() {
  if (!root) return;
  const key = JSON.stringify([days, data, err]);
  if (key === drawnKey && root.querySelector(".impact-page")) return;   // the app re-renders every 30 s: keep the charts
  drawnKey = key;
  for (const k of Object.keys(charts)) { charts[k].destroy(); delete charts[k]; }

  const head = `
    <p class="page-lead">هذه أرقام هذا الفوج كما قاسها النظام أو أدخلها الناس. لا ندّعي تحسّناً قبل مقارنتها بأفواج سابقة.</p>
    <div class="range-row" role="group" aria-label="المدة">
      ${RANGES.map(n => `<button type="button" class="chip-btn${n === days ? " on" : ""}" data-days="${n}" aria-pressed="${n === days}">${rangeName(n)}</button>`).join("")}
    </div>`;
  if (!data) {
    root.innerHTML = `<div class="impact-page stack">${head}<div class="card">${err ? empty("chart", err) : skeleton("card")}</div></div>`;
    wire();
    return;
  }
  const d = data;
  root.innerHTML = `<div class="impact-page stack">
    ${head}
    <p class="hint">${rangeText(d)} · عمر الفوج اليوم ${countAr(d.age_days, NOUN.day)}</p>
    <div class="impact-tiles">${tiles(d)}</div>

    <section class="card">
      <h2>${icon("thermo")}ساعات خارج الحرارة المناسبة ${tip(`ساعات اليوم التي كانت فيها حرارة القسم أبعد من ${num(d.temperature?.band_c)} °م عن الحرارة المطلوبة لعمر الفوج. العمود: متوسط الأقسام. الخط: أسوأ قسم.`)}</h2>
      ${tempBlock(d)}
    </section>

    <div class="impact-cols">
      <section class="card">
        <h2>${icon("scale")}الوزن مقابل المعتاد لهذا العمر</h2>
        ${weightBlock(d)}
      </section>
      <section class="card">
        <h2>${icon("alert")}النفوق</h2>
        ${deathBlock(d)}
      </section>
    </div>

    <div class="impact-cols">
      <section class="card">
        <h2>${icon("heater")}الطاقة وزيارات الليل</h2>
        ${energyBlock(d)}
      </section>
      <section class="card">
        <h2>${icon("task")}ما فعله النظام ${tip("تلقائياً: ينفّذه النظام ضمن حدود الأمان. بعد فحص الشروط: بشروط تُفحص أولاً. بعد موافقتك: ينتظر موافقة المالك. منعته القواعد: رفضته قواعد الأمان.")}</h2>
        ${actionsBlock(d)}
      </section>
    </div>

    ${missingBlock(d)}
  </div>`;
  wire();
  drawCharts(d);
}

function wire() {
  root.querySelectorAll("[data-days]").forEach(b => b.addEventListener("click", () => {
    const n = Number(b.dataset.days);
    if (n === days && data) return;
    days = n; data = null; err = ""; drawnKey = "";
    draw();
    load();
  }));
}

// ---------- the tiles ----------
function tile(label, value, unit, sub, help) {
  return `<div class="impact-tile"><span>${esc(label)}${help ? " " + tip(help) : ""}</span>
    <b>${value}${unit ? `<small> ${esc(unit)}</small>` : ""}</b>${sub ? `<small>${sub}</small>` : ""}</div>`;
}

const measuredDays = d => (d.temperature?.daily || []).filter(x => x.hours_measured > 0);

function tiles(d) {
  const out = [];
  // temperature: the gateway's daily numbers, averaged over FULL days only. A few measured minutes with
  // nothing outside the band would read as «0.0 ساعة», a perfect day that was never measured.
  const all = measuredDays(d);
  const full = all.filter(x => x.hours_measured >= FULL_DAY_H);
  if (full.length) {
    const avg = full.reduce((a, x) => a + x.hours_outside, 0) / full.length;
    out.push(tile("ساعات خارج الحرارة المناسبة (متوسط يومي)", `<span class="num">${num(avg)}</span>`, "ساعة",
      `على ${countAr(full.length, NOUN.day)} قِيست كاملة`));
  } else if (all.length) {
    out.push(tile("ساعات خارج الحرارة المناسبة (متوسط يومي)", "—", "",
      `لا يوم كامل بعد: ${all.length === 1 ? "يوم واحد" : `${all.length} أيام`} بأقل من ${FULL_DAY_H} ساعة قياس`));
  } else out.push(tile("ساعات خارج الحرارة المناسبة (متوسط يومي)", "—", "", "لا قياسات بعد"));

  const r = d.response || {};
  out.push(r.count
    ? tile("زمن الاستجابة (الوسيط)", `<span class="num">${num(r.median_min)}</span>`, "دقيقة", `من ${countAr(r.count, NOUN.case_)}`,
      "الزمن من خروج القسم عن الحالة الطبيعية إلى أول إجراء من النظام.")
    : tile("زمن الاستجابة (الوسيط)", "—", "", "لا حالات في هذه المدة"));

  const m = d.mortality || {};
  const pastAvg = m.past_avg != null ? `متوسط الأفواج السابقة: <span class="num">${num(m.past_avg, 0)}</span>` : "لا أفواج سابقة مسجّلة";
  out.push(tile("النفوق في الفوج حتى الآن", `<span class="num">${num(m.flock || 0, 0)}</span>`, "طير",
    `${m.birds ? `<span class="num">${num(m.pct || 0, 2)}%</span> من ${num(m.birds, 0)} · ` : ""}${pastAvg}`));

  const s = lastSample(d);
  out.push(s
    ? tile("آخر وزن مقابل المعتاد", `<span class="num">${num(s.mean_g, 0)}</span>`, "غرام",
      s.target_g ? `المعتاد لهذا العمر <span class="num">${num(s.target_g, 0)}</span> غ · ${diffText(s)} · عمر ${countAr(s.age_days, NOUN.day)}` : `عمر ${countAr(s.age_days, NOUN.day)}`)
    : tile("آخر وزن مقابل المعتاد", "—", "", "لا عيّنة وزن بعد"));
  return out.join("");
}

function lastSample(d) {
  const list = d.weight?.samples || [];
  return list.length ? list[list.length - 1] : null;
}

function diffText(s) {
  const p = (s.mean_g - s.target_g) / s.target_g * 100;
  if (Math.abs(p) < 0.5) return "مطابق";
  return `${p < 0 ? "أقل" : "أعلى"} بـ <span class="num">${num(Math.abs(p), 0)}%</span>`;
}

// ---------- temperature ----------
function tempBlock(d) {
  if (!measuredDays(d).length) return empty("thermo", "لا قياسات حرارة في هذه المدة بعد", "تظهر الأعمدة بعد أن تصل قراءات الحساسات.");
  return `<div class="chart-box impact-chart"><canvas id="imTemp" aria-label="ساعات خارج الحرارة المناسبة لكل يوم"></canvas></div>
    <p class="chart-key"><i class="k-bar"></i>متوسط الأقسام <i class="k-line"></i>أسوأ قسم <i class="k-grey"></i>قياس ناقص (أقل من ${FULL_DAY_H} ساعة قياس)</p>`;
}

// ---------- weight ----------
function weightBlock(d) {
  const w = d.weight || {};
  const has = (w.samples || []).length;
  const src = w.source ? `<p class="hint" title="${esc(w.source)}">الخط المتقطع: الوزن المعتاد لهذا العمر في دليل التربية.</p>` : "";
  if (!(w.curve || []).length && !has) return empty("scale", "لا عيّنة وزن بعد", "زِن عيّنة من «سجل الفوج».");
  return `<div class="chart-box impact-chart"><canvas id="imWeight" aria-label="الوزن مقابل الوزن المعتاد لكل عمر"></canvas></div>
    <p class="chart-key"><i class="k-line past"></i>الوزن المعتاد لهذا العمر <i class="k-dot"></i>متوسط عيّنة</p>
    ${has ? "" : `<p class="hint">لا عيّنة وزن بعد في هذه المدة. زِن عيّنة من «سجل الفوج» لتظهر هنا.</p>`}${src}`;
}

// ---------- mortality ----------
function deathBlock(d) {
  const m = d.mortality || {};
  const daily = m.daily || [];
  const past = m.past || [];
  const chart = daily.length
    ? `<div class="chart-box impact-chart small"><canvas id="imDeaths" aria-label="النفوق اليومي"></canvas></div>`
    : empty("info", "لم يُسجَّل نفوق في هذه المدة", "إن مات طير فسجّله من «سجل الفوج».");
  const rows = [{ name: "هذا الفوج", n: m.flock || 0, pct: m.pct }, ...past.map(p => ({ name: pastName(p.flock), n: p.mortality, pct: p.pct }))];
  const compare = past.length
    ? `<h3 class="sub-title">هذا الفوج والأفواج السابقة</h3>
       <div class="chart-box impact-chart small"><canvas id="imFlocks" aria-label="نفوق هذا الفوج والأفواج السابقة"></canvas></div>
       ${m.past_avg != null ? `<p class="hint">متوسط الأفواج السابقة: <span class="num">${num(m.past_avg, 0)}</span> طير. الفوج الحالي لم ينتهِ بعد.</p>` : ""}`
    : `<p class="hint">لا أفواج سابقة مسجّلة للمقارنة. يستطيع المالك إدخالها من «سجل الفوج» ← «أفواج سابقة».</p>`;
  deathRows = rows;
  return chart + compare;
}
let deathRows = [];

function pastName(id) {
  const n = String(id || "").match(/^past-(\d+)$/);
  if (n) return `الفوج السابق ${n[1]}`;
  // a flock ended from «الإعدادات»: its id is its start date
  return /^\d{4}-\d{2}-\d{2}$/.test(String(id)) ? `فوج بدأ ${String(id).slice(8, 10)}/${String(id).slice(5, 7)}` : String(id || "فوج سابق");
}

// ---------- energy and night visits ----------
function fuelText(f) {
  const parts = Object.entries(f || {}).filter(([, v]) => v > 0).map(([u, v]) => `<span class="num">${num(v, v % 1 ? 1 : 0)}</span> ${esc(FUEL[u] || u)}`);
  return parts.length ? parts.join("، ") : "—";
}

function energyBlock(d) {
  const e = d.energy || {};
  const nv = d.night_visits || {};
  const rows = [{ name: "هذا الفوج", fuel: e.flock?.fuel, kwh: e.flock?.electricity_kwh },
    ...(e.past || []).map(p => ({ name: pastName(p.flock), fuel: p.fuel, kwh: p.electricity_kwh }))];
  return `<div class="flock-stats">
      <div><span>زيارات الليل هذا الأسبوع</span><b class="num">${num(nv.week || 0, 0)}</b><small>زيارة</small></div>
      <div><span>زيارات الليل في الفوج كله</span><b class="num">${num(nv.flock || 0, 0)}</b><small>زيارة</small></div>
    </div>
    <table class="impact-table">
      <thead><tr><th>الفوج</th><th>الوقود</th><th>الكهرباء</th></tr></thead>
      <tbody>${rows.map(r => `<tr><th>${esc(r.name)}</th><td>${fuelText(r.fuel)}</td>
        <td>${r.kwh != null && (r.kwh > 0 || r.name === "هذا الفوج") ? `<span class="num">${num(r.kwh, 0)}</span> ك.و.س` : "—"}</td></tr>`).join("")}</tbody>
    </table>
    ${(e.past || []).length ? "" : `<p class="hint">لا أفواج سابقة مسجّلة للمقارنة. يُدخل المالك الوقود والكهرباء من «سجل الفوج».</p>`}`;
}

// ---------- actions ----------
function actionsBlock(d) {
  const a = d.actions || {};
  const c = a.by_category || {};
  const total = ["A", "B", "C", "REJECT"].reduce((s, k) => s + (c[k] || 0), 0);
  return `<div class="flock-stats five">
${["A", "B", "C", "REJECT"].map(k => `<div title="${esc(CATEGORY[k].tip)}"><span>${CATEGORY[k].label}</span><b class="num">${c[k] || 0}</b></div>`).join("")}
      <div><span>مهام للعامل</span><b class="num">${a.worker_items || 0}</b><small>أكّد منها ${a.worker_confirmed || 0}</small></div>
    </div>
    ${total ? "" : `<p class="hint">لم يقترح النظام إجراءات في هذه المدة.</p>`}`;
}

// ---------- not measured yet ----------
function missingBlock(d) {
  const list = d.not_measured || [];
  if (!list.length) return "";
  const lines = list.map(t => (MISSING.find(([re]) => re.test(t)) || [null, null])[1]).filter(Boolean);
  const unknown = list.length - lines.length;
  return `<section class="card missing-card">
    <h2>${icon("bell")}لم يُقَس بعد</h2>
    <p class="hint">هذه المقاييس تحتاج أن يدخلها الناس، ولا يقدّرها النظام من عنده:</p>
    <ul class="plain-list">${lines.map(l => `<li>${esc(l)}</li>`).join("")}${unknown ? `<li>ومقاييس أخرى (${unknown}) لم تصل بياناتها بعد.</li>` : ""}</ul>
  </section>`;
}

// ---------- charts ----------
/** The period, but never before the chicks arrived: «منذ وصول الصيصان (15/12) إلى 22/12». */
function rangeText(d) {
  const to = String(d.to || ""), m = to.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (m && d.age_days != null) {
    const start = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]) - d.age_days * 86_400_000).toISOString().slice(0, 10);
    if (String(d.from || "") < start) return `منذ وصول الصيصان (${dayText(start)}) إلى ${dayText(d.to)}`;
  }
  return `من ${dayText(d.from)} إلى ${dayText(d.to)}`;
}

function dayText(day) {
  const m = String(day || "").match(/^\d{4}-(\d{2})-(\d{2})$/);
  return m ? `${Number(m[2])}/${Number(m[1])}` : esc(day || "");
}

const baseOptions = (yTitle, extra = {}) => ({
  responsive: true, maintainAspectRatio: false, animation: false,
  plugins: { legend: { display: false }, tooltip: { rtl: true, textDirection: "rtl", ...extra.tooltip } },
  scales: {
    x: { grid: { display: false }, ...(extra.x || {}) },
    y: { beginAtZero: true, title: { display: true, text: yTitle }, ...(extra.y || {}) },
  },
});

function drawCharts(d) {
  if (!window.Chart) return;
  const font = getComputedStyle(document.body).fontFamily;
  Chart.defaults.font.family = font;
  Chart.defaults.color = C.ink;

  const tc = root.querySelector("#imTemp");
  if (tc) {
    const daily = d.temperature.daily;
    const partial = daily.map(x => x.hours_measured < FULL_DAY_H);
    charts.temp = new Chart(tc, {
      data: {
        labels: daily.map(x => dayText(x.day)),
        datasets: [
          { type: "bar", label: "متوسط الأقسام", data: daily.map(x => x.hours_outside),
            backgroundColor: partial.map(p => (p ? C.grey : C.primary)), borderRadius: 4, maxBarThickness: 38, order: 2 },
          { type: "line", label: "أسوأ قسم", data: daily.map(x => x.hours_outside_worst),
            borderColor: C.hot, backgroundColor: C.hot, borderWidth: 1.5, pointRadius: 2.5, tension: 0, order: 1 },
        ],
      },
      options: baseOptions("ساعات", {
        y: { suggestedMax: 6 },
        tooltip: { callbacks: {
          label: c => `${c.dataset.label}: ${num(c.parsed.y)} ساعة`,
          afterBody: items => {
            const x = daily[items[0].dataIndex];
            return [`ساعات القياس: ${num(x.hours_measured)} من 24`, ...(x.hours_measured < FULL_DAY_H ? ["قياس ناقص"] : []),
              `الحرارة المطلوبة: ${num(x.target_c)} °م`];
          },
        } },
      }),
    });
  }

  const wc = root.querySelector("#imWeight");
  if (wc) {
    const w = d.weight;
    const samples = w.samples || [];
    const maxAge = Math.max(d.age_days || 0, ...samples.map(s => s.age_days)) + 3;
    const curve = (w.curve || []).filter(p => p.age_days <= Math.max(maxAge, 7));
    charts.weight = new Chart(wc, {
      type: "scatter",
      data: { datasets: [
        { type: "line", label: "المعتاد لهذا العمر", data: curve.map(p => ({ x: p.age_days, y: p.target_g })),
          borderColor: C.past, borderDash: [5, 4], borderWidth: 1.5, pointRadius: 0, tension: .2 },
        { label: "متوسط العيّنة", data: samples.map(s => ({ x: s.age_days, y: s.mean_g, s })),
          backgroundColor: C.primary, borderColor: C.primary, pointRadius: 5, pointHoverRadius: 7 },
      ] },
      options: baseOptions("غرام", {
        x: { type: "linear", title: { display: true, text: "عمر الفوج (يوم)" }, ticks: { stepSize: 7 } },
        tooltip: { callbacks: { label: c => {
          const s = c.raw.s;
          return s ? `عيّنة ${countAr(s.n, NOUN.bird)}، عمر ${countAr(s.age_days, NOUN.day)}: ${num(s.mean_g, 0)} غ (المعتاد ${num(s.target_g, 0)} غ)`
            : `المعتاد عند ${countAr(c.parsed.x, NOUN.day)}: ${num(c.parsed.y, 0)} غ`;
        } } },
      }),
    });
  }

  const dc = root.querySelector("#imDeaths");
  if (dc) {
    const daily = d.mortality.daily;
    charts.deaths = new Chart(dc, {
      type: "bar",
      data: { labels: daily.map(x => dayText(x.day)),
        datasets: [{ label: "النفوق", data: daily.map(x => x.count), backgroundColor: C.hot, borderRadius: 4, maxBarThickness: 32 }] },
      options: baseOptions("طير", { y: { ticks: { precision: 0 } }, tooltip: { callbacks: { label: c => `النفوق: ${c.parsed.y} طير` } } }),
    });
  }

  const fc = root.querySelector("#imFlocks");
  if (fc) {
    const avg = d.mortality.past_avg;
    charts.flocks = new Chart(fc, {
      data: { labels: deathRows.map(r => r.name),
        datasets: [
          { type: "bar", label: "النفوق", data: deathRows.map(r => r.n),
            backgroundColor: deathRows.map((r, i) => (i === 0 ? C.primary : C.grey)), borderRadius: 4, maxBarThickness: 44, order: 2 },
          ...(avg != null ? [{ type: "line", label: "متوسط الأفواج السابقة", data: deathRows.map(() => avg),
            borderColor: C.past, borderDash: [5, 4], borderWidth: 1.5, pointRadius: 0, order: 1 }] : []),
        ] },
      options: baseOptions("طير", { y: { ticks: { precision: 0 } }, tooltip: { callbacks: { label: c => {
        const r = deathRows[c.dataIndex];
        return c.dataset.type === "line" ? `${c.dataset.label}: ${num(c.parsed.y, 0)} طير`
          : `${c.parsed.y} طير${r.pct != null ? ` (${num(r.pct, 2)}%)` : ""}`;
      } } } }),
    });
  }
}
