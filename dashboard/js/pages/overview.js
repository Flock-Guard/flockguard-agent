// «الرئيسية»: the house at a glance, in plain words, for a farmer on a phone.
//   1. one status line for the whole house («كل شيء طبيعي» / «القسم 3 يحتاج انتباهك: …»);
//   2. what needs this person now: approvals, open worker tasks, the house setup;
//   3. one simple tile per section (temperature, air, humidity, water in words; the numbers under «الأرقام»);
//   4. big shortcuts (deaths, weighing, tasks), the goal box for the owner, the weather;
//   5. «التفاصيل»: the numbers, the safe limits and the 24 h charts (#25), closed by default.
// Section levels come from status.js (the same rules as the gateway). Refreshes with the app every 30 s.

import { serverNow } from "../api.js";
import { ago, esc, num } from "../format.js";
import { LEVELS, classify, needsAttention, tankHoursLeft, trend, waterToday } from "../status.js";
import * as charts from "./charts.js";
import * as extras from "./extras.js";
import { tip, icon } from "../bits.js";
import { describeAction } from "../labels.js";
import { stillOpen as openTasks, taskText } from "./tasks.js";
import { openWizard } from "./house.js";
import { can, isWorker } from "../perm.js";

let chartsMounted = false;

export function render(root, state, ctx) {
  const sections = Object.entries(state.readings);
  if (!sections.length) {
    root.innerHTML = `<div class="placeholder">${state.error ? "لا توجد بيانات: البوابة غير متصلة." : "جارٍ تحميل القراءات…"}</div>`;
    chartsMounted = false;
    return;
  }

  // Build the page once; afterwards the parts are redrawn and the charts updated in place.
  if (!root.querySelector("#ovHero")) {
    root.innerHTML = `<div class="stack home">
      <div id="ovSetup"></div>
      <div id="ovHero"></div>
      <div id="ovNow"></div>
      <div id="ovSections"></div>
      <div id="ovQuick"></div>
      <div id="ovExtras"></div>
      <details class="card more-details" id="ovDetails">
        <summary><span><b>التفاصيل</b><small>الأرقام، والحدود الآمنة، والرسوم البيانية لآخر 24 ساعة</small></span><span class="plus">+</span></summary>
        <div class="stack" id="ovDetailsBody"><div id="ovKpis"></div><div id="ovCharts"></div></div>
      </details>
    </div>`;
    chartsMounted = false;
    root.addEventListener("click", e => {
      const w = e.target.closest("[data-wizard]");
      if (w) openWizard(state, ctx);
    });
    root.querySelector("#ovDetails").addEventListener("toggle", e => {
      if (e.target.open) { mountCharts(root); charts.update(state); }
    });
  }
  const now = serverNow();
  const g = state.guidance;
  const rows = sections.map(([id, r]) => {
    const history = state.history[id] || [];
    return {
      id, r, history,
      st: classify(r, g, now),
      water: waterOf(state.water && state.water[id], history, g, now),
      hoursLeft: tankHoursLeft(history, now),
    };
  });
  const issues = rows.flatMap(x => issuesOf(x, g));

  root.querySelector("#ovSetup").innerHTML = setupBanner(state);
  root.querySelector("#ovHero").innerHTML = hero(state, rows, issues);
  root.querySelector("#ovNow").innerHTML = needsYou(state);
  paintKeepOpen(root.querySelector("#ovSections"), `<div class="stack"><div class="title-row"><h2 class="section-title">الأقسام</h2></div>
    <div class="grid tiles">${rows.map(x => tile(x, issues.filter(i => i.section === x.id), g)).join("")}</div></div>`);
  root.querySelector("#ovQuick").innerHTML = quick(state);
  extras.render(root.querySelector("#ovExtras"), state);
  root.querySelector("#ovKpis").innerHTML = `${summary(rows, g)}
    <div class="title-row"><h3 class="sub-title">الحدود الآمنة</h3>${g ? tip(`مقارنة بدليل Aviagen لعمر ${num(g.age_days, 0)} يوم.`) : ""}
      ${g && !g.verified_values ? `<span class="tag warn">قيم الدليل تقريبية بعد</span>` : ""}</div>
    ${limitsLine(g)}`;
  if (root.querySelector("#ovDetails").open) { mountCharts(root); charts.update(state); }
}

