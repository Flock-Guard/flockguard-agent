// «الإدارة» (the FlockGuard team only): customers, their farms and houses (each house is one
// gateway), their people, and who did what. #admin lists the customers; #admin/<id> opens one.

import { call } from "../portal.js";
import { esc, stamp } from "../format.js";
import { renderTeam } from "./team.js";
import { toast, confirmBox, promptBox, passwordBox, busy } from "../ui.js";
import { tip, empty } from "../bits.js";

let root = null, me = null;

export function render(el, state) {
  me = state.me;
  if (!me || me.role !== "admin") { el.innerHTML = `<div class="placeholder">هذه الصفحة لمدير المنصة.</div>`; return; }
  const sub = location.hash.split("/")[1];
  const key = sub || "list";
  if (el.dataset.view === key) return;           // render once per view; actions re-render
  el.dataset.view = key;
  root = el;
  if (sub && /^\d+$/.test(sub)) customerView(+sub); else listView();
}

async function listView() {
  root.innerHTML = `<div class="placeholder">جارٍ التحميل…</div>`;
  let rows, admins;
  let reqs;
  try { [rows, admins, reqs] = await Promise.all([call("GET", "/api/admin/customers"), call("GET", "/api/admin/admins"),
                                                  call("GET", "/api/admin/requests").catch(() => [])]); }
  catch (e) { root.innerHTML = `<div class="notice tone-crit">${esc(e.message)}</div>`; return; }
  const pending = reqs.filter(r => r.status === "pending");
  root.innerHTML = `
    <div class="stack">
      ${requestsCard(pending, reqs.filter(r => r.status !== "pending").slice(0, 10))}
      <section class="card">
        <header class="card-head-row"><h2>العملاء ${tip("لكل عميل مزارع، وفي كل مزرعة عنبر أو أكثر، ولكل عنبر جهاز FlockGuard واحد يجمع القراءات ويشغّل المساعد.")}</h2><span class="count">${rows.length}</span></header>
        ${rows.length ? `<div class="table-wrap"><table class="table stackable">
          <thead><tr><th>العميل</th><th>المزارع</th><th>العنابر</th><th>الأشخاص</th><th>الحالة</th><th></th></tr></thead>
          <tbody>${rows.map(c => `<tr>
            <td><b>${esc(c.name)}</b>${c.note ? `<div class="small muted">${esc(c.note)}</div>` : ""}</td>
            <td class="num" data-label="المزارع">${c.farms}</td><td class="num" data-label="العنابر">${c.houses}</td><td class="num" data-label="الأشخاص">${c.people}</td>
            <td data-label="الحالة">${c.active ? `<span class="pill tone-ok">فعّال</span>` : `<span class="pill tone-crit">موقوف</span>`}</td>
            <td><a class="btn small-btn row-go" href="#admin/${c.id}">إدارة ←</a></td></tr>`).join("")}</tbody></table></div>`
          : `<div class="placeholder">لا يوجد عملاء بعد. أضف أول عميل في الأسفل.</div>`}
      </section>

      <details class="card add-card" ${rows.length ? "" : "open"}>
        <summary><span class="plus">+</span> عميل جديد <span class="hint">يُنشأ العميل مع حساب مالكه الأول، ويضيف المالك العمّال بنفسه.</span></summary>
        <form class="form-grid" id="newCust" autocomplete="off">
          <label>اسم العميل<input name="name" required placeholder="مثلاً: مداجن الوادي"></label>
          <label>هاتف (اختياري)<input name="phone" dir="ltr"></label>
          <label class="wide">ملاحظة<input name="note"></label>
          <label>اسم المالك<input name="owner_name" required></label>
          <label>اسم دخول المالك (أحرف إنكليزية وأرقام)<input name="owner_username" dir="ltr" required pattern="[A-Za-z0-9_.@-]{3,64}"></label>
          <div class="form-actions"><button class="btn primary" type="submit">إضافة العميل</button></div>
        </form>
        <div id="newCustOut"></div>
      </details>

      <section class="card">
        <header class="card-head-row"><h2>مديرو المنصة</h2><span class="count">${admins.length}</span></header>
        <div class="table-wrap"><table class="table"><thead><tr><th>الاسم</th><th>اسم الدخول</th><th>آخر دخول</th></tr></thead>
          <tbody>${admins.map(a => `<tr><td>${esc(a.name)}${a.id === me.id ? ` <span class="tag">أنت</span>` : ""}</td><td class="num">${esc(a.username)}</td>
            <td class="small muted">${a.last_login ? stamp(a.last_login) : "—"}</td></tr>`).join("")}</tbody></table></div>
        <details class="add-inline"><summary><span class="plus">+</span> مدير منصة جديد</summary>
        <form class="form-grid" id="newAdmin" autocomplete="off">
          <label>الاسم<input name="name" required></label>
          <label>اسم الدخول<input name="username" dir="ltr" required pattern="[A-Za-z0-9_.@-]{3,64}"></label>
          <div class="form-actions"><button class="btn primary" type="submit">إضافة مدير</button></div>
        </form></details>
        <div id="newAdminOut"></div>
      </section>
    </div>`;
  wireRequests();
  root.querySelector("#newCust").addEventListener("submit", async e => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const owner = { name: fd.get("owner_name"), username: fd.get("owner_username") };
    await busy(e.submitter, async () => {
      try {
        const r = await call("POST", "/api/admin/customers", { name: fd.get("name"), phone: fd.get("phone"), note: fd.get("note"), owner });
        await passwordBox(owner, r.password);
        toast(`أُنشئ العميل «${fd.get("name")}». الخطوة التالية: مزرعة وعنبر.`);
        root.dataset.view = "";
        location.hash = `#admin/${r.id}`;
      } catch (err) { root.querySelector("#newCustOut").innerHTML = `<div class="notice tone-crit">${esc(err.message)}</div>`; }
    });
  });
  root.querySelector("#newAdmin").addEventListener("submit", async e => {
    e.preventDefault();
    const fd = new FormData(e.target);
    await busy(e.submitter, async () => {
      try {
        const r = await call("POST", "/api/admin/admins", { name: fd.get("name"), username: fd.get("username") });
        await passwordBox({ name: fd.get("name"), username: fd.get("username") }, r.password);
        root.dataset.view = ""; await listView();
        toast("أُضيف مدير المنصة");
      } catch (err) { root.querySelector("#newAdminOut").innerHTML = `<div class="notice tone-crit">${esc(err.message)}</div>`; }
    });
  });
}

