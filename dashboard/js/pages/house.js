// «إعدادات العنبر» and the first-time setup wizard. Both ask the same questions about how the
// house is built and run (GET /house, saved with POST /house), so the agent works the way this
// house works: a heater the worker switches by hand becomes a task for the worker, not a command.
//
// The wizard asks one question per screen, with big choices and a one-line explanation each.
// The settings page shows every question on one page (read-only when this person may not edit).

import * as api from "../api.js";
import { esc, num } from "../format.js";
import { icon, empty, skeleton } from "../bits.js";
import { toast, failToast, errorText } from "../ui.js";
import { can } from "../perm.js";

// ---------- the questions ----------
const MODES = {
  windows: [
    ["auto", "يفتحها النظام ويغلقها", "محرّك على الستائر أو الشبابيك، يحرّكه المساعد بنفسه."],
    ["manual", "يفتحها العامل بيده", "يرسل المساعد للعامل مهمة: افتح أو أغلق."],
    ["none", "لا توجد", "العنبر بلا ستائر أو شبابيك تُفتح."],
  ],
  fans: [
    ["auto", "يشغّلها النظام", "المراوح موصولة بالنظام، ويشغّلها المساعد حسب الحاجة."],
    ["manual", "يشغّلها العامل بيده", "يرسل المساعد للعامل مهمة: شغّل أو أطفئ."],
    ["none", "لا توجد مراوح", "التهوية من الشبابيك فقط."],
  ],
  mist: [
    ["auto", "يشغّله النظام", "خط الرذاذ موصول بالنظام، ويشغّله المساعد في الحر."],
    ["manual", "يشغّله العامل بيده", "يرسل المساعد للعامل مهمة عند الحاجة."],
    ["none", "لا يوجد رذاذ", "لا يقترح المساعد الرذاذ أبداً."],
  ],
  pads: [
    ["manual", "توجد، ويشغّلها العامل", "يذكّر المساعدُ العاملَ بتشغيلها في الحر."],
    ["none", "لا توجد", "لا يقترح المساعد خلايا التبريد."],
  ],
  alarm: [
    ["auto", "يوجد إنذار", "صفّارة أو ضوء يشغّله النظام في الخطر."],
    ["none", "لا يوجد إنذار", "التنبيه يصل بالرسائل فقط."],
  ],
};

const FUELS = [
  ["coal", "فحم", ""], ["diesel", "مازوت", ""], ["gas", "غاز", ""],
  ["wood", "حطب", ""], ["electric", "كهرباء", ""], ["other", "غير ذلك", ""], ["none", "لا توجد تدفئة", "عنبر بلا دفايات."],
];

