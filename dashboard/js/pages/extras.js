// Home page extras for the owner: the assistant chat and the outside weather. Each loads on its own
// schedule, so a slow or missing endpoint (an older gateway without /weather or /goals/chat) never holds
// up the house status. The worker has his own home (overview.js workerHome) without these.
//
// The chat (GET /goals/chat) reads like a phone messenger: the owner's message, the assistant's steps as
// short ticked lines («قرأت الحساسات ✓», a coloured chip when a step was an action), a request it made
// for approval as a card with «وافق / ارفض», then its answer. While a goal runs the thread says «يفكّر…»
// and is read again every 3 s. What the owner typed stays in the box until the gateway took it.
// Before anyone types, /health says whether the assistant can answer at all.

import * as api from "../api.js";
import { serverNow } from "../api.js";
import { clock, esc, num } from "../format.js";
import { tip, icon, empty, skeleton } from "../bits.js";
import { can } from "../perm.js";
import { categoryChip, describeAction } from "../labels.js";
import { errorText } from "../ui.js";
import { decideApproval } from "./approvals.js";

// Goals that help most (the first three are the competition's goals). Fewer, bigger chips.
const GOALS = [
  ["قيّم العنبر", "قيّم حالة العنبر، واضبط التدفئة والتهوية حسب الحاجة، وأرسل لي تقريراً بالتوصيات"],
  ["فوج جديد", "فوج جديد يصل يوم الأحد. جهّز المدجنة."],
  ["انخفاض الماء", "راقب استهلاك الماء اليومي في المدجنة، وحدّد سبب انخفاضه، وأبلغني بما يلزم"],
  ["أيّ قسم أزور أولاً؟", "راجع الأقسام كلها وأخبرني أيّها يحتاج زيارتي أولاً ولماذا، وماذا أفحص فيه بيدي"],
];

// a step without a found_ar line (an older gateway): what the tool does, in the assistant's voice
const TOOL_AR = { get_flock_log: "قرأت سجل الفوج", get_readings: "قرأت الحساسات", get_history: "راجعت السجل واستهلاك الماء",
  get_guidance: "قرأت حدود دليل التربية", get_weather_forecast: "قرأت توقعات الطقس", get_recent_actions: "راجعت ما فُعل مؤخراً", get_flock_view: "نظرت عبر الكاميرا",
  propose_action: "اقترحت إجراءً", send_alert: "أرسلت تنبيهاً", write_report: "كتبت تقريراً" };

// why the assistant can't answer now, in plain words (never a setting's name)
const LLM_WHY = {
  off: "لم يُفعَّل المساعد على هذه المدجنة بعد.",
  credit: "انتهى رصيد خدمة المساعد.",
  key: "اشتراك خدمة المساعد غير صالح.",
  network: "لا يوجد إنترنت في المدجنة للوصول إلى خدمة المساعد.",
  other: "خدمة المساعد لا تستجيب الآن.",
};

const POLL_FAST_MS = 3000, POLL_SLOW_MS = 30_000;

let weather = null, weatherAt = 0, weatherErr = "";
let chat = null, chatAt = 0, chatMissing = false, chatTimer = null;
let sending = null;          // the text being sent, until the gateway answers
let sendErr = "";
let el = null, st = null, ctx = null;

/** `container` gets the chat (owner and admin) and the weather. */
export function render(container, state, context) {
  el = container; st = state; ctx = context;
  if (!el.querySelector(".extras")) build();
  const now = Date.now();
  if (now - weatherAt > 10 * 60_000) { weatherAt = now; loadWeather(); }
  if (can(st, "goal") && !chatMissing && now - chatAt > POLL_SLOW_MS) loadChat();
  update();
}