// ---------- «اطلب حساباً»: requests from farmers ----------
const HOUSE_AR = { open: "مفتوح", closed: "مغلق" };
const reqWhen = t => stamp(t);
function suggestUser(r) {
  return "farm" + String(r.phone || "").replace(/\D/g, "").slice(-6);
}
function requestsCard(pending, decided) {
  if (!pending.length && !decided.length) return "";
  return `<section class="card requests-card">
    <header class="card-head-row"><h2>طلبات الحسابات ${tip("من صفحة «اطلب حساباً». بعد الاتصال بالمربّي وترتيب التركيب: «قبول» ينشئ العميل ومزرعته وحساب المالك بكلمة سر مؤقتة. العنبر يُضاف بعد تركيب الجهاز.")}</h2>
      ${pending.length ? `<span class="count tone-warn">${pending.length}</span>` : ""}</header>
    ${pending.length ? `<ul class="req-list">${pending.map(r => `<li class="req" data-req="${r.id}">
        <div class="req-main"><b>${esc(r.name)}</b> <span class="num" dir="ltr">${esc(r.phone)}</span>
          <span class="req-contact"><a class="btn small" href="tel:${esc(String(r.phone).replace(/[^\d+]/g, ""))}">اتصل</a>
            <a class="btn small" target="_blank" rel="noopener" href="https://wa.me/${esc(String(r.phone).replace(/\D/g, ""))}">واتساب</a></span>
          <div class="small muted">${[r.area && esc(r.area), r.house_type && `عنبر ${HOUSE_AR[r.house_type]}`, r.birds && `${esc(r.birds)} طير`, reqWhen(r.ts)].filter(Boolean).join(" · ")}</div>
          ${r.note ? `<div class="small">${esc(r.note)}</div>` : ""}</div>
        <form class="req-form" autocomplete="off">
          <label>اسم دخول المالك<input name="username" dir="ltr" required pattern="[A-Za-z0-9_.@-]{3,64}" value="${esc(suggestUser(r))}"></label>
          <label>اسم المزرعة<input name="farm_name" value="${esc(r.area ? "مزرعة " + r.area : "")}" placeholder="المزرعة"></label>
          <div class="btns"><button class="btn primary" type="submit">قبول</button><button class="btn" type="button" data-reject>رفض</button></div>
        </form></li>`).join("")}</ul>` : `<p class="hint">لا طلبات جديدة.</p>`}
    ${decided.length ? `<details class="req-old"><summary>طلبات قُرّرت (${decided.length})</summary><ul>${decided.map(r =>
      `<li>${esc(r.name)} · ${r.status === "approved" ? `<span class="pill tone-ok">قُبل</span>` : `<span class="pill tone-crit">رُفض</span>`}${r.reason ? ` · ${esc(r.reason)}` : ""} <span class="small muted">${reqWhen(r.decided_at || r.ts)}</span>${r.customer_id ? ` · <a href="#admin/${r.customer_id}">العميل ←</a>` : ""}</li>`).join("")}</ul></details>` : ""}
  </section>`;
}
function wireRequests() {
  root.querySelectorAll(".req").forEach(li => {
    const id = li.dataset.req, form = li.querySelector("form");
    form.addEventListener("submit", async e => {
      e.preventDefault();
      const fd = new FormData(form);
      const who = li.querySelector("b").textContent;
      // Enter in a field submits the form: creating an account always asks first
      if (!await confirmBox({ title: `قبول طلب «${who}»؟`, text: `يُنشأ العميل ومزرعته وحساب المالك «${fd.get("username")}» بكلمة سر مؤقتة تظهر لك مرة واحدة.`, ok: "نعم، اقبل" })) return;
      await busy(e.submitter || form.querySelector("[type=submit]"), async () => {
        try {
          const r = await call("POST", `/api/admin/requests/${id}`, { action: "approve", username: fd.get("username"), farm_name: fd.get("farm_name") });
          await passwordBox({ name: li.querySelector("b").textContent, username: fd.get("username") }, r.password);
          toast("قُبل الطلب. أضف العنبر بعد تركيب الجهاز.");
          root.dataset.view = ""; location.hash = `#admin/${r.customer_id}`;
        } catch (err) { toast(err.message, "crit"); }
      });
    });
    li.querySelector("[data-reject]").addEventListener("click", async () => {
      const reason = await promptBox({ title: "رفض الطلب؟", text: "يبقى الطلب في القائمة مرفوضاً، ولا يُنشأ أي حساب.",
        label: "السبب (اختياري، يبقى في القائمة)", ok: "رفض", danger: true });
      if (reason === null) return;
      try { await call("POST", `/api/admin/requests/${id}`, { action: "reject", reason }); toast("رُفض الطلب"); root.dataset.view = ""; listView(); }
      catch (err) { toast(err.message, "crit"); }
    });
  });
}

