// «تجربة السيناريوهات»: the controls of a house that belongs to this visitor only. The house runs in lab/worker.js
// in this browser; app.js draws it. Only the agent is on the server, and it answers for this house alone.
import { $, feed, section, daysAr } from "./app.js";
import { EVENTS } from "./lab/node.js";

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const house = new Worker("lab/worker.js", { type: "module" });
const tell = (what, more = {}) => house.postMessage({ do: what, ...more });
const waiting = new Map();                              // an approved command -> what to do when the house answers
let S = null, asking = false, giveSnapshot = null;

house.onmessage = ({ data: m }) => {
  if (m.kind === "state") { S = m.data; feed(S); show(); }
  else if (m.kind === "snapshot") giveSnapshot?.(m.data);
  else if (m.kind === "answer") {
    if (m.why) $("agentMsg").textContent = `لم يُنفَّذ: ${m.why}`;
    waiting.get(m.id)?.(!m.why); waiting.delete(m.id);
  }
};
house.onerror = () => { $("loading").hidden = false; $("loading").textContent = "تعذّر تشغيل العنبر في هذا المتصفح."; };
fetch("/api/lab").then((r) => r.json()).then((info) => tell("start", { info }))
  .catch(() => { $("agentMsg").textContent = "تعذّر تحميل أرقام العنبر. أعد فتح الصفحة."; });

// ---------- 1: what happens. Buttons add up; press again to end one ----------
for (const [id, e] of Object.entries(EVENTS)) {
  const b = document.createElement("button");
  b.type = "button"; b.dataset.id = id; b.textContent = e.ar;
  b.onclick = () => tell("toggle", { id, section: section() });
  $(e.out ? "weather" : "faults").append(b);
}
function show() {
  for (const b of document.querySelectorAll("#weather button, #faults button")) {
    const id = b.dataset.id, at = S.on[id];
    b.classList.toggle("on", !!at); b.setAttribute("aria-pressed", !!at);
    b.textContent = EVENTS[id].ar + (at && !EVENTS[id].out ? ` · ق${at}` : "");
  }
  for (const b of $("speeds").querySelectorAll("[data-speed]")) b.classList.toggle("on", !S.paused && +b.dataset.speed === S.speed);
  $("pause").textContent = S.paused ? "استئناف" : "إيقاف"; $("pause").classList.toggle("on", S.paused);
  $("pause").disabled = asking;
  const d = S.sectors[section() - 1].devices.target;
  for (const [id, out, v, text] of [["win", "winOut", d.curtain, (x) => x + "%"], ["ageIn", "ageOut", S.age_days, daysAr], ["birdsIn", "birdsOut", S.birds, String]]) {
    if (document.activeElement !== $(id)) $(id).value = v;
    $(out).textContent = text($(id).value);
  }
  for (const b of $("heat").children) b.classList.toggle("on", +b.dataset.v === d.heater);
}

// ---------- by hand ----------
const command = (device, value) => tell("command", { section: section(), device, value, who: "manual" });
const slider = (id, send) => { $(id).onchange = () => { send(+$(id).value); $(id).blur(); }; };
slider("win", (v) => command("curtain", v)); slider("ageIn", (value) => tell("age", { value })); slider("birdsIn", (value) => tell("birds", { value }));
$("heat").onclick = (e) => { const b = e.target.closest("button"); if (b) command("heater", +b.dataset.v); };
$("mist").onclick = () => command("mist", 120);
$("speeds").onclick = (e) => { const b = e.target.closest("[data-speed]"); if (b && !asking) tell("speed", { value: +b.dataset.speed }); };
$("pause").onclick = () => tell("pause", { value: !S.paused });
$("reset").onclick = () => { tell("reset"); $("agentOut").innerHTML = ""; $("agentMsg").textContent = ""; };

// ---------- 2: the agent ----------
const SAYS = { normal: "كل شيء طبيعي في عنبرك الآن: لا حاجة للوكيل. اختر سيناريو وانتظر حتى يظهر أثره.",
  off: "الوكيل غير مشغّل على هذا السيرفر.", down: "تعذّر الوصول إلى خدمة الوكيل الآن. جرّب بعد قليل.",
  busy: "وصلت أسئلة الوكيل إلى حدّها الآن. جرّب لاحقاً." };
$("ask").onclick = async () => {
  if (asking || !S) return;
  const wasPaused = S.paused;
  asking = true; $("ask").disabled = $("reset").disabled = true; $("agentOut").innerHTML = "";
  $("agentMsg").textContent = "الوكيل يقرأ عنبرك ويفكّر… (الزمن متوقف)";
  tell("pause", { value: true });
  try {
    const snap = await new Promise((ok) => { giveSnapshot = ok; tell("snapshot"); });
    const r = await fetch("/gw/lab/agent", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(snap) });
    const a = r.ok ? await r.json() : { status: r.status === 404 ? "off" : "down" };
    $("agentMsg").textContent = (SAYS[a.status] || "") + (a.status === "normal" && S.on.water ? " نقص الشرب يظهر بعد 3 ساعات على الأقل من زمن التجربة." : "");
    if (a.status === "done") answer(a);
  } catch { $("agentMsg").textContent = SAYS.down; }
  asking = false; $("ask").disabled = $("reset").disabled = false;
  if (!wasPaused) tell("pause", { value: false });
};
const HERE = ["heater", "curtain", "mist", "alarm"];
function answer(a) {
  for (const c of a.commands) tell("command", { ...c, who: "agent" });
  $("agentMsg").textContent = a.commands.length ? "نُفّذت أوامره في عنبرك. راقب ما يتغيّر." : "";
  $("agentOut").innerHTML = `<p class="answer">${esc(a.answer).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")}</p>`;
  for (const t of a.tasks) todo(`مهمة للعامل${t.section ? ` · القسم ${t.section}` : ""}`, t.text, "نفّذها", "أنجزها العامل ✓",
    (ok) => { (t.section ? [t.section] : S.sectors.map((s) => s.id)).forEach((n) => tell("repair", { section: n })); ok(true); });
  for (const p of a.approvals) if (p.device !== "set_target_temp" && !(p.section && HERE.includes(p.device))) {
    todo(`يقترح أيضاً: ${p.text}`, p.reason);              // the vet, the feed times, isolating: nothing to try in this house
  } else todo(`يحتاج موافقتك${p.section ? ` · القسم ${p.section}` : ""}: ${p.text}`, p.reason, "وافق", "نُفّذ ✓", (ok) => {
    if (p.device === "set_target_temp") { tell("target", { value: p.value === "auto" ? null : +p.value, who: "agent" }); ok(true); return; }
    const id = Math.random(); waiting.set(id, ok);
    tell("command", { id, section: p.section, device: p.device, value: p.value, who: "agent" });
  });
  $("agentOut").insertAdjacentHTML("beforeend", `<details class="age-more"><summary>خطوات الوكيل (${a.steps.length})</summary><ul>${a.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ul></details>`);
}
function todo(title, text, label, doneLabel, act) {
  const box = document.createElement("div");
  box.className = "todo";
  box.innerHTML = `<div><b>${esc(title)}</b><br>${esc(text)}</div>${act ? `<button type="button" class="plain">${label}</button>` : ""}`;
  if (act) box.lastChild.onclick = () => act((ok) => {
    if (ok) { box.classList.add("done"); box.lastChild.textContent = doneLabel; box.lastChild.disabled = true; }
  });
  $("agentOut").append(box);
}
