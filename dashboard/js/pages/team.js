// «الفريق»: the customer's people. An owner adds workers (and other owners), gives each
// worker the farms they work in, resets a forgotten password, turns an account off.
// The platform admin sees the same page for any customer (from «الإدارة»).
// Everything is checked again on the server: a worker never gets here.

import { call } from "../portal.js";
import { esc } from "../format.js";
import { toast, confirmBox, passwordBox, busy } from "../ui.js";
import { tip, empty } from "../bits.js";

const when = ts => ts ? new Date(ts * 1000).toLocaleString("en-GB", { dateStyle: "short", timeStyle: "short" }) : "لم يدخل بعد";

/** Render the team of a customer into el. opts.customerId only for the admin. */
export async function renderTeam(el, me, opts = {}) {
  const q = opts.customerId ? `?customer=${opts.customerId}` : "";
  let data;
  try { data = await call("GET", "/api/team" + q); } catch (e) { el.innerHTML = `<div class="notice tone-crit">${esc(e.message)}</div>`; return; }
  const { people, farms } = data;
  const farmName = id => (farms.find(f => f.id === id) || {}).name || "?";
  el.innerHTML = `
    <section class="card">
      <header class="card-head-row"><h2>الأشخاص ${tip("يرى المالك كل المزارع ويوافق على الطلبات. ويرى العامل المزارع التي تمنحه إياها فقط، ولا يوافق.")}</h2><span class="count">${people.length}</span></header>
      <div class="table-wrap"><table class="table">
        <thead><tr><th>الاسم</th><th class="opt">اسم الدخول</th><th>الدور</th><th>المزارع</th><th class="opt">آخر دخول</th><th></th></tr></thead>
        <tbody>${people.map(p => `
          <tr class="${p.active ? "" : "off"}" data-uid="${p.id}">
            <td><b>${esc(p.name)}</b>${p.id === me.id ? ` <span class="tag">أنت</span>` : ""}${p.active ? "" : ` <span class="tag warn">موقوف</span>`}${p.must_change ? ` <span class="tag">كلمة سر مؤقتة</span>` : ""}</td>
            <td class="num opt">${esc(p.username)}</td>
            <td><span class="pill ${p.role === "owner" ? "tone-ok" : "tone-cold"}">${esc(p.role_ar)}</span></td>
            <td>${p.role === "owner" ? `<span class="muted">كل المزارع</span>` : p.farm_ids.length ? p.farm_ids.map(f => `<span class="chip">${esc(farmName(f))}</span>`).join(" ") : `<span class="tag warn">بلا مزارع</span>`}</td>
            <td class="small muted opt">${when(p.last_login)}</td>
            <td><button class="btn small-btn" type="button" data-edit="${p.id}">تعديل</button></td>
          </tr>
          <tr class="edit-row" data-editrow="${p.id}" hidden><td colspan="6">${editForm(p, farms, me)}</td></tr>`).join("")}
        </tbody>
      </table></div>
      <div class="notice tone-ok" id="teamMsg" hidden></div>
    </section>

    <details class="card add-card">
      <summary><span class="plus">+</span> إضافة شخص <span class="hint">عامل أو مالك آخر، وستحصل على كلمة سر مؤقتة لتسلّمها له.</span></summary>
      <form class="form-grid" id="addForm" autocomplete="off">
        <label>الاسم<input name="name" required></label>
        <label>اسم الدخول (إنكليزي)<input name="username" dir="ltr" required pattern="[A-Za-z0-9_.@-]{3,64}"></label>
        <label>الدور<select name="role"><option value="worker">عامل</option><option value="owner">مالك</option></select></label>
        <fieldset class="farms-pick" data-for="add"><legend>المزارع (للعامل)</legend>
          ${farms.length ? farms.map(f => `<label class="check"><input type="checkbox" name="farm" value="${f.id}"> ${esc(f.name)}</label>`).join("") : `<span class="muted">لا توجد مزارع بعد</span>`}
        </fieldset>
        <div class="form-actions"><button class="btn primary" type="submit">إضافة</button></div>
      </form>
    </details>
    <div id="addOut"></div>`;

  const msg = (text, tone = "ok") => { const m = el.querySelector("#teamMsg"); m.className = `notice tone-${tone}`; m.textContent = text; m.hidden = !text; };
  el.querySelectorAll("[data-edit]").forEach(b => b.addEventListener("click", () => {
    const row = el.querySelector(`[data-editrow="${b.dataset.edit}"]`); row.hidden = !row.hidden;
  }));
  el.querySelectorAll("form[data-uform]").forEach(f => f.addEventListener("submit", async e => {
    e.preventDefault();
    const uid = +f.dataset.uform, p = people.find(x => x.id === uid);
    const fd = new FormData(f), body = {};
    if (fd.get("name") !== p.name) body.name = fd.get("name");
    if (fd.get("role") && fd.get("role") !== p.role) body.role = fd.get("role");
    const ids = fd.getAll("farm").map(Number);
    if ((fd.get("role") || p.role) === "worker") body.farm_ids = ids;
    if (body.role === "owner" && !await confirmBox({ title: `جعل ${p.name} مالكاً؟`, text: "يرى المالك كل المزارع، ويوافق على الطلبات، ويدير الفريق.", ok: "نعم، مالك" })) return;
    await busy(e.submitter, async () => {
      try { await call("POST", `/api/team/${uid}${q}`, body); toast("تم الحفظ"); renderTeam(el, me, opts); }
      catch (err) { toast(err.message, "crit"); }
    });
  }));
  el.querySelectorAll("[data-act]").forEach(b => b.addEventListener("click", async () => {
    const uid = +b.dataset.uid, act = b.dataset.act, p = people.find(x => x.id === uid);
    const body = act === "reset" ? { reset_password: true } : { active: act === "on" };
    if (act === "off" && !await confirmBox({ title: `توقيف حساب ${p.name}؟`, text: "يُسجَّل خروجه من كل الأجهزة فوراً، ولن يتمكن من الدخول حتى تعيد تفعيله. لا يُحذف أي شيء.", ok: "توقيف", danger: true })) return;
    if (act === "reset" && !await confirmBox({ title: `كلمة سر مؤقتة جديدة لـ ${p.name}؟`, text: "تبطل كلمة السر القديمة، ويُسجَّل خروجه من كل الأجهزة.", ok: "نعم، جديدة" })) return;
    await busy(b, async () => {
      try {
        const r = await call("POST", `/api/team/${uid}${q}`, body);
        if (r.password) await passwordBox(p, r.password);
        else toast(act === "off" ? "أُوقف الحساب" : "أُعيد تفعيل الحساب");
        await renderTeam(el, me, opts);
      } catch (err) { toast(err.message, "crit"); }
    });
  }));
  // farms only matter for a worker: hide the picker when the role is owner
  el.querySelectorAll("form").forEach(f => {
    const role = f.querySelector('select[name="role"]'), pick = f.querySelector(".farms-pick");
    if (!role || !pick) return;
    const sync = () => { pick.hidden = role.value === "owner"; };
    role.addEventListener("change", sync); sync();
  });
  // Escape closes an open edit row
  el.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    const row = e.target.closest?.(".edit-row"); if (row) row.hidden = true;
  });
  el.querySelector("#addForm").addEventListener("submit", async e => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const body = { name: fd.get("name"), username: fd.get("username"), role: fd.get("role"), farm_ids: fd.getAll("farm").map(Number) };
    if (body.role === "worker" && !body.farm_ids.length && farms.length &&
        !await confirmBox({ title: "لم تختر أي مزرعة", text: "لن يرى العامل شيئاً حتى تمنحه مزرعة. هل تريد المتابعة؟", ok: "متابعة دون مزارع" })) return;
    await busy(e.submitter, async () => {
      try {
        const r = await call("POST", "/api/team" + q, body);
        await passwordBox(body, r.password);
        await renderTeam(el, me, opts);
        toast(`أُضيف ${body.name}`);
      } catch (err) { el.querySelector("#addOut").innerHTML = `<div class="notice tone-crit">${esc(err.message)}</div>`; }
    });
  });
}

