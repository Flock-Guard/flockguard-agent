import { call, PortalError } from "./portal.js";

const $ = id => document.getElementById(id);
const next = () => { location.href = "./" + (new URLSearchParams(location.search).get("next") || ""); };

function showErr(el, msg) { el.textContent = msg; el.hidden = !msg; }

async function start() {
  try {
    const me = await call("GET", "/api/me");
    if (me.must_change) { $("loginForm").hidden = true; $("pwForm").hidden = false; return; }
    return next();
  } catch { /* not signed in */ }
  if (new URLSearchParams(location.search).get("expired")) {
    showErr($("loginInfo"), "انتهت الجلسة أو سُجّل خروجك من جهاز آخر. سجّل الدخول من جديد.");
  }
  $("username").focus();
}

$("loginForm").addEventListener("submit", async e => {
  e.preventDefault();
  showErr($("loginErr"), "");
  // Arabic messages, whatever the browser's language (no native «Please fill out this field.»)
  if (!$("username").value.trim()) { showErr($("loginErr"), "اكتب اسم الدخول"); return $("username").focus(); }
  if (!$("password").value) { showErr($("loginErr"), "اكتب كلمة السر"); return $("password").focus(); }
  if ($("loginBtn").disabled) return;
  $("loginBtn").disabled = true;
  $("loginBtn").textContent = "جارٍ الدخول…";
  try {
    const me = await call("POST", "/api/login", { username: $("username").value, password: $("password").value });
    forgetOthers(me);
    if (me.must_change) {
      $("loginForm").hidden = true; $("pwForm").hidden = false;
      $("pwOld").value = $("password").value; $("pwUser").value = $("username").value; $("pwNew").focus();
      return;
    }
    next();
  } catch (err) {
    showErr($("loginErr"), err instanceof PortalError ? err.message : "حدث خطأ");
  } finally {
    $("loginBtn").disabled = false;
    $("loginBtn").textContent = "دخول";
  }
});

$("pwForm").addEventListener("submit", async e => {
  e.preventDefault();
  showErr($("pwErr"), "");
  if ($("pwNew").value !== $("pwNew2").value) return showErr($("pwErr"), "كلمتا السر غير متطابقتين");
  if ($("pwNew").value.length < 8) return showErr($("pwErr"), "كلمة السر 8 أحرف على الأقل");
  if ($("pwNew").value === $("pwOld").value) return showErr($("pwErr"), "اختر كلمة سر مختلفة عن المؤقتة");
  const btn = e.target.querySelector("[type=submit]");
  if (btn.disabled) return;
  btn.disabled = true;               // one tap, one request
  try {
    await call("POST", "/api/me/password", { old: $("pwOld").value, new: $("pwNew").value });
    next();
  } catch (err) {
    showErr($("pwErr"), err.message);
  } finally { btn.disabled = false; }
});

start();

// show / hide the password
document.querySelectorAll("[data-eye]").forEach(b => b.addEventListener("click", () => {
  const i = document.getElementById(b.dataset.eye);
  const show = i.type === "password";
  i.type = show ? "text" : "password";
  b.textContent = show ? "إخفاء" : "إظهار";
  i.focus();
}));

// Caps Lock is a common reason for "wrong password"
for (const id of ["password", "pwNew"]) {
  const i = $(id);
  i?.addEventListener("keyup", e => {
    const on = e.getModifierState && e.getModifierState("CapsLock");
    const w = $(id === "password" ? "capsWarn" : "capsWarn2");
    if (w) w.hidden = !on;
  });
}

// The phone keeps the last data it saw (for a weak network) and entries waiting to be sent.
// When another person signs in on it, none of that belongs to them: forget it.
function forgetOthers(me) {
  try {
    const before = JSON.parse(localStorage.getItem("fg-cache:/api/me") || "null");
    if (before && before.id === me.id) return;
    for (const k of Object.keys(localStorage)) if (k.startsWith("fg-cache:") || k === "fg-outbox") localStorage.removeItem(k);
  } catch { /* nothing kept */ }
}