function build() {
  const mayAsk = can(st, "goal");
  el.innerHTML = `<div class="extras">
      ${mayAsk ? `<article class="card extra-card chat-card" id="chatCard">
        <div class="card-head-row"><h2>${icon("chat")}اسأل المساعد ${tip("اكتب ما تريد بكلماتك: يقسمه المساعد إلى خطوات، ويقرأ الحساسات والطقس ودليل التربية، ويقترح ما يلزم. كل اقتراح يمرّ على قواعد الأمان الثابتة، والحساس منها ينتظر موافقتك.")}</h2>
          <a class="how-link" href="#how">كيف يعمل؟</a></div>
        <div id="chatState"></div>
        <div class="chat-thread" id="chatThread" aria-live="polite"></div>
        <div class="goal-quick">${GOALS.map((g, i) => `<button type="button" class="chip-btn big-chip" data-goal="${i}">${esc(g[0])}</button>`).join("")}</div>
        <form id="goalForm">
          <textarea id="goalText" rows="2" placeholder="مثلاً: قيّم حالة العنبر الآن، وأخبرني بأهم مشكلة وكيف أحلّها"></textarea>
          <p class="chat-err" id="chatErr" role="alert" hidden></p>
          <div class="goal-row">
            <button class="btn primary big-btn" type="submit" id="goalSend">أرسل</button>
            ${MIC_OK ? micButton() : ""}
          </div>
          ${MIC_OK ? `<p class="mic-msg" id="micMsg" hidden></p>` : ""}
          ${MIC_OK && !noteSeen() ? `<p class="voice-note">التعرّف على الكلام تقدّمه خدمة المتصفح وتحتاج إنترنت؛ لا تذكر أسماء أو أرقام هواتف.</p>` : ""}
        </form>
      </article>` : ""}
      <div id="wxBox"></div>
    </div>`;
  el.querySelectorAll("[data-goal]").forEach(b => b.addEventListener("click", () => {
    const box = el.querySelector("#goalText");
    box.value = GOALS[+b.dataset.goal][1];
    box.focus();
  }));
  el.querySelector("#goalForm")?.addEventListener("submit", sendGoal);
  el.querySelector("#micBtn")?.addEventListener("click", toggleMic);
  el.querySelector("#chatThread")?.addEventListener("click", onThreadClick);
}

function update() {
  const wx = el.querySelector("#wxBox");
  const html = weatherCard();
  if (wx.dataset.html !== html) { wx.dataset.html = html; wx.innerHTML = html; }
  if (!el.querySelector("#chatCard")) return;
  if (chatMissing) { el.querySelector("#chatCard").hidden = true; return; }
  drawState();
  drawThread();
}

// ---------- can the assistant answer now? ----------
/** null when it can, else the plain reason. An older gateway (no /health) is not blocked. */
function blockedWhy() {
  if (st.readOnly) return "هذه الصفحة للعرض فقط: إرسال الطلبات للمساعد من صلاحية المالك.";
  const l = st.health?.llm;
  if (!l || st.healthMissing) return null;
  if (l.state === "off") return LLM_WHY.off;
  if (l.state === "down") return LLM_WHY[l.kind] || LLM_WHY.other;
  return null;
}

function drawState() {
  const why = blockedWhy();
  const box = el.querySelector("#chatState");
  const html = why ? `<div class="chat-off" role="status">${icon("alert")}<div><b>المساعد متوقف الآن. التحكم بالحرارة والإنذارات شغّال.</b><span>${esc(why)}</span></div></div>` : "";
  if (box.dataset.html !== html) { box.dataset.html = html; box.innerHTML = html; }
  const btn = el.querySelector("#goalSend");
  btn.disabled = !!why || !!sending;
  btn.innerHTML = sending ? "يفكّر…" : "أرسل";
  const err = el.querySelector("#chatErr");
  err.textContent = sendErr; err.hidden = !sendErr;
}

// ---------- the thread ----------
async function loadChat() {
  chatAt = Date.now();
  try {
    const c = await api.getGoalChat(10);
    if (c == null) chatMissing = true; else chat = c;
  } catch { /* no connection: keep the last thread */ }
  if (el) update();
  schedule();
}

/** Read again every 3 s while a goal runs (or one is being sent), else with the page every 30 s. */
function schedule() {
  clearTimeout(chatTimer);
  const running = sending || (chat?.goals || []).some(g => g.status === "running");
  if (running) chatTimer = setTimeout(() => { if (el && document.body.contains(el)) loadChat(); }, POLL_FAST_MS);
}

