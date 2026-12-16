// «حسابي»: who I am, and changing my password (every other session of mine ends).
import { call } from "../portal.js";
import { esc } from "../format.js";

export function render(el, state) {
  const me = state.me;
  if (!me) { el.innerHTML = `<div class="placeholder">لا توجد حسابات في هذا التشغيل.</div>`; return; }
  if (el.dataset.loaded === "1") return;
  el.dataset.loaded = "1";
  el.innerHTML = `
    <div class="stack narrow">
      <section class="card">
        <h2>${esc(me.name)}</h2>
        <dl class="facts">
          <div><dt>اسم الدخول</dt><dd class="num">${esc(me.username)}</dd></div>
          <div><dt>الدور</dt><dd>${esc(me.role_ar)}</dd></div>
          ${me.customer ? `<div><dt>العميل</dt><dd>${esc(me.customer.name)}</dd></div>` : ""}
          <div><dt>صلاحياتك</dt><dd>${me.role === "owner" ? "ترى كل مزارعك، وتوافق على الطلبات، وترسل الأهداف إلى الوكيل، وتدير العمّال."
            : me.role === "worker" ? "ترى المزارع التي منحك إياها المالك: القراءات والمهام والسجل. الموافقة من صلاحية المالك."
            : "تدير العملاء والمزارع والعنابر والحسابات، وترى كل العنابر، وتوافق على الطلبات، وترسل الأهداف إلى الوكيل."}</dd></div>
        </dl>
      </section>
      <section class="card">
        <h2>تغيير كلمة السر</h2>
        <form class="form-grid" id="pwForm" autocomplete="off">
          <label>الحالية<input id="old" type="password" dir="ltr" autocomplete="current-password" required></label>
          <label>الجديدة<input id="new" type="password" dir="ltr" autocomplete="new-password" minlength="8" required></label>
          <label>أعد كتابتها<input id="new2" type="password" dir="ltr" autocomplete="new-password" minlength="8" required></label>
          <div class="form-actions"><button class="btn primary" type="submit">حفظ</button></div>
        </form>
        <div id="pwOut"></div>
      </section>
    </div>`;
  el.querySelector("#pwForm").addEventListener("submit", async e => {
    e.preventDefault();
    const out = el.querySelector("#pwOut"), v = id => el.querySelector(id).value;
    if (v("#new") !== v("#new2")) { out.innerHTML = `<div class="notice tone-crit">كلمتا السر غير متطابقتين</div>`; return; }
    try {
      await call("POST", "/api/me/password", { old: v("#old"), new: v("#new") });
      e.target.reset();
      out.innerHTML = `<div class="notice tone-ok">تغيّرت كلمة السر، وسُجّل الخروج من أي جهاز آخر كان يستخدم حسابك.</div>`;
    } catch (err) { out.innerHTML = `<div class="notice tone-crit">${esc(err.message)}</div>`; }
  });
}
