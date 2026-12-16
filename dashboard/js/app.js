// App shell: farm choice (#54), page switching (by URL hash), polling the
// gateway every 30 s, and the connection status. Each page lives in js/pages/ and gets the shared state.

import * as api from "./api.js";
import { watchBidi } from "./bidi.js";
import { ago, esc, num } from "./format.js";
import * as overview from "./pages/overview.js";
import * as approvals from "./pages/approvals.js";
import * as log from "./pages/log.js";
import * as farmsPage from "./pages/farms.js";
import * as team from "./pages/team.js";
import * as admin from "./pages/admin.js";
import * as account from "./pages/account.js";
import * as reportPage from "./pages/report.js";
import * as portal from "./portal.js";

const REFRESH_MS = 30_000;
const HISTORY_HOURS = 48;               // today plus yesterday, for water comparisons and charts
const HISTORY_RELOAD_MS = 5 * 60_000;   // full history every 5 min; in between, add the latest reading
const PAGES = { overview, approvals, log, report: reportPage, farms: farmsPage, team, admin, account };
// pages that show one house's gateway data; the others work without a house
const HOUSE_PAGES = new Set(["overview", "approvals", "log", "report"]);

const FARM_KIND = { real: "مزرعة حقيقية", sim: "محاكاة" };

const state = {
  me: null,           // the signed-in person behind the portal, or null without a portal (dev_server.py)
  farms: null,        // [{id, name, kind, note, viewer_port, online}], or null with a single gateway
  farm: null,         // the farm shown, one of state.farms
  readOnly: false,    // the server in front of the dashboard refuses approvals and goals
  readings: {},       // latest reading per section
  history: {},        // readings per section, oldest first, last HISTORY_HOURS hours
  guidance: null,     // targets and limits for the flock's age
  water: null,        // per section, from GET /water (null if the gateway has no /water)
  pending: [],        // pending approvals
  approvals: [],      // the latest 50 approvals, newest first, any status
  updated: null,      // when the last refresh succeeded
  error: null,        // message if the last refresh failed
};

const $ = id => document.getElementById(id);

// ---------- farms ----------
// The farm is in the address (?farm=sim) so a link opens the same farm. Changing
// farm reloads the page: every page and chart starts clean, with no data mixed
// between farms.
// localStorage throws in some browsers (private mode, storage blocked); the
// remembered farm is a convenience, so a failure is ignored.
const remembered = {
  get() { try { return localStorage.getItem("fg.farm"); } catch { return null; } },
  set(id) { try { localStorage.setItem("fg.farm", id); } catch { /* not remembered */ } },
};

async function chooseFarm() {
  let farms = await api.getFarms();
  if (state.me && !farms) {          // the portal with no house for this person yet
    state.farms = [];
    state.readOnly = true;
    $("farmPick").hidden = true;
    return;
  }
  state.readOnly = Boolean(farms && farms[0].read_only);   // the server in front refuses writes
  if (!farms) return;   // the gateway serves the page itself: no farms, paths stay as they are
  state.farms = farms;
  const asked = new URLSearchParams(location.search).get("farm") || remembered.get();
  // Without a choice: the real mock-up if it is up, else any farm that is up, so
  // the page does not open on a farm that is offline.
  state.farm = state.farms.find(f => f.id === asked)
    || state.farms.find(f => f.kind === "real" && f.online)
    || state.farms.find(f => f.online)
    || state.farms[0];
  remembered.set(state.farm.id);
  api.setFarm(state.farm.id);

  // One farm (e.g. sim/twin/run_local.py): its name and 3D viewer link, no picker.
  const several = farms.length > 1;
  $("farmPick").hidden = false;
  $("farm").hidden = !several;
  document.querySelector('label[for="farm"]').hidden = !several;
  document.querySelector('label[for="farm"]').textContent = state.me ? "العنبر" : "المزرعة";
  $("farm").addEventListener("change", e => openHouse(e.target.value, location.hash));
  renderFarms();
}

