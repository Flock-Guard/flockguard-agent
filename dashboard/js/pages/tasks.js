// «المهام»: work that needs hands in the house. Two kinds come from GET /actions:
//   - worker tasks the agent sends (device worker_task, isolate_section, feed_schedule);
//   - commands to a device the worker runs by hand (house settings: mode "manual"), status "assigned".
// Every open item carries todo: true and task_ar (the instruction in plain Arabic). «تم» confirms it
// (POST /actions/{id}/done). An older gateway has no todo: its worker tasks of today are listed as sent.

import * as api from "../api.js";
import { serverNow } from "../api.js";
import { clock, esc, ago, num, farmMidnight } from "../format.js";
import { describeAction } from "../labels.js";
import { icon, empty, skeleton } from "../bits.js";
import { toast, confirmBox, errorText } from "../ui.js";
import { can, isWorker } from "../perm.js";

const TASK_DEVICES = new Set(["worker_task", "isolate_section", "feed_schedule"]);

/** The instruction in words. */
export function taskText(a) {
  if (a.task_ar) return a.task_ar;
  if (a.device === "worker_task") return typeof a.value === "string" ? a.value : (a.detail?.value ?? "مهمة");
  return describeAction(a);
}

/** Open items, oldest first (the one waiting longest on top). */
export function openTasks(state) {
  return (state.actions || []).filter(a => a.todo === true && a.status !== "replaced").sort((a, b) => a.time - b.time);
}

/** Ids of tasks marked «تم» on this phone without a connection: they wait in the outbox. */
export function waitingIds() {
  const prefix = api.base() + "/actions/";
  const ids = new Set();
  for (const item of api.pending()) {
    const m = item.path.startsWith(prefix) && item.path.slice(prefix.length).match(/^(\d+)\/done$/);
    if (m) ids.add(Number(m[1]));
  }
  return ids;
}

/** Open items nobody has confirmed yet, not even offline (for the badges). */
export function stillOpen(state) {
  const waiting = waitingIds();
  return openTasks(state).filter(a => !waiting.has(a.id));
}

/** Has this gateway the todo field at all (the new contract)? */
const knowsTodo = state => (state.actions || []).some(a => "todo" in a);

function finishedToday(state) {
  const midnight = farmMidnight();
  const acts = state.actions || [];
  if (knowsTodo(state)) {
    return acts.filter(a => a.todo === false && a.confirmed_at && a.confirmed_at * 1000 >= midnight.getTime())
      .sort((a, b) => b.confirmed_at - a.confirmed_at);
  }
  return acts.filter(a => TASK_DEVICES.has(a.device) && a.time >= midnight && a.status === "done").sort((a, b) => b.time - a.time);
}

const busyIds = new Set();
let root = null, st = null, ctx = null;
let redraw = () => {};       // the page or the worker's home: whichever shows the list now

/** Only the open tasks with their big «تم», for the worker's home page. */
export function mountList(el, state, context) {
  st = state; ctx = context;
  redraw = () => mountList(el, state, context);
  if (!state.actions) { el.innerHTML = skeleton("list", 2); return; }
  const open = openTasks(state);
  const mayDone = can(state, "done") && knowsTodo(state);
  const waiting = waitingIds();
  el.innerHTML = open.length ? open.map(a => taskCard(a, mayDone, waiting.has(a.id))).join("")
    : `<div class="card">${empty("check", "لا توجد مهام مفتوحة", "عندما يحتاج العنبر عملاً باليد تظهر المهمة هنا")}</div>`;
  el.querySelectorAll("[data-done]").forEach(b => b.addEventListener("click", () => markDone(b)));
}

