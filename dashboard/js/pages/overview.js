// «الرئيسية»: the house at a glance, in plain words, for a farmer on a phone.
//   1. one answer per section (advice.js): what is wrong and the one thing to do, never two that fight;
//   2. what needs this person now: approvals, open worker tasks, the house setup;
//   3. one simple tile per section (temperature, ammonia smell, humidity, water in words; numbers under «الأرقام»);
//   4. the day in one bar per section (timeline.js), big shortcuts, the assistant chat, the weather;
//   5. «التفاصيل»: the numbers, the safe limits and the 24 h charts (#25), closed by default.
// The worker gets his own home: three big buttons and his open tasks (workerHome below).
// Section levels come from status.js (the same rules as the gateway). Refreshes with the app every 30 s.

import { serverNow } from "../api.js";
import { lastNight } from "./night.js";
import { ago, esc, num } from "../format.js";
import { LEVELS, classify, needsAttention, tankHoursLeft, trend, waterToday } from "../status.js";
import { sectionAdvice, rhBand, rhState, ammoniaWord } from "../advice.js";
import * as charts from "./charts.js";
import * as extras from "./extras.js";
import * as timeline from "./timeline.js";
import { tip, icon, skeleton } from "../bits.js";
import { describeAction, heaterHasLevels, deviceAbsent, countAr, NOUN } from "../labels.js";
import { stillOpen as openTasks, taskText, mountList } from "./tasks.js";
import { openWizard } from "./house.js";
import { can, isWorker } from "../perm.js";

let chartsMounted = false;

