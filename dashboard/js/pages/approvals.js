// Approvals page (#26): pending category C requests with the reason, expected
// effect and time left, Approve / Reject (POST /approvals/{id}), and the history.
//
// Rules from the proposal, enforced by the gateway (actions.py), shown here:
//   - nothing runs before approval; a rejection runs nothing;
//   - each approval covers exactly one action and expires (30 min by default);
//   - an expired request can no longer be approved: the agent must ask again.
//   - the owner never approves something they cannot see: without the action's
//     details the Approve button is disabled.
// Each approval from GET /approvals carries its action. Times are on the
// gateway's clock (serverNow), which decides when a request expires.

import { serverNow } from "../api.js";
import { clock, esc } from "../format.js";
import { APPROVAL_STATUS, actionStatus, decidedBy, describeAction, reasonsOf } from "../labels.js";
import * as api from "../api.js";
import { tip, icon, empty } from "../bits.js";
import { confirmBox } from "../ui.js";

let root = null;
let ctx = null;
let timer = null;
const busy = new Set();          // approval ids with a request in flight
const notices = new Map();       // approval id -> {tone, text} shown after a decision

export function render(el, state, context) {
  root = el;
  ctx = context;
  if (!state.updated) {
    root.innerHTML = `<div class="placeholder">${state.error ? "لا توجد بيانات: البوابة غير متصلة." : "جارٍ التحميل…"}</div>`;
    return;
  }

  const pending = state.pending;
  const done = state.approvals.filter(ap => ap.status !== "pending");

  const histOpen = root.querySelector("details.more-details")?.open;
  root.innerHTML = `
    <div class="stack narrow">
      ${state.readOnly ? `<div class="notice tone-warn">${state.me?.role === "worker" ? "الموافقة والرفض من صلاحية المالك فقط. إذا كان هناك طلب عاجل فأبلغ المالك."
        : state.me?.role === "admin" ? "مدير المنصة يطّلع فقط: الموافقة من صلاحية مالك المزرعة."
        : "هذه اللوحة للعرض فقط: الموافقة والرفض من تيليجرام (حساب المالك)."}</div>` : ""}

      <section class="stack" aria-labelledby="apPendingTitle">
        <p class="page-lead">قبل أي قرار حساس يتوقف الوكيل ويطلب موافقتك هنا وفي تيليجرام. لا يُنفَّذ شيء قبل موافقتك.</p>
        <div class="title-row"><h2 class="section-title" id="apPendingTitle">بانتظار قرارك</h2>${pending.length ? `<span class="count">${pending.length}</span>` : ""}
          ${tip("كل موافقة تخص إجراءً واحداً محدداً، ولها مهلة 30 دقيقة. لا يُنفَّذ شيء قبل الموافقة، والرفض لا يُنفّذ شيئاً. وعند الموافقة تُفحص القواعد مرة أخرى وفق الظروف الحالية.")}</div>
        ${pending.length
          ? pending.map(ap => pendingCard(ap, state.readOnly)).join("")
          : `<div class="card">${empty("check", "لا توجد طلبات بانتظار قرارك", "عندما يحتاج الوكيل موافقتك يظهر الطلب هنا")}</div>`}
        ${[...notices.entries()].filter(([id]) => !pending.some(p => p.id === id))
          .map(([, n]) => `<div class="notice tone-${n.tone}">${esc(n.text)}</div>`).join("")}
      </section>

      <details class="card more-details" aria-labelledby="apHistTitle">
        <summary><span><b id="apHistTitle">القرارات السابقة</b><small>${done.length ? `${done.length} قرار` : "لا شيء بعد"}</small></span><span class="plus">+</span></summary>
        ${done.length ? historyTable(done) : empty("task", "لا توجد قرارات سابقة بعد")}
      </details>
    </div>`;

  if (histOpen) root.querySelector("details.more-details").open = true;
  root.querySelectorAll("[data-decide]").forEach(b => b.addEventListener("click", onDecide));
  tick();
  clearInterval(timer);
  timer = setInterval(tick, 1000);
}

// ---------- pending request ----------
function pendingCard(ap, readOnly) {
  const act = ap.action;
  const a = act || {};
  const title = act ? describeAction(act) : `طلب #${ap.id}`;
  const isBusy = busy.has(ap.id);
  const n = notices.get(ap.id);
  return `
    <article class="card request" data-expires="${ap.expires.getTime()}" data-id="${ap.id}">
      <header>
        <span class="pill tone-hot">يحتاج موافقتك</span>
        <span class="countdown"><span class="muted">تنتهي خلال</span> <b class="num" data-countdown>--:--</b></span>
      </header>
      <h3>${esc(title)}</h3>
      <dl class="facts">
        ${act?.section ? `<div><dt>القسم</dt><dd>${esc(act.section)}</dd></div>` : ""}
        ${a.reason ? `<div><dt>لماذا</dt><dd>${esc(a.reason)}</dd></div>` : ""}
        ${a.expected_effect ? `<div><dt>ماذا سيحدث</dt><dd>${esc(a.expected_effect)}</dd></div>` : ""}
        <div><dt>طُلب</dt><dd><time>${clock(ap.time)}</time> · طلب #${ap.id}</dd></div>
      </dl>
      ${act ? "" : `<div class="notice tone-warn">تفاصيل الطلب غير متاحة، افتحه من تيليجرام. الموافقة معطّلة هنا لأنك لا ترى ما ستوافق عليه.</div>`}
      <div class="expired-note" hidden>انتهت المهلة: لم يُنفَّذ شيء، ولا يمكن الموافقة على هذا الطلب. يحتاج الوكيل إلى طلب جديد.</div>
      ${n ? `<div class="notice tone-${n.tone}">${esc(n.text)}</div>` : ""}
      <div class="actions"${readOnly ? " hidden" : ""}>
        <button type="button" class="btn primary big-btn" data-decide="approve" data-id="${ap.id}" data-device="${esc(a.device || "")}" ${isBusy || !act ? "disabled" : ""}>${isBusy ? "جارٍ الإرسال…" : "موافقة"}</button>
        <button type="button" class="btn big-btn" data-decide="reject" data-id="${ap.id}" ${isBusy ? "disabled" : ""}>رفض</button>
      </div>
    </article>`;
}

