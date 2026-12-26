// «اطلب حساباً»: a farmer asks for an account; the platform admin approves it in «الإدارة».
import { call, PortalError } from "./portal.js";

const $ = id => document.getElementById(id);
const form = $("signupForm");

form.addEventListener("submit", async e => {
  e.preventDefault();
  const err = $("signupErr"), btn = $("signupBtn");
  err.hidden = true;
  const f = new FormData(form);
  const body = Object.fromEntries(["name", "phone", "area", "house_type", "birds", "note", "website"].map(k => [k, (f.get(k) || "").toString().trim()]));
  if (body.name.length < 2) return show("اكتب اسمك");
  // Arabic phone keyboards type ٠٩٩…: the same digits; spaces and dashes are fine
  body.phone = body.phone.replace(/[٠-٩]/g, d => "٠١٢٣٤٥٦٧٨٩".indexOf(d)).replace(/[۰-۹]/g, d => "۰۱۲۳۴۵۶۷۸۹".indexOf(d)).replace(/[\s\-().]/g, "");
  if (!/^\+?[0-9]{6,16}$/.test(body.phone)) return show("اكتب رقم هاتف صحيحاً (أرقام فقط، ويمكن أن يبدأ بـ +)");
  btn.disabled = true; btn.textContent = "جارٍ الإرسال…";
  try {
    await call("POST", "/api/signup", body);
    form.hidden = true; $("signupDone").hidden = false;
  } catch (x) {
    show(x instanceof PortalError ? x.message : "تعذّر الإرسال. تأكد من الإنترنت وجرّب مرة ثانية.");
  } finally { btn.disabled = false; btn.textContent = "أرسل الطلب"; }

  function show(msg) { err.textContent = msg; err.hidden = false; err.scrollIntoView({ block: "nearest" }); }
});

form.querySelector("[name=name]").focus();