function mountCharts(root) {
  if (chartsMounted) return;
  charts.mount(root.querySelector("#ovCharts"));
  chartsMounted = true;
}

/** Redraw a box, keeping its open <details> open (a reader shouldn't lose them every 30 s). */
function paintKeepOpen(box, html) {
  if (box.dataset.html === html) return;
  const open = new Set([...box.querySelectorAll("details[open][data-key]")].map(d => d.dataset.key));
  box.dataset.html = html;
  box.innerHTML = html;
  box.querySelectorAll("details[data-key]").forEach(d => { if (open.has(d.dataset.key)) d.open = true; });
}

// ---------- the house in one line ----------
// What a farmer should know and do, per problem. Plain words, no units.
function issuesOf(x, g) {
  const out = [];
  const lv = x.st.level;
  const add = (tone, what, todo, ico) => out.push({ section: x.id, tone, what, todo, ico });
  if (lv === "stale") add("muted", "لا تصل قراءات من القسم", "تأكّد من الكهرباء واتصال جهاز القياس.", "wifi");
  else if (lv === "fault") add("crit", "جهاز القياس في القسم لا يعمل جيداً", "افحص الحساس، أو اتصل بالدعم.", "wifi");
  else {
    if (x.st.temp === "crit") add("crit", "الجو حار جداً", "افتح الشبابيك كلها، وتأكّد أن الماء يصل إلى الطيور.", "thermo");
    else if (x.st.temp === "hot") add("hot", "الجو حار", "افتح الشبابيك، وتأكّد أن الماء متوفر.", "thermo");
    else if (x.st.temp === "warn") add("warn", "الجو أدفأ قليلاً من المطلوب", "راقب الطيور. إذا كانت تلهث فافتح الشبابيك أكثر.", "thermo");
    else if (x.st.temp === "cold") add("cold", "الجو بارد على الطيور", "تأكّد أن الدفاية تعمل وأن الشبابيك مغلقة.", "thermo");
    if (x.st.nh3 === "crit") add("crit", "الهواء سيئ جداً", "افتح الشبابيك الآن لتجديد الهواء، وافحص الفرشة.", "wind");
    else if (x.st.nh3 !== "ok" || x.st.co2 !== "ok") add("warn", "الهواء سيئ", "افتح الشبابيك قليلاً لتجديد الهواء.", "wind");
    if (x.r && x.r.ok && rhTone(x.r.rh, g) === "warn") {
      const [lo] = rhBand(g);
      if (lo != null && x.r.rh < lo) add("warn", "الهواء جاف", "لا تفتح الشبابيك كثيراً، ورطّب الهواء إن أمكن.", "water");
      else add("warn", "الرطوبة عالية", "جدّد الهواء، وافحص الفرشة والمناهل من التسريب.", "water");
    }
  }
  if (x.water.alert) add("warn", "الطيور تشرب أقل من المعتاد", "افحص خطوط الشرب والمناهل.", "water");
  else if (x.water.low) add("warn", "خزان الماء منخفض", "املأ الخزان.", "water");
  return out;
}

const RANK = { crit: 5, hot: 4, warn: 3, cold: 3, muted: 2, ok: 0 };

