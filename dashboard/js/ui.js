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

function dialog(html, onReady) {
  return new Promise(resolve => {
    const prev = document.activeElement;
    const back = document.createElement("div");
    back.className = "modal-back";
    back.innerHTML = `<div class="modal card" role="dialog" aria-modal="true">${html}</div>`;
    document.body.appendChild(back);
    const close = v => {
      back.classList.remove("in");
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
export function confirmBox({ title, text, ok = "تأكيد", danger = false }) {
  return dialog(`
    <h2>${esc(title)}</h2>
    ${text ? `<p class="modal-text">${esc(text)}</p>` : ""}
    <div class="modal-actions">
      <button class="btn ${danger ? "danger-solid" : "primary"}" type="button" data-close="yes">${esc(ok)}</button>
      <button class="btn" type="button" data-close="no">إلغاء</button>
    </div>`, back => back.querySelector('[data-close="yes"]').focus());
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
