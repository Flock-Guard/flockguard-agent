// «سجل الفوج»: what people count by hand (GET /flock, POST /flock/entries).
//   - deaths, every day (the worker or the owner);
//   - weight samples: weigh some birds, type each weight, save; compared with the Aviagen target for the age;
//   - night visits, fuel and electricity, and past flocks from memory (the owner).
// The agent never moves equipment from these numbers; they are for the owner, the report and the impact measures.
//
// The page is built once and then updated in parts, so the 30-second refresh never clears what someone is typing.

import * as api from "../api.js";
import { esc, num } from "../format.js";
import { tip, icon, empty } from "../bits.js";
import { toast, confirmBox, busy } from "../ui.js";
import { can } from "../perm.js";

const FUEL = { diesel_l: "لتر مازوت", coal_kg: "كغ فحم", gas_kg: "كغ غاز", wood_kg: "كغ حطب" };
const KIND_AR = { mortality: "نفوق", night_visit: "زيارة ليلية", fuel: "وقود", electricity: "كهرباء", weight: "عيّنة وزن" };
const SRC_AR = { owner: "المالك", worker: "العامل", dashboard: "اللوحة", "dashboard:owner": "المالك", "dashboard:worker": "العامل",
  "telegram:owner": "المالك · تيليجرام", "telegram:worker": "العامل · تيليجرام" };
const MIN_G = 20, MAX_G = 6000, MAX_BIRDS = 300;

let flock = null, flockAt = 0, flockErr = "";
let root = null, st = null, builtFor = null, chart = null;
let sample = [];            // grams, in the order typed
let sampleSection = "";

const store = {
  key: () => `fg.sample.${st?.farm?.id || "main"}`,
  load() { try { const v = JSON.parse(localStorage.getItem(this.key()) || "null"); return v && Array.isArray(v.w) ? v : null; } catch { return null; } },
  save() { try { localStorage.setItem(this.key(), JSON.stringify({ w: sample, s: sampleSection })); } catch { /* not kept */ } },
};

/** Exported for the home page: the flock summary, loaded here. */
export function current() { return flock; }

export async function loadFlock(force = false) {
  if (!force && Date.now() - flockAt < 30_000) return flock;
  flockAt = Date.now();
  try { flock = await api.getFlock(); flockErr = ""; }
  catch (e) { flockErr = e.status === 404 ? "البوابة نسخة أقدم لا تدعم سجل الفوج" : e.message; }
  return flock;
}

export function render(el, state) {
  root = el; st = state;
  if (builtFor !== el || !el.querySelector(".flock-page")) build();
  loadFlock().then(update);
  update();
  if (location.hash === "#flock/weigh") {          // the «زِن عيّنة» shortcut on the home page
    history.replaceState(null, "", "#flock");
    const card = root.querySelector("#fkWeigh");
    requestAnimationFrame(() => { card?.scrollIntoView({ block: "start" }); root.querySelector("#wIn")?.focus({ preventScroll: true }); });
  }
}

// ---------- the skeleton, once ----------
function build() {
  builtFor = root;
  const saved = store.load();
  if (saved) { sample = saved.w.filter(w => w >= MIN_G && w <= MAX_G); sampleSection = saved.s || ""; }
  const secs = Object.keys(st.readings || {});
  const mayLog = can(st, "log");
  root.innerHTML = `
    <div class="stack flock-page">
      <div id="fkStats"></div>
      <div class="flock-cols">
        <section class="card" id="fkDeaths">
          <h2>${icon("task")}النفوق اليوم</h2>
          ${mayLog ? `<form class="big-form" id="deathForm" novalidate>
            <label class="field lg"><span class="field-label">كم طيراً نفق اليوم؟</span>
              <span class="field-input"><input type="number" name="value" min="1" max="20000" step="1" inputmode="numeric" placeholder="العدد" required><span class="unit">طير</span></span></label>
            ${secs.length > 1 ? sectionChips("dSec", secs, "") : ""}
            <button class="btn primary big-btn" type="submit">سجّل النفوق</button>
          </form>` : `<p class="hint">التسجيل من صلاحية المالك والعامل.</p>`}
          <div id="fkDeathNums"></div>
        </section>

        <section class="card" id="fkWeigh">
          <h2>${icon("scale")}وزن عيّنة ${tip("زِن بعض الطيور من أماكن مختلفة في القسم (30 طيراً أو أكثر أفضل). اكتب وزن كل طير بالغرام واضغط Enter. تُقارن العيّنة بالوزن المستهدف في Aviagen لعمر الفوج.")}</h2>
          <div id="fkWeighBody"></div>
        </section>
      </div>
      <section class="card" id="fkLatest" hidden></section>
      <div id="fkMore"></div>
    </div>`;
  if (mayLog) wireDeaths();
  buildWeigh(secs, mayLog);
}