let lastWizardState = null;
export function render(root, state, ctx) {
  lastWizardState = state;
  const sections = Object.entries(state.readings);
  if (!sections.length) {
    root.innerHTML = state.error && !state.updated
      ? `<div class="placeholder">لا توجد بيانات: المدجنة غير متصلة.</div>`
      : `<div class="stack home">${skeleton("hero")}${skeleton("tiles")}</div>`;
    chartsMounted = false;
    return;
  }
  if (isWorker(state)) return workerHome(root, state, ctx);

  // Build the page once; afterwards the parts are redrawn and the charts updated in place.
  if (!root.querySelector("#ovHero")) {
    root.innerHTML = `<div class="stack home">
      <div id="ovSetup"></div>
      <div class="ov-top"><div id="ovHero"></div><div id="ovNow"></div></div>
      <div id="ovNight"></div>
      <div id="ovSections"></div>
      <div id="ovQuick"></div>
      <details class="ov-more" id="ovMore"><summary class="card"><span><b>المساعد والطقس</b><small>اسأل المساعد، وحالة الجو في الخارج</small></span><span class="plus">+</span></summary>
        <div id="ovExtras"></div></details>
      <details class="card more-details" id="ovDetails">
        <summary><span><b>التفاصيل</b><small>حال العنبر في آخر ساعة، والأرقام، والحدود الآمنة، والرسوم البيانية لآخر 24 ساعة</small></span><span class="plus">+</span></summary>
        <div class="stack" id="ovDetailsBody"><div id="ovTimeline"></div><div id="ovKpis"></div><div id="ovCharts"></div></div>
      </details>
    </div>`;
    chartsMounted = false;
    if (!root.dataset.bound) {         // the page is rebuilt now and then; its click handler is added once
      root.dataset.bound = "1";
      root.addEventListener("click", e => {
        const w = e.target.closest("[data-wizard]");
        if (w) openWizard(lastWizardState || state, ctx);
        // the whole section card opens «الأرقام والأجهزة» (the link itself and anything inside stay as they are)
        const t = e.target.closest(".tile");
        if (t && !e.target.closest("details, a, button, input, select")) {
          const d = t.querySelector("details.tile-more");
          if (d) d.open = !d.open;
        }
      });
    }
    // on a phone the assistant and the weather fold under one line, so the sections and tasks come first;
    // on a wider screen they are always open (the line is hidden)
    const phone = matchMedia("(max-width: 640px)");
    const more = root.querySelector("#ovMore");
    const fit = () => { more.open = !phone.matches; };
    fit(); phone.addEventListener("change", fit);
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
      cam: state.camera?.enabled ? state.camera.sections?.[id] || null : null,
      frame: state.cameraFrames?.[id] || null,
    };
  });
  const profile = state.house?.profile || null;
  for (const x of rows) x.advice = sectionAdvice(x, g, profile);
  const advices = rows.map(x => x.advice).filter(Boolean);

  root.querySelector("#ovSetup").innerHTML = setupBanner(state);
  paintKeepOpen(root.querySelector("#ovHero"), hero(state, rows, advices));
  root.querySelector("#ovNow").innerHTML = needsYou(state);
  root.querySelector("#ovNight").innerHTML = lastNight(state);
  paintKeepOpen(root.querySelector("#ovSections"), `<div class="stack"><div class="title-row"><h2 class="section-title">الأقسام</h2></div>
    <div class="grid tiles" style="--n:${Math.max(1, Math.min(rows.length, 4))}">${rows.map(x => tile(x, g)).join("")}</div></div>`);
  timeline.render(root.querySelector("#ovTimeline"), state);
  root.querySelector("#ovQuick").innerHTML = quick(state);
  extras.render(root.querySelector("#ovExtras"), state, ctx);
  root.querySelector("#ovKpis").innerHTML = `${summary(rows, g)}
    <div class="title-row"><h3 class="sub-title">الحدود الآمنة</h3>${g ? tip(`حدود دليل التربية (Aviagen) لعمر ${countAr(g.age_days, NOUN.day)}.`) : ""}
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

// ---------- the worker's home: his three jobs, then his tasks ----------
function workerHome(root, state, ctx) {
  const open = openTasks(state);
  if (!root.querySelector(".worker-home")) {
    root.innerHTML = `<div class="stack narrow worker-home">
      <nav class="worker-btns" aria-label="ما تحتاجه الآن" id="wkBtns"></nav>
      <section class="wk-secs" aria-label="الأقسام الآن" id="wkSecs"></section>
      <section class="stack" aria-labelledby="wkTasks"><div class="title-row"><h2 class="section-title" id="wkTasks">مهامك الآن</h2><span class="count" id="wkCount"></span></div>
        <div class="stack" id="wkList"></div></section>
    </div>`;
  }
  root.querySelector("#wkBtns").innerHTML = `
    <a class="worker-btn primary" href="#tasks">${icon("task")}<b>مهامي</b><span class="num-badge">${open.length}</span></a>
    <a class="worker-btn" href="#flock/deaths">${icon("alert")}<b>سجّل نفوق</b></a>
    <a class="worker-btn" href="#flock/weigh">${icon("scale")}<b>زِن عيّنة</b></a>`;
  // where to look first: each section's temperature and one word
  const now = serverNow();
  const word = { normal: "طبيعي", warm: "دافئ", hot: "حار", critical: "خطر", cold: "بارد", air: "الهواء ثقيل", fault: "الحساس معطّل", stale: "لا قراءات" };
  root.querySelector("#wkSecs").innerHTML = Object.entries(state.readings).map(([id, r]) => {
    const st = classify(r, state.guidance, now);
    const tone = LEVELS[st.level]?.tone || "muted";
    const t = r && r.ok && st.level !== "stale" ? `<span class="num">${num(r.temp)}°</span>` : "";
    return `<div class="wk-sec tone-${tone}"><b>القسم ${esc(id)}</b>${t}<span class="pill tone-${tone}">${word[st.level] || "—"}</span></div>`;
  }).join("");
  const c = root.querySelector("#wkCount");
  c.textContent = open.length || ""; c.hidden = !open.length;
  mountList(root.querySelector("#wkList"), state, ctx);
}

// ---------- one answer per section ----------
const RANK = { crit: 5, hot: 4, warn: 3, cold: 3, muted: 2, watch: 1, ok: 0 };

function hero(state, rows, advices) {
  if (state.error) {
    return `<section class="hero tone-muted">${icon("wifi")}<div><h2>لا يوجد اتصال بالعنبر الآن</h2>
      <p>آخر ما وصل ظاهر أدناه، وقد يكون قديماً. نحاول مجدداً كل 30 ثانية.</p></div></section>`;
  }
  const updated = state.updated ? `آخر تحديث ${ago(state.updated)}` : "";
  // requests waiting for this person's decision: the top box never says «كل شيء طبيعي» above them
  const waitN = can(state, "approve") ? (state.pending || []).length : 0;
  const waitText = waitN === 1 ? "طلب واحد ينتظر قرارك" : waitN === 2 ? "طلبان ينتظران قرارك" : `${waitN} ${waitN <= 10 ? "طلبات تنتظر" : "طلباً ينتظر"} قرارك`;
  if (!advices.length) {
    const okText = rows.length === 1 ? "القسم طبيعي" : `الأقسام ${rows.length} كلها طبيعية`;
    if (waitN) {
      return `<section class="hero tone-warn">${icon("bell")}<div><h2>${rows.length === 1 ? "العنبر طبيعي" : "الأقسام طبيعية"} · ${waitText}</h2>
        <p>${okText}: الحرارة والهواء والماء كما يجب. لا يُنفَّذ أي طلب قبل قرارك.</p>
        <small>${updated}</small></div></section>`;
    }
    return `<section class="hero tone-ok">${icon("check")}<div><h2>كل شيء طبيعي</h2>
      <p>${okText}: الحرارة والهواء والماء كما يجب.</p>
      <small>${updated}</small></div></section>`;
  }
  const worst = advices.reduce((a, b) => (RANK[b.tone] > RANK[a.tone] ? b : a));
  const n = advices.length;
  const calm = worst.tone === "watch";            // only mild things: say so, don't sound an alarm
  const title = calm ? (rows.length === 1 ? "لا شيء عاجل: أمر للمتابعة" : `لا شيء عاجل · ${n === 1 ? "قسم واحد" : n === 2 ? "قسمان" : `${n} أقسام`} للمتابعة`)
    : n === 1
    ? (rows.length === 1 ? "العنبر يحتاج انتباهك" : `القسم ${esc(advices[0].section)} يحتاج انتباهك`)
    : `${n === 2 ? "قسمان يحتاجان" : `${n} أقسام تحتاج`} انتباهك`;
  const list = grouped([...advices].sort((a, b) => RANK[b.tone] - RANK[a.tone]));
  return `<section class="hero tone-${worst.tone}">${icon(calm ? "check" : worst.ico)}<div><h2>${title}</h2>
    <ul class="hero-list">${list.map(i => `<li class="tone-${i.tone}">${adviceHtml(i, rows.length > 1 ? sectionsText(i.sections, rows.length) : "")}</li>`).join("")}</ul>
    <small>${updated}</small></div></section>`;
}

/** The sentence, the «وأيضاً» line and the «ليش؟» numbers. `who` is «القسم 2» (or "" for one section). */
function adviceHtml(a, who, key = a.sections ? a.sections.join("-") : a.section) {
  const why = a.whyBy || [[a.section, a.why]];
  const whyLines = why.flatMap(([sec, list]) => list.map(t => (why.length > 1 ? `القسم ${sec}: ${t}` : t)));
  return `<p class="advice"><b>${who ? `${esc(who)}: ` : ""}${esc(a.what)}.</b> ${esc(a.todo)}</p>
    ${a.also.length ? `<p class="also">وأيضاً: ${esc(a.also.join(" "))}</p>` : ""}
    ${whyLines.length ? `<details class="why-box" data-key="why-${esc(key)}"><summary>ليش؟</summary><ul>${whyLines.map(t => `<li>${esc(t)}</li>`).join("")}</ul></details>` : ""}`;
}

/** The same advice in several sections is said once: «الأقسام 1 و2: الرطوبة عالية». */
function grouped(advices) {
  const by = new Map();
  for (const a of advices) {
    const k = [a.what, a.todo, ...a.also].join("|");
    if (!by.has(k)) by.set(k, { ...a, sections: [], whyBy: [] });
    by.get(k).sections.push(a.section);
    by.get(k).whyBy.push([a.section, a.why]);
  }
  return [...by.values()];
}

function sectionsText(secs, total) {
  if (secs.length === total && total > 1) return "كل الأقسام";
  if (secs.length === 1) return `القسم ${secs[0]}`;
  return `الأقسام ${secs.slice(0, -1).join("، ")} و${secs.at(-1)}`;
}

// ---------- what needs this person now ----------
function needsYou(state) {
  const items = [];
  const now = serverNow();
  for (const ap of [...state.pending].reverse()) {
    const mins = Math.max(0, Math.ceil((ap.expires - now) / 60000));
    const what = ap.action ? describeAction(ap.action) : `طلب #${ap.id}`;
    items.push(`<a class="now-item tone-hot" href="#approvals">
      ${icon("bell")}<span><b>${can(state, "approve") ? "المساعد يطلب موافقتك" : "طلب بانتظار موافقة المالك"}</b>
      <span>${esc(what)}${ap.action?.section ? ` · القسم ${esc(ap.action.section)}` : ""} · ينتهي خلال ${mins} د</span></span>
      <span class="go">${can(state, "approve") ? "راجِع الطلب" : "عرض"}</span></a>`);
  }
  // the worker's tasks are the worker's job: the owner sees how many, not each one
  const tasks = openTasks(state);
  if (tasks.length) {
    const n = tasks.length;
    items.push(`<a class="now-item tone-watch now-line" href="#tasks">
      ${icon("task")}<span><b>${n === 1 ? "مهمة واحدة عند العامل" : n === 2 ? "مهمتان عند العامل" : `${n} ${n <= 10 ? "مهام" : "مهمة"} عند العامل`}</b>
      <span>تُغلق عندما يضغط العامل «تم»</span></span><span class="go">عرض</span></a>`);
  }
  if (!items.length) return "";
  return `<section class="now" aria-labelledby="nowTitle"><h2 class="section-title" id="nowTitle">يحتاجك الآن</h2>
    <div class="now-list">${items.join("")}</div></section>`;
}

