// «الإعدادات»: the owner's settings in one place.
//   - الفوج الحالي: when this flock arrived (its age drives the target temperature, the water and the
//     weights) and «بدء فوج جديد» when new chicks arrive (POST /settings/flock).
//   - التنبيهات والتقرير: where alerts and approvals go, and the daily report's time (POST /settings/alerts).
//   - العنبر: a short summary of «إعدادات العنبر», with a link to change it.
// Safety limits are not here on purpose: the rules engine keeps them fixed.

import * as api from "../api.js";
import { esc, num, farmDay } from "../format.js";
import { icon, empty, skeleton, tip } from "../bits.js";
import { toast, failToast, confirmBox } from "../ui.js";
import { can } from "../perm.js";
import { countAr, NOUN } from "../labels.js";

let data = null, err = "", loadedAt = 0, busy = false, formOpen = false, fixDate = false;   // fixDate: the form corrects this flock's date
let root = null, st = null, ctx = null;

let drawnKey = "";
export function render(el, state, context) {
  const fresh = root !== el || !el.querySelector(".settings-page, .card");
  root = el; st = state; ctx = context;
  if (!busy && Date.now() - loadedAt > 30_000) load();
  // the house details come a moment after the page (app.js loads them): draw them when they arrive
  const typing = root.contains(document.activeElement) && document.activeElement.matches("input, select, textarea");
  if (fresh || (houseKey(state) !== drawnHouse && !typing && !formOpen)) draw();   // the 30 s refresh never wipes what the owner is typing
}

let drawnHouse = "";
const houseKey = state => JSON.stringify(state.house?.summary_ar ?? state.house?.configured ?? null);

async function load() {
  busy = true; loadedAt = Date.now();
  try {
    data = await api.getSettings();
    err = data ? "" : "نظام هذه المدجنة نسخة أقدم لا تدعم الإعدادات.";
  } catch (e) {
    err = e.message;
  } finally {
    busy = false;
    const key = JSON.stringify([data, err]);
    // redraw only when something changed, and never under the owner's fingers
    if (key !== drawnKey && !(root && root.contains(document.activeElement) && document.activeElement.matches("input, select, textarea"))
        && !formOpen) draw();
  }
}