function sectionChips(name, secs, chosen) {
  return `<div class="chip-pick" role="radiogroup" aria-label="القسم">
    <span class="field-label">القسم</span>
    <label class="chip-opt"><input type="radio" name="${name}" value="" ${!chosen ? "checked" : ""}><span>كل العنبر</span></label>
    ${secs.map(s => `<label class="chip-opt"><input type="radio" name="${name}" value="${esc(s)}" ${chosen === s ? "checked" : ""}><span>القسم ${esc(s)}</span></label>`).join("")}
  </div>`;
}

// ---------- updates ----------
function update() {
  if (!root || !root.querySelector(".flock-page")) return;
  const stats = root.querySelector("#fkStats");
  if (!flock) {
    stats.innerHTML = flockErr ? `<div class="card">${empty("task", flockErr)}</div>` : `<div class="skeleton"></div>`;
    return;
  }
  const m = flock.mortality;
  stats.innerHTML = `<div class="flock-stats">
      <div><span>عمر الفوج</span><b class="num">${num(flock.age_days, 0)}</b><small>يوم</small></div>
      <div><span>الطيور</span><b class="num">${num(flock.birds, 0)}</b><small>في العنبر</small></div>
      <div><span>نفوق اليوم</span><b class="num">${m.today}</b></div>
      <div><span>نفوق الفوج كله</span><b class="num">${m.flock}</b>${m.pct != null ? `<small>${num(m.pct, 2)}% من الطيور</small>` : ""}</div>
    </div>`;
  root.querySelector("#fkDeathNums").innerHTML = !m.last7?.length ? ""
    : m.last7.every(d => !d.mortality) ? `<p class="hint">لا نفوق مسجّل في آخر 7 أيام.</p>` : `<ul class="week-bars" aria-label="النفوق آخر 7 أيام">${m.last7.map(d => {
      const max = Math.max(1, ...m.last7.map(x => x.mortality));
      return `<li title="${esc(d.day)}"><i style="height:${Math.round((d.mortality / max) * 100)}%"></i><b class="num">${d.mortality}</b><small>${esc(d.day.slice(5))}</small></li>`;
    }).join("")}</ul><p class="hint">النفوق في آخر 7 أيام</p>`;
  latestCard();
  paintMore();
}

const QUEUED = "حُفظ على الجهاز وسيُرسل عند عودة الاتصال";

// ---------- deaths ----------
function wireDeaths() {
  const f = root.querySelector("#deathForm");
  f.addEventListener("submit", e => {
    e.preventDefault();
    const v = Number(f.value.value);
    if (!(v >= 1)) return toast("اكتب عدد الطيور النافقة", "warn");
    const sec = f.querySelector("input[name=dSec]:checked")?.value || null;
    addEntries([{ kind: "mortality", value: v, section: sec }], f.querySelector("[type=submit]"),
      `سُجّل: نفوق ${v}${sec ? ` في القسم ${sec}` : ""}`, () => { f.value.value = ""; });
  });
}

async function addEntries(list, button, okText, after) {
  await busy(button, async () => {
    try {
      let last, queued = false;
      for (const e of list) { last = await api.addFlockEntry(e); if (last && last.queued) queued = true; }
      if (queued) toast(QUEUED, "warn");     // no connection: kept on the phone, sent when it is back
      else {
        if (last && last.summary) flock = last.summary; else await loadFlock(true);
        toast(okText, "ok");
      }
      after && after();
      update();
    } catch (err) {
      toast(err.message, "crit");      // keep what was typed so it can be fixed
    }
  });
}

