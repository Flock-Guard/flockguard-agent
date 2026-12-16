// Overview extras under the section cards: outside weather, the worker's tasks today, and a
// box to give the agent a goal (owner only). Each loads on its own schedule, so a slow or
// missing endpoint (an older gateway without /weather) never holds up the section cards.

import * as api from "../api.js";
import { clock, esc, num } from "../format.js";
import { tip, icon, empty } from "../bits.js";
import { toast, confirmBox, busy } from "../ui.js";

// Goals that help the worker: he says only what he alone knows (what he sees, what happens on the
// farm); the agent reads the sensors, the forecast, the water log and the handbook itself.
// The first three are the competition's goals.
const GOALS = [
  ["قيّم العنبر", "قيّم حالة العنبر، واضبط التدفئة والتهوية حسب الحاجة، وأرسل لي تقريراً بالتوصيات"],
  ["فوج جديد", "فوج جديد يصل يوم الأحد. جهّز المدجنة."],
  ["انخفاض الماء", "راقب استهلاك الماء اليومي في المدجنة، وحدّد سبب انخفاضه، وأبلغني بما يلزم"],
  ["أيّ قسم أزور أولاً؟", "راجع الأقسام كلها وأخبرني أيّها يحتاج زيارتي أولاً ولماذا، وماذا أفحص فيه بيدي"],
  ["جهّز لليلة", "راجع توقعات الطقس للساعات القادمة وجهّز العنبر لها بنفسك، وأخبرني بما فعلت"],
  ["لخّص آخر 12 ساعة", "لخّص لي ما حدث في العنبر في آخر 12 ساعة وما الذي فعلته، وهل بقي شيء يحتاجني"],
  ["هل الحساسات سليمة؟", "تحقّق من الحساسات كلها: أيّ قراءة لا يمكن الوثوق بها، وماذا أفحص فيها بيدي؟"],
  ["الصيصان متجمّعة", "الصيصان متجمّعة تحت المدافئ في القسم 2، ما السبب وماذا أفعل؟"],
];

let weather = null, weatherAt = 0, weatherErr = "";
let tasks = null, tasksAt = 0;
let goalBusy = false, goalAnswer = null;
let flock = null, flockAt = 0, flockErr = "";
let el = null, flockEl = null, st = null;

/** `container` gets weather, tasks and the goal box; `flockContainer` (below the charts) the flock log. */
export function render(container, state, flockContainer = null) {
  el = container; flockEl = flockContainer; st = state;
  const now = Date.now();
  if (now - weatherAt > 10 * 60_000) { weatherAt = now; loadWeather(); }
  if (now - tasksAt > 25_000) { tasksAt = now; loadTasks(); }
  if (now - flockAt > 30_000) { flockAt = now; loadFlock(); }
  draw();
}

/** Redraw only when something changed, and never while someone is typing in a form here
 *  (the overview refreshes every few seconds). Open «+» sections stay open. */
const lastHtml = new WeakMap();
function typing(box) {
  const a = document.activeElement;
  if (a && box.contains(a) && a.matches("input, textarea, select")) return true;
  return [...box.querySelectorAll("input, textarea")].some(i => i.value.trim() !== "");
}

function paint(box, html, force, after) {
  if (!box || (!force && (html === lastHtml.get(box) || typing(box)))) return;
  const open = [...box.querySelectorAll("details")].map(d => d.open);
  lastHtml.set(box, html);
  box.innerHTML = html;
  box.querySelectorAll("details").forEach((d, i) => { if (open[i]) d.open = true; });
  after();
}

function draw(force = false) {
  if (!el) return;
  paint(el, build(), force, wire);
  paint(flockEl, flockEl ? `<div class="extras">${flockCard()}</div>` : "", force, wireFlock);
}

function build() {
  const canGoal = !st.readOnly;
  return `
    <div class="extras">
      ${weatherCard()}
      ${tasksCard()}
      ${canGoal ? goalCard() : ""}
      ${flockEl ? "" : flockCard()}
    </div>`;
}