function setupBanner(state) {
  const h = state.house;
  if (!h || h.configured !== false || !can(state, "house")) return "";
  return `<section class="setup-banner">${icon("task")}<div><b>أكمل إعداد عنبرك</b>
    <span>أسئلة قصيرة عن التدفئة والتهوية والماء، ليعمل المساعد حسب طريقة عنبرك.</span></div>
    <button type="button" class="btn primary" data-wizard>ابدأ الإعداد</button></section>`;
}

// ---------- big shortcuts ----------
function quick(state) {
  const items = [];
  if (can(state, "log")) {
    items.push(["#flock/deaths", "alert", "سجّل النفوق", "عدد الطيور النافقة اليوم"]);
    items.push(["#flock/weigh", "scale", "زِن عيّنة", "أوزان بعض الطيور بالغرام"]);
  }
  // only actions here: «المهام» and «الإعدادات» are in the menu already
  return `<nav class="quick" aria-label="اختصارات">${items.map(([href, ico, t, s]) =>
    `<a href="${href}" class="quick-btn">${icon(ico)}<span><b>${t}</b><small>${s}</small></span></a>`).join("")}</nav>`;
}

// ---------- one simple tile per section ----------
const TEMP_WORD = { ok: ["مناسبة", "ok"], warn: ["دافئة", "warn"], hot: ["حارّة", "hot"], crit: ["حارّة جداً", "crit"], cold: ["باردة", "cold"] };