// ---------- weight sample ----------
function buildWeigh(secs, mayLog) {
  const body = root.querySelector("#fkWeighBody");
  if (!mayLog) { body.innerHTML = `<p class="hint">التسجيل من صلاحية المالك والعامل.</p>`; return; }
  body.innerHTML = `
    <form class="weigh-form" id="weighForm" novalidate>
      <label class="field lg"><span class="field-label">وزن الطير</span>
        <span class="field-input"><input id="wIn" type="number" inputmode="numeric" min="${MIN_G}" max="${MAX_G}" step="1" placeholder="مثلاً 420" autocomplete="off"><span class="unit">غرام</span></span></label>
      <button class="btn big-btn" type="submit">أضف</button>
    </form>
    <p class="hint">اكتب الوزن واضغط Enter أو «أضف». يُفرَّغ الحقل للطير التالي.</p>
    ${secs.length > 1 ? sectionChips("wSec", secs, sampleSection) : ""}
    <div class="sample-live" id="wLive" aria-live="polite"></div>
    <ul class="sample-list" id="wList"></ul>
    <div class="sample-actions">
      <button type="button" class="btn primary big-btn" id="wSave">حفظ العيّنة</button>
      <button type="button" class="btn ghost" id="wClear">مسح الكل</button>
    </div>`;
  const form = body.querySelector("#weighForm"), input = body.querySelector("#wIn");
  form.addEventListener("submit", e => {
    e.preventDefault();
    const v = Math.round(Number(input.value));
    if (!input.value.trim()) return;
    if (!(v >= MIN_G && v <= MAX_G)) { toast(`الوزن بالغرام، من ${MIN_G} إلى ${num(MAX_G, 0)}`, "warn"); input.select(); return; }
    if (sample.length >= MAX_BIRDS) { toast(`العيّنة ${MAX_BIRDS} طير على الأكثر`, "warn"); return; }
    sample.push(v);
    input.value = "";
    input.focus();
    store.save();
    drawSample();
  });
  body.querySelectorAll("input[name=wSec]").forEach(r => r.addEventListener("change", () => { sampleSection = r.value; store.save(); }));
  body.querySelector("#wList").addEventListener("click", e => {
    const b = e.target.closest("[data-rm]");
    if (!b) return;
    sample.splice(Number(b.dataset.rm), 1);
    store.save();
    drawSample();
  });
  body.querySelector("#wClear").addEventListener("click", async () => {
    if (!sample.length) return;
    if (!(await confirmBox({ title: "مسح العيّنة؟", text: `ستُمسح ${sample.length} أوزان لم تُحفظ.`, ok: "امسح", danger: true }))) return;
    sample = []; store.save(); drawSample();
  });
  body.querySelector("#wSave").addEventListener("click", e => saveSample(e.currentTarget));
  drawSample();
}

export function sampleStats(ws) {
  const n = ws.length;
  if (!n) return { n: 0 };
  const mean = ws.reduce((a, b) => a + b, 0) / n;
  const sd = n > 1 ? Math.sqrt(ws.reduce((a, w) => a + (w - mean) ** 2, 0) / (n - 1)) : 0;
  const within = ws.filter(w => Math.abs(w - mean) <= 0.1 * mean).length;
  return { n, mean, cv: mean ? (sd / mean) * 100 : 0, uniformity: (within / n) * 100 };
}

function drawSample() {
  const live = root.querySelector("#wLive"), list = root.querySelector("#wList");
  if (!live) return;
  const s = sampleStats(sample);
  live.innerHTML = `<div><span>عدد الطيور</span><b class="num">${s.n}</b></div>
    <div><span>المتوسط</span><b class="num">${s.n ? num(s.mean, 0) : "—"}</b><small>غرام</small></div>
    <div><span>التجانس ${tip("نسبة الطيور التي وزنها قريب من المتوسط (ضمن 10% فوقه أو تحته). كلما زادت كان القطيع متجانساً أكثر.")}</span><b class="num">${s.n > 1 ? num(s.uniformity, 0) + "%" : "—"}</b></div>`;
  list.innerHTML = sample.map((w, i) => ({ w, i })).reverse().map(({ w, i }) =>
    `<li><span class="num">${w}</span><small>غ</small><button type="button" class="icon-btn" data-rm="${i}" aria-label="احذف ${w} غرام">×</button></li>`).join("");
  const save = root.querySelector("#wSave");
  save.disabled = !sample.length;
  save.textContent = sample.length ? `حفظ العيّنة (${sample.length})` : "حفظ العيّنة";
}