function wire() {
  el.querySelectorAll("[data-goal]").forEach(b => b.addEventListener("click", () => {
    el.querySelector("#goalText").value = GOALS[+b.dataset.goal][1];
    el.querySelector("#goalText").focus();
  }));
  el.querySelector("#goalForm")?.addEventListener("submit", sendGoal);
  if (!flockEl) wireFlock();
}

// ---------- weather ----------
async function loadWeather() {
  try { weather = await api.getWeather(72); weatherErr = ""; }
  catch (e) { weather = null; weatherErr = e.status === 404 ? "البوابة نسخة أقدم لا تدعم توقعات الطقس" : e.status === 503 ? "خدمة الطقس لا تستجيب حالياً" : e.message; }
  draw();
}

function weatherCard() {
  if (!weather) {
    return `<article class="card extra-card"><h2>${icon("sun")}الطقس في الخارج</h2>${weatherErr ? empty("sun", weatherErr) : `<div class="skeleton"></div>`}</article>`;
  }
  const h = weather.hours || [];
  const next24 = h.slice(0, 24);
  const t = next24.map(x => x.temp).filter(v => v != null);
  const rain = next24.reduce((a, x) => a + (x.rain_mm || 0), 0);
  const wind = Math.max(0, ...next24.map(x => x.wind_kmh || 0));
  const inside = Object.values(st.readings || {}).filter(r => r && r.ok && r.temp != null).map(r => r.temp);
  const inAvg = inside.length ? inside.reduce((a, b) => a + b, 0) / inside.length : null;
  const nowT = h[0]?.temp;
  // three days at a glance: min/max per day
  const days = [];
  for (let d = 0; d < 3; d++) {
    const part = h.slice(d * 24, d * 24 + 24).map(x => x.temp).filter(v => v != null);
    if (part.length) days.push({ d, lo: Math.min(...part), hi: Math.max(...part), rain: h.slice(d * 24, d * 24 + 24).reduce((a, x) => a + (x.rain_mm || 0), 0) });
  }
  const dayName = d => ["اليوم", "غداً", "بعد غد"][d];
  const cmp = nowT != null && inAvg != null
    ? (nowT < inAvg - 1 ? `الخارج أبرد من الداخل بـ ${num(inAvg - nowT)} °م: فتح الستائر يبرّد العنبر`
      : nowT > inAvg + 1 ? `الخارج أحرّ من الداخل بـ ${num(nowT - inAvg)} °م: فتح الستائر يسخّن العنبر`
      : "حرارة الخارج والداخل متقاربة")
    : "";
  return `
    <article class="card extra-card">
      <header class="card-head-row"><h2>${icon("sun")}الطقس في الخارج</h2>${weather.source === "open-meteo" ? `<span class="muted small">Open-Meteo</span>` : `<span class="tag warn">${weather.source === "fixed" ? "طقس ثابت (عرض)" : "طقس المحاكاة"}</span>`}</header>
      <div class="wx-now">
        <div class="big"><span class="num">${nowT != null ? num(nowT) : "—"}</span><span class="deg">°</span></div>
        <div class="wx-facts">
          <div>الداخل (معدّل الأقسام) <b class="num">${inAvg != null ? num(inAvg) + "°" : "—"}</b></div>
          <div>رياح حتى <b class="num">${num(wind, 0)}</b> كم/س · مطر <b class="num">${num(rain)}</b> مم (24 س)</div>
        </div>
      </div>
      ${cmp ? `<p class="wx-hint">${esc(cmp)}</p>` : ""}
      <ul class="wx-days">${days.map(x => `<li><span>${dayName(x.d)}</span><b class="num">${num(x.lo, 0)}°–${num(x.hi, 0)}°</b>${x.rain >= 0.5 ? `<small>مطر ${num(x.rain)} مم</small>` : ""}</li>`).join("")}</ul>
    </article>`;
}

// ---------- worker tasks ----------
async function loadTasks() {
  try {
    const acts = await api.getActions();
    const midnight = new Date(api.serverNow()); midnight.setHours(0, 0, 0, 0);
    tasks = acts.filter(a => a.device === "worker_task" && a.time >= midnight && a.status !== "rejected_by_rules")
      .sort((a, b) => b.time - a.time);
  } catch { tasks = tasks || null; }
  draw();
}