async function customerView(cid) {
  root.innerHTML = `<div class="placeholder">جارٍ التحميل…</div>`;
  let c, audit;
  try { [c, audit] = await Promise.all([call("GET", `/api/admin/customers/${cid}`), call("GET", `/api/audit?customer=${cid}`)]); }
  catch (e) { root.innerHTML = `<div class="notice tone-crit">${esc(e.message)}</div><a class="btn" href="#admin">رجوع</a>`; return; }
  root.innerHTML = `
    <div class="stack">
      <a class="back" href="#admin">→ كل العملاء</a>
      ${steps(c)}
      <section class="card">
        <header class="card-head-row"><h2>${esc(c.name)}</h2>${c.active ? `<span class="pill tone-ok">فعّال</span>` : `<span class="pill tone-crit">موقوف</span>`}</header>
        <form class="form-grid" id="custForm">
          <label>الاسم<input name="name" value="${esc(c.name)}" required></label>
          <label>هاتف<input name="phone" value="${esc(c.phone)}" dir="ltr"></label>
          <label class="wide">ملاحظة<input name="note" value="${esc(c.note)}"></label>
          <div class="form-actions">
            <button class="btn primary" type="submit">حفظ</button>
            <button class="btn ${c.active ? "danger" : ""}" type="button" id="custActive">${c.active ? "توقيف العميل" : "تفعيل العميل"}</button>
          </div>
        </form>
      </section>

      <section class="card">
        <header class="card-head-row"><h2>المزارع والعنابر</h2><span class="count">${c.farms.length}</span></header>
        ${c.farms.map(f => farmBlock(f)).join("") || empty("task", "لا توجد مزارع بعد", "أضف أول مزرعة من الأسفل")}
        <details class="add-inline"><summary><span class="plus">+</span> مزرعة جديدة</summary>
        <form class="form-grid" id="newFarm" autocomplete="off">
          <label>اسم المزرعة<input name="name" required placeholder="مثلاً: مزرعة التلة"></label>
          <label>المكان<input name="location" placeholder="مثلاً: الريف الشمالي"></label>
          <div class="form-actions"><button class="btn primary" type="submit">إضافة المزرعة</button></div>
        </form></details>
      </section>

      <div id="custTeam" class="stack"></div>

      <section class="card">
        <h2>سجل النشاط</h2>
        ${audit.length ? `<div class="table-wrap"><table class="table"><thead><tr><th>الوقت</th><th>المستخدم</th><th>النشاط</th></tr></thead><tbody>
          ${audit.slice(0, 60).map(a => `<tr><td class="small num">${stamp(a.ts)}</td>
            <td>${esc(a.who || "—")}</td><td>${esc(AUDIT_AR[a.action] || a.action)}</td></tr>`).join("")}</tbody></table></div>` : empty("task", "لا يوجد نشاط بعد")}
      </section>
    </div>`;
  const err = (sel, e) => { const o = root.querySelector(sel); if (o) o.innerHTML = `<div class="notice tone-crit">${esc(e.message)}</div>`; };
  const reload = () => { const y = scrollY; root.dataset.view = ""; customerView(cid).then(() => scrollTo(0, y)); };
  const run = (btn, work, done) => busy(btn, async () => {
    try { await work(); if (done) toast(done); reload(); } catch (x) { toast(x.message, "crit"); }
  });
  root.querySelector("#custForm").addEventListener("submit", async e => {
    e.preventDefault(); const fd = new FormData(e.target);
    run(e.submitter, () => call("POST", `/api/admin/customers/${cid}`, { name: fd.get("name"), phone: fd.get("phone"), note: fd.get("note") }), "تم الحفظ");
  });
  root.querySelector("#custActive").addEventListener("click", async e => {
    if (c.active && !await confirmBox({ title: `توقيف «${c.name}»؟`, text: "يُسجَّل خروج جميع أشخاصه فوراً، ولن يتمكنوا من الدخول حتى تعيد تفعيله. تبقى البوابات في المزارع تعمل.", ok: "توقيف العميل", danger: true })) return;
    run(e.target, () => call("POST", `/api/admin/customers/${cid}`, { active: !c.active }), c.active ? "أُوقف العميل" : "أُعيد تفعيل العميل");
  });
  root.querySelector("#newFarm").addEventListener("submit", async e => {
    e.preventDefault(); const fd = new FormData(e.target);
    run(e.submitter, () => call("POST", `/api/admin/customers/${cid}/farms`, { name: fd.get("name"), location: fd.get("location") }), "أُضيفت المزرعة. أضف عنبرها.");
  });
  root.querySelectorAll("form[data-newhouse]").forEach(f => f.addEventListener("submit", async e => {
    e.preventDefault(); const fd = new FormData(f);
    busy(e.submitter, async () => {
      try { await call("POST", `/api/admin/farms/${f.dataset.newhouse}/houses`, houseBody(fd, true)); toast("أُضيف العنبر"); reload(); }
      catch (x) { err(`[data-out="${f.dataset.newhouse}"]`, x); }
    });
  }));
  root.querySelectorAll("form[data-house]").forEach(f => f.addEventListener("submit", async e => {
    e.preventDefault(); const fd = new FormData(f);
    run(e.submitter, () => call("POST", `/api/admin/houses/${f.dataset.house}`, houseBody(fd, false)), "حُفظ العنبر");
  }));
  root.querySelectorAll("[data-delhouse]").forEach(b => b.addEventListener("click", async () => {
    if (!await confirmBox({ title: "حذف العنبر من المنصة؟", text: "لن يظهر في اللوحة لأحد بعد ذلك. لا تُحذف البوابة نفسها ولا بياناتها، ويمكنك إضافته مجدداً.", ok: "حذف", danger: true })) return;
    run(b, () => call("DELETE", `/api/admin/houses/${b.dataset.delhouse}`), "حُذف العنبر");
  }));
  root.querySelectorAll("[data-delfarm]").forEach(b => b.addEventListener("click", async () => {
    if (!await confirmBox({ title: "حذف المزرعة؟", text: "المزرعة فارغة، لا عنابر فيها.", ok: "حذف", danger: true })) return;
    run(b, () => call("DELETE", `/api/admin/farms/${b.dataset.delfarm}`), "حُذفت المزرعة");
  }));
  root.querySelectorAll("[data-edithouse]").forEach(b => b.addEventListener("click", () => {
    const r = root.querySelector(`tr[data-houserow="${b.dataset.edithouse}"]`); r.hidden = !r.hidden;
  }));
  renderTeam(root.querySelector("#custTeam"), me, { customerId: cid });
}