async function saveSample(btn) {
  if (!sample.length) return;
  if (sample.length < 10 && !(await confirmBox({ title: "العيّنة صغيرة", text: `وزنت ${sample.length} طيور فقط. العيّنة من 30 طيراً أو أكثر أدق. هل تحفظها كما هي؟`, ok: "احفظ" }))) return;
  const entry = { kind: "weight", weights: [...sample] };
  if (sampleSection) entry.section = sampleSection;
  await busy(btn, async () => {
    try {
      const res = await api.addFlockEntry(entry);
      const n = sample.length;
      if (res && res.queued) toast(QUEUED, "warn");
      else {
        if (res && res.summary) flock = res.summary; else await loadFlock(true);
        toast(`حُفظت العيّنة: ${n} طير`, "ok");
      }
      sample = []; store.save();
      update();
    } catch (err) { toast(err.message, "crit"); }
  });
  drawSample();
}

// ---------- the latest sample against the target ----------
export function weightVerdict(w) {
  if (!w) return null;
  const lines = [];
  let tone = "ok";
  if (w.target_g == null || w.diff_pct == null) lines.push("لا يوجد وزن مستهدف لهذا العمر في الدليل.");
  else if (w.diff_pct < -5) { tone = "warn"; lines.push(`الوزن أقل من المستهدف بـ ${num(Math.abs(w.diff_pct), 0)}%. تأكّد من العلف والماء وحرارة العنبر.`); }
  else if (w.diff_pct > 5) lines.push(`الوزن أعلى من المستهدف بـ ${num(w.diff_pct, 0)}%.`);
  else lines.push(`الوزن قريب من المستهدف لعمر ${num(w.age_days, 0)} يوم.`);
  if (w.uniformity_pct != null) {
    if (w.uniformity_pct < 70) { tone = "warn"; lines.push(`التجانس ضعيف (${num(w.uniformity_pct, 0)}%): الطيور مختلفة الأحجام. تأكّد أن كل الطيور تصل إلى المعالف والمناهل.`); }
    else if (w.uniformity_pct < 80) lines.push(`التجانس مقبول (${num(w.uniformity_pct, 0)}%).`);
    else lines.push(`التجانس جيد (${num(w.uniformity_pct, 0)}%).`);
  }
  return { tone, text: lines.join(" ") };
}

function latestCard() {
  const box = root.querySelector("#fkLatest");
  const w = flock && flock.weights;
  if (!w) { box.hidden = true; return; }            // an older gateway: no weights yet
  box.hidden = false;
  const L = w.latest;
  if (!L) {
    box.innerHTML = `<h2>${icon("scale")}الوزن مقارنة بالمستهدف</h2>${empty("check", "لا توجد عيّنة وزن بعد", "زِن عيّنة من الطيور مرة في الأسبوع على الأقل")}`;
    destroyChart();
    return;
  }
  const v = weightVerdict(L);
  box.innerHTML = `
    <header class="card-head-row"><h2>${icon("scale")}الوزن مقارنة بالمستهدف</h2>
      <span class="muted small">آخر عيّنة ${esc(L.day)}${L.section ? ` · القسم ${esc(L.section)}` : ""} · ${L.n} طير</span></header>
    <div class="verdict tone-${v.tone}">${esc(v.text)}</div>
    <div class="flock-stats">
      <div><span>متوسط العيّنة</span><b class="num">${num(L.mean_g, 0)}</b><small>غرام${L.min_g != null && L.max_g != null ? ` · من ${num(L.min_g, 0)} إلى ${num(L.max_g, 0)}` : ""}</small></div>
      <div><span>المستهدف لعمر ${num(L.age_days, 0)} يوم</span><b class="num">${L.target_g != null ? num(L.target_g, 0) : "—"}</b><small>غرام · Aviagen</small></div>
      <div><span>الفرق</span><b class="num">${L.diff_pct != null ? `${L.diff_pct > 0 ? "+" : L.diff_pct < 0 ? "−" : ""}${num(Math.abs(L.diff_pct), 1)}%` : "—"}</b></div>
      <div><span>التجانس</span><b class="num">${L.uniformity_pct != null ? num(L.uniformity_pct, 0) + "%" : "—"}</b><small>معامل الاختلاف ${num(L.cv_pct, 1)}%</small></div>
    </div>
    ${(w.history || []).length > 1 ? `<div class="weight-chart"><canvas id="wChart" aria-label="متوسط الوزن والمستهدف"></canvas></div>
      <ul class="legend"><li><span class="sw line"></span>متوسط العيّنات</li><li><span class="sw dash" style="--c:#8a8f88"></span>المستهدف حسب Aviagen</li></ul>` : ""}`;
  drawChart(w.history || []);
}