function drawThread() {
  const box = el.querySelector("#chatThread");
  const goals = chat?.goals || [];
  let html;
  if (!chat && !sending) html = skeleton("list", 1);
  else {
    const items = goals.map(goalHtml);
    // the question being sent, until the gateway lists it
    if (sending && !goals.some(g => g.goal === sending && g.status === "running")) {
      items.push(`<div class="msg me"><p>${esc(sending)}</p></div><div class="msg bot thinking"><span>يفكّر</span><i></i><i></i><i></i></div>`);
    }
    html = items.length ? items.join("")
      : `<div class="chat-empty">${empty("chat", "لا محادثة بعد", "اكتب طلبك أو اختر واحداً من الأزرار تحت.")}</div>`;
  }
  if (box.dataset.html === html) return;
  // follow when: at the bottom, still where we put it last time (the owner didn't scroll), or a new question came
  const asked = (html.match(/class="msg me"/g) || []).length;
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40 || !box.dataset.html
    || String(Math.round(box.scrollTop)) === box.dataset.pinTop || asked > Number(box.dataset.asked || 0);
  box.dataset.asked = asked;
  box.dataset.html = html;
  box.innerHTML = html;
  // follow the newest question: its steps and the start of the answer stay in view (if the whole
  // exchange fits, show it to the end; if not, start at the question so the steps aren't scrolled away)
  if (atBottom) {
    const mine = box.querySelectorAll(".msg.me"), last = mine[mine.length - 1];
    const fromQ = last ? box.scrollHeight - last.offsetTop : 0;
    box.scrollTop = last && fromQ > box.clientHeight ? last.offsetTop - 8 : box.scrollHeight;
    box.dataset.pinTop = String(Math.round(box.scrollTop));
  }
}

function goalHtml(g) {
  const out = [`<div class="msg me"><p>${esc(g.goal)}</p><time>${clock(new Date(g.t * 1000))}</time></div>`];
  if (g.steps.length) {
    out.push(`<ul class="msg-steps">${g.steps.map(s => `<li>${esc(s.found_ar || TOOL_AR[s.tool] || "خطوة")} <span class="tick">✓</span>
      ${s.category ? `${categoryChip(s.category)}${s.rule_ar ? `<small>${esc(s.rule_ar)}</small>` : ""}` : ""}</li>`).join("")}</ul>`);
  }
  for (const ap of approvalsOf(g)) out.push(approvalHtml(ap));
  if (g.status === "running") out.push(`<div class="msg bot thinking"><span>يفكّر</span><i></i><i></i><i></i></div>`);
  else if (g.status === "done") out.push(`<div class="msg bot"><p>${answerHtml(g.answer || "انتهيت دون جواب مكتوب.")}</p>${g.done_t ? `<time>${clock(new Date(g.done_t * 1000))}</time>` : ""}</div>`);
  else if (g.status === "unavailable") out.push(`<div class="msg bot off"><p><b>ما قدر المساعد يجاوب.</b> ${esc(g.reason_ar || "خدمة المساعد لا تستجيب الآن.")}</p><small>سؤالك محفوظ هنا. التحكم بالحرارة والإنذارات شغّال.</small></div>`);
  else out.push(`<div class="msg bot off"><p>لم يكتمل الجواب (ربما أُعيد تشغيل النظام). أرسل سؤالك مرة ثانية.</p></div>`);
  return out.join("");
}

/** Pending requests made while this goal ran (the gateway asks for approval inside the run). */
function approvalsOf(g) {
  const end = (g.done_t || serverNow().getTime() / 1000) + 30;
  return (st.pending || []).filter(ap => ap.ts >= g.t - 1 && ap.ts <= end);
}

function approvalHtml(ap) {
  const a = ap.action;
  const title = a ? describeAction(a) : `طلب #${ap.id}`;
  const mins = Math.max(0, Math.ceil((ap.expires - serverNow()) / 60000));
  const may = can(st, "approve") && !st.readOnly;
  return `<div class="msg-approval">
    <b>${icon("bell")}يحتاج موافقتك: ${esc(title)}${a?.section ? ` · القسم ${esc(a.section)}` : ""}</b>
    ${a?.reason ? `<p>${esc(a.reason)}</p>` : ""}
    <small>ينتهي خلال ${mins} د</small>
    ${may && a ? `<div class="msg-approval-btns">
      <button type="button" class="btn primary" data-ap="${ap.id}" data-yes="1" data-title="${esc(title)}" data-device="${esc(a.device || "")}">وافق</button>
      <button type="button" class="btn" data-ap="${ap.id}" data-title="${esc(title)}">ارفض</button></div>` : `<a href="#approvals">افتح الموافقات ←</a>`}
  </div>`;
}

async function onThreadClick(e) {
  const b = e.target.closest("[data-ap]");
  if (!b || b.disabled) return;
  const btns = b.parentElement.querySelectorAll("button");
  btns.forEach(x => { x.disabled = true; });
  const n = await decideApproval({ id: Number(b.dataset.ap), title: b.dataset.title, device: b.dataset.device, approve: !!b.dataset.yes });
  if (!n || n.tone === "crit") btns.forEach(x => { x.disabled = false; });
  if (n) ctx?.refresh();
}

