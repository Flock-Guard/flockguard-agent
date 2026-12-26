// Small in-page helpers for the portal pages: toasts, a confirm box, the temporary-password
// box, and a busy state for buttons. They replace the browser's alert()/confirm(), which
// look foreign in an Arabic page and can't explain what will happen.

import { esc } from "./format.js";

let toastBox = null;

/** A short message at the bottom of the page. tone: ok | crit | warn */
export function toast(text, tone = "ok") {
  if (!toastBox) {
    toastBox = document.createElement("div");
    toastBox.className = "toasts";
    toastBox.setAttribute("role", "status");
    toastBox.setAttribute("aria-live", "polite");
    document.body.appendChild(toastBox);
  }
  const t = document.createElement("div");
  t.className = `toast tone-${tone}`;
  t.textContent = text;
  toastBox.appendChild(t);
  requestAnimationFrame(() => t.classList.add("in"));
  setTimeout(() => { t.classList.remove("in"); setTimeout(() => t.remove(), 300); }, tone === "crit" ? 6000 : 3200);
}

/** A failed save in plain words: «ما انحفظ. جرّب مرة ثانية» plus the gateway's own Arabic reason
 *  when it sent one (422 «الوزن …», 409 «لم تعد مفتوحة», 403 «من صلاحية المالك»). */
export function errorText(err, lead = "ما انحفظ. جرّب مرة ثانية") {
  if (!err) return lead;
  if (err.status === 0) return `${lead}. لا اتصال بالمدجنة الآن.`;
  const why = err.detail || (/[\u0600-\u06FF]/.test(err.message || "") ? err.message : "");
  return why ? `${lead}. ${why}` : lead;
}

/** Red toast for a failed save; what was typed stays where it is. */
export function failToast(err, lead) {
  toast(errorText(err, lead), "crit");
}

function dialog(html, onReady) {
  return new Promise(resolve => {
    const prev = document.activeElement;
    const back = document.createElement("div");
    back.className = "modal-back";
    const id = "dlg" + Math.random().toString(36).slice(2, 8);
    back.innerHTML = `<div class="modal card" role="dialog" aria-modal="true" aria-labelledby="${id}">${html}</div>`;
    back.querySelector("h2")?.setAttribute("id", id);
    document.body.appendChild(back);
    // the page behind can't be reached with Tab or a screen reader while the dialog is open
    const behind = [...document.body.children].filter(e => e !== back && !e.inert);
    behind.forEach(e => { e.inert = true; });
    const close = v => {
      back.classList.remove("in");
      behind.forEach(e => { e.inert = false; });
      document.removeEventListener("keydown", onKey);
      setTimeout(() => back.remove(), 180);
      if (prev && prev.focus) prev.focus();
      resolve(v);
    };
    const onKey = e => { if (e.key === "Escape") close(false); };
    document.addEventListener("keydown", onKey);
    back.addEventListener("click", e => { if (e.target === back) close(false); });
    back.querySelectorAll("[data-close]").forEach(b => b.addEventListener("click", () => close(b.dataset.close === "yes")));
    requestAnimationFrame(() => back.classList.add("in"));
    onReady && onReady(back);
  });
}

/** Ask before something that can't be undone easily. Resolves true / false. */
export function confirmBox({ title, text, ok = "تأكيد", cancel = "إلغاء", danger = false }) {
  return dialog(`
    <h2>${esc(title)}</h2>
    ${text ? `<p class="modal-text">${esc(text)}</p>` : ""}
    <div class="modal-actions">
      <button class="btn ${danger ? "danger-solid" : "primary"}" type="button" data-close="yes">${esc(ok)}</button>
      <button class="btn" type="button" data-close="no">${esc(cancel)}</button>
    </div>`, back => back.querySelector('[data-close="yes"]').focus());
}

/** Ask for one short text (a reason). Resolves the text ("" allowed when optional) or null on cancel. */
export function promptBox({ title, text, label, ok = "تأكيد", danger = false, optional = true, max = 200 }) {
  return dialog(`
    <h2>${esc(title)}</h2>
    ${text ? `<p class="modal-text">${esc(text)}</p>` : ""}
    <label class="modal-field">${esc(label)}<textarea rows="2" maxlength="${max}" data-prompt></textarea></label>
    <div class="modal-actions">
      <button class="btn ${danger ? "danger-solid" : "primary"}" type="button" data-close="yes">${esc(ok)}</button>
      <button class="btn" type="button" data-close="no">إلغاء</button>
    </div>`, back => {
      const ta = back.querySelector("[data-prompt]");
      ta.focus();
      back.querySelector('[data-close="yes"]').addEventListener("click", () => { back.dataset.value = ta.value.trim(); }, { capture: true });
      if (!optional) ta.addEventListener("input", () => { back.querySelector('[data-close="yes"]').disabled = !ta.value.trim(); });
      if (!optional) back.querySelector('[data-close="yes"]').disabled = true;
      promptBox.last = back;
    }).then(yes => yes ? (promptBox.last?.dataset.value ?? "") : null);
}

/** Show a new temporary password once, with a copy button and a ready message to send. */
export function passwordBox(who, pw) {
  const msg = `مرحباً ${who.name || ""}، هذا حسابك على FlockGuard:\nاسم الدخول: ${who.username}\nكلمة السر المؤقتة: ${pw}\nالرابط: ${location.origin}/\nستغيّر كلمة السر عند أول دخول.`;
  return dialog(`
    <h2>كلمة السر المؤقتة</h2>
    <p class="modal-text">لـ <b>${esc(who.name || who.username)}</b> · اسم الدخول <span class="num" dir="ltr">${esc(who.username)}</span></p>
    <div class="pw-big"><code class="num" dir="ltr">${esc(pw)}</code></div>
    <p class="hint">لن تظهر مرة أخرى. سلّمها له يدوياً أو برسالة خاصة، وسيغيّرها عند أول دخول.</p>
    <div class="modal-actions">
      <button class="btn primary" type="button" data-copy="msg">نسخ رسالة جاهزة</button>
      <button class="btn" type="button" data-copy="pw">نسخ كلمة السر</button>
      <button class="btn" type="button" data-close="yes">تم</button>
    </div>`, back => {
      back.querySelectorAll("[data-copy]").forEach(b => b.addEventListener("click", async () => {
        const text = b.dataset.copy === "pw" ? pw : msg;
        try { await navigator.clipboard.writeText(text); toast("تم النسخ"); }
        catch { toast("تعذّر النسخ، انسخها يدوياً", "warn"); }
      }));
      back.querySelector("[data-copy=msg]").focus();
    });
}

/** Disable a button while its request runs, so nothing is sent twice. */
export async function busy(button, work) {
  if (!button) return work();
  const label = button.innerHTML;
  button.disabled = true;
  button.classList.add("is-busy");
  try { return await work(); }
  finally { button.disabled = false; button.classList.remove("is-busy"); button.innerHTML = label; }
}