function tile(x, g) {
  const { id, r, st, water, advice } = x;
  const lv = LEVELS[st.level];
  const tone = advice ? advice.tone : lv.tone === "muted" ? "muted" : "ok";
  const plain = { ok: "طبيعي", watch: "للمتابعة", warn: "انتبه", hot: "انتبه", cold: "انتبه", crit: "خطر", muted: "لا قراءات" }[tone];
  const head = `<header><h3>القسم ${esc(id)}</h3><span class="pill tone-${tone}">${plain}</span></header>`;
  // the advice itself is said once, in the box at the top; the card only names it (no repeated paragraph)
  const say = advice ? `<p class="tile-tag tone-${advice.tone}">${esc(advice.what)}</p>` : "";
  if (!r || st.level === "stale") {
    return `<article class="card tile tone-${tone}">${head}${say || `<p class="tile-msg">${esc(st.problems[0] || "لا توجد قراءات")}</p>`}
      ${r ? `<p class="foot">آخر قراءة ${ago(r.time)}</p>` : ""}</article>`;
  }
  const { bad, tw, tt, nw, nt, rhWord, wWord } = words(x, g);
  return `<article class="card tile tone-${tone}">
    ${head}
    <div class="tile-temp"><span class="big ${bad ? "tone-muted" : `tone-${st.temp}`}"><span class="num">${num(r.temp)}</span><span class="deg">°</span></span>
      ${st.dt != null ? `<span class="target">المطلوب <span class="num">${num(r.temp - st.dt)}°</span></span>` : ""}</div>
    ${say}
    <ul class="plain">
      ${plainRow("thermo", "الحرارة", tw, tt)}
      ${plainRow("wind", "ريحة الأمونيا", nw, nt)}
      ${!bad && st.co2 !== "ok" ? plainRow("wind", "الهواء", "ثقيل (تهوية قليلة)", "warn") : ""}
      ${plainRow("water", "الرطوبة", rhWord[0], rhWord[1])}
      ${plainRow("water", "ماء الشرب", wWord[0], wWord[1])}
      ${camRows(x.cam)}
    </ul>
    <details data-key="sec-${esc(id)}" class="tile-more"><summary>الأرقام والأجهزة</summary>${card(x, g)}</details>
    <p class="foot">آخر قراءة ${ago(r.time)}</p>
  </article>`;
}