/** What's left to set this customer up: farm → house → a person who can sign in. */
function steps(c) {
  const houses = c.farms.reduce((n, f) => n + f.houses.length, 0);
  const s = [
    ["عميل ومالك", true],
    ["مزرعة", c.farms.length > 0],
    ["عنبر (بوابة)", houses > 0],
    ["دخل المالك وغيّر كلمة السر", !!c.owner_ready],
  ];
  if (s.every(x => x[1])) return "";
  return `<ol class="setup-steps">${s.map(([t, done], i) => `<li class="${done ? "done" : ""}"><span>${done ? "✓" : i + 1}</span>${t}</li>`).join("")}</ol>`;
}

function farmBlock(f) {
  return `
    <div class="farm-admin">
      <header class="card-head-row"><h3>${esc(f.name)}${f.location ? ` <span class="muted small">· ${esc(f.location)}</span>` : ""}</h3>
        ${f.houses.length ? "" : `<button class="btn small-btn danger" type="button" data-delfarm="${f.id}">حذف</button>`}</header>
      ${f.houses.length ? `<div class="table-wrap"><table class="table stackable">
        <thead><tr><th>العنبر</th><th>النوع</th><th>البوابة</th><th>الرمز السري</th><th></th></tr></thead><tbody>
        ${f.houses.map(h => `<tr>
          <td><b>${esc(h.name)}</b>${h.note ? `<div class="small muted">${esc(h.note)}</div>` : ""}</td>
          <td data-label="النوع">${h.kind === "sim" ? `<span class="tag warn">محاكاة</span>` : "حقيقي"}</td>
          <td class="num small" data-label="البوابة"><span dir="ltr">${esc(h.gateway)}${h.viewer_port ? ` · 3D :${esc(h.viewer_port)}` : ""}</span></td>
          <td data-label="الرمز السري">${h.has_token ? `<span class="pill tone-ok">محفوظ</span>` : `<span class="pill tone-warn">غير محفوظ</span>`}</td>
          <td><button class="btn small-btn" type="button" data-edithouse="${h.id}">تعديل</button>
              <button class="btn small-btn danger" type="button" data-delhouse="${h.id}">حذف</button></td></tr>
          <tr class="edit-row" data-houserow="${h.id}" hidden><td colspan="5"><form class="form-grid" data-house="${h.id}">${houseFields(h)}
            <div class="form-actions"><button class="btn primary" type="submit">حفظ العنبر</button></div></form></td></tr>`).join("")}
        </tbody></table></div>` : empty("task", "لا توجد عنابر في هذه المزرعة", "لكل عنبر بوابة واحدة: أضف عنوانها من الأسفل")}
      <details class="add-inline"><summary><span class="plus">+</span> عنبر جديد في هذه المزرعة</summary>
        <form class="form-grid" data-newhouse="${f.id}" autocomplete="off">${houseFields(null)}
          <div class="form-actions"><button class="btn primary" type="submit">إضافة العنبر</button></div></form>
        <div data-out="${f.id}"></div>
      </details>
    </div>`;
}