function tasksCard() {
  const STATUS = { done: ["أُرسلت للعامل", "ok"], executing: ["قيد الإرسال", "muted"], waiting_approval: ["بانتظار المالك", "warn"],
    expired: ["انتهت المهلة", "muted"], rejected_by_owner: ["رفضها المالك", "muted"] };
  return `
    <article class="card extra-card">
      <header class="card-head-row"><h2>${icon("task")}مهام العامل اليوم ${tip("يرسل الوكيل مهمة للعامل عندما يلزم عمل يدوي: تفقد خط الماء، تبديل الفرشة، فحص حساس…")}</h2>${tasks && tasks.length ? `<span class="count">${tasks.length}</span>` : ""}</header>
      ${tasks == null ? `<div class="skeleton"></div>`
        : !tasks.length ? empty("check", "لا توجد مهام اليوم", "لا مهام للعامل من الوكيل")
        : `<ul class="task-list">${tasks.slice(0, 6).map(a => {
            const [label, tone] = STATUS[a.status] || [a.status, "muted"];
            const text = typeof a.value === "string" ? a.value : (a.detail?.value ?? "");
            return `<li><div><b>${esc(text || "مهمة")}</b><small class="muted">${a.section ? `القسم ${esc(a.section)} · ` : ""}${clock(a.time)}</small></div>
              <span class="pill tone-${tone}">${esc(label)}</span></li>`;
          }).join("")}</ul>${tasks.length > 6 ? `<a class="small" href="#log">كل المهام في سجل القرارات</a>` : ""}`}
    </article>`;
}

// ---------- goal for the agent ----------
function goalCard() {
  return `
    <article class="card extra-card goal-card">
      <h2>${icon("spark")}اطلب من الوكيل ${tip("اكتب هدفاً لا سؤالاً: يقسمه الوكيل إلى خطوات، ويقرأ الحساسات والطقس ودليل Aviagen، ويقترح إجراءات تمرّ على قواعد الأمان الثابتة. وينتظر الحساس منها موافقتك.")}</h2>
      <div class="goal-quick">${GOALS.map((g, i) => `<button type="button" class="chip-btn" data-goal="${i}">${esc(g[0])}</button>`).join("")}</div>
      <form id="goalForm">
        <textarea id="goalText" rows="2" placeholder="مثلاً: قيّم حالة العنبر الآن، وأخبرني بأهم مشكلة وكيف أحلّها" ${goalBusy ? "disabled" : ""}></textarea>
        <button class="btn primary" type="submit" ${goalBusy ? "disabled" : ""}>${goalBusy ? "الوكيل يعمل…" : "أرسل للوكيل"}</button>
      </form>
      ${goalAnswer ? `<div class="goal-answer ${goalAnswer.tone}"><b>${goalAnswer.title}</b><p>${answerHtml(goalAnswer.text)}</p>${goalAnswer.steps ? `<small class="muted">${goalAnswer.steps}</small>` : ""}</div>` : ""}
    </article>`;
}

async function sendGoal(e) {
  e.preventDefault();
  const text = el.querySelector("#goalText").value.trim();
  if (!text || goalBusy) return;
  goalBusy = true; goalAnswer = null; draw(true);
  el.querySelector("#goalText").value = text;
  try {
    const r = await api.sendGoal(text);
    const off = /no language model/i.test(r.answer || "");
    goalAnswer = off
      ? { tone: "tone-warn", title: "الوكيل متوقف", text: "لا يوجد مفتاح للنموذج اللغوي (FG_LLM_API_KEY) على هذه البوابة. المراقبة وقواعد الأمان تعمل، لكن الوكيل لا يخطط." }
      : { tone: "tone-ok", title: "جواب الوكيل", text: r.answer || "انتهى دون جواب مكتوب.", steps: r.trace ? `${r.trace.length} خطوة · التفاصيل في سجل القرارات` : "" };
  } catch (err) {
    goalAnswer = { tone: "tone-crit", title: "لم يصل الهدف", text: err.status === 401 || err.status === 403 ? "إرسال الأهداف من صلاحية المالك فقط." : err.message };
  } finally {
    goalBusy = false; draw(true);
  }
}

