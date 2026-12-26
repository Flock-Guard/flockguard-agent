// «حسابي»: who I am (name and phone I can change), my password, the devices I'm signed in on
// (end one, or all the others), and what I did lately (my own lines of the audit log).
import { call } from "../portal.js";
import { esc, stamp } from "../format.js";
import { toast, confirmBox } from "../ui.js";
import { AUDIT_AR } from "./admin.js";
import { countAr, NOUN } from "../labels.js";
import { initialsOf } from "../initials.js";

let root = null, st = null, sessions = null, activity = null, showAllSessions = false;

export function render(el, state) {
  root = el; st = state;
  const me = state.me;
  if (!me) { el.innerHTML = `<div class="placeholder">لا توجد حسابات في هذا التشغيل.</div>`; return; }
  if (el.dataset.loaded === "1") return;
  el.dataset.loaded = "1";
  draw();
  load();
}

async function load() {
  const [s, a] = await Promise.all([call("GET", "/api/me/sessions").catch(() => []), call("GET", "/api/me/activity").catch(() => [])]);
  sessions = s; activity = a;
  drawSessions(); drawActivity();
}

const RIGHTS = {
  owner: "ترى كل مزارعك، وتوافق على الطلبات، وترسل الأهداف إلى المساعد، وتدير العمّال.",
  worker: "ترى المزارع التي منحك إياها المالك: القراءات والمهام والسجل. الموافقة من صلاحية المالك.",
  admin: "تدير العملاء والمزارع والعنابر والحسابات، وترى كل العنابر، وتوافق على الطلبات، وترسل الأهداف إلى المساعد.",
};

function draw() {
  const me = st.me;
  const initials = initialsOf(me.name);
  root.innerHTML = `
    <div class="stack narrow account-page">
      <section class="card profile-card">
        <div class="profile-head">
          <span class="avatar" aria-hidden="true">${esc(initials)}</span>
          <div><h2>${esc(me.name)}</h2><p class="muted">${esc(me.role_ar)}${me.customer ? ` · ${esc(me.customer.name)}` : ""}</p></div>
        </div>
        <form class="form-grid" id="profileForm" novalidate>
          <label>الاسم<input name="name" value="${esc(me.name)}" maxlength="80" required autocomplete="name"></label>
          <label>رقم الهاتف<input name="phone" value="${esc(me.phone || "")}" type="tel" inputmode="tel" dir="ltr" maxlength="20" autocomplete="tel" placeholder="+963 9xx xxx xxx"></label>
          <div class="form-actions"><button class="btn primary" type="submit">احفظ</button></div>
        </form>
        <dl class="facts">
          <div><dt>اسم الدخول</dt><dd class="num" dir="ltr">${esc(me.username)}</dd></div>
          <div><dt>صلاحياتك</dt><dd>${RIGHTS[me.role] || ""}</dd></div>
        </dl>
        <p class="hint">الهاتف ليتواصل معك ${me.role === "worker" ? "المالك" : "فريق FlockGuard"} فقط. لا يُرسل إلى المساعد الذكي.</p>
      </section>

      <section class="card">
        <h2>تغيير كلمة السر</h2>
        <form class="form-grid" id="pwForm" autocomplete="off">
          <input type="text" autocomplete="username" value="${esc(me.username)}" hidden aria-hidden="true" tabindex="-1">
          <label>الحالية<input id="old" type="password" dir="ltr" autocomplete="current-password" required></label>
          <label>الجديدة (8 أحرف على الأقل)<input id="new" type="password" dir="ltr" autocomplete="new-password" minlength="8" required></label>
          <label>أعد كتابتها<input id="new2" type="password" dir="ltr" autocomplete="new-password" minlength="8" required></label>
          <div class="form-actions"><button class="btn primary" type="submit">غيّر كلمة السر</button></div>
        </form>
        <div id="pwOut"></div>
      </section>

      <section class="card" id="sessionsCard"><h2>الأجهزة التي دخلت منها</h2><div class="skeleton-line"></div></section>
      <section class="card" id="activityCard"><h2>آخر ما فعلته</h2><div class="skeleton-line"></div></section>
    </div>`;

  root.querySelector("#profileForm").addEventListener("submit", async e => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector("[type=submit]");
    btn.disabled = true;
    try {
      const me = await call("POST", "/api/me", { name: f.name.value.trim(), phone: f.phone.value.trim() });
      st.me = { ...st.me, ...me };
      toast("حُفظ حسابك", "ok");
      window.dispatchEvent(new CustomEvent("fg:me", { detail: st.me }));      // the header icon and the sidebar
      root.querySelector(".profile-head h2").textContent = me.name;
      root.querySelector(".avatar").textContent = initialsOf(me.name);
    } catch (err) { toast(err.message, "crit"); }
    finally { btn.disabled = false; }
  });

  root.querySelector("#pwForm").addEventListener("submit", async e => {
    e.preventDefault();
    const out = root.querySelector("#pwOut"), v = id => root.querySelector(id).value;
    if (v("#new") !== v("#new2")) { out.innerHTML = `<div class="notice tone-crit">كلمتا السر غير متطابقتين</div>`; return; }
    if (v("#new").length < 8) { out.innerHTML = `<div class="notice tone-crit">كلمة السر 8 أحرف على الأقل</div>`; return; }
    if (v("#new") === v("#old")) { out.innerHTML = `<div class="notice tone-crit">اختر كلمة سر مختلفة عن الحالية</div>`; return; }
    const btn = e.target.querySelector("[type=submit]");
    if (btn.disabled) return;
    btn.disabled = true;
    try {
      await call("POST", "/api/me/password", { old: v("#old"), new: v("#new") });
      e.target.reset();
      out.innerHTML = `<div class="notice tone-ok">تغيّرت كلمة السر، وسُجّل الخروج من أي جهاز آخر كان يستخدم حسابك.</div>`;
      load();
    } catch (err) { out.innerHTML = `<div class="notice tone-crit">${esc(err.message)}</div>`; }
    finally { btn.disabled = false; }
  });
}