function houseFields(h) {
  return `
    <label>اسم العنبر<input name="name" value="${esc(h ? h.name : "")}" required placeholder="العنبر 1"></label>
    <label>النوع<select name="kind"><option value="real" ${h && h.kind === "sim" ? "" : "selected"}>حقيقي</option><option value="sim" ${h && h.kind === "sim" ? "selected" : ""}>محاكاة</option></select></label>
    <label>عنوان البوابة<input name="gateway" dir="ltr" value="${esc(h ? h.gateway : "")}" required placeholder="http://192.168.1.20:8000"></label>
    <label>الرمز السري للبوابة<input name="token" type="password" dir="ltr" autocomplete="new-password" placeholder="${h ? (h.has_token ? "محفوظ: اتركه فارغاً للإبقاء عليه" : "غير محفوظ") : "اختياري"}"></label>
    <label>منفذ العرض ثلاثي الأبعاد (للمحاكاة)<input name="viewer_port" dir="ltr" inputmode="numeric" value="${h && h.viewer_port ? esc(h.viewer_port) : ""}"></label>
    <label>ملاحظة<input name="note" value="${esc(h ? h.note : "")}"></label>`;
}

function houseBody(fd, isNew) {
  const b = { name: fd.get("name"), kind: fd.get("kind"), gateway: fd.get("gateway"), viewer_port: fd.get("viewer_port"), note: fd.get("note") };
  const t = fd.get("token");
  if (isNew || t) b.token = t;
  return b;
}