// ---------- flock log: deaths, night visits, energy (impact measures, Table 11) ----------
const FUEL = { diesel_l: "لتر مازوت", coal_kg: "كغ فحم", gas_kg: "كغ غاز", wood_kg: "كغ حطب" };
const KIND_AR = { mortality: "نفوق", night_visit: "زيارة ليلية", fuel: "وقود", electricity: "كهرباء" };
const SRC_AR = { owner: "المالك", worker: "العامل", dashboard: "اللوحة", "telegram:owner": "المالك · تيليجرام", "telegram:worker": "العامل · تيليجرام" };

/** The agent's answer: escaped, with its **bold** and line breaks shown instead of raw markdown (16 Dec). */
function answerHtml(text) {
  return esc(text || "").replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\*\*/g, "");   // the box keeps line breaks (pre-wrap)
}

/** Who may write here: behind the portal by role; without it, unless the proxy is read-only. */
function flockRole() {
  if (st.me) return st.me.role === "owner" || st.me.role === "admin" ? "owner" : st.me.role === "worker" ? "worker" : null;
  return st.readOnly ? null : "owner";
}

async function loadFlock() {
  try { flock = await api.getFlock(); flockErr = ""; }
  catch (e) { flockErr = e.status === 404 ? "البوابة نسخة أقدم لا تدعم سجل الفوج" : e.message; }
  draw();
}

function flockCard() {
  const role = flockRole();
  const title = `<h2>${icon("task")}سجل الفوج ${tip("مقاييس الأثر في المقترح (الجدول 11) التي لا تُقاس تلقائياً: النفوق، وزيارات الليل، والطاقة. يسجّل العامل النفوق، ويسجّل المالك الباقي. ويمكن إرسالها عبر تيليجرام: «نفوق 3»، «زيارة»، «وقود 20 لتر مازوت»، «كهرباء 150». لا يبني الوكيل قراراته على هذه الأرقام، فهي للتقرير فقط.")}</h2>`;
  if (!flock) {
    return `<article class="card extra-card flock-card">${title}${flockErr ? empty("task", flockErr) : `<div class="skeleton"></div>`}</article>`;
  }
  const m = flock.mortality, secs = Object.keys(st.readings || {});
  const recent = flock.entries.slice(0, 5);
  return `
    <article class="card extra-card flock-card">
      <header class="card-head-row">${title}<span class="muted small">عمر الفوج ${num(flock.age_days, 0)} يوم</span></header>
      <div class="flock-stats">
        <div><span>نفوق اليوم</span><b class="num">${m.today}</b></div>
        <div><span>نفوق الفوج</span><b class="num">${m.flock}</b>${m.flock && m.pct != null ? `<small class="num">${num(m.pct, 2)}% من ${flock.birds}</small>` : ""}</div>
        <div><span>زيارات الليل</span><b class="num">${flock.night_visits.week}</b><small>هذا الأسبوع</small></div>
        ${m.past_avg != null ? `<div><span>الأفواج السابقة</span><b class="num">${m.past_avg}</b><small>متوسط النفوق</small></div>` : ""}
      </div>
      ${role ? `
      <form class="flock-form" id="deathForm">
        <label>نفوق اليوم<input type="number" name="value" min="1" max="20000" step="1" inputmode="numeric" placeholder="عدد" required></label>
        ${secs.length > 1 ? `<label>القسم<select name="section"><option value="">كل الأقسام</option>${secs.map(x => `<option value="${esc(x)}">القسم ${esc(x)}</option>`).join("")}</select></label>` : ""}
        <button class="btn primary" type="submit">سجّل</button>
      </form>` : ""}
      ${role === "owner" ? `
      <div class="flock-actions">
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
      </div>` : ""}
      ${recent.length ? `<ul class="flock-entries">${recent.map(e => `
        <li><span><span><b>${KIND_AR[e.kind] || e.kind}${e.kind === "night_visit" ? "" : ` ${entryValue(e)}`}</b>${e.section ? ` · القسم ${esc(e.section)}` : ""}${String(e.flock || "").startsWith("past") || (e.note || "").includes("ذاكرة") ? " · فوج سابق" : ""}</span>
          <small class="muted">${esc(e.day)} · ${SRC_AR[e.source] || esc(e.source)}</small></span>
          ${role === "owner" ? `<button type="button" class="icon-btn" data-del="${e.id}" aria-label="حذف القيد" title="حذف القيد">×</button>` : ""}</li>`).join("")}</ul>`
        : empty("task", "لا توجد قيود لهذا الفوج بعد", role === "worker" ? "سجّل النفوق يومياً من هنا أو عبر تيليجرام" : "النفوق اليومي أهم رقم: ابدأ به")}
    </article>`;
}