export function render(el, state, context) {
  root = el; st = state; ctx = context;
  redraw = () => render(root, st, ctx);
  if (!state.actions) {
    root.innerHTML = state.error && !state.updated ? `<div class="placeholder">لا توجد بيانات: المدجنة غير متصلة.</div>`
      : `<div class="stack narrow">${skeleton("list", 3)}</div>`;
    return;
  }
  const open = openTasks(state);
  const done = finishedToday(state);
  const mayDone = can(state, "done") && knowsTodo(state);
  const worker = isWorker(state);
  const waiting = waitingIds();
  root.innerHTML = `
    <div class="stack wide-page tasks-page">
      <p class="page-lead">${worker
        ? "عندما يحتاج العنبر عملاً باليد يرسل المساعد مهمة إلى هنا. أنجز المهمة، ثم اضغط «تم»."
        : "ما يحتاج عملاً باليد في العنبر: مهام يرسلها المساعد، وأجهزة يشغّلها العامل بيده. يضغط العامل «تم» بعد إنجازها."}</p>
      <div class="two-col">
      <section class="stack" aria-labelledby="tkOpen">
        <div class="title-row"><h2 class="section-title" id="tkOpen">${worker ? "مهامك الآن" : "بانتظار العامل"}</h2>${open.length ? `<span class="count">${open.length}</span>` : ""}</div>
        ${open.length ? open.map(a => taskCard(a, mayDone, waiting.has(a.id))).join("")
          : `<div class="card">${empty("check", "لا توجد مهام مفتوحة", knowsTodo(state) ? "كل المهام أُنجزت" : "")}</div>`}
      </section>
      <section class="card" aria-labelledby="tkDone">
        <h2 id="tkDone">${icon("check")}${knowsTodo(state) ? "أُنجزت اليوم" : "مهام اليوم"}</h2>
        ${done.length ? `<ul class="done-list">${done.map(a => `<li>${icon("check")}<span><b>${esc(taskText(a))}</b>
            <small class="muted">${a.section ? `القسم ${esc(a.section)} · ` : ""}${a.confirmed_at ? `تمّت ${clock(new Date(a.confirmed_at * 1000))}` : `أُرسلت للعامل ${clock(a.time)}`}</small></span></li>`).join("")}</ul>`
          : empty("task", "لم تُنجَز مهام اليوم بعد")}
      </section>
      </div>
    </div>`;
  root.querySelectorAll("[data-done]").forEach(b => b.addEventListener("click", () => markDone(b)));
}

function taskCard(a, mayDone, waiting) {
  const manual = a.status === "assigned";
  const busy = busyIds.has(a.id);
  return `<article class="card task-card${waiting ? " queued" : ""}" data-id="${a.id}">
    <div class="task-main">
      <span class="task-ico">${icon(manual ? deviceIcon(a.device) : "task")}</span>
      <div>
        <p class="task-text">${esc(taskText(a))}</p>
        <p class="task-meta">${a.section ? `القسم ${esc(a.section)} · ` : ""}${sectionTemp(a.section)}${manual ? "جهاز يُشغَّل باليد · " : ""}منذ ${esc(ago(a.time).replace(/^قبل /, ""))}</p>
      </div>
    </div>
    ${waiting ? `<span class="wait-chip">تمّت · بانتظار الإرسال</span>`
      : mayDone ? `<button type="button" class="btn primary big-btn done-btn" data-done="${a.id}" ${busy ? "disabled" : ""}>${icon("check")}${busy ? "جارٍ الإرسال…" : "تم"}</button>`
      : `<span class="pill tone-warn">بانتظار العامل</span>`}
  </article>`;
}

/** «الحرارة الآن 27.1°» for the task's section, from the latest reading (nothing if unknown or faulty). */
function sectionTemp(sec) {
  const r = sec && st?.readings?.[sec];
  return r && r.ok && r.temp != null ? `الحرارة الآن <span class="num">${num(r.temp)}°</span> · ` : "";
}

function deviceIcon(d) {
  return { heater: "heater", curtain: "curtain", fan: "fan", mist: "mist", alarm: "alarm" }[d] || "task";
}

async function markDone(btn) {
  const id = Number(btn.dataset.done);
  if (busyIds.has(id)) return;        // a double tap opens one question and sends one «تم»
  busyIds.add(id);
  const text = btn.closest(".task-card").querySelector(".task-text").textContent;
  const ok = await confirmBox({ title: "هل أنجزت المهمة؟", text, ok: "نعم، تمّت" });
  if (!ok) { busyIds.delete(id); return; }
  redraw();
  try {
    // behind the portal the server sets "by" from the role
    const res = await api.actionDone(id, isWorker(st) ? "worker" : "owner", undefined, `تمّت: ${text}`.slice(0, 120));
    if (res && res.queued) {
      // no connection: the «تم» waits on this phone; the card stays, greyed, until it is sent
      toast("حُفظ على الجهاز وسيُرسل عند عودة الاتصال", "warn");
    } else {
      const a = (st.actions || []).find(x => x.id === id);
      if (a) { a.todo = false; a.confirmed_at = serverNow().getTime() / 1000; }
      toast("سُجّلت المهمة منجزة", "ok");
    }
  } catch (err) {
    toast(err.status === 409 ? "هذه المهمة لم تعد مفتوحة (ربما أكّدها شخص آخر)." : errorText(err), err.status === 409 ? "warn" : "crit");
  } finally {
    busyIds.delete(id);
    ctx.refresh();
  }
}