const STEPS = [
  { id: "type", title: "ما نوع عنبرك؟", fields: [{ key: "house_type", type: "choice", options: [
      ["open", "مفتوح الجوانب", "ستائر أو شبابيك على الجانبين، والهواء يدخل منها."],
      ["closed", "مغلق", "جدران مغلقة، والتهوية بالمراوح."]] }] },
  { id: "birds", title: "كم طيراً في العنبر؟", why: "يحسب المساعد منه الماء والعلف المتوقّعين.", fields: [
      { key: "birds", type: "number", req: true, label: "عدد الطيور في العنبر كله", min: 1, max: 200000, unit: "طير", big: true },
      { key: "breed", type: "text", label: "السلالة (اختياري)", placeholder: "مثلاً Ross 308", suggest: ["Ross 308", "Cobb 500", "Indian River"] }] },
  { id: "fuel", title: "بماذا تُدفّئ العنبر؟", fields: [{ key: "heating.fuel", type: "choice", options: FUELS, cols: 3 }] },
  { id: "heatmode", title: "من يشغّل التدفئة؟", show: p => p.heating.fuel !== "none", fields: [{ key: "heating.mode", type: "choice", options: [
      ["auto", "يشغّلها النظام", "الدفاية موصولة بالنظام، ويرفعها المساعد ويخفضها بنفسه."],
      ["manual", "يشغّلها العامل بيده", "يرسل المساعد للعامل مهمة: ارفع الدفاية أو اخفضها."]] }] },
  { id: "levels", title: "كيف تعمل الدفاية؟", show: p => p.heating.fuel !== "none", fields: [{ key: "heating.levels", type: "choice", number: true, options: [
      ["1", "تشغيل وإطفاء فقط", "الدفاية إمّا تعمل أو مطفأة."],
      ["2", "درجتان", "منخفضة وعالية."],
      ["3", "ثلاث درجات", "منخفضة ومتوسطة وعالية."]] }] },
  { id: "heatsec", title: "في أي الأقسام توجد دفاية؟", show: (p, h) => p.heating.fuel !== "none" && h.sections.length > 1,
    fields: [{ key: "heating.sections", type: "sections" }] },
  { id: "windows", title: "الستائر والشبابيك", fields: [{ key: "windows.mode", type: "choice", options: MODES.windows }] },
  { id: "fans", title: "المراوح", fields: [
      { key: "fans.mode", type: "choice", options: MODES.fans },
      { key: "fans.count", type: "number", req: true, label: "عدد المراوح", min: 1, max: 200, unit: "مروحة", show: p => p.fans.mode !== "none" }] },
  { id: "mist", title: "الرذاذ (المرشّات)", fields: [{ key: "mist.mode", type: "choice", options: MODES.mist }] },
  { id: "pads", title: "خلايا التبريد", show: p => p.house_type === "closed", fields: [{ key: "pads.mode", type: "choice", options: MODES.pads }] },
  { id: "water", title: "خزان الماء", why: "استهلاك الماء أول علامة على مشكلة في الطيور.", fields: [
      { key: "water.mode", type: "choice", options: [
        ["sensor", "عليه حساس مستوى", "النظام يقرأ الماء في الخزان بنفسه."],
        ["manual", "العامل يقرأ الخزان", "يسجّل العامل مستوى الخزان بيده."],
        ["none", "لا يوجد خزان", "الماء من الشبكة مباشرة."]] },
      { key: "water.capacity_l", type: "number", label: "سعة الخزان الواحد", min: 1, max: 100000, unit: "لتر", show: p => p.water.mode !== "none" },
      { key: "water.sections", type: "sections", label: "الأقسام التي لها خزان", show: (p, h) => p.water.mode !== "none" && h.sections.length > 1 }] },
  { id: "alarm", title: "الإنذار", fields: [{ key: "alarm.mode", type: "choice", options: MODES.alarm }] },
  { id: "notes", title: "ملاحظات للمساعد (اختياري)", why: "أي شيء يساعد المساعد على فهم عنبرك.", fields: [
      { key: "notes", type: "textarea", max: 300, placeholder: "مثلاً: الشباك الشمالي في القسم 1 مكسور.",
        warn: "لا تكتب أسماء أشخاص أو أرقام هواتف: هذه الملاحظات تصل إلى المساعد." }] },
];

// ---------- the draft profile ----------
const clone = o => JSON.parse(JSON.stringify(o || {}));
const get = (o, path) => path.split(".").reduce((a, k) => (a == null ? undefined : a[k]), o);
function set(o, path, v) {
  const keys = path.split(".");
  let a = o;
  for (const k of keys.slice(0, -1)) a = a[k] = a[k] && typeof a[k] === "object" ? a[k] : {};
  a[keys.at(-1)] = v;
}

/** Fill the parts a gateway might leave out, so every question has a value to show. */
function normal(house) {
  const p = clone(house.profile);
  const secs = house.sections || [];
  p.house_type ??= "open"; p.birds ??= ""; p.breed ??= ""; p.notes ??= "";
  p.heating = { fuel: "none", mode: "none", levels: 1, sections: [...secs], ...(p.heating || {}) };
  for (const k of ["windows", "mist", "pads", "alarm"]) p[k] = { mode: "none", ...(p[k] || {}) };
  p.fans = { mode: "none", count: 0, ...(p.fans || {}) };
  p.water = { mode: "none", capacity_l: "", sections: [...secs], ...(p.water || {}) };
  return p;
}

