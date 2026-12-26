// Decision log and reports (#27): what the agent did, when and why, each action's
// category (A/B/C), and its reports. From GET /events (the audit log) and
// GET /actions (category, reason, expected effect; the latest 50, older rows
// fall back to what the event itself carries).
//
// The impact measures (proposal Table 11) are NOT computed here any more: «الأثر» (GET /impact) is the
// one place with one value per measure; this page links to it.

import * as api from "../api.js";
import { serverNow } from "../api.js";
import { clock, esc, num, farmMidnight } from "../format.js";
import { APPROVAL_STATUS, CATEGORY, DEVICES, ackTime, actionStatus, decidedBy, describeAction, devicesLine,
         problemText, reasonText, reasonsOf, countAr, NOUN } from "../labels.js";
import { LEVELS } from "../status.js";
import { tip, icon, empty, skeleton } from "../bits.js";
import { can, role } from "../perm.js";

const FILTERS = {
  all:      { label: "الكل",                  kinds: null },
  actions:  { label: "الإجراءات",             kinds: ["action_executed", "action_rejected", "message_sent", "target_changed", "flock_age_set", "hold_step", "window_close", "humidity_purge", "task_confirmed", "manual_assigned", "house_profile_saved", "demo_reset"] },
  warnings: { label: "التحذيرات والموافقات",  kinds: ["deviation", "water_drop", "emergency_fallback", "agent_unavailable", "approval_requested", "approval_granted", "approval_rejected", "approval_expired", "approval_blocked", "goal_step_limit", "target_reached", "agent_idle", "approval_reminded", "approval_reassess"] },
  agent:    { label: "الأهداف والتقارير",     kinds: ["goal_received", "agent_step", "goal_finished", "report"] },
};
const RANGES = { 24: "24 ساعة", 72: "3 أيام", 168: "7 أيام" };
// The longer ranges are heavy (every agent tool call is an event), so they reload less often.
const RELOAD_MS = { 24: 30_000, 72: 5 * 60_000, 168: 5 * 60_000 };
const HIDDEN = new Set(["tool_call", "llm_usage", "backup"]);   // internals, not decisions
// how the agent thinks, step by step: for the platform team; the owner sees the goal, what was done and the answer
const TEAM_ONLY = new Set(["agent_step", "agent_idle", "goal_step_limit", "approval_reassess", "demo_reset"]);

let filter = "all";
let steps = null;         // show the agent's steps? null = the default for this account (see stepsOn)
let hours = 24;
let events = null;        // events for the current range, oldest first
let actions = new Map();  // action id -> action (GET /actions)
let loadedAt = 0;
let loading = false;
let loadError = null;
let root = null;
let lastState = null;
let drawnKey = "";        // what the page shows now; unchanged data is not redrawn

export function render(el, state) {
  root = el;
  lastState = state;
  if (!events || Date.now() - loadedAt > RELOAD_MS[hours]) load();
  draw();
}

/** The agent's step-by-step events: on for the platform team and on a demo (the judges watch the agent think),
 *  off for a farm owner unless they turn it on. */
function stepsOn(state) {
  return steps ?? (role(state) === "admin" || !!state.health?.demo);
}

let loadSeq = 0;
async function load() {
  const my = ++loadSeq;               // a newer range choice wins over an older answer still on its way
  loading = true;
  try {
    const [ev, acts] = await Promise.all([api.getEvents(hours), api.getActions()]);
    if (my !== loadSeq) return;
    events = ev.filter(e => !HIDDEN.has(e.kind));
    for (const a of acts) actions.set(a.id, a);
    loadError = null;
    loadedAt = Date.now();
  } catch (err) {
    if (my !== loadSeq) return;
    loadError = err.message;
  } finally {
    if (my === loadSeq) { loading = false; draw(); }
  }
}

// the assistant switched off: the log says the rules handled it, not «أُبلغ المساعد»
const llmOn = () => lastState?.health?.llm?.state !== "off";

let shown = 40;            // rows on screen; «عرض المزيد» adds 40 (a day can have hundreds)

