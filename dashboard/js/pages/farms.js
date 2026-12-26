// «المزارع»: every farm and house this person may see, live, like a fleet view.
// An owner sees all of their customer's farms; a worker only the farms an owner gave them;
// the platform admin sees every customer's. Opening a house switches the whole dashboard to it.

import { esc, num, ago } from "../format.js";
import { LEVELS, classify } from "../status.js";

let root = null, ctx = null, ctxState = null, live = {}, loadedAt = 0, query = "", onlyAttention = false;

// worst first: problems at the top of each farm, and farms with problems first
const RANK = { "tone-crit": 0, "tone-hot": 1, "tone-warn": 2, "tone-cold": 3, "tone-muted": 4, "tone-ok": 5 };

export function render(el, state, context) {
  root = el; ctx = context; ctxState = state;
  const houses = state.farms || [];
  if (!houses.length) {
    root.innerHTML = `<div class="placeholder">${state.me?.role === "admin"
      ? "لا توجد عنابر بعد. أضف عميلاً ومزرعة وعنبراً من صفحة «الإدارة»."
      : "لا توجد مزارع مفتوحة لحسابك بعد. اطلب من المالك أن يمنحك مزرعة."}</div>`;
    return;
  }
  if (Date.now() - loadedAt > 25_000) { loadedAt = Date.now(); loadLive(houses); }
  const many = houses.length > 4;
  const q = query.trim().toLowerCase();
  const shown = houses.filter(h => {
    if (q && ![h.customer, h.farm, h.house, h.name].join(" ").toLowerCase().includes(q)) return false;
    if (onlyAttention && status(h).tone === "tone-ok") return false;
    return true;
  });
  // group: customer (admin only) → farm → houses
  const groups = new Map();
  for (const h of shown.sort((a, b) => RANK[status(a).tone] - RANK[status(b).tone])) {
    const key = `${h.customer || ""}|${h.farm_id}`;
    if (!groups.has(key)) groups.set(key, { customer: h.customer, farm: h.farm, houses: [] });
    groups.get(key).houses.push(h);
  }
  const total = houses.length, up = houses.filter(h => h.online).length;
  const attention = houses.filter(h => status(h).tone !== "tone-ok" && status(h).tone !== "tone-muted").length;
  const focused = document.activeElement && document.activeElement.id === "pfSearch";
  root.innerHTML = `
    <div class="stack">
      ${many ? `<div class="filter-bar">
        <input id="pfSearch" type="search" placeholder="ابحث باسم المزرعة أو العنبر${state.me?.role === "admin" ? " أو العميل" : ""}" value="${esc(query)}">
        <label class="check"><input type="checkbox" id="pfAttention" ${onlyAttention ? "checked" : ""}> ما يحتاج انتباهاً فقط${attention ? ` (${attention})` : ""}</label>
      </div>` : ""}
      ${!shown.length ? `<div class="placeholder">لا توجد عنابر تطابق البحث.</div>` : ""}
      <div class="kpis portal-kpis">
        <div class="card kpi"><div class="label">المزارع</div><div class="value num">${new Set(houses.map(h => h.farm_id)).size}</div></div>
        <div class="card kpi"><div class="label">العنابر</div><div class="value num">${total}</div></div>
        <div class="card kpi"><div class="label">متصلة الآن</div><div class="value"><span class="num">${up}</span> <small class="muted">من ${total}</small></div></div>
        <div class="card kpi"><div class="label">بانتظار موافقة</div><div class="value num" id="pfPending">…</div></div>
      </div>
      ${[...groups.values()].map(g => `
        <section class="card farm-card">
          <header class="farm-head">
            <div>
              ${g.customer ? `<div class="crumb">${esc(g.customer)}</div>` : ""}
              <h2>${esc(g.farm)}</h2>
            </div>
            <span class="count">${g.houses.length === 1 ? "عنبر واحد" : g.houses.length === 2 ? "عنبران" : `${g.houses.length} ${g.houses.length <= 10 ? "عنابر" : "عنبراً"}`}</span>
          </header>
          <div class="house-grid">${g.houses.map(h => houseCard(h, state)).join("")}</div>
        </section>`).join("")}
    </div>`;
  root.querySelectorAll("[data-open]").forEach(b => b.addEventListener("click", e => { e.stopPropagation(); ctx.openHouse(b.dataset.open); }));
  // the whole card opens the house (keyboard too)
  root.querySelectorAll(".house[data-house]").forEach(c => {
    c.addEventListener("click", () => ctx.openHouse(c.dataset.house));
    c.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); ctx.openHouse(c.dataset.house); } });
  });
  const s = root.querySelector("#pfSearch");
  if (s) {
    s.addEventListener("input", () => { query = s.value; render(root, state, ctx); });
    if (focused) { s.focus(); s.setSelectionRange(s.value.length, s.value.length); }
  }
  root.querySelector("#pfAttention")?.addEventListener("change", e => { onlyAttention = e.target.checked; render(root, state, ctx); });
  const pend = Object.values(live).reduce((n, x) => n + (x.pending || 0), 0);
  const el2 = root.querySelector("#pfPending");
  if (el2) el2.textContent = Object.keys(live).length ? pend : "…";
}