function hero(state, rows, issues) {
  if (state.error) {
    return `<section class="hero tone-muted">${icon("wifi")}<div><h2>لا يوجد اتصال بالعنبر الآن</h2>
      <p>آخر ما وصل ظاهر أدناه، وقد يكون قديماً. نحاول مجدداً كل 30 ثانية.</p></div></section>`;
  }
  const updated = state.updated ? `آخر تحديث ${ago(state.updated)}` : "";
  if (!issues.length) {
    return `<section class="hero tone-ok">${icon("check")}<div><h2>كل شيء طبيعي</h2>
      <p>${rows.length === 1 ? "القسم طبيعي" : `الأقسام ${rows.length} كلها طبيعية`}: الحرارة والهواء والماء كما يجب.</p>
      <small>${updated}</small></div></section>`;
  }
  const worst = issues.reduce((a, b) => (RANK[b.tone] > RANK[a.tone] ? b : a));
  const secs = [...new Set(issues.map(i => i.section))];
  const title = secs.length === 1
    ? (rows.length === 1 ? "العنبر يحتاج انتباهك" : `القسم ${esc(secs[0])} يحتاج انتباهك`)
    : `${secs.length === 2 ? "قسمان يحتاجان" : `${secs.length} أقسام تحتاج`} انتباهك`;
  return `<section class="hero tone-${worst.tone}">${icon(worst.ico)}<div><h2>${title}</h2>
    <ul class="hero-list">${grouped(issues).map(i => `<li><b>${rows.length > 1 ? `${sectionsText(i.sections, rows.length)}: ` : ""}${esc(i.what)}.</b> ${esc(i.todo)}</li>`).join("")}</ul>
    <small>${updated}</small></div></section>`;
}

/** The same problem in several sections is said once: «الأقسام 1 و2: الرطوبة عالية». */
function grouped(issues) {
  const by = new Map();
  for (const i of issues) {
    if (!by.has(i.what)) by.set(i.what, { ...i, sections: [] });
    by.get(i.what).sections.push(i.section);
  }
  return [...by.values()];
}

function sectionsText(secs, total) {
  if (secs.length === total && total > 1) return "كل الأقسام";
  if (secs.length === 1) return `القسم ${esc(secs[0])}`;
  return `الأقسام ${secs.slice(0, -1).map(esc).join("، ")} و${esc(secs.at(-1))}`;
}

// ---------- what needs this person now ----------
function needsYou(state) {
  const items = [];
  const now = serverNow();
  for (const ap of [...state.pending].reverse()) {
    const mins = Math.max(0, Math.ceil((ap.expires - now) / 60000));
    const what = ap.action ? describeAction(ap.action) : `طلب #${ap.id}`;
    items.push(`<a class="now-item tone-hot" href="#approvals">
      ${icon("bell")}<span><b>${can(state, "approve") ? "الوكيل يطلب موافقتك" : "طلب بانتظار موافقة المالك"}</b>
      <span>${esc(what)}${ap.action?.section ? ` · القسم ${esc(ap.action.section)}` : ""} · ينتهي خلال ${mins} د</span></span>
      <span class="go">${can(state, "approve") ? "راجِع الطلب" : "عرض"}</span></a>`);
  }
  const tasks = openTasks(state);
  for (const a of tasks.slice(0, 3)) {
    items.push(`<a class="now-item tone-warn" href="#tasks">
      ${icon("task")}<span><b>${isWorker(state) ? "مهمة لك" : "مهمة بانتظار العامل"}</b>
      <span>${esc(taskText(a))}${a.section ? ` · القسم ${esc(a.section)}` : ""}</span></span>
      <span class="go">${can(state, "done") ? "افتح المهام" : "عرض"}</span></a>`);
  }
  if (tasks.length > 3) items.push(`<a class="now-more" href="#tasks">و${tasks.length - 3} مهام أخرى ←</a>`);
  if (!items.length) return "";
  return `<section class="now" aria-labelledby="nowTitle"><h2 class="section-title" id="nowTitle">يحتاجك الآن</h2>
    <div class="now-list">${items.join("")}</div></section>`;
}

function setupBanner(state) {
  const h = state.house;
  if (!h || h.configured !== false || !can(state, "house")) return "";
  return `<section class="setup-banner">${icon("task")}<div><b>أكمل إعداد عنبرك</b>
    <span>أسئلة قصيرة عن التدفئة والتهوية والماء، ليعمل الوكيل حسب طريقة عنبرك.</span></div>
    <button type="button" class="btn primary" data-wizard>ابدأ الإعداد</button></section>`;
}