/** The assistant's answer: escaped, with its **bold** shown instead of raw markdown (16 Dec). */
function answerHtml(text) {
  return esc(text || "").replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\*\*/g, "");   // line breaks kept (pre-wrap)
}

// ---------- sending ----------
async function sendGoal(e) {
  e.preventDefault();
  const box = el.querySelector("#goalText");
  const text = box.value.trim();
  if (!text || sending || blockedWhy()) return;
  if (listening) rec?.abort();      // the owner read the words and pressed send
  sending = text; sendErr = "";
  update(); schedule();
  try {
    const r = await api.sendGoal(text);
    // taken: the thread has the question now. If the assistant could not answer, the words stay in the
    // box so the owner can send them again later.
    if (!r?.unavailable && box.value.trim() === text) box.value = "";
  } catch (err) {
    sendErr = errorText(err, "ما وصل سؤالك. جرّب مرة ثانية");   // the words stay in the box
  } finally {
    sending = null;
    await loadChat();
    ctx?.refresh();            // an action or a request for approval may have come out of it
  }
}

// ---------- the goal by voice ----------
// The browser's speech recognition (Chrome sends the audio to its own speech service, so it needs the
// internet). The words appear in the box as they are spoken; nothing is sent until the owner reads
// them and presses «أرسل». Hidden where the API is missing or the page is not https/localhost.
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
const MIC_OK = !!SR && window.isSecureContext;
const LANGS = ["ar-SY", "ar"];
const MIC_ERRORS = {
  "not-allowed": "اسمح للمتصفح باستعمال الميكروفون",
  "service-not-allowed": "اسمح للمتصفح باستعمال الميكروفون",
  "no-speech": "لم أسمع شيئاً، حاول مرة أخرى",
  "audio-capture": "لا يوجد ميكروفون يعمل على هذا الجهاز",
  "network": "التعرّف على الكلام يحتاج إنترنت، اكتب طلبك بدلاً من ذلك",
};
let rec = null, listening = false, micError = "", langIndex = 0, spokenBase = "", retry = false;

function noteSeen() { try { return localStorage.getItem("fg.voiceNote") === "1"; } catch { return false; } }