const when = t => {
  if (!t) return "—";
  const s = (Date.now() / 1000 - t);
  if (s < 120) return "الآن";
  if (s < 3600) return `قبل ${countAr(Math.round(s / 60), NOUN.minute)}`;
  return stamp(t);
};

function drawSessions() {
  const card = root?.querySelector("#sessionsCard");
  if (!card) return;
  const all = sessions || [];
  const others = all.filter(s => !s.current).length;
  // this device first, then the most recently used; the rest behind «عرض الكل»
  const sorted = [...all].sort((x, y) => (y.current - x.current) || ((y.last_seen || y.created) - (x.last_seen || x.created)));
  const rows = showAllSessions ? sorted : sorted.slice(0, 4);
  card.innerHTML = `<h2>الأجهزة التي دخلت منها</h2>
    <ul class="session-list">${rows.map(s => `<li>
        <div><b>${esc(s.device || "جهاز غير معروف")}</b>${s.current ? ` <span class="tag ok">هذا الجهاز</span>` : ""}
          <div class="muted small">آخر استخدام: ${when(s.last_seen || s.created)} · دخل ${when(s.created)}</div></div>
        ${s.current ? "" : `<button type="button" class="btn small" data-end="${s.id}">أخرِجه</button>`}
      </li>`).join("")}</ul>
    ${sorted.length > rows.length ? `<button type="button" class="link-btn" id="allSessions">عرض كل الأجهزة (${sorted.length})</button>` : ""}
    ${others ? `<button type="button" class="btn" id="endOthers">اخرج من كل الأجهزة الأخرى (${others})</button>` : `<p class="hint">لا أجهزة أخرى مسجّلة بحسابك.</p>`}
    <p class="hint">إن رأيت جهازاً لا تعرفه، أخرِجه ثم غيّر كلمة السر.</p>`;
  card.querySelectorAll("[data-end]").forEach(b => b.addEventListener("click", async () => {
    try { await call("POST", `/api/me/sessions/${b.dataset.end}/end`, {}); toast("خرج ذلك الجهاز من حسابك", "ok"); load(); }
    catch (err) { toast(err.message, "crit"); }
  }));
  card.querySelector("#allSessions")?.addEventListener("click", () => { showAllSessions = true; drawSessions(); });
  card.querySelector("#endOthers")?.addEventListener("click", async () => {
    if (!await confirmBox({ title: "الخروج من كل الأجهزة الأخرى؟", text: "يبقى هذا الجهاز داخلاً. الأجهزة الأخرى تحتاج كلمة السر من جديد.", ok: "نعم، أخرِجها" })) return;
    try { await call("POST", "/api/me/sessions/end-others", {}); toast("خرجت الأجهزة الأخرى", "ok"); load(); }
    catch (err) { toast(err.message, "crit"); }
  });
}

function drawActivity() {
  const card = root?.querySelector("#activityCard");
  if (!card) return;
  // the same thing done several times in a row is one line: «دخل (×5)», with the latest time
  const rows = [];
  for (const r of activity || []) {
    const last = rows.at(-1);
    if (last && last.action === r.action) last.n++; else rows.push({ ...r, n: 1 });
  }
  const shown = rows.slice(0, 8);
  card.innerHTML = `<h2>آخر ما فعلته</h2>${shown.length ? `<ul class="activity-list">${shown.map(r =>
      `<li><span>${esc(r.action === "login" ? "تسجيل الدخول" : AUDIT_AR[r.action] || "عملية أخرى")}${r.n > 1 ? ` <span class="muted small">(${countAr(r.n, NOUN.time)})</span>` : ""}</span><span class="muted small">${when(r.ts)}</span></li>`).join("")}</ul>`
    : `<p class="hint">لا شيء بعد.</p>`}`;
}