function draw() {
  if (!root || root.hidden) return;
  const state = lastState;
  if (!events) {
    drawnKey = "";
    root.innerHTML = loadError ? `<div class="placeholder">تعذّر تحميل السجل: ${esc(loadError)}</div>` : `<div class="stack">${skeleton("table", 5)}</div>`;
    return;
  }

  const approvals = new Map(state.approvals.map(a => [a.id, a]));
  const kinds = FILTERS[filter].kinds;
  const rows = events
    .filter(e => !kinds || kinds.includes(e.kind))
    .filter(e => stepsOn(state) || !TEAM_ONLY.has(e.kind))
    .map(e => ({ ...describe(e, approvals), key: e.id, kind: e.kind }))
    .reverse();
  collapseRepeats(rows);
  const reports = events.filter(e => e.kind === "report").reverse();

  // Redraw only when something shown changed, and keep open details/reports
  // open, so reading a report is not interrupted by the 30-second refresh.
  // the impact numbers live on one page only («الأثر»), so each has one value everywhere
  const top = can(state, "house")
    ? `<a class="strip tone-cold" href="#impact">${icon("chart")}<span><b>أرقام الأثر</b> (ساعات خارج الحرارة المناسبة، زمن الاستجابة، النفوق، الطاقة) في صفحة «الأثر».</span><span class="go">افتح الأثر ←</span></a>` : "";
  const key = [filter, hours, shown, stepsOn(state), events.length, events.at(-1)?.id, top,
    state.approvals.map(a => a.id + a.status).join()].join("|");
  if (key === drawnKey && root.querySelector(".stack")) return;
  drawnKey = key;
  const open = new Set([...root.querySelectorAll("details[open][data-key]")].map(d => d.dataset.key));

  root.innerHTML = `
    <div class="stack">
      ${top}

      <section class="card">
        <header class="chart-head">
          <h2>${icon("task")}ماذا فعل النظام ${tip("كل ما فعله النظام: ماذا ولماذا، وهل نُفّذ تلقائياً أو بعد موافقتك، وهل أكّده الجهاز. «خطوات المساعد» تُظهر كيف فكّر المساعد خطوة خطوة.")}</h2>
          <div class="seg" role="tablist" aria-label="المدة">
            ${Object.entries(RANGES).map(([h, l]) => `<button type="button" data-hours="${h}" aria-selected="${Number(h) === hours}">${l}</button>`).join("")}
          </div>
        </header>
        <div class="tabs" role="tablist" aria-label="التصفية">
          ${Object.entries(FILTERS).map(([k, f]) => `<button type="button" data-filter="${k}" aria-selected="${k === filter}">${f.label}</button>`).join("")}
        </div>
        <label class="check-line steps-toggle"><input type="checkbox" data-steps ${stepsOn(state) ? "checked" : ""}> أظهر خطوات المساعد (كيف فكّر خطوة خطوة)</label>
        ${rows.length ? table(rows.slice(0, shown)) : `<div style="margin-top:12px">${empty("info", "لا توجد سجلات في هذه المدة", "جرّب مدة أطول أو تصفية أخرى")}</div>`}
        ${rows.length > shown ? `<button type="button" class="btn more-rows" data-more>عرض المزيد (بقي ${rows.length - shown})</button>` : ""}
        ${rows.length ? `<p class="hint" style="margin-top:8px">${Math.min(shown, rows.length)} من ${countAr(rows.length, NOUN.record)}</p>` : ""}
      </section>

      <section class="card" id="reports">
        <h2>التقارير ${tip("يكتب المساعد تقريراً بعد كل هدف، ويرسل النظام التقرير اليومي كل صباح.")}</h2>
        ${reports.length ? reports.map(report).join("") : empty("task", "لا توجد تقارير في هذه المدة")}
      </section>
    </div>`;

  root.querySelectorAll("details[data-key]").forEach(d => { if (open.has(d.dataset.key)) d.open = true; });
  root.querySelector("[data-steps]")?.addEventListener("change", e => { steps = e.target.checked; shown = 40; draw(); });
  root.querySelectorAll("[data-filter]").forEach(b => b.addEventListener("click", () => { filter = b.dataset.filter; shown = 40; draw(); }));
  root.querySelector("[data-more]")?.addEventListener("click", () => { shown += 40; draw(); });
  root.querySelectorAll("[data-hours]").forEach(b => b.addEventListener("click", () => {
    hours = Number(b.dataset.hours);
    shown = 40;
    events = null;
    draw();
    load();
  }));
}