/** The platform team's line: when the house last sent a reading, and any part that isn't working. */
function supportLine(L) {
  const times = Object.values(L.readings).map(r => r && r.time).filter(Boolean);
  const newest = times.length ? new Date(Math.max(...times)) : null;
  const h = L.health || {};
  const bad = [];
  if (h.bus?.state === "down") bad.push("اللوحات مقطوعة");
  if (h.readings?.state === "stale" || h.readings?.state === "none") bad.push("لا قراءات حديثة");
  else if (h.readings?.state === "partial") bad.push("بعض الأقسام لا ترسل");
  if (Object.values(L.readings).some(r => r && !r.ok)) bad.push("حساس معطّل");
  if (h.llm?.state === "down") bad.push("المساعد متوقف");
  if (h.weather?.state === "down") bad.push("الطقس متعذّر");
  return `<p class="support-line ${bad.length ? "bad" : ""}">${newest ? `آخر قراءة ${ago(newest)}` : "لا قراءات"}${bad.length ? ` · ${esc(bad.join("، "))}` : " · كل الأجزاء تعمل"}</p>`;
}

/** The house's overall state: the worst of its sections. */
function status(h) {
  const L = live[h.id];
  if (!h.online) return { tone: "tone-crit", label: "غير متصل" };
  if (!L || !L.readings) return { tone: "tone-muted", label: "متصل" };
  const levels = Object.values(L.readings).map(r => LEVELS[classify(r, L.guidance).level]);
  const worst = ["crit", "hot", "warn", "cold", "muted", "ok"].find(t => levels.some(l => l.tone === t)) || "ok";
  return { tone: `tone-${worst}`, label: worst === "ok" ? "طبيعي" : (levels.find(l => l.tone === worst) || {}).label || "تنبيه" };
}

function houseCard(h, state) {
  const L = live[h.id];
  const cur = state.farm && state.farm.id === h.id;
  let body = `<p class="hint">${h.online ? "جارٍ التحميل…" : "لا اتصال بالمدجنة. تأكّد أن جهاز المدجنة يعمل ومتصل بالإنترنت."}</p>`;
  const { tone, label } = status(h);
  if (L && L.readings) {
    const secs = Object.entries(L.readings);
    const temps = secs.map(([, r]) => r && r.temp).filter(v => v != null);
    body = `
      <dl class="house-facts">
        <div><dt>الأقسام</dt><dd class="num">${secs.length}</dd></div>
        <div><dt>الحرارة</dt><dd class="num">${temps.length ? `${num(Math.min(...temps))}–${num(Math.max(...temps))}°` : "—"}</dd></div>
        <div><dt>عمر الفوج</dt><dd class="num">${L.guidance ? num(L.guidance.age_days, 0) : "—"}</dd></div>
        <div><dt>موافقات</dt><dd class="num ${L.pending ? "pending-dot" : ""}">${L.pending ?? "—"}</dd></div>
      </dl>${state.me?.role === "admin" ? supportLine(L) : ""}`;
  }
  return `
    <article class="house ${cur ? "current" : ""}" data-house="${esc(h.id)}" tabindex="0" aria-label="افتح ${esc(h.farm || "")} · ${esc(h.house || h.name)}">
      <header><h3>${esc(h.house || h.name)}${cur ? ` <span class="tag">مفتوح الآن</span>` : ""}</h3><span class="pill ${tone}">${esc(label)}</span></header>
      ${h.kind === "sim" ? `<span class="tag warn">محاكاة</span>` : ""}
      ${body}
      <button class="btn ${cur ? "" : "primary"}" type="button" data-open="${esc(h.id)}">${cur ? "العودة إلى العنبر" : "افتح العنبر"}</button>
    </article>`;
}

// keep the farms page live while it is open
setInterval(() => {
  if (root && !root.hidden && document.visibilityState === "visible") { loadedAt = 0; ctx && ctx.rerender(); }
}, 30_000);

async function loadLive(houses) {
  await Promise.all(houses.filter(h => h.online).map(async h => {
    try {
      const get = p => fetch(`/farms/${encodeURIComponent(h.id)}${p}`, { cache: "no-store" }).then(r => r.ok ? r.json() : null);
      const admin = ctxState?.me?.role === "admin";
      const [readings, guidance, pending, health] = await Promise.all([get("/readings"), get("/guidance"),
        get("/approvals?status=pending"), admin ? get("/health") : null]);
      const rd = {};
      for (const [k, r] of Object.entries(readings || {})) rd[k] = r ? { ...r, time: new Date(r.ts * 1000), ok: Boolean(r.ok) } : null;
      live[h.id] = { readings: rd, guidance, pending: Array.isArray(pending) ? pending.length : null, health };
    } catch { /* stays "loading" */ }
  }));
  if (root && !root.hidden) ctx.rerender();
}