/** Keep the answers consistent before saving: no fuel = no heating to switch. */
function tidy(p) {
  const out = clone(p);
  if (out.heating.fuel === "none") out.heating.mode = "none";
  else if (out.heating.mode === "none") out.heating.mode = "manual";
  if (out.fans.mode === "none") out.fans.count = 0;
  if (out.house_type !== "closed" && out.pads.mode !== "none") out.pads.mode = "none";
  out.birds = Number(out.birds) || out.birds;
  if (out.water.capacity_l !== "" && out.water.capacity_l != null) out.water.capacity_l = Number(out.water.capacity_l);
  out.breed = String(out.breed || "").trim();
  out.notes = String(out.notes || "").trim();
  return out;
}

// ---------- one field ----------
function fieldHtml(f, p, house, size) {
  if (f.show && !f.show(p, house)) return "";
  const v = get(p, f.key);
  const name = esc(f.key);
  if (f.type === "choice") {
    return `<div class="choices ${size}${f.cols ? ` cols-${f.cols}` : ""}" role="radiogroup">
      ${f.options.map(([val, label, sub]) => `
        <label class="choice">
          <input type="radio" name="${name}" value="${esc(val)}" ${String(v) === val ? "checked" : ""} ${f.number ? "data-num" : ""}>
          <span class="choice-body"><b>${esc(label)}</b>${sub && size === "lg" ? `<small>${esc(sub)}</small>` : ""}</span>
        </label>`).join("")}
    </div>`;
  }
  if (f.type === "sections") {
    const chosen = new Set((v || []).map(String));
    return `<fieldset class="sec-pick">${f.label ? `<legend>${esc(f.label)}</legend>` : ""}
      ${house.sections.map(s => `<label class="choice small"><input type="checkbox" name="${name}" value="${esc(s)}" ${chosen.has(String(s)) ? "checked" : ""}>
        <span class="choice-body"><b>القسم ${esc(s)}</b></span></label>`).join("")}</fieldset>`;
  }
  if (f.type === "textarea") {
    return `<label class="field">
      <textarea name="${name}" rows="3" maxlength="${f.max}" placeholder="${esc(f.placeholder || "")}">${esc(v || "")}</textarea>
      <span class="field-foot"><span class="warn-line">${icon("alert")}${esc(f.warn)}</span><span class="muted"><span data-left="${name}">${(v || "").length}</span> / ${f.max}</span></span>
    </label>`;
  }
  const isNum = f.type === "number";
  return `<label class="field${f.big ? " lg" : ""}">
    <span class="field-label">${esc(f.label)}</span>
    <span class="field-input">
      <input name="${name}" type="${isNum ? "number" : "text"}" ${isNum ? `inputmode="numeric" min="${f.min}" max="${f.max}" step="1" data-num` : `dir="auto" maxlength="60"`}
        value="${esc(v ?? "")}" placeholder="${esc(f.placeholder || "")}">
      ${f.unit ? `<span class="unit">${esc(f.unit)}</span>` : ""}
    </span>
    ${f.suggest ? `<span class="suggest">${f.suggest.map(s => `<button type="button" class="chip-btn" data-suggest="${name}" data-value="${esc(s)}">${esc(s)}</button>`).join("")}</span>` : ""}
  </label>`;
}

/** Read a change from an input back into the draft. Returns true when the visible questions may change. */
function readInput(input, p) {
  const key = input.name;
  if (!key) return false;
  if (input.type === "checkbox") {
    const box = input.closest("fieldset");
    set(p, key, [...box.querySelectorAll(`input[name="${CSS.escape(key)}"]:checked`)].map(i => i.value));
    return false;
  }
  if (input.type === "radio") {
    set(p, key, "num" in input.dataset ? Number(input.value) : input.value);
    if (key === "fans.mode" && input.value !== "none" && !(Number(p.fans.count) > 0)) p.fans.count = "";   // ask how many
    return true;
  }
  set(p, key, "num" in input.dataset ? (input.value === "" ? "" : Number(input.value)) : input.value);
  const left = input.form?.querySelector?.(`[data-left="${CSS.escape(key)}"]`) || input.closest("label")?.querySelector("[data-left]");
  if (left) left.textContent = input.value.length;
  return false;
}