// ---------- big shortcuts ----------
function quick(state) {
  const items = [];
  if (can(state, "log")) {
    items.push(["#flock", "task", "سجّل النفوق", "عدد الطيور النافقة اليوم"]);
    items.push(["#flock/weigh", "scale", "زِن عيّنة", "أوزان بعض الطيور بالغرام"]);
  }
  items.push(["#tasks", "task", "المهام", "ما يحتاج عملاً باليد"]);
  if (can(state, "house") || state.house) items.push(["#house", "sliders", "إعدادات العنبر", "التدفئة والتهوية والماء"]);
  return `<nav class="quick" aria-label="اختصارات">${items.map(([href, ico, t, s]) =>
    `<a href="${href}" class="quick-btn">${icon(ico)}<span><b>${t}</b><small>${s}</small></span></a>`).join("")}</nav>`;
}

// ---------- one simple tile per section ----------
const TEMP_WORD = { ok: ["مناسبة", "ok"], warn: ["دافئة", "warn"], hot: ["حارّة", "hot"], crit: ["حارّة جداً", "crit"], cold: ["باردة", "cold"] };

function tile(x, issues, g) {
  const { id, r, st, water } = x;
  const lv = LEVELS[st.level];
  // the tile's colour is its worst problem (humidity and water too, not only the gateway's level)
  const tone = issues.reduce((a, i) => (RANK[i.tone] > RANK[a] ? i.tone : a), lv.tone === "muted" ? "muted" : "ok");
  const plain = { ok: "طبيعي", warn: "انتبه", hot: "انتبه", cold: "انتبه", crit: "خطر", muted: "لا قراءات" }[tone];
  const head = `<header><h3>القسم ${esc(id)}</h3><span class="pill tone-${tone}">${plain}</span></header>`;
  if (!r || st.level === "stale") {
    return `<article class="card tile tone-${tone}">${head}<p class="tile-msg">${esc(st.problems[0] || "لا توجد قراءات")}</p>
      ${r ? `<p class="foot">آخر قراءة ${ago(r.time)}</p>` : ""}</article>`;
  }
  const bad = !r.ok;
  const [tw, tt] = bad ? ["غير معروفة", "muted"] : TEMP_WORD[st.temp] || TEMP_WORD.ok;
  const air = bad ? ["غير معروف", "muted"] : st.nh3 === "crit" ? ["سيئ جداً", "crit"] : st.nh3 !== "ok" || st.co2 !== "ok" ? ["سيئ", "warn"] : ["جيد", "ok"];
  const rhT = bad ? "muted" : rhTone(r.rh, g);
  const [lo] = rhBand(g);
  const rhWord = rhT === "warn" ? (lo != null && r.rh < lo ? "منخفضة" : "عالية") : rhT === "muted" ? "غير معروفة" : "مناسبة";
  const tank = r.tank_l == null ? null : water.fraction != null ? `${pct(water.fraction)}` : `${num(r.tank_l, 0)} لتر`;
  const wWord = water.alert ? ["يشربون أقل", "warn"] : water.low ? [`منخفض${tank ? ` · ${tank}` : ""}`, "warn"] : tank ? [`متوفر · ${tank}`, "ok"] : ["—", "muted"];
  return `<article class="card tile tone-${tone}">
    ${head}
    <div class="tile-temp"><span class="big ${bad ? "tone-muted" : `tone-${st.temp}`}"><span class="num">${num(r.temp)}</span><span class="deg">°</span></span>
      ${st.dt != null ? `<span class="target">المطلوب <span class="num">${num(r.temp - st.dt)}°</span></span>` : ""}</div>
    <ul class="plain">
      ${plainRow("thermo", "الحرارة", tw, tt)}
      ${plainRow("wind", "الهواء", air[0], air[1])}
      ${plainRow("water", "الرطوبة", rhWord, rhT === "warn" ? "warn" : rhT)}
      ${plainRow("water", "ماء الشرب", wWord[0], wWord[1])}
    </ul>
    ${bad ? `<p class="tile-msg">${esc(st.problems[0])}</p>` : ""}
    <details data-key="sec-${esc(id)}" class="tile-more"><summary>الأرقام والأجهزة</summary>${card(x, g)}</details>
    <p class="foot">آخر قراءة ${ago(r.time)}</p>
  </article>`;
}

function plainRow(ico, label, word, tone) {
  return `<li class="tone-${tone}">${icon(ico)}<span>${label}</span><b>${esc(word)}</b></li>`;
}