function destroyChart() { if (chart) { chart.destroy(); chart = null; } }

function drawChart(hist) {
  destroyChart();
  const canvas = root.querySelector("#wChart");
  if (!canvas || !window.Chart) return;
  chart = new Chart(canvas, {
    type: "line",
    data: {
      labels: hist.map(h => h.day.slice(5)),
      datasets: [
        { label: "المتوسط", data: hist.map(h => h.mean_g), borderColor: "#0f7c86", backgroundColor: "#0f7c86", tension: .25, pointRadius: 3 },
        { label: "المستهدف", data: hist.map(h => h.target_g), borderColor: "#8a8f88", borderDash: [5, 4], pointRadius: 0, tension: .25 },
      ],
    },
    options: { responsive: true, maintainAspectRatio: false, animation: false,
      plugins: { legend: { display: false }, tooltip: { rtl: true, callbacks: { label: c => `${c.dataset.label}: ${num(c.parsed.y, 0)} غ` } } },
      scales: { x: { grid: { display: false } }, y: { title: { display: true, text: "غرام" } } } },
  });
}

// ---------- energy, night visits, past flocks, recent entries ----------
let moreHtml = "";
function paintMore() {
  const box = root.querySelector("#fkMore");
  if (!flock || !box) return;
  const owner = can(st, "energy");
  const recent = flock.entries.slice(0, 8);
  const html = `<div class="flock-cols">
    ${owner ? `<section class="card">
      <h2>${icon("bell")}الزيارات والطاقة ${tip("مقاييس الأثر في المقترح: زيارات الليل، والوقود والكهرباء لكل فوج. يمكن إرسالها أيضاً عبر تيليجرام: «زيارة»، «وقود 20 لتر مازوت»، «كهرباء 150».")}</h2>
      <div class="flock-stats"><div><span>زيارات الليل</span><b class="num">${flock.night_visits.week}</b><small>هذا الأسبوع</small></div>
        ${flock.mortality.past_avg != null ? `<div><span>نفوق الأفواج السابقة</span><b class="num">${flock.mortality.past_avg}</b><small>المتوسط</small></div>` : ""}</div>
      <button type="button" class="btn" id="visitBtn">${icon("check")}زرت المدجنة الليلة</button>
      <details class="add-inline"><summary><span class="plus">+</span> طاقة الفوج</summary>
        <form class="flock-form" id="energyForm">
          <label>وقود<input type="number" name="fuel" min="0" step="0.1" placeholder="الكمية"></label>
          <label>نوعه<select name="unit">${Object.entries(FUEL).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
          <label>كهرباء (كيلوواط ساعي)<input type="number" name="kwh" min="0" step="0.1" placeholder="من الفاتورة"></label>
          <button class="btn primary" type="submit">سجّل</button>
        </form>
      </details>
      <details class="add-inline"><summary><span class="plus">+</span> أفواج سابقة ${tip("أرقام تقريبية من ذاكرتك للأفواج السابقة، لمقارنة هذا الفوج بها. تُحفظ على أنها «من ذاكرة المالك».")}</summary>
        <form class="flock-form" id="pastForm">
          <label>أي فوج<select name="flock">${[1, 2, 3, 4, 5].map(i => `<option value="past-${i}">${["الفوج الماضي", "قبل فوجين", "قبل 3 أفواج", "قبل 4 أفواج", "قبل 5 أفواج"][i - 1]}</option>`).join("")}</select></label>
          <label>النفوق كله<input type="number" name="deaths" min="0" step="1" placeholder="عدد"></label>
          <label>وقود<input type="number" name="fuel" min="0" step="0.1"></label>
          <label>نوعه<select name="unit">${Object.entries(FUEL).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
          <button class="btn primary" type="submit">احفظ</button>
        </form>
      </details>
    </section>` : ""}
    <section class="card">
      <h2>${icon("task")}آخر القيود</h2>
      ${recent.length ? `<ul class="flock-entries">${recent.map(e => `
        <li><span><span><b>${KIND_AR[e.kind] || esc(e.kind)}${e.kind === "night_visit" ? "" : ` ${entryValue(e)}`}</b>${e.section ? ` · القسم ${esc(e.section)}` : ""}${String(e.flock || "").startsWith("past") || (e.note || "").includes("ذاكرة") ? " · فوج سابق" : ""}</span>
          <small class="muted">${esc(e.day)} · ${SRC_AR[e.source] || esc(e.source)}</small></span>
          ${owner ? `<button type="button" class="icon-btn" data-del="${e.id}" aria-label="حذف القيد" title="حذف القيد">×</button>` : ""}</li>`).join("")}</ul>`
        : empty("task", "لا توجد قيود لهذا الفوج بعد", "النفوق اليومي أهم رقم: ابدأ به")}
    </section></div>`;
  if (html === moreHtml && box.innerHTML) return;
  if (box.contains(document.activeElement) && document.activeElement.matches("input, select") ||
      [...box.querySelectorAll("input")].some(i => i.value.trim())) return;   // someone is typing
  const open = [...box.querySelectorAll("details")].map(d => d.open);
  moreHtml = html;
  box.innerHTML = html;
  box.querySelectorAll("details").forEach((d, i) => { if (open[i]) d.open = true; });
  wireMore(box);
}

function entryValue(e) {
  if (e.kind === "fuel") return `${num(e.value, e.value % 1 ? 1 : 0)} ${FUEL[e.unit] || e.unit}`;
  if (e.kind === "electricity") return `${num(e.value, e.value % 1 ? 1 : 0)} كيلوواط ساعي`;
  if (e.kind === "weight") return e.value != null ? `${num(e.value, 0)} غ` : "";
  return num(e.value, 0);
}

function wireMore(box) {
  box.querySelector("#visitBtn")?.addEventListener("click", e =>
    addEntries([{ kind: "night_visit", value: 1 }], e.currentTarget, "سُجّلت زيارة الليلة"));
  const en = box.querySelector("#energyForm");
  en?.addEventListener("submit", e => {
    e.preventDefault();
    const d = new FormData(en), list = [];
    if (Number(d.get("fuel")) > 0) list.push({ kind: "fuel", value: Number(d.get("fuel")), unit: d.get("unit") });
    if (Number(d.get("kwh")) > 0) list.push({ kind: "electricity", value: Number(d.get("kwh")) });
    if (!list.length) return toast("اكتب كمية الوقود أو الكهرباء", "warn");
    addEntries(list, en.querySelector("button"), "سُجّلت طاقة الفوج", () => en.reset());
  });
  const pf = box.querySelector("#pastForm");
  pf?.addEventListener("submit", e => {
    e.preventDefault();
    const d = new FormData(pf), fl = d.get("flock"), note = "من ذاكرة المالك", list = [];
    if (Number(d.get("deaths")) > 0) list.push({ kind: "mortality", value: Number(d.get("deaths")), flock: fl, note });
    if (Number(d.get("fuel")) > 0) list.push({ kind: "fuel", value: Number(d.get("fuel")), unit: d.get("unit"), flock: fl, note });
    if (!list.length) return toast("اكتب النفوق أو الوقود لهذا الفوج", "warn");
    addEntries(list, pf.querySelector("button"), "حُفظت أرقام الفوج السابق", () => pf.reset());
  });
  box.querySelectorAll("[data-del]").forEach(b => b.addEventListener("click", async () => {
    const ok = await confirmBox({ title: "حذف القيد؟", text: "يبقى القيد محفوظاً في السجل، لكنه لا يُحتسب في الأرقام.", ok: "احذف", danger: true });
    if (!ok) return;
    try { flock = (await api.deleteFlockEntry(Number(b.dataset.del))).summary; toast("حُذف القيد", "ok"); }
    catch (err) { toast(err.message, "crit"); }
    moreHtml = "";
    update();
  }));
}