function renderFarms() {
  if (!state.farms) return;
  const opt = f => `<option value="${esc(f.id)}"${f.id === state.farm.id ? " selected" : ""}>` +
    `${esc(state.me ? (f.house || f.name) : f.name)} · ${FARM_KIND[f.kind] || esc(f.kind || "")}${f.online === false ? " · غير متصلة" : ""}</option>`;
  if (state.me) {                    // behind the portal: houses grouped by farm (and customer for the admin)
    const groups = new Map();
    for (const f of state.farms) {
      const g = [f.customer, f.farm].filter(Boolean).join(" · ");
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push(f);
    }
    $("farm").innerHTML = [...groups.entries()].map(([g, list]) => `<optgroup label="${esc(g)}">${list.map(opt).join("")}</optgroup>`).join("");
  } else {
    $("farm").innerHTML = state.farms.map(opt).join("");
  }
  const farm = state.farm;
  $("brandSub").textContent = [farm.name, farm.note].filter(Boolean).join(" · ");
  document.title = `${farm.name} · لوحة تحكم FlockGuard`;
  const viewer = $("viewer");
  viewer.hidden = !farm.viewer_port;
  if (farm.viewer_port) viewer.href = `${location.protocol}//${location.hostname}:${farm.viewer_port}/`;
}

async function refreshFarms() {
  const farms = await api.getFarms();
  if (!farms) return;
  state.farms = farms;
  state.farm = farms.find(f => f.id === state.farm.id) || state.farm;
  renderFarms();
}

function currentPage() {
  const name = location.hash.slice(1).split("/")[0];
  if (PAGES[name] && allowed(name)) return name;
  // behind the portal, people with several houses (and the admin) start on «المزارع»
  if (state.me && (state.me.role === "admin" || (state.farms || []).length !== 1)) return "farms";
  return "overview";
}

function allowed(name) {
  if (name === "team") return state.me?.role === "owner";
  if (name === "admin") return state.me?.role === "admin";
  if (name === "farms" || name === "account") return !!state.me;
  return true;
}

/** Show another house: the whole page starts clean on it (no data mixed between houses). */
function openHouse(id, hash = "#overview") {
  const url = new URL(location.href);
  url.searchParams.set("farm", id);
  url.hash = hash && !/^#(farms|admin|team|account)/.test(hash) ? hash : "#overview";
  location.href = url.href;
}

function show(name) {
  for (const key of Object.keys(PAGES)) {
    $(`page-${key}`).hidden = key !== name;
  }
  document.querySelectorAll(".nav a").forEach(a => a.classList.toggle("active", a.dataset.page === name));
  $("pageTitle").textContent = $(`page-${name}`).dataset.title;
  // account pages (farms, team, admin, my account) are not about one house: no house tools there
  document.body.classList.toggle("account-page", !HOUSE_PAGES.has(name));
  $("allFarms").hidden = !(state.me && HOUSE_PAGES.has(name) && (state.farms || []).length > 1);
  if (state.me) $("brandSub").textContent = !HOUSE_PAGES.has(name)
    ? (state.me.customer?.name || "منصة FlockGuard")
    : state.farm ? [state.farm.farm, state.farm.house].filter(Boolean).join(" · ") : "";
  render();
}

// Passed to every page: lets a page ask for an immediate refresh (after approving, say).
const ctx = { refresh: () => refresh(), rerender: () => render(), openHouse };

function render() {
  const name = currentPage();
  const el = $(`page-${name}`);
  if (HOUSE_PAGES.has(name) && state.me && !state.farm) {
    el.innerHTML = `<div class="placeholder">لا يوجد عنبر مفتوح لحسابك بعد.</div>`;
  } else {
    PAGES[name].render(el, state, ctx);
  }
  renderChrome();
}