// The gateway's water figures (GET /water), the same ones the agent and the daily
// report use. An older gateway without /water: compute them here from tank_l.
function waterOf(w, history, g, now) {
  if (!w) return { ...waterToday(history, g, now), expected: null, fraction: null, low: false, note: "" };
  return {
    today: w.today_l,
    yesterday: w.yesterday_same_hours_l,
    drop: w.drop_fraction,
    alert: w.alert,
    // the gateway only judges water after 3 h of data; before that an "expected" range is noise
    expected: w.expected_l && w.hours >= 3 && !w.note ? w.expected_l : null,
    vsExpected: w.vs_expected_low,
    fraction: w.tank_fraction,
    low: w.tank_low,
    note: waterNote(w),
  };
}

/** Why the water isn't judged yet, in plain words (the gateway's own reason, shortened). */
function waterNote(w) {
  if (!w.note) return "";
  if (/less than [\d.]+ h/.test(w.note)) return "تُجمع البيانات، ويصدر الحكم بعد 3 ساعات";
  if (/fault|stale|no reading/i.test(w.note)) return "لا يمكن الحكم: عطل في الحساس أو قراءات قديمة";
  return w.note_ar || "لا يوجد حكم على استهلاك الماء بعد";
}

// ---------- summary row ----------
function summary(rows, g) {
  const attention = rows.filter(x => needsAttention(x.st.level));
  // farthest from the target in either direction (too hot or too cold)
  const hottest = rows.filter(x => x.st.dt != null).sort((a, b) => Math.abs(b.st.dt) - Math.abs(a.st.dt))[0];

  const today = rows.map(x => x.water.today).filter(v => v != null);
  const yesterday = rows.map(x => x.water.yesterday).filter(v => v != null);
  const totalToday = today.length ? today.reduce((a, b) => a + b, 0) : null;
  const totalYesterday = yesterday.length === rows.length ? yesterday.reduce((a, b) => a + b, 0) : null;
  const waterAlert = rows.find(x => x.water.alert);
  const expected = rows.every(x => x.water.expected)
    ? rows.reduce((a, x) => [a[0] + x.water.expected.low, a[1] + x.water.expected.high], [0, 0]) : null;

  // lowest by percentage when the gateway knows the tank size, otherwise by litres
  const tanks = rows.filter(x => x.r && x.r.tank_l != null)
    .sort((a, b) => (a.water.fraction ?? a.r.tank_l) - (b.water.fraction ?? b.r.tank_l));
  const lowTank = tanks[0];

  return `
    <section class="kpis" aria-label="ملخص">
      ${kpi("حالة الأقسام",
            attention.length ? `${attention.length === 1 ? "قسم واحد" : `${attention.length} أقسام`}` : "كلها طبيعية",
            attention.length ? `تحتاج انتباهاً: ${attention.map(x => `القسم ${esc(x.id)}`).join("، ")}` : "لا شيء يحتاج انتباهك",
            attention.some(x => LEVELS[x.st.level].tone === "crit") ? "crit" : attention.length ? "warn" : "ok")}
      ${kpi("أبعد قسم عن الهدف",
            hottest ? `<span class="num">${signed(hottest.st.dt)}</span> <small>°م</small>` : "—",
            hottest ? `القسم ${esc(hottest.id)} · ${hottest.st.dt >= 0 ? "فوق" : "تحت"} الهدف ${g ? num(g.target_temp_c) : ""}` : "",
            hottest ? LEVELS[hottest.st.level].tone : "")}
      ${kpi("الماء اليوم",
            totalToday != null ? `<span class="num">${num(totalToday)}</span> <small>لتر</small>` : "—",
            waterAlert ? `القسم ${esc(waterAlert.id)}: ${waterReason(waterAlert.water)}`
              : [expected ? `المتوقع ${num(expected[0])}–${num(expected[1])} لتر` : "",
                 totalYesterday ? `أمس لنفس الساعات ${num(totalYesterday)} لتر` : ""].filter(Boolean).join(" · ")
                || "لا بيانات للأمس بعد",
            waterAlert ? "warn" : "")}
      ${kpi("أقل خزان",
            lowTank ? tankValue(lowTank) : "—",
            lowTank ? `القسم ${esc(lowTank.id)}${lowTank.hoursLeft != null ? ` · ≈ ${hoursText(lowTank.hoursLeft)} بهذا الاستهلاك` : ""}` : "",
            lowTank && (lowTank.water.low || (lowTank.hoursLeft != null && lowTank.hoursLeft < 3)) ? "warn" : "")}
    </section>`;
}