function wireSuggest(box, p, after) {
  box.querySelectorAll("[data-suggest]").forEach(b => b.addEventListener("click", () => {
    set(p, b.dataset.suggest, b.dataset.value);
    const i = box.querySelector(`input[name="${CSS.escape(b.dataset.suggest)}"]`);
    if (i) i.value = b.dataset.value;
    after && after();
  }));
}

// ---------- answers in words (summary, read-only page) ----------
function answer(step, p, house) {
  const parts = [];
  for (const f of step.fields) {
    if (f.show && !f.show(p, house)) continue;
    const v = get(p, f.key);
    if (f.type === "choice") parts.push(f.options.find(o => o[0] === String(v))?.[1] || "—");
    else if (f.type === "sections") parts.push(v && v.length ? `الأقسام ${v.join("، ")}` : "لا قسم");
    else if (f.type === "number") { if (v !== "" && v != null) parts.push(`${num(Number(v), 0)} ${f.unit || ""}`.trim()); }
    else if (v) parts.push(String(v));
  }
  return parts.join(" · ") || "—";
}

const visible = (p, house) => STEPS.filter(s => !s.show || s.show(p, house));

// ---------- the settings page ----------
let root = null, st = null, ctx = null, draft = null, dirty = false, shownFor = null, saving = false;

export function render(el, state, context) {
  root = el; st = state; ctx = context;
  const house = state.house;
  if (state.houseMissing || (!house && state.updated)) {
    root.innerHTML = `<div class="card">${empty("task", "إعدادات العنبر غير متاحة بعد", "نظام هذه المدجنة نسخة أقدم لا تحفظ إعدادات العنبر.")}</div>`;
    shownFor = null;
    return;
  }
  if (!house) { root.innerHTML = `<div class="stack narrow">${skeleton("card")}${skeleton("list", 3)}</div>`; return; }
  if (dirty && shownFor && root.querySelector(".house-form")) return;   // never redraw over someone's changes
  if (shownFor === house && root.querySelector(".house-form, .house-view")) return;
  shownFor = house;
  draft = normal(house);
  dirty = false;
  draw();
}

function draw() {
  const house = st.house;
  const edit = can(st, "house");
  const intro = `<div class="card house-intro">
      <p class="lead">كيف بُني عنبرك ومن يشغّل كل جهاز. يعمل المساعد حسب هذه الإجابات: الجهاز الذي يشغّله العامل بيده يصير مهمة للعامل، والجهاز غير الموجود لا يقترحه المساعد أبداً.</p>
      ${!house.configured ? `<div class="notice tone-warn">لم يُحفظ إعداد هذا العنبر بعد. القيم أدناه افتراضية.</div>` : ""}
      ${edit ? `<div><button type="button" class="btn" id="hsWizard">${icon("check")}أجب خطوة بخطوة</button></div>` : ""}
    </div>`;
  if (!edit) {
    root.innerHTML = `<div class="stack narrow">${intro}
      <div class="card house-view"><dl class="answers">${visible(draft, house).map(s =>
        `<div><dt>${esc(s.title)}</dt><dd>${esc(answer(s, draft, house))}</dd></div>`).join("")}</dl>
        <p class="hint">${st.me?.role === "worker" ? "تغيير الإعدادات من صلاحية المالك." : "هذه اللوحة للعرض فقط."}</p></div></div>`;
    return;
  }
  root.innerHTML = `<form class="stack narrow house-form" novalidate>${intro}
      ${visible(draft, house).map(s => `<fieldset class="card q-card" data-step="${s.id}">
        <legend class="sr-only">${esc(s.title)}</legend>
        <h3>${esc(s.title)}</h3>${s.why ? `<p class="hint">${esc(s.why)}</p>` : ""}
        ${s.fields.map(f => fieldHtml(f, draft, house, "compact")).join("")}
      </fieldset>`).join("")}
      <div class="save-bar"><span class="muted" id="hsState">${dirty ? "لديك تغييرات لم تُحفظ" : "لا تغييرات"}</span>
        <button class="btn primary big-btn" type="submit" ${saving ? "disabled" : ""}>احفظ الإعدادات</button></div>
    </form>`;
  const form = root.querySelector("form");
  form.addEventListener("change", e => {
    const relayout = readInput(e.target, draft);
    markDirty();
    if (relayout) { const y = scrollY; draw(); scrollTo(0, y); }
  });
  form.addEventListener("input", e => { if (e.target.matches("input[type=text], input[type=number], textarea")) { readInput(e.target, draft); markDirty(); } });
  wireSuggest(form, draft, markDirty);
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const btn = form.querySelector("[type=submit]");
    btn.disabled = true; saving = true;
    try {
      st.house = await api.saveHouse(tidy(draft));
      dirty = false; shownFor = null;
      toast("حُفظت إعدادات العنبر", "ok");
      ctx.rerender();
    } catch (err) {
      failToast(err);               // the answers stay on the page, still marked as not saved
    } finally { saving = false; btn.disabled = false; }
  });
  root.querySelector("#hsWizard")?.addEventListener("click", () => openWizard(st, ctx));
}