const today = () => farmDay();       // the farm's day on the gateway's clock: a phone with a wrong date or zone can't pick a refused day
const dayAr = iso => iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}` : "—";   // same as stamp(): 22/12/2026
const hourAr = h => `${String(h).padStart(2, "0")}:00`;

function draw() {
  if (!root) return;
  drawnKey = JSON.stringify([data, err]);
  drawnHouse = houseKey(st);
  if (!data) {
    root.innerHTML = err ? `<div class="card">${empty("sliders", "الإعدادات غير متاحة", err)}</div>`
      : `<div class="stack narrow">${skeleton("card")}${skeleton("card")}</div>`;
    return;
  }
  const edit = can(st, "house");
  root.innerHTML = `<div class="stack wide-page settings-page"><div class="two-col"><div class="stack">${flockCard(edit)}${houseCard()}</div><div class="stack">${alertsCard(edit)}</div></div>
    <p class="hint center">حدود الأمان (أعلى حرارة، الرذاذ، الأمونيا) ثابتة في النظام ولا تُغيَّر من هنا، حتى لا يطلب أحد شيئاً خطراً.</p></div>`;
  wire(edit);
}

// ---------- the flock ----------
function flockCard(edit) {
  const f = data.flock;
  const birds = f.birds || st.house?.profile?.birds || "";
  const finished = (f.finished || []).slice().reverse();
  return `<section class="card set-card">
      <header class="card-head-row"><h2>${icon("task")}الفوج الحالي ${tip("عمر الفوج يُحسب من يوم وصول الصيصان، ومنه الحرارة المطلوبة والماء المتوقع والوزن المعتاد حسب دليل التربية.")}</h2></header>
      <dl class="set-facts">
        <div><dt>وصلت الصيصان</dt><dd>${f.start_date ? dayAr(f.start_date) : "غير مسجّل"}</dd></div>
        <div><dt>عمر الفوج</dt><dd class="num">${countAr(f.age_days, NOUN.day)}</dd></div>
        <div><dt>عدد الطيور</dt><dd>${f.birds ? `<span class="num">${num(f.birds, 0)}</span>` : "—"}</dd></div>
        <div><dt>الحرارة المطلوبة</dt><dd><span class="num">${num(f.target_c)}</span> °م${f.owner_target ? ` <small class="muted">(وافقت عليها؛ الدليل ${num(f.handbook_target_c)} °م)</small>` : ""}</dd></div>
      </dl>
      ${edit && !formOpen ? `<button type="button" class="btn big-btn" id="newFlockBtn">${icon("spark")}بدء فوج جديد</button>
        ${f.start_date ? `<button type="button" class="link-btn" id="fixDateBtn">التاريخ غير صحيح؟ صحّحه</button>` : ""}` : ""}
      ${edit && formOpen ? `<form class="flock-form set-form" id="newFlockForm" novalidate>
        <p class="hint">${fixDate ? "للفوج الحالي نفسه: يُحسب عمره من التاريخ الصحيح، وتبقى سجلاته كلها."
          : "عند وصول صيصان جديدة: يبدأ العمر من يوم الوصول، وتعود الحرارة المطلوبة إلى دليل التربية، ويُحفظ الفوج الحالي مع الأفواج السابقة للمقارنة."}</p>
        <label class="field">يوم وصول الصيصان<input type="date" name="start" required max="${today()}" value="${fixDate ? esc(f.start_date) : today()}"></label>
        ${fixDate ? "" : `<label class="field">عدد الطيور<input type="number" name="birds" inputmode="numeric" min="10" step="1" value="${esc(birds)}"></label>`}
        <div class="btns"><button type="submit" class="btn primary">${fixDate ? "صحّح التاريخ" : "ابدأ الفوج"}</button><button type="button" class="btn" id="newFlockCancel">إلغاء</button></div>
      </form>` : ""}
      ${finished.length ? `<details class="set-past"><summary>الأفواج المنتهية (${countAr(finished.length, NOUN.flock)})</summary>
        <ul>${finished.map(x => `<li>من ${dayAr(x.start)} إلى ${dayAr(x.end)}${x.birds ? ` · ${countAr(x.birds, NOUN.bird)}` : ""}</li>`).join("")}</ul>
        <p class="hint">نفوقها يظهر في «الأثر» مقابل الفوج الحالي.</p></details>` : ""}
    </section>`;
}

// ---------- alerts and the daily report ----------
function alertsCard(edit) {
  const a = data.alerts, t = a.telegram || {};
  // not linked is information, not a fault: an «i», not a warning triangle
  const line = (ok, yes, no) => `<li class="${ok ? "ok" : "off"}">${icon(ok ? "check" : "info")}<span>${ok ? yes : no}</span></li>`;
  return `<section class="card set-card">
      <header class="card-head-row"><h2>${icon("bell")}التنبيهات والتقرير</h2></header>
      <ul class="set-status">
        ${line(t.bot && t.owner, "التنبيهات وطلبات الموافقة تصلك على تيليجرام", "تيليجرام غير مربوط: التنبيهات وطلبات الموافقة هنا في اللوحة")}
        ${line(t.bot && (t.worker || t.owner), t.worker ? "مهام العامل تصله على تيليجرام" : "مهام العامل تصل إلى محادثتك على تيليجرام", "مهام العامل تظهر في صفحة «المهام»")}
        <li class="ok">${icon("check")}<span>طلب الموافقة ينتظر ${countAr(a.approval_timeout_min ?? 30, NOUN.minute)}، ثم يُلغى، ولا يُنفَّذ شيء دون موافقتك</span></li>
      </ul>
      ${!(t.bot && t.owner) ? `<p class="hint">ربط تيليجرام يتم مرة واحدة عند تركيب الجهاز في المدجنة.</p>` : ""}
      <form class="set-form" id="alertsForm" novalidate>
        <label class="check-row"><input type="checkbox" name="on" ${a.report_on ? "checked" : ""} ${edit ? "" : "disabled"}>
          <span>أرسل لي تقريراً يومياً عن العنبر</span></label>
        <label class="field">ساعة التقرير<select name="hour" ${edit && a.report_on ? "" : "disabled"}>
          ${Array.from({ length: 24 }, (_, h) => `<option value="${h}" ${h === a.report_hour ? "selected" : ""}>${hourAr(h)}</option>`).join("")}
        </select></label>
        ${edit ? `<button type="submit" class="btn primary">احفظ</button>` : ""}
      </form>
    </section>`;
}

// ---------- the house (summary, the full page is «إعدادات العنبر») ----------
function houseCard() {
  const h = st.house;
  const lines = Array.isArray(h?.summary_ar) ? h.summary_ar : h?.summary_ar ? [h.summary_ar] : [];   // one line per answer
  return `<section class="card set-card">
      <header class="card-head-row"><h2>${icon("sliders")}العنبر</h2></header>
      ${h && h.configured === false ? `<div class="notice tone-warn">لم يُحفظ إعداد العنبر بعد.</div>` : ""}
      ${lines.length ? `<ul class="set-house">${lines.map(l => `<li>${esc(l)}</li>`).join("")}</ul>` : h ? "" : skeleton("list", 3)}
      <a class="btn" href="#house">${icon("sliders")}${can(st, "house") ? "عدّل إعدادات العنبر" : "اعرض إعدادات العنبر"}</a>
    </section>`;
}

function wire(edit) {
  if (!edit) return;
  root.querySelector("#newFlockBtn")?.addEventListener("click", () => { formOpen = true; fixDate = false; draw(); root.querySelector("#newFlockForm input")?.focus(); });
  root.querySelector("#fixDateBtn")?.addEventListener("click", () => { formOpen = true; fixDate = true; draw(); root.querySelector("#newFlockForm input")?.focus(); });
  root.querySelector("#newFlockCancel")?.addEventListener("click", () => { formOpen = false; draw(); });
  root.querySelector("#newFlockForm")?.addEventListener("submit", async e => {
    e.preventDefault();
    const form = e.target, start = form.start.value, birds = form.birds?.value ? Number(form.birds.value) : null, fix = fixDate;
    if (!start) { toast("اختر يوم وصول الصيصان", "warn"); return; }
    if (!(await confirmBox(fix ? { title: "تصحيح يوم الوصول؟", ok: "نعم، صحّحه",
      text: `يصبح يوم وصول الفوج الحالي ${dayAr(start)}، ويُحسب عمره منه. السجلات كلها تبقى لهذا الفوج.` } : { title: "بدء فوج جديد؟", ok: "نعم، ابدأ",
      text: `يبدأ عمر الفوج من ${dayAr(start)}، وتعود الحرارة المطلوبة إلى دليل التربية. سجلات الفوج الحالي تبقى، وتنتقل إلى الأفواج السابقة.` }))) return;
    const btn = form.querySelector("[type=submit]"); btn.disabled = true;
    try {
      data = await api.startFlock(start, birds, fix);
      formOpen = false; loadedAt = Date.now();
      toast(`${fix ? "صُحّح التاريخ: عمر الفوج" : "بدأ الفوج الجديد: عمره"} ${countAr(data.flock.age_days, NOUN.day)}`, "ok");
      draw();
      api.getHouse().then(h => { if (h) { st.house = h; draw(); } }).catch(() => {});   // the bird count may have changed
      ctx?.rerender?.();
    } catch (err) {
      failToast(err); btn.disabled = false;   // the form keeps what was typed
    }
  });
  const af = root.querySelector("#alertsForm");
  af?.on?.addEventListener("change", () => { af.hour.disabled = !af.on.checked; });
  af?.addEventListener("submit", async e => {
    e.preventDefault();
    const btn = af.querySelector("[type=submit]"); btn.disabled = true;
    try {
      data = await api.saveAlerts({ report_on: af.on.checked, report_hour: Number(af.hour.value) });
      toast(data.alerts.report_on ? `يصلك التقرير كل يوم الساعة ${hourAr(data.alerts.report_hour)}` : "أُوقف التقرير اليومي", "ok");
      draw();
    } catch (err) {
      failToast(err); btn.disabled = false;
    }
  });
}