/** The plain words for one section (shared by the card and the table). */
function words(x, g) {
  const { r, st, water } = x;
  const bad = !r.ok;
  const [tw, tt] = bad ? ["غير معروفة", "muted"]
    : st.temp === "crit" && st.dt < 0 ? ["باردة جداً", "crit"] : TEMP_WORD[st.temp] || TEMP_WORD.ok;
  const [nw, nt] = bad ? ["غير معروفة", "muted"] : ammoniaWord(r.nh3, g);
  const hum = bad ? "" : rhState(r.rh, g);
  const rhWord = bad ? ["غير معروفة", "muted"] : hum === "dry" ? ["منخفضة", "watch"] : hum === "humid" ? ["عالية", "watch"] : ["مناسبة", "ok"];
  const tank = r.tank_l == null ? null : water.fraction != null ? `${pct(water.fraction)}` : `${num(r.tank_l, 0)} لتر`;
  const wWord = water.alert ? ["يشربون أقل", "warn"] : water.low ? [`منخفض${tank ? ` · ${tank}` : ""}`, "warn"] : tank ? [`متوفر · ${tank}`, "ok"] : ["—", "muted"];
  return { bad, tw, tt, nw, nt, rhWord, wWord };
}

// ---------- the top-view camera (camera branch) ----------
/** The camera's word for the chicks, and a line for a bird that hasn't moved; nothing without a camera. */
function camRows(c) {
  if (!c) return "";
  let word;
  if (!c.frames || c.stale) word = ["الكاميرا لا ترسل", "muted"];
  else if (c.layout === "huddled") word = [c.sign_ar?.includes("الدفاية") ? "متلاصقة عند الدفاية" : "متلاصقة", "cold"];
  else if (c.layout === "few") word = ["قليلة تحت الكاميرا", "muted"];
  else if (c.layout === "even") word = ["منتشرة", "ok"];
  else word = ["لا يمكن الحكم", "muted"];
  const still = c.stale ? [] : c.still || [];
  return plainRow("eye", "الصيصان (الكاميرا)", word[0], word[1])
    + (still.length ? (still.length === 1 ? plainRow("alert", "طير لم يتحرّك", `منذ ${still[0].still_min} د`, "warn")
      : plainRow("alert", "طيور لم تتحرّك", String(still.length), "warn")) : "");
}

/** A drawing of what the camera detected (from numbers: the camera never sends a picture).
 *  Nothing when the camera has stopped: an old drawing would look live. */
