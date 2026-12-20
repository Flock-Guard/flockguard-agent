// Decision log and reports (#27): what the agent did, when and why, each action's
// category (A/B/C), and its reports. From GET /events (the audit log) and
// GET /actions (category, reason, expected effect; the latest 50, older rows
// fall back to what the event itself carries).
//
// Impact indicators (proposal Table 11, issue #45): the two that the data
// allows are computed here. Lead time to visible signs and energy are not
// measured by the system (the gateway's daily report lists them the same way).

import * as api from "../api.js";
import { serverNow } from "../api.js";
import { clock, esc, num } from "../format.js";
import { APPROVAL_STATUS, CATEGORY, DEVICES, ackTime, actionStatus, decidedBy, describeAction, devicesLine,
         problemText, reasonText, reasonsOf } from "../labels.js";
import { LEVELS } from "../status.js";
import { tip, icon, empty } from "../bits.js";

const FILTERS = {
  all:      { label: "الكل",                  kinds: null },
  actions:  { label: "الإجراءات",             kinds: ["action_executed", "action_rejected", "message_sent", "target_changed", "flock_age_set", "hold_step", "humidity_purge", "task_confirmed", "manual_assigned", "house_profile_saved", "demo_reset"] },
  warnings: { label: "التحذيرات والموافقات",  kinds: ["deviation", "water_drop", "emergency_fallback", "agent_unavailable", "approval_requested", "approval_granted", "approval_rejected", "approval_expired", "approval_blocked", "goal_step_limit", "target_reached", "agent_idle", "approval_reminded", "approval_reassess"] },
  agent:    { label: "الأهداف والتقارير",     kinds: ["goal_received", "agent_step", "goal_finished", "report"] },
};
const RANGES = { 24: "24 ساعة", 72: "3 أيام", 168: "7 أيام" };
// The longer ranges are heavy (every agent tool call is an event), so they reload less often.
const RELOAD_MS = { 24: 30_000, 72: 5 * 60_000, 168: 5 * 60_000 };
const HIDDEN = new Set(["tool_call", "llm_usage", "backup"]);   // internals, not decisions

let filter = "all";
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

async function load() {
  if (loading) return;
  loading = true;
  try {
    const [ev, acts] = await Promise.all([api.getEvents(hours), api.getActions()]);
    events = ev.filter(e => !HIDDEN.has(e.kind));
    for (const a of acts) actions.set(a.id, a);
    loadError = null;
    loadedAt = Date.now();
  } catch (err) {
    loadError = err.message;
  } finally {
    loading = false;
    draw();
  }
}

function draw() {
  if (!root || root.hidden) return;
  const state = lastState;
  if (!events) {
    drawnKey = "";
    root.innerHTML = `<div class="placeholder">${loadError ? `تعذّر تحميل السجل: ${esc(loadError)}` : "جارٍ تحميل السجل…"}</div>`;
    return;
  }

  const approvals = new Map(state.approvals.map(a => [a.id, a]));
  const kinds = FILTERS[filter].kinds;
  const rows = events
    .filter(e => !kinds || kinds.includes(e.kind))
    .map(e => ({ ...describe(e, approvals), key: e.id, kind: e.kind }))
    .reverse();
  collapseRepeats(rows);
  const reports = events.filter(e => e.kind === "report").reverse();

  // Redraw only when something shown changed, and keep open details/reports
  // open, so reading a report is not interrupted by the 30-second refresh.
  const top = indicators(state, events);
  const key = [filter, hours, events.length, events.at(-1)?.id, top,
    state.approvals.map(a => a.id + a.status).join()].join("|");
  if (key === drawnKey && root.querySelector(".stack")) return;
  drawnKey = key;
  const open = new Set([...root.querySelectorAll("details[open][data-key]")].map(d => d.dataset.key));

  root.innerHTML = `
    <div class="stack">
      ${top}

      <section class="card">
        <header class="chart-head">
          <h2>${icon("task")}سجل قرارات الوكيل ${tip("كل إجراء مسجّل مع فئته (A/B/C) وسببه ونتيجته وتأكيد العقدة. وتظهر الأهداف وخطوات الوكيل تحت «الأهداف والتقارير».")}</h2>
          <div class="seg" role="tablist" aria-label="المدة">
            ${Object.entries(RANGES).map(([h, l]) => `<button type="button" data-hours="${h}" aria-selected="${Number(h) === hours}">${l}</button>`).join("")}
          </div>
        </header>
        <div class="tabs" role="tablist" aria-label="التصفية">
          ${Object.entries(FILTERS).map(([k, f]) => `<button type="button" data-filter="${k}" aria-selected="${k === filter}">${f.label}</button>`).join("")}
        </div>
        ${rows.length ? table(rows) : `<div style="margin-top:12px">${empty("check", "لا توجد سجلات في هذه المدة", "جرّب مدة أطول أو تصفية أخرى")}</div>`}
        ${rows.length ? `<p class="hint" style="margin-top:8px">${rows.length} سجل</p>` : ""}
      </section>

      <section class="card" id="reports">
        <h2>التقارير ${tip("يكتب الوكيل تقريراً بعد كل هدف، وترسل البوابة التقرير اليومي كل صباح.")}</h2>
        ${reports.length ? reports.map(report).join("") : empty("task", "لا توجد تقارير في هذه المدة")}
      </section>
    </div>`;

  root.querySelectorAll("details[data-key]").forEach(d => { if (open.has(d.dataset.key)) d.open = true; });
  root.querySelectorAll("[data-filter]").forEach(b => b.addEventListener("click", () => { filter = b.dataset.filter; draw(); }));
  root.querySelectorAll("[data-hours]").forEach(b => b.addEventListener("click", () => {
    hours = Number(b.dataset.hours);
    events = null;
    draw();
    load();
  }));
}