// Countdowns run every second without redrawing the page, on the gateway's
// clock. At zero the buttons go and the page asks the gateway for the real state.
let expiredSeen = new Set();
function tick() {
  if (!root || root.hidden) return;
  const now = serverNow().getTime();
  root.querySelectorAll(".request[data-expires]").forEach(card => {
    const left = Math.max(0, Math.round((Number(card.dataset.expires) - now) / 1000));
    card.querySelector("[data-countdown]").textContent =
      `${String(Math.floor(left / 60)).padStart(2, "0")}:${String(left % 60).padStart(2, "0")}`;
    const expired = left === 0;
    if (expired && !expiredSeen.has(card.dataset.id)) {
      expiredSeen.add(card.dataset.id);
      setTimeout(() => ctx && ctx.refresh(), 3000);   // the gateway expires it within a monitor period
    }
    card.classList.toggle("expired", expired);
    card.classList.toggle("urgent", !expired && left < 5 * 60);
    card.querySelector(".expired-note").hidden = !expired;
    card.querySelectorAll("[data-decide]").forEach(b => { b.hidden = expired; });
  });
}

async function onDecide(e) {
  const btn = e.currentTarget;
  const id = Number(btn.dataset.id);
  const approve = btn.dataset.decide === "approve";
  const card = btn.closest(".request");
  const title = card.querySelector("h3").textContent;
  const sure = await confirmBox(approve
    ? { title: "توافق على هذا الإجراء؟", text: `${title}. سيُنفَّذ فوراً.`, ok: "نعم، موافق" }
    : { title: "ترفض هذا الإجراء؟", text: `${title}. لن يُنفَّذ شيء.`, ok: "نعم، ارفض", danger: true });
  if (!sure) return;

  busy.add(id);
  card.querySelectorAll("[data-decide]").forEach(b => { b.disabled = true; });
  try {
    // The reply carries a code (approved | rejected | blocked | ...) and an Arabic
    // message; decisions in code go by the code, never by the text.
    const res = await api.decide(id, approve);
    const status = res.result?.status;
    const device = btn.dataset.device;
    if (res.code === "blocked") {
      // approved, but the gateway checked the rules again now and the action is no longer safe
      const why = reasonsOf(res.result || {}).join("، ");
      notices.set(id, { tone: "warn", text: `وافقت على «${title}» لكن لم يُنفَّذ: الظروف تغيّرت منذ الطلب.${why ? ` السبب: ${why}` : ""}` });
    } else {
      notices.set(id, approve
        ? { tone: status === "done" ? "ok" : "warn", text: `تمت الموافقة على «${title}»: ${actionStatus(status || "done", device)}.` }
        : { tone: "muted", text: `رُفض «${title}». لم يُنفَّذ شيء.` });
    }
  } catch (err) {
    notices.set(id, {
      tone: "crit",
      text: err.status === 409
        ? `تعذّر القرار على «${title}»: ${conflictText(err.message)}`
        : err.status === 401 || err.status === 403
          ? err.message   // "الموافقة غير مسموحة من هنا، استعمل تيليجرام"
          : `تعذّر إرسال القرار: ${err.message}`,
    });
  } finally {
    busy.delete(id);
    setTimeout(() => notices.delete(id), 60_000);
    ctx.refresh();
  }
}

// 409 messages from gateway/flockguard/actions.py: Arabic since #75 (shown as they
// are); the English ones are from an older gateway.
function conflictText(msg) {
  if (/expired/.test(msg)) return "انتهت المهلة، ويحتاج الوكيل إلى طلب جديد.";
  if (/already/.test(msg)) return "اتُّخذ القرار مسبقاً (ربما من تيليجرام).";
  if (/unknown/.test(msg)) return "الطلب غير موجود.";
  return msg;
}

// ---------- history ----------
function historyTable(list) {
  return `
    <div class="table-wrap">
      <table class="table">
        <thead><tr><th>الوقت</th><th>الطلب</th><th>القرار</th><th>بواسطة</th><th>النتيجة</th></tr></thead>
        <tbody>
          ${list.map(ap => {
            const act = ap.action;
            const st = APPROVAL_STATUS[ap.status] || { label: ap.status, tone: "muted" };
            return `<tr>
              <td><time>${clock(ap.decided || ap.time)}</time></td>
              <td>${act ? esc(describeAction(act)) : `#${ap.action_id}`}${act?.section ? ` <span class="muted">· ق${esc(act.section)}</span>` : ""}</td>
              <td><span class="pill tone-${st.tone}">${st.label}</span></td>
              <td>${esc(decidedBy(ap.decided_by))}</td>
              <td class="muted">${!act ? "—" : ap.status === "approved" && act.status === "rejected_by_rules"
                ? "لم يُنفَّذ: تغيّرت الظروف عند الموافقة" : esc(actionStatus(act.status, act.device))}</td>
            </tr>`;
          }).join("")}
        </tbody>
      </table>
    </div>`;
}