// ---------- safe ranges (Aviagen, for the flock's age) ----------
// Shown in words so a visitor with no poultry background knows what "normal" is.
function rhBand(g) {
  const [lo, hi] = (g && g.rh_acceptable_pct_for_age) || [];
  return [lo ?? null, hi ?? null];
}

function rhText(g) {
  const [lo, hi] = rhBand(g);
  if (lo != null && hi != null) return `${num(lo, 0)}–${num(hi, 0)}٪`;
  if (hi != null) return `حتى ${num(hi, 0)}٪`;
  if (lo != null) return `من ${num(lo, 0)}٪`;
  return `${num(g.rh_ideal_pct[0], 0)}–${num(g.rh_ideal_pct[1], 0)}٪`;
}

function rhTone(rh, g) {
  const [lo, hi] = rhBand(g);
  if (rh == null || !g) return "ok";
  return (hi != null && rh > hi) || (lo != null && rh < lo) ? "warn" : "ok";
}

function limitsLine(g) {
  if (!g) return "";
  const item = (name, val) => `<span class="limit"><b>${name}</b> ${val}</span>`;
  return `<div class="limits-line">
    <span class="muted">الحدود الآمنة لعمر ${num(g.age_days, 0)} يوم:</span>
    ${item("الحرارة", `${num(g.normal_band_c[0])}–${num(g.normal_band_c[1])} °م (الهدف ${num(g.target_temp_c)})`)}
    ${item("الرطوبة", rhText(g))}
    ${item("CO₂", `أقل من <bdi>${num(g.co2_max_ppm, 0)} ppm</bdi>`)}
    ${item("الأمونيا NH₃", `أقل من <bdi>${num(g.nh3_max_ppm, 0)} ppm</bdi> (والأفضل أقل من <bdi>${num(g.nh3_ideal_ppm, 0)} ppm</bdi>)`)}
  </div>`;
}

function kpi(label, value, sub, tone = "") {
  return `<div class="kpi ${tone ? `tone-${tone}` : ""}">
    <div class="label">${label}</div>
    <div class="value">${value}</div>
    <div class="sub">${sub}</div>
  </div>`;
}

function waterReason(w) {
  const parts = [];
  if (w.drop != null && w.drop > 0.02) parts.push(`أقل من أمس بـ ${pct(w.drop)}`);
  if (w.vsExpected != null && w.vsExpected < 0) parts.push(`أقل من المتوقع بـ ${pct(-w.vsExpected)}`);
  return parts.join(" و") || "استهلاك أقل من المعتاد";
}

function tankValue(x) {
  return x.water.fraction != null
    ? `<span class="num">${pct(x.water.fraction)}</span> <small>(${num(x.r.tank_l)} لتر)</small>`
    : `<span class="num">${num(x.r.tank_l)}</span> <small>لتر</small>`;
}