// An emergency step as the gateway logs it: "fan=100 (done)" -> "المراوح إلى 100% · نُفّذ وأكّده الجهاز"
function stepText(st) {
  const m = /^(\w+)=([\s\S]*) \((\w+)\)$/.exec(st);
  if (!m) return st;
  const value = /^-?[\d.]+$/.test(m[2]) ? Number(m[2]) : m[2];
  return `${describeAction({ device: m[1], value })} · ${actionStatus(m[3], m[1])}`;
}

// Goals the gateway gives the agent on its own are written in English
// ("Monitoring alert for section 1: …"); show a short Arabic title, keep the text in the details.
function goalTitle(d) {
  const g = d.goal || "";
  if (/^Monitoring alert/.test(g)) return { title: "تنبيه مراقبة آلي", original: g };
  if (/^Water alert/.test(g)) return { title: "تنبيه الماء: البحث عن السبب", original: g };
  return { title: g, original: "" };
}

// ---------- one event -> one row ----------
// returns {time, section, type, tone, what, why, result, resultTone, more} or null
function describe(e, approvals) {
  const d = e.detail || {};
  const act = d.action_id != null ? actions.get(d.action_id) : null;
  const a = act ? act.detail : d;
  const cat = act ? CATEGORY[act.category] : null;
  const base = { time: e.time, section: e.section };

  switch (e.kind) {
    case "action_executed": {
      const ok = d.ack?.status === "done";
      return { ...base, type: cat ? `إجراء · ${cat.short}` : "إجراء", typeTip: cat?.tip, tone: cat?.tone || "ok",
        what: describeAction(act ? act.detail : { device: d.device, value: d.value }), why: reasonText(a.reason),
        result: ok ? "نُفّذ وأكّده الجهاز" : actionStatus(`device_${d.ack?.status}`), resultTone: ok ? "ok" : "crit",
        // how long the node took to confirm, measured by the gateway (contract: under 5 s)
        sub: ok ? ackTime(act) : "",
        more: act?.detail.expected_effect ? `الأثر المتوقع: ${act.detail.expected_effect}` : "" };
    }
    case "message_sent":
      return { ...base, type: cat ? `رسالة · ${cat.short}` : "رسالة", typeTip: cat?.tip, tone: "cold",
        what: describeAction(act ? act.detail : { device: d.device }), why: reasonText(a.reason),
        result: d.to === "worker" ? "أُرسلت للعامل" : "أُرسلت للمالك", resultTone: "ok" };
    case "action_rejected":
      return { ...base, type: "رفض القواعد", tone: "crit",
        what: act ? describeAction(act.detail) : "إجراء", why: reasonText(a.reason),
        result: "لم يُنفَّذ", resultTone: "muted",
        more: reasonsOf(d).join(" · ") };
    case "target_changed":
      return { ...base, type: cat ? `إعداد · ${cat.short}` : "إعداد", typeTip: cat?.tip, tone: "hot",
        what: d.target_temp_c == null ? "الحرارة المطلوبة: حسب الدليل" : `أصبحت الحرارة المطلوبة ${num(d.target_temp_c)} °م`,
        why: reasonText(a.reason), result: "نُفّذ", resultTone: "ok" };
    case "emergency_fallback":
      return { ...base, type: "طوارئ", tone: "crit",
        what: "قاعدة الطوارئ: خطوات آمنة فقط",
        why: d.cause === "agent_unavailable"
          ? `تعذّر تشغيل المساعد الذكي والحالة حرجة: ${(d.problems || []).map(problemText).join("، ")}`
          : `انتهت مهلة الطلب #${d.approval_id} والحالة حرجة: ${(d.problems || []).map(problemText).join("، ")}`,
        result: "لم يُنفَّذ الإجراء المطلوب", resultTone: "muted",
        more: (d.steps_ar && d.steps_ar.length ? d.steps_ar : (d.steps || []).map(stepText)).join("\n") };
    case "approval_blocked":
      // approved, but the rules checked again at that moment and the action did not run
      return { ...base, type: "موافقة", tone: "warn",
        what: `وافق ${decidedBy(d.by)} على الطلب #${d.approval_id} لكن لم يُنفَّذ: الظروف تغيّرت`,
        why: reasonsOf(d).join("، "), result: "لم يُنفَّذ شيء", resultTone: "warn" };
    case "device_state_restored":
      return { ...base, type: "النظام", tone: "muted", what: "أُعيد وضع المعدات بعد تشغيل النظام",
        why: Object.entries(d.devices || {}).map(([sec, dev]) => `ق${sec}: ${devicesLine(dev)}`).join("، "),
        result: "", resultTone: "muted" };
    case "water_drop":
      return { ...base, type: "تحذير", tone: "warn", what: "انخفاض استهلاك الماء",
        why: [d.yesterday_same_hours_l ? `اليوم ${num(d.today_l)} لتر مقابل ${num(d.yesterday_same_hours_l)} أمس لنفس الساعات` : `اليوم ${num(d.today_l)} لتر`,
              d.vs_expected_low != null && d.vs_expected_low < 0 ? `أقل من المتوقع بـ ${Math.round(-d.vs_expected_low * 100)}%` : ""].filter(Boolean).join("، "),
        result: llmOn() ? "أُبلغ المالك والمساعد" : "أُبلغ المالك", resultTone: "muted" };
    case "deviation": {
      const lv = LEVELS[d.level] || { label: d.level, tone: "warn" };
      return { ...base, type: "تحذير", tone: lv.tone,
        what: `تنبيه: ${lv.label}`, why: (d.problems_ar || (d.problems || []).map(problemText)).join("، "),
        result: llmOn() ? "وصل التنبيه إلى المساعد" : "القواعد تتولّى (المساعد متوقف)", resultTone: "muted" };
    }
    case "hold_step": {     // the gateway's own small stove step toward the target (#112), not an agent run
      const ok = d.status === "done";
      return { ...base, type: "تثبيت الحرارة", tone: ok ? "ok" : "warn",
        what: `الدفاية من المستوى ${d.heater_from} إلى ${d.heater_to}`,
        why: `${num(d.temp)} °م، الهدف ${num(d.target)} °م: النظام يحرّك الدفاية درجة واحدة نحو الهدف`,
        result: actionStatus(d.status, "heater"), resultTone: ok ? "ok" : "warn",
        more: (d.reasons_ar || []).join(" · ") };
    }
    case "window_close": {   // cold section, good air, open windows: the gateway closes them a step, not an agent run
      const ok = d.status === "done";
      return { ...base, type: "تثبيت الحرارة", tone: ok ? "ok" : "warn",
        what: `الشبابيك من ${num(d.window_from, 0)}% إلى ${num(d.window_to, 0)}%`,
        why: `${num(d.temp)} °م، الهدف ${num(d.target)} °م، والأمونيا ${num(d.nh3, 0)} ppm: القسم بارد والهواء جيد، فالنظام يغلق الشبابيك تدريجياً`,
        result: actionStatus(d.status, "curtain"), resultTone: ok ? "ok" : "warn",
        more: (d.reasons_ar || []).join(" · ") };
    }
    case "humidity_purge": {   // the gateway's own heat-then-ventilate for too-humid air (16 Dec), not an agent run
      const ph = String(d.phase || "");
      const what = ph === "start" ? "بدء تهوية الرطوبة"
        : ph === "gave_up" ? "تهوية الرطوبة: تعذّر تخزين الحرارة، ستُعاد المحاولة لاحقاً"
        : ph.startsWith("heater=") ? `تهوية الرطوبة: رفع الدفاية إلى المستوى ${ph.split("=")[1]}`
        : ph.startsWith("curtain=") ? `تهوية الرطوبة: الشبابيك إلى ${ph.split("=")[1]}%` : "تهوية الرطوبة";
      const ok = !d.status || d.status === "done";
      return { ...base, type: "تهوية الرطوبة", tone: ok ? "cold" : "warn", what,
        why: [d.rh != null ? `الرطوبة ${num(d.rh, 0)}%` : "", d.rh_limit != null ? `الحد ${num(d.rh_limit, 0)}%` : "",
              d.temp != null ? `الحرارة ${num(d.temp)} °م` : ""].filter(Boolean).join("، "),
        result: d.status ? actionStatus(d.status, ph.split("=")[0]) : "", resultTone: ok ? "ok" : "warn",
        more: (d.reasons_ar || []).join(" · ") };
    }
    case "target_reached":
      return { ...base, type: "متابعة", tone: "ok", what: "وصلت الحرارة إلى الهدف",
        why: `${num(d.temp)} °م، الهدف ${num(d.target)} °م: طُلب من المساعد أن يخفّف ما شغّله حتى تثبت عندها`,
        result: "أُبلغ المساعد", resultTone: "muted" };
    case "approval_requested": {
      const ap = approvals.get(d.approval_id);
      const st = ap ? APPROVAL_STATUS[ap.status] : null;
      // approved, but blocked by the rules re-checked at that moment
      const blocked = ap?.status === "approved" && (ap.action?.status || act?.status) === "rejected_by_rules";
      return { ...base, type: "موافقة · بعد موافقتك", typeTip: CATEGORY.C.tip, tone: "hot",
        what: `طلب موافقة: ${act ? describeAction(act.detail) : `#${d.approval_id}`}`, why: reasonText(a.reason),
        result: blocked ? "تمت الموافقة، لم يُنفَّذ" : st ? st.label : "بانتظارك",
        resultTone: blocked ? "warn" : st ? st.tone : "warn",
        more: act?.detail.expected_effect ? `الأثر المتوقع: ${act.detail.expected_effect}` : "" };
    }
    case "approval_granted":
      return { ...base, type: "موافقة", tone: "ok", what: `وافق ${decidedBy(d.by)} على الطلب #${d.approval_id}`,
        why: "", result: actionStatus(d.result), resultTone: d.result === "done" ? "ok" : "warn" };
    case "approval_rejected":
      return { ...base, type: "موافقة", tone: "muted", what: `رفض ${decidedBy(d.by)} الطلب #${d.approval_id}`,
        why: "", result: "لم يُنفَّذ شيء", resultTone: "muted" };
    case "agent_step": {
      const TOOL_AR = { get_flock_log: "قرأ سجل الفوج (النفوق)", get_readings: "قرأ الحساسات", get_history: "راجع السجل واستهلاك الماء", get_guidance: "قرأ حدود دليل التربية",
        get_weather_forecast: "قرأ توقعات الطقس", get_recent_actions: "قرأ سجل الإجراءات", propose_action: "اقترح إجراءً", send_alert: "أرسل تنبيهاً", write_report: "كتب تقريراً" };
      const ar = d.args || {};
      const extra = d.tool === "propose_action" && ar.device ? describeAction(ar)
        : d.tool === "send_alert" && ar.text ? String(ar.text).slice(0, 120) : "";
      return { ...base, section: ar.section || e.section, type: `خطوة ${d.step || ""}`.trim(), tone: "cold",
        what: TOOL_AR[d.tool] || d.tool, why: [extra, goalTitle(d).title].filter(Boolean).join(" · "),
        result: d.status ? actionStatus(d.status, ar.device) : "", resultTone: d.status === "done" ? "ok" : "muted" };
    }
    case "agent_unavailable":
      return { ...base, type: "المساعد", tone: "warn",
        what: d.error === "skipped" ? "لم يعمل المساعد: بلغ الحد الأقصى لعدد التشغيلات" : "تعذّر تشغيل المساعد (خدمة النموذج لم تستجب)",
        why: goalTitle(d).title, result: "تابع النظام المراقبة", resultTone: "muted" };
    case "agent_idle":
      return { ...base, type: "المساعد", tone: "muted",
        what: "المساعد في وضع الانتظار",
        why: (d.sections || []).length ? `${d.sections.length === 1 ? "القسم" : "الأقسام"} ${d.sections.join(" و")} بحاجة لنظرة` : "",
        result: "التحكم بالحرارة والإنذارات شغّال", resultTone: "muted" };
    case "flock_age_set":
      return { ...base, type: "الفوج", tone: "muted", what: `أصبح عمر الفوج ${d.age_days} يوماً`,
        why: `الحرارة المطلوبة الآن ${d.target != null ? Number(d.target).toFixed(1) : "—"} °م حسب دليل التربية`
          + (d.cleared_override != null ? ` · ألغي الهدف اليدوي ${d.cleared_override} °م` : ""),
        result: "القواعد وفق العمر الجديد", resultTone: "ok" };
    case "backup":
      return { ...base, type: "النظام", tone: "muted", what: "نسخة احتياطية لقاعدة البيانات", why: (d.file || "").split("/").pop(), result: "تمّت", resultTone: "ok" };
    case "approval_expired":
      return { ...base, type: "موافقة", tone: "crit", what: `انتهت مهلة الطلب #${d.approval_id}`,
        why: "لا رد من المالك", result: "لم يُنفَّذ شيء", resultTone: "muted" };
    case "goal_received": {
      const g = goalTitle(d);
      const from = { monitor: "من المراقبة الآلية", telegram: "من المالك · تيليجرام" }[d.source] || "من المالك";
      return { ...base, type: "هدف", tone: "cold", what: g.title, why: from, result: "", resultTone: "muted", more: g.original };
    }
    case "goal_finished": {
      const g = goalTitle(d);
      return { ...base, type: "خطة", tone: "cold", what: `أنهى المساعد: ${g.title}`, why: "",
        result: d.steps ? `${d.steps} خطوات` : "", resultTone: "muted", more: [d.answer, g.original].filter(Boolean).join("\n\n") };
    }
    case "goal_step_limit":
      return { ...base, type: "تحذير", tone: "warn", what: `توقف المساعد قبل إنهاء الهدف: ${goalTitle(d).title}`, why: "تجاوز عدد الخطوات المسموح", result: "", resultTone: "muted", more: goalTitle(d).original };
    case "report":
      return { ...base, type: "تقرير", tone: "cold", what: d.title || "تقرير", why: "",
        result: `<a href="#log" data-report="${e.id}">عرض</a>`, resultTone: "muted", html: true };
    case "task_confirmed":
      return { ...base, type: "العامل", tone: "muted",
        what: `أكّد العامل: ${d.device === "worker_task" ? "مهمة" : (DEVICES[d.device] || "مهمة")}${d.action_id ? ` (#${d.action_id})` : ""}`,
        why: d.note || "", result: "تم", resultTone: "ok" };
    case "manual_assigned":
      return { ...base, type: "العامل", tone: "warn", what: d.task_ar || `${DEVICES[d.device] || "جهاز"} يعمل باليد`,
        why: "هذا الجهاز يعمل باليد في هذا العنبر حسب بيانات المزرعة", result: "بانتظار «تم» من العامل", resultTone: "muted" };
    case "approval_reminded":
      return { ...base, type: "موافقة", tone: "warn", what: `تذكير بالطلب #${d.approval_id}`,
        why: d.minutes_left != null ? `بقي ${Math.round(d.minutes_left)} دقيقة على انتهاء المهلة` : "", result: "أُرسل التذكير", resultTone: "muted" };
    case "approval_reassess":
      return { ...base, type: "المساعد", tone: "muted", what: `انتهت مهلة الطلب #${d.approval_id} فأعاد المساعد تقييم القسم`,
        why: d.second_time ? "مرة ثانية لنفس الطلب" : "", result: "الطلب نفسه لم يُنفَّذ", resultTone: "muted" };
    case "house_profile_saved":
      return { ...base, type: "العنبر", tone: "muted", what: "حُفظت بيانات العنبر", why: Array.isArray(d.summary_ar) ? d.summary_ar.join("؛ ") : d.summary_ar || "",
        result: "المساعد والقواعد يعملان بها", resultTone: "ok" };
    case "flock_started":
      return { ...base, type: "الفوج", tone: "muted", what: `بدأ فوج جديد: وصلت الصيصان ${d.start_date || ""}`,
        why: `عمره الآن ${countAr(d.age_days || 0, NOUN.day)}${d.birds ? ` · ${countAr(d.birds, NOUN.bird)}` : ""}${d.target != null ? ` · الحرارة المطلوبة ${Number(d.target).toFixed(1)} °م` : ""}`,
        result: d.previous ? "الفوج السابق محفوظ للمقارنة" : "", resultTone: "ok" };
    case "flock_corrected":
      return { ...base, type: "الفوج", tone: "muted", what: `صُحّح يوم وصول الصيصان: ${d.start_date || ""}`,
        why: `عمر الفوج الآن ${countAr(d.age_days || 0, NOUN.day)}`, result: "سجلات الفوج باقية كما هي", resultTone: "ok" };
    case "alerts_saved":
      return { ...base, type: "الإعدادات", tone: "muted",
        what: d.report_on ? `التقرير اليومي الساعة ${String(d.report_hour).padStart(2, "0")}:00` : "أُوقف التقرير اليومي",
        why: "", result: "", resultTone: "muted" };
    case "demo_reset":
      return { ...base, type: "العرض", tone: "muted", what: "أُعيد العرض لبدايته",
        why: `أُغلقت ${d.approvals || 0} موافقة و${(d.actions || 0) + (d.tasks || 0)} مهمة أو إجراء معلّق (باقية في السجل)`,
        result: d.sim ? "أُعيدت المحاكاة لأولها" : "", resultTone: "ok" };
    default:
      return { ...base, type: "النظام", tone: "muted", what: "حدث في النظام", why: "", result: "", resultTone: "muted" };
  }
}

function table(rows) {
  return `
    <div class="table-wrap">
      <table class="table log stackable">
        <thead><tr><th>الوقت</th><th>القسم</th><th>القرار والسبب</th><th>النتيجة</th></tr></thead>
        <tbody>
          ${rows.map(r => `<tr>
            <td data-label="الوقت"><time>${clock(r.time)}</time>${dayLabel(r.time)}</td>
            <td data-label="القسم">${r.section ? `القسم ${esc(r.section)}` : "الكل"}</td>
            <td class="what-cell">
              <span class="pill tone-${r.tone}"${r.typeTip ? ` title="${esc(r.typeTip)}"` : ""}>${esc(r.type)}</span>
              <b>${esc(r.what)}</b>
              ${r.why ? `<div class="why">${esc(r.why)}</div>` : ""}
              ${r.more ? `<details data-key="ev-${r.key}"><summary>التفاصيل</summary><div class="why">${esc(r.more)}</div></details>` : ""}
            </td>
            <td class="tone-${r.resultTone} result" data-label="النتيجة">${r.html ? r.result : esc(r.result)}${r.sub ? `<div class="muted small">${esc(r.sub)}</div>` : ""}</td>
          </tr>`).join("")}
        </tbody>
      </table>
    </div>`;
}

function dayLabel(t) {
  const today = farmMidnight();
  if (t >= today) return "";
  const diff = Math.ceil((today - t) / 86_400_000);
  return `<div class="muted small">${diff === 1 ? "أمس" : diff === 2 ? "قبل يومين" : `قبل ${countAr(diff, NOUN.day)}`}</div>`;
}

/** The monitor re-raises the same warning every 15 minutes while it lasts: keep the newest row,
 *  drop older identical ones within 3 hours, and say how often and since when. (rows: newest first) */
function collapseRepeats(rows) {
  const seen = new Map();
  for (let i = 0; i < rows.length; i++) {
    const r = rows[i];
    if (r.kind !== "deviation") continue;
    const k = `${r.section}|${r.what}`;
    const top = seen.get(k);
    if (top && top.time - r.time < 3 * 3600_000) {
      top.repeats = (top.repeats || 1) + 1;
      top.since = r.time;
      rows.splice(i--, 1);
    } else {
      seen.set(k, r);
    }
  }
  for (const r of seen.values()) {
    if (r.repeats) r.result = `تكرّر ${countAr(r.repeats, NOUN.time)} منذ ${clock(r.since)} · ${r.result}`;
  }
}

/** Older gateways titled the daily report in English. */
function reportTitle(t) {
  return !t ? "تقرير" : t === "daily report" ? "التقرير اليومي" : t;
}

function report(e) {
  const d = e.detail || {};
  return `
    <details class="report" id="report-${e.id}" data-key="report-${e.id}">
      <summary><b>${esc(reportTitle(d.title))}</b> <span class="muted">· <time>${clock(e.time)}</time>${dayLabel(e.time) ? " · " + dayLabel(e.time).replace(/<[^>]+>/g, "") : ""}</span></summary>
      <div class="report-body">${esc((d.body || "").replace(/\*\*/g, ""))}</div>
    </details>`;
}

// report links in the table open the matching report below
document.addEventListener("click", e => {
  const a = e.target.closest("[data-report]");
  if (!a) return;
  e.preventDefault();
  const det = document.getElementById(`report-${a.dataset.report}`);
  if (det) { det.open = true; det.scrollIntoView({ behavior: "smooth", block: "center" }); }
});