function entryValue(e) {
  if (e.kind === "fuel") return `${num(e.value, e.value % 1 ? 1 : 0)} ${FUEL[e.unit] || e.unit}`;
  if (e.kind === "electricity") return `${num(e.value, e.value % 1 ? 1 : 0)} كيلوواط ساعي`;
  return num(e.value, 0);
}

async function addEntries(list, button, okText) {
  await busy(button, async () => {
    try {
      let last;
      for (const e of list) last = await api.addFlockEntry(e);
      if (last) flock = last.summary;
      toast(okText, "ok");
      draw(true);                      // clears the form
    } catch (err) {
      toast(err.message, "crit");      // keep what was typed so it can be fixed
    }
  });
}

function wireFlock() {
  const box = flockEl || el;
  const f = box.querySelector("#deathForm");
  f?.addEventListener("submit", e => {
    e.preventDefault();
    const d = new FormData(f), v = Number(d.get("value")), sec = d.get("section") || null;
    addEntries([{ kind: "mortality", value: v, section: sec }], f.querySelector("button"),
      `سُجّل: نفوق ${v}${sec ? ` في القسم ${sec}` : ""}`);
  });
  box.querySelector("#visitBtn")?.addEventListener("click", e =>
    addEntries([{ kind: "night_visit", value: 1 }], e.currentTarget, "سُجّلت زيارة الليلة"));
  const en = box.querySelector("#energyForm");
  en?.addEventListener("submit", e => {
    e.preventDefault();
    const d = new FormData(en), list = [];
    if (Number(d.get("fuel")) > 0) list.push({ kind: "fuel", value: Number(d.get("fuel")), unit: d.get("unit") });
    if (Number(d.get("kwh")) > 0) list.push({ kind: "electricity", value: Number(d.get("kwh")) });
    if (!list.length) return toast("اكتب كمية الوقود أو الكهرباء", "warn");
    addEntries(list, en.querySelector("button"), "سُجّلت طاقة الفوج");
  });
  const pf = box.querySelector("#pastForm");
  pf?.addEventListener("submit", e => {
    e.preventDefault();
    const d = new FormData(pf), fl = d.get("flock"), note = "من ذاكرة المالك", list = [];
    if (Number(d.get("deaths")) > 0) list.push({ kind: "mortality", value: Number(d.get("deaths")), flock: fl, note });
    if (Number(d.get("fuel")) > 0) list.push({ kind: "fuel", value: Number(d.get("fuel")), unit: d.get("unit"), flock: fl, note });
    if (!list.length) return toast("اكتب النفوق أو الوقود لهذا الفوج", "warn");
    addEntries(list, pf.querySelector("button"), "حُفظت أرقام الفوج السابق");
  });
  box.querySelectorAll("[data-del]").forEach(b => b.addEventListener("click", async () => {
    const ok = await confirmBox({ title: "حذف القيد؟", text: "يبقى القيد محفوظاً في السجل، لكنه لا يُحتسب في الأرقام.", ok: "احذف", danger: true });
    if (!ok) return;
    try { flock = (await api.deleteFlockEntry(Number(b.dataset.del))).summary; toast("حُذف القيد", "ok"); }
    catch (err) { toast(err.message, "crit"); }
    draw(true);
  }));
}