export const AUDIT_AR = {
  "login": "دخل", "password.changed": "غيّر كلمة السر", "customer.created": "إنشاء العميل", "customer.changed": "تعديل العميل",
  "farm.created": "مزرعة جديدة", "farm.changed": "تعديل مزرعة", "farm.deleted": "حذف مزرعة",
  "house.created": "عنبر جديد", "house.changed": "تعديل عنبر", "house.deleted": "حذف عنبر",
  "team.added": "شخص جديد", "team.changed": "تعديل شخص", "approval.decided": "قرار على طلب موافقة", "goal.sent": "طلب للمساعد", "flock.entry": "قيد في سجل الفوج", "flock.deleted": "حذف قيد من سجل الفوج",
  "admin.added": "مدير منصة جديد",
  "house.saved": "حفظ إعدادات العنبر", "task.done": "تأكيد مهمة «تم»", "demo.reset": "إعادة العرض لبدايته",
  "flock.started": "بدء فوج جديد", "alerts.saved": "تعديل التقرير اليومي", "profile.changed": "تعديل الحساب",
  "sessions.ended": "إخراج جهاز من الحساب", "signup.requested": "طلب حساب جديد", "signup.approved": "قبول طلب حساب",
  "signup.rejected": "رفض طلب حساب",
};
