// Home page extras: outside weather and a box to give the agent a goal (owner only). Each loads on
// its own schedule, so a slow or missing endpoint (an older gateway without /weather) never holds up
// the house status. The worker's tasks have their own page (tasks.js), the flock log too (flock.js).

import * as api from "../api.js";
import { clock, esc, num } from "../format.js";
import { tip, icon, empty } from "../bits.js";
import { can } from "../perm.js";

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
let goalBusy = false, goalAnswer = null;
let el = null, st = null;

/** `container` gets the weather and, for the owner, the goal box. */
export function render(container, state) {
  el = container; st = state;
  const now = Date.now();
  if (now - weatherAt > 10 * 60_000) { weatherAt = now; loadWeather(); }
  draw();
}

/** Redraw only when something changed, and never while someone is typing in a form here
 *  (the overview refreshes every few seconds). Open «+» sections stay open. */
const lastHtml = new WeakMap();
function typing(box) {
  if (listening && box.contains(document.getElementById("goalText"))) return true;   // words are arriving by voice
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
}

function build() {
  return `
    <div class="extras">
      ${can(st, "goal") ? goalCard() : ""}
      ${weatherCard()}
    </div>`;
}

function wire() {
  el.querySelectorAll("[data-goal]").forEach(b => b.addEventListener("click", () => {
    el.querySelector("#goalText").value = GOALS[+b.dataset.goal][1];
    el.querySelector("#goalText").focus();
  }));
  el.querySelector("#goalForm")?.addEventListener("submit", sendGoal);
  el.querySelector("#micBtn")?.addEventListener("click", toggleMic);
}

// ---------- the goal by voice ----------
// The browser's speech recognition (Chrome sends the audio to its own speech service, so it needs the
// internet). The words appear in the box as they are spoken; nothing is sent until the owner reads
// them and presses «أرسل للوكيل». Hidden where the API is missing or the page is not https/localhost.
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
const MIC_OK = !!SR && window.isSecureContext;
const LANGS = ["ar-SY", "ar"];
const MIC_ERRORS = {
  "not-allowed": "اسمح للمتصفح باستعمال الميكروفون",
  "service-not-allowed": "اسمح للمتصفح باستعمال الميكروفون",
  "no-speech": "لم أسمع شيئاً، حاول مرة أخرى",
  "audio-capture": "لا يوجد ميكروفون يعمل على هذا الجهاز",
  "network": "التعرّف على الكلام يحتاج إنترنت، اكتب الهدف بدلاً من ذلك",
};
let rec = null, listening = false, micError = "", langIndex = 0, spokenBase = "";

function noteSeen() { try { return localStorage.getItem("fg.voiceNote") === "1"; } catch { return false; } }

function micButton() {
  return listening
    ? `<button type="button" class="btn mic-btn listening" id="micBtn" aria-pressed="true"><i class="mic-dot" aria-hidden="true"></i>أستمع… اضغط للإيقاف</button>`
    : `<button type="button" class="btn mic-btn" id="micBtn" aria-pressed="false" ${goalBusy ? "disabled" : ""}>${icon("mic")}تكلّم</button>`;
}

/** Update only the button and the message: a full redraw would lose what is being spoken. */
function micUi() {
  const b = el?.querySelector("#micBtn");
  if (b) b.outerHTML = micButton();
  el?.querySelector("#micBtn")?.addEventListener("click", toggleMic);
  const m = el?.querySelector("#micMsg");
  if (m) { m.textContent = micError; m.hidden = !micError; }
}

function toggleMic() {
  if (listening) { rec?.stop(); return; }
  micError = "";
  if (!navigator.onLine) { micError = MIC_ERRORS.network; micUi(); return; }
  try { localStorage.setItem("fg.voiceNote", "1"); } catch { /* the note shows again next time */ }
  const box = el.querySelector("#goalText");
  spokenBase = box.value.trim() ? box.value.trim() + " " : "";
  start();
}

function start() {
  rec = new SR();
  rec.lang = LANGS[langIndex];
  rec.interimResults = true;
  rec.continuous = true;
  rec.onresult = e => {
    let text = "";
    for (let i = 0; i < e.results.length; i++) text += e.results[i][0].transcript;
    const box = el.querySelector("#goalText");
    if (box) box.value = spokenBase + text.trim();
  };
  rec.onerror = e => {
    if (e.error === "language-not-supported" && langIndex < LANGS.length - 1) { langIndex++; retry = true; return; }
    if (e.error !== "aborted") micError = MIC_ERRORS[e.error] || "تعذّر التعرّف على الكلام، اكتب الهدف بدلاً من ذلك";
  };
  rec.onend = () => {
    if (retry) { retry = false; start(); return; }
    listening = false; rec = null; micUi();
    el.querySelector("#goalText")?.focus();
  };
  try { rec.start(); listening = true; }
  catch { listening = false; micError = "تعذّر تشغيل الميكروفون"; }
  micUi();
}
let retry = false;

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

// ---------- goal for the agent ----------
function goalCard() {
  return `
    <article class="card extra-card goal-card">
      <h2>${icon("chat")}اطلب من الوكيل ${tip("اكتب هدفاً لا سؤالاً: يقسمه الوكيل إلى خطوات، ويقرأ الحساسات والطقس ودليل Aviagen، ويقترح إجراءات تمرّ على قواعد الأمان الثابتة. وينتظر الحساس منها موافقتك.")}</h2>
      <div class="goal-quick">${GOALS.map((g, i) => `<button type="button" class="chip-btn" data-goal="${i}">${esc(g[0])}</button>`).join("")}</div>
      <form id="goalForm">
        <textarea id="goalText" rows="2" placeholder="مثلاً: قيّم حالة العنبر الآن، وأخبرني بأهم مشكلة وكيف أحلّها" ${goalBusy ? "disabled" : ""}></textarea>
        <div class="goal-row">
          <button class="btn primary" type="submit" ${goalBusy ? "disabled" : ""}>${goalBusy ? "الوكيل يعمل…" : "أرسل للوكيل"}</button>
          ${MIC_OK ? micButton() : ""}
        </div>
        ${MIC_OK ? `<p class="mic-msg" id="micMsg" ${micError ? "" : "hidden"}>${esc(micError)}</p>` : ""}
        ${MIC_OK && !noteSeen() ? `<p class="voice-note">التعرّف على الكلام تقدّمه خدمة المتصفح وتحتاج إنترنت؛ لا تذكر أسماء أو أرقام هواتف.</p>` : ""}
      </form>
      ${goalAnswer ? `<div class="goal-answer ${goalAnswer.tone}"><b>${goalAnswer.title}</b><p>${answerHtml(goalAnswer.text)}</p>${goalAnswer.steps ? `<small class="muted">${goalAnswer.steps}</small>` : ""}</div>` : ""}
    </article>`;
}

async function sendGoal(e) {
  e.preventDefault();
  const text = el.querySelector("#goalText").value.trim();
  if (!text || goalBusy) return;
  if (listening) rec?.abort();      // the owner read the words and pressed send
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

/** The agent's answer: escaped, with its **bold** and line breaks shown instead of raw markdown (16 Dec). */
function answerHtml(text) {
  return esc(text || "").replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\*\*/g, "");   // the box keeps line breaks (pre-wrap)
}