// An emergency step as the gateway logs it: "fan=100 (done)" -> "المراوح إلى 100% · نُفّذ بتأكيد العقدة"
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
      return { ...base, type: cat ? `إجراء · ${act.category}` : "إجراء", tone: cat?.tone || "ok",
        what: describeAction(act ? act.detail : { device: d.device, value: d.value }), why: reasonText(a.reason),
        result: ok ? "نُفّذ بتأكيد العقدة" : actionStatus(`device_${d.ack?.status}`), resultTone: ok ? "ok" : "crit",
        // how long the node took to confirm, measured by the gateway (contract: under 5 s)
        sub: ok ? ackTime(act) : "",
        more: act?.detail.expected_effect ? `الأثر المتوقع: ${act.detail.expected_effect}` : "" };
    }
    case "message_sent":
      return { ...base, type: cat ? `رسالة · ${act.category}` : "رسالة", tone: "cold",
        what: describeAction(act ? act.detail : { device: d.device }), why: reasonText(a.reason),
        result: d.to === "worker" ? "أُرسلت للعامل" : "أُرسلت للمالك", resultTone: "ok" };
    case "action_rejected":
      return { ...base, type: "رفض القواعد", tone: "crit",
        what: act ? describeAction(act.detail) : "إجراء", why: reasonText(a.reason),
        result: "لم يُنفَّذ", resultTone: "muted",
        more: reasonsOf(d).join(" · ") };
    case "target_changed":
      return { ...base, type: cat ? `إعداد · ${act.category}` : "إعداد", tone: "hot",
        what: d.target_temp_c == null ? "الحرارة المستهدفة: حسب الدليل" : `أصبحت الحرارة المستهدفة ${num(d.target_temp_c)} °م`,
        why: reasonText(a.reason), result: "نُفّذ", resultTone: "ok" };
    case "emergency_fallback":
      return { ...base, type: "طوارئ", tone: "crit",
        what: "قاعدة الطوارئ: خطوات آمنة فقط",
        why: d.cause === "agent_unavailable"
          ? `تعذّر تشغيل الوكيل الذكي والحالة حرجة: ${(d.problems || []).map(problemText).join("، ")}`
          : `انتهت مهلة الطلب #${d.approval_id} والحالة حرجة: ${(d.problems || []).map(problemText).join("، ")}`,
        result: "لم يُنفَّذ الإجراء المطلوب", resultTone: "muted",
        more: (d.steps_ar && d.steps_ar.length ? d.steps_ar : (d.steps || []).map(stepText)).join("\n") };
    case "approval_blocked":
      // approved, but the rules checked again at that moment and the action did not run
      return { ...base, type: "موافقة", tone: "warn",
        what: `وافق ${decidedBy(d.by)} على الطلب #${d.approval_id} لكن لم يُنفَّذ: الظروف تغيّرت`,
        why: reasonsOf(d).join("، "), result: "لم يُنفَّذ شيء", resultTone: "warn" };
    case "device_state_restored":
      return { ...base, type: "البوابة", tone: "muted", what: "أُعيد وضع المعدات بعد تشغيل البوابة",
        why: Object.entries(d.devices || {}).map(([sec, dev]) => `ق${sec}: ${devicesLine(dev)}`).join("، "),
        result: "", resultTone: "muted" };
    case "water_drop":
      return { ...base, type: "تحذير", tone: "warn", what: "انخفاض استهلاك الماء",
        why: [d.yesterday_same_hours_l ? `اليوم ${num(d.today_l)} لتر مقابل ${num(d.yesterday_same_hours_l)} أمس لنفس الساعات` : `اليوم ${num(d.today_l)} لتر`,
              d.vs_expected_low != null && d.vs_expected_low < 0 ? `أقل من المتوقع بـ ${Math.round(-d.vs_expected_low * 100)}%` : ""].filter(Boolean).join("، "),
        result: "أُبلغ المالك والوكيل", resultTone: "muted" };
    case "deviation": {
      const lv = LEVELS[d.level] || { label: d.level, tone: "warn" };
      return { ...base, type: "تحذير", tone: lv.tone,
        what: `انحراف: ${lv.label}`, why: (d.problems_ar || (d.problems || []).map(problemText)).join("، "),
        result: "أُبلغ الوكيل", resultTone: "muted" };
    }
    case "hold_step": {     // the gateway's own small stove step toward the target (#112), not an agent run
      const ok = d.status === "done";
      return { ...base, type: "تثبيت الحرارة", tone: ok ? "ok" : "warn",
        what: `الدفاية من المستوى ${d.heater_from} إلى ${d.heater_to}`,
        why: `${num(d.temp)} °م، الهدف ${num(d.target)} °م: البوابة تحرّك الدفاية درجة واحدة نحو الهدف`,
        result: actionStatus(d.status, "heater"), resultTone: ok ? "ok" : "warn",
        more: (d.reasons_ar || []).join(" · ") };
    }
    case "humidity_purge": {   // the gateway's own heat-then-ventilate for too-humid air (16 Dec), not an agent run
      const ph = String(d.phase || "");
      const what = ph === "start" ? "بدء تهوية الرطوبة"
        : ph === "gave_up" ? "تهوية الرطوبة: تعذّر تخزين الحرارة، ستُعاد المحاولة لاحقاً"
        : ph.startsWith("heater=") ? `تهوية الرطوبة: رفع الدفاية إلى المستوى ${ph.split("=")[1]}`
        : ph.startsWith("curtain=") ? `تهوية الرطوبة: النوافذ إلى ${ph.split("=")[1]}%` : "تهوية الرطوبة";
      const ok = !d.status || d.status === "done";
      return { ...base, type: "تهوية الرطوبة", tone: ok ? "cold" : "warn", what,
        why: [d.rh != null ? `الرطوبة ${num(d.rh, 0)}%` : "", d.rh_limit != null ? `الحد ${num(d.rh_limit, 0)}%` : "",
              d.temp != null ? `الحرارة ${num(d.temp)} °م` : ""].filter(Boolean).join("، "),
        result: d.status ? actionStatus(d.status, ph.split("=")[0]) : "", resultTone: ok ? "ok" : "warn",
        more: (d.reasons_ar || []).join(" · ") };
    }
    case "target_reached":
      return { ...base, type: "متابعة", tone: "ok", what: "وصلت الحرارة إلى الهدف",
        why: `${num(d.temp)} °م، الهدف ${num(d.target)} °م: طُلب من الوكيل أن يخفّف ما شغّله حتى تثبت عندها`,
        result: "أُبلغ الوكيل", resultTone: "muted" };
    case "approval_requested": {
      const ap = approvals.get(d.approval_id);
      const st = ap ? APPROVAL_STATUS[ap.status] : null;
      // approved, but blocked by the rules re-checked at that moment
      const blocked = ap?.status === "approved" && (ap.action?.status || act?.status) === "rejected_by_rules";
      return { ...base, type: "موافقة · C", tone: "hot",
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
      const TOOL_AR = { get_flock_log: "قرأ سجل الفوج (النفوق)", get_readings: "قرأ الحساسات", get_history: "راجع السجل واستهلاك الماء", get_guidance: "قرأ حدود مرجع Aviagen",
        get_weather_forecast: "قرأ توقعات الطقس", get_recent_actions: "قرأ سجل الإجراءات", propose_action: "اقترح إجراءً", send_alert: "أرسل تنبيهاً", write_report: "كتب تقريراً" };
      const ar = d.args || {};
      const extra = d.tool === "propose_action" && ar.device ? describeAction(ar)
        : d.tool === "send_alert" && ar.text ? String(ar.text).slice(0, 120) : "";
      return { ...base, section: ar.section || e.section, type: `خطوة ${d.step || ""}`.trim(), tone: "cold",
        what: TOOL_AR[d.tool] || d.tool, why: [extra, goalTitle(d).title].filter(Boolean).join(" · "),
        result: d.status ? actionStatus(d.status, ar.device) : "", resultTone: d.status === "done" ? "ok" : "muted" };
    }
    case "agent_unavailable":
      return { ...base, type: "الوكيل", tone: "warn",
        what: d.error === "skipped" ? "لم يعمل الوكيل: بلغ الحد الأقصى لعدد التشغيلات" : "تعذّر تشغيل الوكيل (خدمة النموذج لم تستجب)",
        why: goalTitle(d).title, result: "تابعت البوابة المراقبة", resultTone: "muted" };
    case "agent_idle":
      return { ...base, type: "الوكيل", tone: "muted",
        what: "الوكيل بانتظار فتح الصفحة (وضع العرض: لا استهلاك دون مشاهد)",
        why: (d.sections || []).length ? `أقسام تنتظر: ${d.sections.join("، ")}` : "",
        result: "التثبيت والقواعد والخطوات الآمنة تعمل", resultTone: "muted" };
    case "flock_age_set":
      return { ...base, type: "الفوج", tone: "muted", what: `أصبح عمر الفوج ${d.age_days} يوماً`,
        why: `الحرارة المستهدفة الآن ${d.target != null ? Number(d.target).toFixed(1) : "—"} °م حسب دليل Aviagen`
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
      return { ...base, type: "خطة", tone: "cold", what: `أنهى الوكيل: ${g.title}`, why: "",
        result: d.steps ? `${d.steps} خطوات` : "", resultTone: "muted", more: [d.answer, g.original].filter(Boolean).join("\n\n") };
    }
    case "goal_step_limit":
      return { ...base, type: "تحذير", tone: "warn", what: `توقف الوكيل قبل إنهاء الهدف: ${goalTitle(d).title}`, why: "تجاوز عدد الخطوات المسموح", result: "", resultTone: "muted", more: goalTitle(d).original };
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
      return { ...base, type: "الوكيل", tone: "muted", what: `انتهت مهلة الطلب #${d.approval_id} فأعاد الوكيل تقييم القسم`,
        why: d.second_time ? "مرة ثانية لنفس الطلب" : "", result: "الطلب نفسه لم يُنفَّذ", resultTone: "muted" };
    case "house_profile_saved":
      return { ...base, type: "العنبر", tone: "muted", what: "حُفظت بيانات العنبر", why: d.summary_ar || "",
        result: "الوكيل والقواعد يعملان بها", resultTone: "ok" };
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
      <table class="table log">
        <thead><tr><th>الوقت</th><th>القسم</th><th>القرار والسبب</th><th>النتيجة</th></tr></thead>
        <tbody>
          ${rows.map(r => `<tr>
            <td><time>${clock(r.time)}</time>${dayLabel(r.time)}</td>
            <td>${r.section ? `ق${esc(r.section)}` : "الكل"}</td>
            <td>
              <span class="pill tone-${r.tone}">${esc(r.type)}</span>
              <b>${esc(r.what)}</b>
              ${r.why ? `<div class="why">${esc(r.why)}</div>` : ""}
              ${r.more ? `<details data-key="ev-${r.key}"><summary>التفاصيل</summary><div class="why">${esc(r.more)}</div></details>` : ""}
            </td>
            <td class="tone-${r.resultTone} result">${r.html ? r.result : esc(r.result)}${r.sub ? `<div class="muted small">${esc(r.sub)}</div>` : ""}</td>
          </tr>`).join("")}
        </tbody>
      </table>
    </div>`;
}

function dayLabel(t) {
  const today = serverNow(); today.setHours(0, 0, 0, 0);
  if (t >= today) return "";
  const diff = Math.ceil((today - t) / 86_400_000);
  return `<div class="muted small">${diff === 1 ? "أمس" : `قبل ${diff} أيام`}</div>`;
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
    if (r.repeats) r.result = `تكرّر ${r.repeats} مرات منذ ${clock(r.since)} · ${r.result}`;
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

// ---------- impact indicators (proposal Table 11) ----------
function indicators(state, events) {
  const g = state.guidance;
  const midnight = serverNow(); midnight.setHours(0, 0, 0, 0);

  // 1) hours outside the target range today, per section (from the readings;
  //    faulty readings say nothing about the temperature and are skipped)
  const outside = Object.entries(state.history).map(([id, list]) => {
    if (!g) return [id, null];
    let secs = 0;
    for (let i = 1; i < list.length; i++) {
      const prev = list[i - 1], cur = list[i];
      if (cur.time < midnight || !prev.ok || prev.temp == null) continue;
      const step = Math.min(cur.ts - prev.ts, 300);   // ignore gaps longer than 5 min
      if (prev.temp < g.normal_band_c[0] || prev.temp > g.normal_band_c[1]) secs += step;
    }
    return [id, secs / 3600];
  });

  // 2) response time: from a deviation to the first action in that section (within 30 min)
  const acts = events.filter(e => ["action_executed", "approval_requested", "message_sent"].includes(e.kind));
  const responses = [];
  for (const e of events.filter(x => x.kind === "deviation" && x.time >= midnight)) {
    const first = acts.find(a => a.section === e.section && a.ts >= e.ts && a.ts - e.ts <= 1800);
    if (first) responses.push(first.ts - e.ts);
  }
  const avg = responses.length ? responses.reduce((a, b) => a + b, 0) / responses.length : null;

  return `
    <section aria-labelledby="impTitle">
      <div class="title-row"><h2 class="section-title" id="impTitle">مؤشرات الأثر اليوم</h2>${tip("من الجدول 11 في المقترح، محسوبة من القراءات والسجل. لا نعلن أي تحسّن قبل الاختبار.")}</div>
      <div class="kpis" style="margin-top:10px">
        <div class="kpi">
          <div class="label">ساعات خارج النطاق المستهدف</div>
          <div class="value">${outside.map(([id, h]) => `<span class="num">${h == null ? "—" : num(h)}</span> <small>ق${esc(id)}</small>`).join(" · ")}</div>
          <div class="sub">${g ? `النطاق ${num(g.normal_band_c[0])}–${num(g.normal_band_c[1])} °م منذ منتصف الليل` : ""}</div>
        </div>
        <div class="kpi">
          <div class="label">زمن الاستجابة للانحراف</div>
          <div class="value">${avg == null ? "—" : avg < 60
            ? `<span class="num">${num(avg, 0)}</span> <small>ثانية</small>`
            : `<span class="num">${num(avg / 60)}</span> <small>دقيقة</small>`}</div>
          <div class="sub">${responses.length ? `متوسط ${responses.length} انحراف اليوم` : "لا انحرافات تبعها إجراء اليوم"}</div>
        </div>
        <div class="kpi tone-muted">
          <div class="label">الزمن بين التنبيه وظهور المشكلة</div>
          <div class="value">—</div>
          <div class="sub">لا يُقاس آلياً بعد: يحتاج ملاحظة في المزرعة</div>
        </div>
        <div class="kpi tone-muted">
          <div class="label">استهلاك الطاقة</div>
          <div class="value">—</div>
          <div class="sub">لا يُقاس آلياً بعد: لا عدّاد كهرباء في المجسّم</div>
        </div>
      </div>
    </section>`;
}

// report links in the table open the matching report below
document.addEventListener("click", e => {
  const a = e.target.closest("[data-report]");
  if (!a) return;
  e.preventDefault();
  const det = document.getElementById(`report-${a.dataset.report}`);
  if (det) { det.open = true; det.scrollIntoView({ behavior: "smooth", block: "center" }); }
});