function camView(c, f) {
  if (!c || !c.frames || c.stale || !f || !f.view) return "";
  const v = f.view, W = (v.x1 - v.x0) * 100, H = (v.y1 - v.y0) * 100;
  const X = x => ((x - v.x0) * 100).toFixed(0), Y = y => ((v.y1 - y) * 100).toFixed(0);   // north at the top
  const still = c.still || [];
  const dots = (f.birds || []).map(([x, y]) => `<circle cx="${X(x)}" cy="${Y(y)}" r="6"/>`).join("");
  const rings = still.map(p => `<circle class="still" cx="${X(p.x)}" cy="${Y(p.y)}" r="16"/>`).join("");
  const stove = f.stove ? `<circle class="stove" cx="${X(f.stove[0])}" cy="${Y(f.stove[1])}" r="30"/>` : "";
  const area = c.view ? `نحو ${num(c.view.area_m2, 0)} م²${c.view.stove_in_view ? " حول الدفاية" : ""}، أي ${num(c.view.share * 100, 0)}% من القسم` : "";
  return `<figure class="cam-view">
    <svg viewBox="0 0 ${W.toFixed(0)} ${H.toFixed(0)}" role="img" aria-label="رسم لما تكتشفه الكاميرا">${stove}${dots}${rings}</svg>
    <figcaption>${icon("eye")}ما تكتشفه الكاميرا: ${area} · ${countAr((f.birds || []).length, NOUN.bird)}${still.length ? ` · <b>الدائرة الحمراء: طير لم يتحرّك</b>` : ""}
      <small>رسم من أرقام الكاميرا؛ لا تُرسل الكاميرا صوراً ولا تُحفظ.</small></figcaption>
  </figure>`;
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

// ---------- safe ranges (the breeding handbook, for the flock's age) ----------
// Shown in words so a visitor with no poultry background knows what "normal" is.
function rhText(g) {
  const [lo, hi] = rhBand(g);
  if (lo != null && hi != null) return `${num(lo, 0)}–${num(hi, 0)}٪`;
  if (hi != null) return `حتى ${num(hi, 0)}٪`;
  if (lo != null) return `من ${num(lo, 0)}٪`;
  return `${num(g.rh_ideal_pct[0], 0)}–${num(g.rh_ideal_pct[1], 0)}٪`;
}

const rhTone = (rh, g) => (rhState(rh, g) ? "warn" : "ok");

function limitsLine(g) {
  if (!g) return "";
  const item = (name, val) => `<span class="limit"><b>${name}</b> ${val}</span>`;
  return `<div class="limits-line">
    <span class="muted">الحدود الآمنة لعمر ${countAr(g.age_days, NOUN.day)}:</span>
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
function card({ r, history, st, water, hoursLeft, cam, frame }, g) {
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
      ${camView(cam, frame)}
      ${st.problems.length ? `<ul class="problems">${st.problems.map(p => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
    </div>`;
}

/** What the section's equipment is doing now, as the node reported it with this reading. */
const DEV_ICON = { "المراوح": "fan", "الشبابيك": "curtain", "الدفاية": "heater", "الرذاذ": "mist", "الإنذار": "alarm" };
function devicesRow(r, bad) {
  let d = r.devices;
  if (typeof d === "string") { try { d = JSON.parse(d); } catch { d = null; } }
  if (!d || typeof d !== "object") return "";
  const items = [];
  if (d.fan != null && !deviceAbsent("fan")) items.push(["المراوح", Number(d.fan) ? `${num(d.fan, 0)}%` : "متوقفة", Number(d.fan) > 0]);
  if (d.curtain != null && !deviceAbsent("curtain")) items.push(["الشبابيك", Number(d.curtain) ? `مفتوحة ${num(d.curtain, 0)}%` : "مغلقة", Number(d.curtain) > 0]);
  if (d.heater != null && !deviceAbsent("heater")) items.push(["الدفاية", !Number(d.heater) ? "مطفأة" : !heaterHasLevels() ? "تعمل" : `المستوى ${num(d.heater, 0)}`, Number(d.heater) > 0]);
  if (d.mist != null && !deviceAbsent("mist")) items.push(["الرذاذ", Number(d.mist) ? `${num(d.mist, 0)} ث` : "متوقف", Number(d.mist) > 0]);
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

function hoursText(h) {
  if (h >= 48) return countAr(h / 24, NOUN.day);
  if (h >= 1) return countAr(h, NOUN.hour);
  return countAr(Math.max(1, Math.round(h * 60)), NOUN.minute);
}