function editForm(p, farms, me) {
  const self = p.id === me.id;
  return `
    <form class="form-grid" data-uform="${p.id}">
      <label>الاسم<input name="name" value="${esc(p.name)}" required></label>
      <label>الدور<select name="role" ${self ? "disabled" : ""}>
        <option value="worker" ${p.role === "worker" ? "selected" : ""}>عامل</option>
        <option value="owner" ${p.role === "owner" ? "selected" : ""}>مالك</option></select></label>
      <fieldset class="farms-pick"><legend>المزارع (للعامل)</legend>
        ${farms.map(f => `<label class="check"><input type="checkbox" name="farm" value="${f.id}" ${p.farm_ids.includes(f.id) ? "checked" : ""}> ${esc(f.name)}</label>`).join("") || `<span class="muted">لا توجد مزارع</span>`}
      </fieldset>
      <div class="form-actions">
        <button class="btn primary" type="submit">حفظ</button>
        ${self ? "" : `<button class="btn" type="button" data-act="reset" data-uid="${p.id}">كلمة سر مؤقتة جديدة</button>
        ${p.active ? `<button class="btn danger" type="button" data-act="off" data-uid="${p.id}">توقيف الحساب</button>`
                   : `<button class="btn" type="button" data-act="on" data-uid="${p.id}">تفعيل الحساب</button>`}`}
      </div>
    </form>`;
}

export function showPassword(el, who, pw) {
  el.innerHTML = `
    <div class="pw-box">
      <b>كلمة السر المؤقتة لـ ${esc(who.name || who.username)} (اسم الدخول <span class="num">${esc(who.username)}</span>):</b>
      <code class="num">${esc(pw)}</code>
      <p class="hint">سلّمها له يدوياً أو برسالة خاصة. لن تظهر مرة أخرى، وسيغيّرها عند أول دخول.</p>
    </div>`;
}

// the page itself (for owners): #team
export function render(el, state) {
  if (el.dataset.loaded === "1" && el.dataset.for === String(state.me?.id)) return;
  el.dataset.loaded = "1"; el.dataset.for = String(state.me?.id);
  if (!state.me || state.me.role !== "owner") { el.innerHTML = `<div class="placeholder">هذه الصفحة للمالك.</div>`; return; }
  el.innerHTML = `<div class="stack" id="teamRoot"><div class="placeholder">جارٍ التحميل…</div></div>`;
  renderTeam(el.querySelector("#teamRoot"), state.me);
}