function markDirty() {
  dirty = true;
  const s = root.querySelector("#hsState");
  if (s) s.textContent = "لديك تغييرات لم تُحفظ";
}

// ---------- the wizard ----------
const SKIP_KEY = id => `fg.setupLater.${id || "main"}`;
export function skipped(state) {
  try { return sessionStorage.getItem(SKIP_KEY(state.farm?.id)) === "1"; } catch { return false; }
}
function skipNow(state) {
  try { sessionStorage.setItem(SKIP_KEY(state.farm?.id), "1"); } catch { /* the banner stays anyway */ }
}

let wiz = null;

/** One question per screen over the whole page. Saving = POST /house. */
export function openWizard(state, context) {
  if (wiz || !state.house) return;
  const house = state.house;
  const p = normal(house);
  let i = -1;                         // -1 = the welcome screen; STEPS.length = the summary
  const back = document.createElement("div");
  back.className = "wizard";
  back.setAttribute("role", "dialog");
  back.setAttribute("aria-modal", "true");
  back.setAttribute("aria-label", "إعداد العنبر");
  document.body.appendChild(back);
  document.body.classList.add("wizard-open");
  wiz = back;

  const steps = () => visible(p, house);
  const close = () => { back.remove(); document.body.classList.remove("wizard-open"); wiz = null; };

  function screen() {
    const list = steps();
    const where = state.farm ? [state.farm.farm || state.farm.name, state.farm.house].filter(Boolean).join(" · ") : "";
    if (i < 0) {
      return `<div class="wiz-body wiz-welcome">
        <h2>لنضبط عنبرك</h2>
        ${where ? `<p class="wiz-where">${esc(where)}</p>` : ""}
        <p class="lead">أسئلة قصيرة عن عنبرك: نوعه، والتدفئة، والتهوية، والماء. <b>ليعمل المساعد حسب طريقة عنبرك.</b></p>
        <ul class="wiz-points"><li>سؤال واحد في كل شاشة، نحو دقيقتين.</li><li>يمكنك تغيير أي إجابة لاحقاً من «إعدادات العنبر».</li></ul>
      </div>
      <div class="wiz-nav"><button type="button" class="btn primary big-btn" data-go="next">ابدأ</button>
        <button type="button" class="btn ghost" data-go="later">لاحقاً</button></div>`;
    }
    if (i >= list.length) {
      return `<div class="wiz-body"><p class="wiz-count">المراجعة</p><h2>هل هذه الإجابات صحيحة؟</h2>
        <dl class="answers">${list.map((s, k) => `<div><dt>${esc(s.title)}</dt><dd>${esc(answer(s, p, house))}</dd>
          <button type="button" class="link-btn" data-jump="${k}">غيّر</button></div>`).join("")}</dl>
        <p class="wiz-error" id="wizErr" hidden></p></div>
        <div class="wiz-nav"><button type="button" class="btn primary big-btn" data-go="save">احفظ</button>
          <button type="button" class="btn" data-go="back">رجوع</button></div>`;
    }
    const s = list[i];
    return `<div class="wiz-body">
        <p class="wiz-count">السؤال ${i + 1} من ${list.length}</p>
        <div class="wiz-bar" aria-hidden="true"><i style="width:${Math.round(((i + 1) / list.length) * 100)}%"></i></div>
        <h2>${esc(s.title)}</h2>${s.why ? `<p class="lead">${esc(s.why)}</p>` : ""}
        <form class="wiz-fields" novalidate>${s.fields.map(f => fieldHtml(f, p, house, "lg")).join("")}</form>
      </div>
      <div class="wiz-nav"><button type="button" class="btn primary big-btn" data-go="next">التالي</button>
        <button type="button" class="btn" data-go="back">رجوع</button>
        <button type="button" class="btn ghost" data-go="later">أكمل لاحقاً</button></div>`;
  }

  function paint() {
    back.innerHTML = `<div class="wiz-card">
      <header class="wiz-head"><span>${icon("task")}إعداد العنبر</span><button type="button" class="icon-btn" data-go="later" aria-label="إغلاق">×</button></header>
      ${screen()}</div>`;
    const form = back.querySelector(".wiz-fields");
    if (form) {
      form.addEventListener("change", e => { if (readInput(e.target, p)) repaintFields(form); });
      form.addEventListener("input", e => { if (!e.target.matches("[type=radio], [type=checkbox]")) readInput(e.target, p); });
      form.addEventListener("submit", e => { e.preventDefault(); go("next"); });
      wireSuggest(form, p);
    }
    back.querySelectorAll("[data-go]").forEach(b => b.addEventListener("click", () => go(b.dataset.go, b)));
    back.querySelectorAll("[data-jump]").forEach(b => b.addEventListener("click", () => { i = Number(b.dataset.jump); paint(); }));
    const first = back.querySelector(".wiz-fields input:checked, .wiz-fields input:not([type=radio]):not([type=checkbox]), .wiz-fields textarea") || back.querySelector(".wiz-nav .btn");
    first?.focus({ preventScroll: true });
    back.querySelector(".wiz-card").scrollTop = 0;
  }

  // a choice can show or hide the follow-up fields of the same question (e.g. the number of fans)
  function repaintFields(form) {
    const s = steps()[i];
    form.innerHTML = s.fields.map(f => fieldHtml(f, p, house, "lg")).join("");
    wireSuggest(form, p);
  }

  async function go(where, btn) {
    const list = steps();
    if (where === "later") {
      skipNow(state); close(); context.rerender();
      toast("يمكنك إكمال الإعداد في أي وقت من «إعدادات العنبر»", "ok");
      return;
    }
    if (where === "back") { i = Math.max(-1, i - 1); return paint(); }
    if (where === "next") {
      if (i >= 0 && i < list.length) {
        const problem = check(list[i], p, house);
        if (problem) return toast(problem, "warn");
      }
      i = Math.min(list.length, i + 1);
      return paint();
    }
    if (where === "save") {
      btn.disabled = true;
      try {
        state.house = await api.saveHouse(tidy(p));
        close();
        toast("حُفظ إعداد العنبر. سيعمل المساعد حسبه من الآن.", "ok");
        context.rerender();
      } catch (err) {
        const e = back.querySelector("#wizErr");
        e.hidden = false;
        e.textContent = errorText(err);   // the wizard stays open with every answer
        failToast(err);
        btn.disabled = false;
      }
    }
  }
  paint();
}

/** A short reason why this screen can't be left yet, or "". */
function check(step, p, house) {
  for (const f of step.fields) {
    if (f.show && !f.show(p, house)) continue;
    const v = get(p, f.key);
    if (f.type === "choice" && !f.options.some(o => o[0] === String(v))) return "اختر إجابة";
    if (f.type === "number" && f.req && (v === "" || v == null)) return `اكتب ${f.label}`;
    if (f.type === "number" && v !== "" && v != null && !(Number(v) >= f.min && Number(v) <= f.max)) return `${f.label}: رقم من ${f.min} إلى ${num(f.max, 0)}`;
    if (f.type === "sections" && !(v || []).length) return "اختر قسماً واحداً على الأقل";
  }
  return "";
}