// ---------- the numbers of one section (under «الأرقام والأجهزة») ----------
function card({ r, history, st, water, hoursLeft }, g) {
  const bad = !r.ok || st.level === "stale";
  const q = bad ? "؟" : "";
  return `<div class="sec-numbers${bad ? " unreliable" : ""}">
      <div class="metrics">
        ${metric("الحرارة", num(r.temp) + q, "°م", bad ? "muted" : st.temp, st.dt != null ? `المطلوب ${num(r.temp - st.dt)} · الفرق ${signed(st.dt)}` : "")}
        ${metric("الرطوبة", num(r.rh, 0) + q, "%", bad ? "muted" : rhTone(r.rh, g), g ? `الآمن ${rhText(g)}` : "")}
        ${metric("CO₂", num(r.co2, 0) + q, "ppm", bad ? "muted" : st.co2, g ? `الآمن أقل من ${num(g.co2_max_ppm, 0)}` : "")}
        ${metric("الأمونيا NH₃", num(r.nh3) + (bad ? q : trend(history, "nh3")), "ppm", bad ? "muted" : st.nh3,
                 g ? `الآمن أقل من ${num(g.nh3_max_ppm, 0)}` : "")}
        ${metric("الماء اليوم", water.today != null ? num(water.today) : "—", "لتر", water.alert ? "warn" : "ok",
                 water.note || [vsYesterday(water.drop), water.expected ? `المتوقع ${num(water.expected.low)}–${num(water.expected.high)}` : ""]
                   .filter(Boolean).join(" · "))}
        ${metric("الخزان", num(r.tank_l) + q, "لتر", water.low ? "warn" : "ok",
                 [water.fraction != null ? pct(water.fraction) : "", hoursLeft != null && !bad ? `يكفي ≈ ${hoursText(hoursLeft)}` : ""].filter(Boolean).join(" · "))}
      </div>
      ${devicesRow(r, bad)}
      ${st.problems.length ? `<ul class="problems">${st.problems.map(p => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
    </div>`;
}

/** What the section's equipment is doing now, as the node reported it with this reading. */
const DEV_ICON = { "المراوح": "fan", "الستارة": "curtain", "الدفاية": "heater", "الرذاذ": "mist", "الإنذار": "alarm" };
function devicesRow(r, bad) {
  let d = r.devices;
  if (typeof d === "string") { try { d = JSON.parse(d); } catch { d = null; } }
  if (!d || typeof d !== "object") return "";
  const items = [];
  if (d.fan != null) items.push(["المراوح", Number(d.fan) ? `${num(d.fan, 0)}%` : "متوقفة", Number(d.fan) > 0]);
  if (d.curtain != null) items.push(["الستارة", Number(d.curtain) ? `مفتوحة ${num(d.curtain, 0)}%` : "مغلقة", Number(d.curtain) > 0]);
  if (d.heater != null) items.push(["الدفاية", Number(d.heater) ? "تعمل" : "مطفأة", Number(d.heater) > 0]);
  if (d.mist != null) items.push(["الرذاذ", Number(d.mist) ? `${num(d.mist, 0)} ث` : "متوقف", Number(d.mist) > 0]);
  if (d.alarm != null && Number(d.alarm)) items.push(["الإنذار", "يعمل", true, "crit"]);
  if (!items.length) return "";
  return `<ul class="devices${bad ? " stale" : ""}" title="حالة المعدات مع آخر قراءة">${items.map(([k, v, on, tone]) =>
    `<li class="${on ? "on" : ""} ${tone ? "tone-" + tone : ""}" title="${k}">${icon(DEV_ICON[k])}<span>${k}</span><b>${v}</b></li>`).join("")}</ul>`;
}

function metric(label, value, unit, tone = "ok", extra = "") {
  return `<div class="metric tone-${tone}">
    <div class="label">${label}</div>
    <div class="value"><span class="num">${value}</span> <small>${unit}</small></div>
    ${extra ? `<div class="extra">${esc(extra)}</div>` : ""}
  </div>`;
}

const signed = v => `${v > 0 ? "+" : v < 0 ? "−" : ""}${num(Math.abs(v))}`;
const pct = f => `${Math.round(f * 100)}%`;

// drop > 0 means less water than the same hours yesterday
function vsYesterday(drop) {
  if (drop == null) return "";
  if (Math.abs(drop) < 0.02) return "مثل أمس";
  return `${drop > 0 ? "أقل" : "أكثر"} من أمس بـ ${pct(Math.abs(drop))}`;
}

// Arabic counted nouns: 3–10 take the plural (3 ساعات), otherwise the singular (12 ساعة)
const counted = (n, one, few) => `${n} ${n >= 3 && n <= 10 ? few : one}`;
function hoursText(h) {
  if (h >= 48) return counted(Math.round(h / 24), "يوم", "أيام");
  if (h >= 1) return counted(Math.round(h), "ساعة", "ساعات");
  return counted(Math.max(1, Math.round(h * 60)), "دقيقة", "دقائق");
}