function micButton() {
  return listening
    ? `<button type="button" class="btn big-btn mic-btn listening" id="micBtn" aria-pressed="true"><i class="mic-dot" aria-hidden="true"></i>أستمع… اضغط للإيقاف</button>`
    : `<button type="button" class="btn big-btn mic-btn" id="micBtn" aria-pressed="false">${icon("mic")}تكلّم</button>`;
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
    if (e.error !== "aborted") micError = MIC_ERRORS[e.error] || "تعذّر التعرّف على الكلام، اكتب طلبك بدلاً من ذلك";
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

// ---------- weather ----------
async function loadWeather() {
  try { weather = await api.getWeather(72); weatherErr = ""; }
  catch (e) { weather = null; weatherErr = e.status === 404 ? "نظام المدجنة نسخة أقدم لا تدعم توقعات الطقس" : e.status === 503 ? "خدمة الطقس لا تستجيب حالياً" : e.message; }
  if (el) update();
}

function weatherCard() {
  if (!weather) {
    return `<article class="card extra-card"><h2>${icon("sun")}الطقس في الخارج</h2>${weatherErr ? empty("sun", weatherErr) : skeleton("card")}</article>`;
  }
  const h = weather.hours || [];
  const next24 = h.slice(0, 24);
  const rain = next24.reduce((a, x) => a + (x.rain_mm || 0), 0);
  const wind = Math.max(0, ...next24.map(x => x.wind_kmh || 0));
  const inside = Object.values(st.readings || {}).filter(r => r && r.ok && r.temp != null).map(r => r.temp);
  const inAvg = inside.length ? inside.reduce((a, b) => a + b, 0) / inside.length : null;
  const nowT = h[0]?.temp;
  // three days at a glance: min/max per CALENDAR day. The rows' times are the farm's local time
  // ("2026-12-22T15:00"), so «اليوم» is the rest of today and «غداً» is tomorrow 00:00–23:00 (it used
  // to take 24-hour blocks from now, so every box was shifted by the hours left today: 22 Dec).
  // A source without dates (the fixed offline weather) keeps 24-hour blocks.
  const dated = h.length && h.every(x => /^\d{4}-\d{2}-\d{2}T/.test(String(x.time || "")));
  const groups = [];
  if (dated) {
    for (const x of h) {
      const day = String(x.time).slice(0, 10);
      if (!groups.length || groups.at(-1).day !== day) groups.push({ day, rows: [] });
      groups.at(-1).rows.push(x);
    }
  } else {
    for (let d = 0; d < 3; d++) groups.push({ day: d, rows: h.slice(d * 24, d * 24 + 24) });
  }
  const days = [];
  groups.slice(0, 3).forEach((g, d) => {
    const part = g.rows.map(x => x.temp).filter(v => v != null);
    if (part.length) days.push({ d, lo: Math.min(...part), hi: Math.max(...part), rain: g.rows.reduce((a, x) => a + (x.rain_mm || 0), 0) });
  });
  const dayName = d => ["اليوم", "غداً", "بعد غد"][d];
  // the next 18 hours, one cell every 3 hours, and the coldest hour ahead: what a farmer plans the night by
  const hourOf = (x, i) => dated ? String(x.time).slice(11, 13) + ":00" : `+${i} س`;
  const nextHours = h.slice(0, 19).map((x, i) => ({ x, i })).filter(({ i }) => i % 3 === 0 && i > 0);
  const ahead = h.slice(0, 24).map((x, i) => ({ x, i })).filter(({ x }) => x.temp != null);
  const coldest = ahead.length ? ahead.reduce((m, c) => c.x.temp < m.x.temp ? c : m) : null;
  const cmp = nowT != null && inAvg != null
    ? (nowT < inAvg - 1 ? `الخارج أبرد من الداخل بـ ${num(inAvg - nowT)} °م: فتح الشبابيك يبرّد العنبر`
      : nowT > inAvg + 1 ? `الخارج أحرّ من الداخل بـ ${num(nowT - inAvg)} °م: فتح الشبابيك يسخّن العنبر`
      : "حرارة الخارج والداخل متقاربة")
    : "";
  // where the forecast comes from: only a demo says «طقس المحاكاة»
  const demo = !!st.health?.demo;
  const src = weather.source === "open-meteo" ? `<span class="muted small">Open-Meteo</span>`
    : demo ? `<span class="tag warn">${weather.source === "fixed" ? "طقس ثابت (عرض)" : "طقس المحاكاة"}</span>` : "";
  return `
    <article class="card extra-card">
      <header class="card-head-row"><h2>${icon("sun")}الطقس في الخارج</h2>${src}</header>
      <div class="wx-now">
        <div class="big"><span class="num">${nowT != null ? num(nowT) : "—"}</span><span class="deg">°</span></div>
        <div class="wx-facts">
          <div>الداخل (معدّل الأقسام) <b class="num">${inAvg != null ? num(inAvg) + "°" : "—"}</b></div>
          <div>رياح حتى <b class="num">${num(wind, 0)}</b> كم/س · مطر <b class="num">${num(rain)}</b> مم (24 س)</div>
        </div>
      </div>
      ${cmp ? `<p class="wx-hint">${esc(cmp)}</p>` : ""}
      ${nextHours.length ? `<div class="wx-hours-box">
        <div class="wx-sub"><span>الساعات القادمة</span>${coldest ? `<span class="muted">الأبرد: <b class="num">${num(coldest.x.temp, 0)}°</b> عند <span class="num">${hourOf(coldest.x, coldest.i)}</span></span>` : ""}</div>
        <ol class="wx-hours">${nextHours.map(({ x, i }) => `<li class="${coldest && x === coldest.x ? "cold" : ""}"><span class="num">${hourOf(x, i)}</span><b class="num">${x.temp != null ? num(x.temp, 0) + "°" : "—"}</b>${(x.rain_mm || 0) >= 0.2 ? `<small>مطر</small>` : `<small>رياح <span class="num">${num(x.wind_kmh || 0, 0)}</span></small>`}</li>`).join("")}</ol>
      </div>` : ""}
      <ul class="wx-days">${days.map(x => `<li><span>${dayName(x.d)}</span><b class="num">${num(x.lo, 0)}°–${num(x.hi, 0)}°</b>${x.rain >= 0.5 ? `<small>مطر ${num(x.rain)} مم</small>` : ""}</li>`).join("")}</ul>
    </article>`;
}