function renderChrome() {
  const live = $("live");
  live.classList.toggle("ok", !state.error && !!state.updated);
  live.classList.toggle("bad", !!state.error);
  $("liveText").textContent = state.error
    ? "غير متصل بالبوابة"
    : state.updated ? `مباشر · آخر تحديث ${ago(state.updated)}` : "جارٍ الاتصال…";

  const banner = $("banner");
  banner.hidden = !state.error || !HOUSE_PAGES.has(currentPage());
  if (state.error) banner.textContent = state.farm
    ? `بوابة «${state.farm.name}» غير متصلة${state.error === api.OFFLINE ? "" : ` (${state.error})`}. سنحاول مجدداً كل 30 ثانية.`
    : `${state.error}. تأكد أن البوابة تعمل؛ سنحاول مجدداً كل 30 ثانية.`;

  const g = state.guidance;
  if (!HOUSE_PAGES.has(currentPage())) {
    $("crumb").textContent = state.me?.role === "admin" ? "منصة FlockGuard · مدير المنصة"
      : [state.me?.customer?.name, state.me?.role_ar].filter(Boolean).join(" · ");
  } else if (state.me && state.farm) {
    $("crumb").textContent = [state.farm.farm, state.farm.house].filter(Boolean).join(" · ")
      + (g ? ` · عمر الفوج ${num(g.age_days, 0)} يوم · الهدف ${num(g.target_temp_c)} °م` : "");
  } else $("crumb").textContent = g
    ? `عمر الفوج: ${num(g.age_days, 0)} يوم · الحرارة المستهدفة ${num(g.target_temp_c)} °م`
      + (g.target_source === "owner override" ? " (بأمر المالك)" : "")
    : "عمر الفوج: …";

  const n = state.pending.length;
  $("pendingBadge").hidden = n === 0;
  $("pendingBadge").textContent = n;

  const sections = Object.values(state.readings);
  setDot("sysGateway", state.error ? "bad" : state.updated ? "ok" : "", state.error ? "غير متصلة" : state.updated ? "متصلة" : "…");
  setDot("sysSections", sections.length ? "ok" : "", sections.length ? `${sections.filter(Boolean).length} / ${sections.length}` : "…");
  const faults = sections.filter(r => r && !r.ok).length;
  setDot("sysSensors", !sections.length ? "" : faults ? "bad" : "ok", !sections.length ? "…" : faults ? `${faults} عطل` : "سليمة");
}

function setDot(id, cls, text) {
  const el = $(id);
  el.className = `dot-label ${cls}`;
  el.textContent = text;
}

async function refresh() {
  if (state.me && !state.farm) { render(); return; }   // nothing to poll
  if (state.farms) refreshFarms();   // online / offline in the farm list; doesn't hold up the readings
  try {
    // Each approval carries its action, so the approvals page needs no /actions
    // (whose last-50 limit could hide what a request is about).
    const [readings, guidance, pending, approvals, water] = await Promise.all([
      api.getReadings(),
      api.getGuidance(),
      api.getApprovals("pending"),
      api.getApprovals(),
      api.getWater().catch(err => { if (err.status === 0) throw err; return null; }),
    ]);
    await updateHistory(readings);
    Object.assign(state, { readings, guidance, pending, approvals, water, updated: api.serverNow(), error: null });
  } catch (err) {
    state.error = err.message;
  }
  render();
}

let historyLoaded = 0;

async function updateHistory(readings) {
  const sections = Object.keys(readings);
  if (Date.now() - historyLoaded > HISTORY_RELOAD_MS || sections.some(s => !state.history[s])) {
    const lists = await Promise.all(sections.map(s => api.getHistory(s, HISTORY_HOURS)));
    sections.forEach((s, i) => { state.history[s] = lists[i]; });
    historyLoaded = Date.now();
    return;
  }
  const cutoff = api.serverNow().getTime() - HISTORY_HOURS * 3600_000;
  for (const s of sections) {
    const list = state.history[s];
    const r = readings[s];
    if (r && (!list.length || r.ts > list[list.length - 1].ts)) list.push(r);
    while (list.length && list[0].time < cutoff) list.shift();
  }
}

window.addEventListener("hashchange", () => show(currentPage()));
setInterval(refresh, REFRESH_MS);
setInterval(renderChrome, 5_000);   // keeps "آخر تحديث قبل …" ticking between refreshes

// ---------- the portal: who is signed in ----------
const me = await portal.me();
if (me === null) {
  location.href = "login.html?next=" + encodeURIComponent(location.search + location.hash);
  await new Promise(() => {});        // the page is leaving
}
if (me) {
  state.me = me;
  document.body.dataset.portal = "1";
  $("account").hidden = false;
  $("meName").textContent = me.name;
  $("meRole").textContent = [me.role_ar, me.customer?.name].filter(Boolean).join(" · ");
  document.querySelectorAll("[data-portal]").forEach(a => { a.hidden = false; });
  document.querySelectorAll("[data-role]").forEach(a => { a.hidden = a.dataset.role !== me.role; });
  $("logout").addEventListener("click", async () => {
    try { await portal.logout(); } finally { location.href = "login.html"; }
  });
}

await chooseFarm();
show(currentPage());
refresh();

// for the browser console while developing: fg.api.getEvents(), fg.state, …
window.fg = { api, state, refresh, portal };

watchBidi();   // numbers with units and English names keep their order inside Arabic lines
