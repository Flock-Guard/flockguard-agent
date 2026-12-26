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
import * as tasks from "./pages/tasks.js";
import * as flockPage from "./pages/flock.js";
import * as house from "./pages/house.js";
import * as settingsPage from "./pages/settings.js";
import * as impact from "./pages/impact.js";
import * as how from "./pages/how.js";
import { can, isWorker } from "./perm.js";
import { setHeaterLevels, setAbsentDevices, countAr, NOUN } from "./labels.js";
import { toast, confirmBox } from "./ui.js";
import * as portal from "./portal.js";
import { initialsOf } from "./initials.js";
import { maybeStartTour, startTour } from "./tour.js";

const REFRESH_MS = 30_000;
const HISTORY_HOURS = 48;               // today plus yesterday, for water comparisons and charts
const HISTORY_RELOAD_MS = 5 * 60_000;   // full history every 5 min; in between, add the latest reading
const PAGES = { overview, approvals, tasks, flock: flockPage, report: reportPage, impact, log, house, settings: settingsPage, how, farms: farmsPage, team, admin, account };
// pages that show one house's gateway data; the others work without a house
const HOUSE_PAGES = new Set(["overview", "approvals", "tasks", "flock", "report", "impact", "log", "house", "settings"]);
const HOUSE_RELOAD_MS = 10 * 60_000;   // the house profile changes rarely; saving updates it at once
const HEALTH_MS = 20_000;               // GET /health: each part of the system working or not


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
  actions: null,      // the latest actions (GET /actions): worker tasks are the ones with todo: true
  house: null,        // GET /house: {configured, sections, profile}; null until loaded or on an older gateway
  houseMissing: false, // the gateway has no /house (older): settings and the setup wizard are hidden
  updated: null,      // when the last refresh succeeded
  error: null,        // message if the last refresh failed
  health: null,       // GET /health; null until loaded, or on an older gateway (healthMissing)
  healthMissing: false,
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
    `${esc(state.me ? (f.house || f.name) : [f.name, f.house].filter(Boolean).join(" · "))}${f.online === false ? " · غير متصل" : ""}</option>`;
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
  // the farm and house as the owner named them; the note is for the team only (never «التوأم الرقمي» on screen)
  $("brandSub").textContent = [farm.farm || farm.name, farm.house].filter(Boolean).join(" · ");
  setTitle();
  const viewer = $("viewer");
  viewer.hidden = !farm.viewer_port || !state.health?.demo || isWorker(state);   // the 3D house is for demos only
  // The 3D viewer is served over plain HTTP on its own port, also when the dashboard is behind HTTPS.
  if (farm.viewer_port) viewer.href = `http://${location.hostname}:${farm.viewer_port}/`;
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
  if (name === "impact") return !isWorker(state) && (!state.me || ["owner", "admin"].includes(state.me.role));   // the portal gives the worker 404
  if (name === "approvals") return !isWorker(state);      // the worker never approves: no tab, no page
  if (name === "settings") return !isWorker(state);       // «الإعدادات» is the owner's page (also in the ?role=worker preview)
  if (name === "report" || name === "log" || name === "how") return !isWorker(state);   // reports and the agent's reasoning are the owner's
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

function setMore(open) {
  document.body.classList.toggle("more-open", open);
  $("moreBtn").setAttribute("aria-expanded", open);
}

function show(name) {
  setMore(false);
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
// «جولة سريعة» replays the first-visit tour from the home page
document.addEventListener("click", e => {
  if (!e.target.closest("[data-tour]")) return;
  document.querySelector(".more-sheet.open, .nav.open")?.classList.remove("open");
  if (currentPage() !== "overview") { location.hash = "#overview"; setTimeout(startTour, 700); } else startTour();
});

function render() {
  const name = currentPage();
  const el = $(`page-${name}`);
  if (HOUSE_PAGES.has(name) && state.me && !state.farm) {
    el.innerHTML = `<div class="placeholder">لا يوجد عنبر مفتوح لحسابك بعد.</div>`;
  } else {
    try { PAGES[name].render(el, state, ctx); if (name === "overview" && state.readings) maybeStartTour(); }
    catch (e) {                         // one page's bug must not freeze the menu, header and the other pages
      console.error(e);
      el.innerHTML = `<div class="placeholder">تعذّر عرض هذه الصفحة الآن. حدّث الصفحة، وإن تكرّر ذلك أخبر فريق FlockGuard.</div>`;
    }
  }
  renderChrome();
}

// net.lastGood is the phone's clock; ago() measures on the gateway's: move it over before comparing
const goodAt = net => new Date(api.serverNow().getTime() - (Date.now() - net.lastGood));

// the tab says where you are, with a count when approvals wait: «(2) الموافقات · مزرعتي · FlockGuard»
function setTitle() {
  const page = $("pageTitle")?.textContent?.trim();
  const place = state.farm && HOUSE_PAGES.has(currentPage()) ? (state.farm.farm || state.farm.name) : (state.me?.customer?.name || "");
  const n = !isWorker(state) ? (state.pending || []).length : 0;
  document.title = `${n ? `(${n}) ` : ""}${[page, place, "FlockGuard"].filter(Boolean).join(" · ")}`;
}

function renderChrome() {
  setTitle();
  const net = api.netState();
  const offline = !net.online;
  const live = $("live");
  live.classList.toggle("ok", !offline && !state.error && !!state.updated);
  live.classList.toggle("bad", offline || !!state.error);
  $("liveText").textContent = offline
    ? `غير متصل${net.lastGood ? ` · آخر تحديث ${ago(goodAt(net))}` : ""}`
    : state.error ? "غير متصل بالمدجنة"
    : state.updated ? (ago(state.updated) === "الآن" ? "مباشر · محدَّث الآن" : `مباشر · آخر تحديث ${ago(state.updated)}`) : "جارٍ الاتصال…";

  // the connection banner: on every page while there is no connection or something waits to be sent
  const banner = $("banner");
  banner.className = "banner";
  if (offline || net.outbox) {
    banner.classList.add("offline");
    const age = net.lastGood ? ` · تعرض آخر بيانات وصلت ${ago(goodAt(net))}` : ". سنحاول مجدداً كل 30 ثانية.";
    banner.innerHTML = (offline ? `لا اتصال بالمدجنة${esc(age)}` : "عاد الاتصال، جارٍ إرسال ما حُفظ على الجهاز…")
      + (net.outbox ? ` <span class="queued">بانتظار الإرسال: <span class="num">${net.outbox}</span></span>` : "");
    banner.hidden = false;
  } else if (backUntil > Date.now()) {
    banner.classList.add("back");
    banner.textContent = backText;
    banner.hidden = false;
  } else if (state.error && HOUSE_PAGES.has(currentPage())) {
    banner.textContent = state.farm
      ? `بوابة «${state.farm.name}» غير متصلة${state.error === api.OFFLINE ? "" : ` (${state.error})`}. سنحاول مجدداً كل 30 ثانية.`
      : `${state.error}. تأكّد أن جهاز المدجنة يعمل؛ سنحاول مجدداً كل 30 ثانية.`;
    banner.hidden = false;
  } else banner.hidden = true;
  renderHealth(offline);

  const g = state.guidance;
  if (!HOUSE_PAGES.has(currentPage())) {
    $("crumb").textContent = state.me?.role === "admin" ? "منصة FlockGuard · مدير المنصة"
      : [state.me?.customer?.name, state.me?.role_ar].filter(Boolean).join(" · ");
  } else if (state.me && state.farm) {
    $("crumb").textContent = [state.farm.farm, state.farm.house].filter(Boolean).join(" · ")
      + (g ? ` · عمر الفوج ${countAr(g.age_days, NOUN.day)} · الهدف ${num(g.target_temp_c)} °م` : "");
  } else $("crumb").textContent = g
    ? `عمر الفوج ${countAr(g.age_days, NOUN.day)} · الحرارة المطلوبة ${num(g.target_temp_c)} °م`
      + (g.target_source === "owner override" ? " (بأمر المالك)" : "")
    : "عمر الفوج: …";

  const n = state.pending.length;
  $("pendingBadge").hidden = n === 0;
  $("pendingBadge").textContent = n;
  const t = tasks.stillOpen(state).length;
  $("tasksBadge").hidden = t === 0;
  $("tasksBadge").textContent = t;
  $("moreBadge").hidden = !(state.house && state.house.configured === false && can(state, "house"));

  const sections = Object.values(state.readings);
  const h = offline ? null : state.health;
  const gwDown = offline || state.error;
  if (gwDown) setDot("sysGateway", "bad", "غير متصلة");
  else if (h && h.bus?.state === "down") setDot("sysGateway", "bad", "اللوحات مقطوعة");
  else setDot("sysGateway", state.updated ? "ok" : "", state.updated ? "متصلة" : "…");
  setDot("sysSections", sections.length ? "ok" : "", sections.length ? `${sections.filter(Boolean).length} / ${sections.length}` : "…");
  const faults = sections.filter(r => r && !r.ok).length;
  const rd = h?.readings?.state;
  if (rd === "stale" || rd === "none") setDot("sysSensors", "bad", "لا قراءات حديثة");
  else if (rd === "partial") setDot("sysSensors", "warn", "بعضها لا يرسل");
  else setDot("sysSensors", !sections.length ? "" : faults ? "bad" : "ok", !sections.length ? "…" : faults ? `${faults} عطل` : "سليمة");
  const [wCls, wText] = weatherDot(h?.weather, !!h?.demo);
  setDot("sysWeather", gwDown ? "" : wCls, gwDown ? "—" : wText);
  const [lCls, lText] = llmDot(h?.llm);
  setDot("sysLlm", gwDown ? "" : lCls, gwDown ? "—" : lText);

  // «إعادة العرض»: only on a demo gateway; behind the portal only for the platform admin,
  // with dev_server.py for everyone unless the page is read-only
  // «حالة النظام» is the team's checklist: only the platform admin sees it; everyone else gets the red line
  // above the page (the health strip) only when something is broken
  $("sysBox").hidden = state.me?.role !== "admin";

  const mayReset = !!(state.health?.demo) && (state.me ? state.me.role === "admin" : !state.readOnly);
  document.querySelectorAll("[data-reset]").forEach(b => { b.hidden = !mayReset; });
}

const SIM_WEATHER = new Set(["fixed", "simulation", "sim", "offline"]);

function weatherDot(w, demo) {
  if (!w) return ["", "…"];
  if (w.state === "offline_source" || SIM_WEATHER.has(w.source)) return ["ok", demo ? "طقس المحاكاة" : "يعمل"];
  return { ok: ["ok", "يعمل"], stale: ["warn", "آخر توقعات"], down: ["bad", "متعذّر"] }[w.state] || ["", "لم يُجلب بعد"];
}

function llmDot(l) {
  if (!l) return ["", "…"];
  return { ok: ["ok", "يعمل"], down: ["bad", "متوقف"], off: ["", "غير مفعّل"] }[l.state] || ["", "لم يُستعمل بعد"];
}

// ---------- the health strip: one line per part that is not working, only on house pages ----------
const LLM_WHY = {
  credit: "انتهى رصيد الخدمة",
  key: "مفتاح الخدمة غير صحيح",
  network: "لا إنترنت للوصول إليه",
  other: "تعذّر الوصول إليه",
};

function healthProblems(h) {
  const out = [];   // [{text, bad}]
  if (h.bus?.state === "down") out.push({ text: "انقطع الاتصال بلوحات العنبر.", bad: true });
  const r = h.readings || {};
  if (r.state === "stale" || r.state === "none") {
    const age = typeof r.newest_s === "number" ? ` (آخرها قبل ${Math.max(1, Math.round(r.newest_s / 60))} د)` : "";
    out.push({ text: `لا قراءات حديثة من الحساسات${age}. لا تُرسل أوامر للأجهزة حتى تعود.`, bad: true });
  } else if (r.state === "partial") {
    out.push({ text: "بعض الأقسام لا ترسل قراءات.", bad: false });
  }
  const l = h.llm || {};
  if (l.state === "down") {
    out.push({ text: `المساعد متوقف: ${LLM_WHY[l.kind] || LLM_WHY.other}. التحكم بالحرارة والإنذارات شغّال كالمعتاد.`, bad: false });
  }
  const w = h.weather || {};
  if (!(w.state === "offline_source" || SIM_WEATHER.has(w.source))) {
    if (w.state === "stale") out.push({ text: "لا إنترنت للطقس: يستعمل المساعد آخر توقعات وصلت.", bad: false });
    else if (w.state === "down") out.push({ text: "تعذّر جلب الطقس.", bad: false });
  }
  return out;
}

function renderHealth(offline) {
  const strip = $("healthStrip");
  const h = state.health;
  // without a connection the banner says it all; an older gateway (no /health) shows nothing
  const list = !offline && h && HOUSE_PAGES.has(currentPage()) ? healthProblems(h) : [];
  strip.hidden = !list.length;
  strip.classList.toggle("bad", list.some(p => p.bad));
  strip.innerHTML = list.map(p => `<p>${esc(p.text)}</p>`).join("");
}

async function loadHealth() {
  if (state.healthMissing || (state.me && !state.farm)) return;
  try {
    const h = await api.getHealth();
    if (h) state.health = h; else { state.healthMissing = true; state.health = null; }
  } catch { /* no connection: the banner covers it; keep the last answer for the sidebar */ }
  renderFarms();          // the 3D link shows only on a demo
  renderChrome();
  if (currentPage() === "overview") render();   // the assistant's state shows before anyone types
}

// a short note when the connection comes back
let backUntil = 0, backText = "";
function showBack(text) {
  backText = text;
  backUntil = Date.now() + 6000;
  renderChrome();
  setTimeout(renderChrome, 6100);
}

window.addEventListener("fg-net", e => {
  if (e.detail.online) {
    if (!e.detail.outbox) showBack("عاد الاتصال.");
    refresh();
    loadHealth();
  } else renderChrome();
});
window.addEventListener("fg-outbox", e => {
  const { count, sent = 0, dropped = 0 } = e.detail;
  if (!count && (sent || dropped)) {
    showBack(dropped ? `عاد الاتصال وأُرسل ما حُفظ على الجهاز. لم يقبل النظام ${dropped} منها (ربما سُجّلت من قبل).`
      : "عاد الاتصال، أُرسل كل شيء.");
    refresh();
  } else renderChrome();
  if (currentPage() === "tasks") render();     // a «تم» that waited is no longer greyed
});

async function resetDemo() {
  setMore(false);
  const ok = await confirmBox({
    title: "إعادة العرض لبدايته؟",
    text: "تُغلق الموافقات والمهام المفتوحة، ويعود العنبر المحاكى إلى حالته الأولى. السجل يبقى.",
    ok: "أعد العرض", danger: true,
  });
  if (!ok) return;
  try {
    const r = await api.resetDemo();
    toast(`أُعيد العرض لبدايته · موافقات أُغلقت: ${r?.approvals ?? 0} · مهام أُغلقت: ${r?.tasks ?? 0}`
      + (r?.sim_reset ? " · عاد العنبر المحاكى لحالته الأولى" : ""), "ok");
  } catch (err) {
    toast(err.message, "crit");
  }
  refresh();
  loadHealth();
}
document.querySelectorAll("[data-reset]").forEach(b => b.addEventListener("click", resetDemo));

function setDot(id, cls, text) {
  const el = $(id);
  el.className = `dot-label ${cls}`;
  el.textContent = text;
}

let refreshSeq = 0;
async function refresh() {
  if (state.me && !state.farm) { render(); return; }   // nothing to poll
  const my = ++refreshSeq;            // a slower, older refresh never overwrites a newer one
  if (state.farms) refreshFarms();   // online / offline in the farm list; doesn't hold up the readings
  try {
    // Each approval carries its action, so the approvals page needs no /actions
    // (whose last-50 limit could hide what a request is about).
    const [readings, guidance, pending, approvals, water, actions] = await Promise.all([
      api.getReadings(),
      api.getGuidance(),
      api.getApprovals("pending"),
      api.getApprovals(),
      api.getWater().catch(err => { if (err.status === 0) throw err; return null; }),
      api.getActions().catch(err => { if (err.status === 0) throw err; return state.actions; }),
    ]);
    await updateHistory(readings).catch(() => {});   // charts can wait; the readings must still show
    if (my !== refreshSeq) return;
    // without a connection the answers are the phone's last copies: say so and keep their age
    const net = api.netState();
    Object.assign(state, { readings, guidance, pending, approvals, water, actions,
      updated: net.online ? api.serverNow() : (net.lastGood ? goodAt(net) : state.updated),
      error: net.online ? null : api.OFFLINE });
    await loadHouse();
  } catch (err) {
    if (my !== refreshSeq) return;
    state.error = err.message;
  }
  render();
  // the camera comes after: on a slow connection it must never hold up the temperatures
  if (!state.error && await loadCamera(my) && currentPage() === "overview") render();
}

let houseLoaded = 0, wizardOffered = false;

async function loadHouse() {
  if (state.houseMissing || Date.now() - houseLoaded < HOUSE_RELOAD_MS) return;
  try {
    const h = await api.getHouse();
    houseLoaded = Date.now();
    if (h) state.house = h; else state.houseMissing = true;
    setHeaterLevels(h?.profile?.heating?.levels);       // «الدفاية إلى المستوى 2» or «تشغيل الدفاية»
    setAbsentDevices(h?.profile);
  } catch { /* try again on the next refresh */ }
  // First sign-in of an owner whose house was never set up: the short wizard, once per visit.
  if (!wizardOffered && state.me && state.house && state.house.configured === false && can(state, "house")
      && HOUSE_PAGES.has(currentPage()) && !house.skipped(state)) {
    wizardOffered = true;
    house.openWizard(state, ctx);
  }
}

// The top-view camera (camera branch): only when the gateway has one; a gateway without /camera is asked once.
// True when there is something new to draw; an answer that arrives after a newer refresh began is dropped.
async function loadCamera(my) {
  if (state.cameraMissing) return false;
  try {
    const c = await api.getCamera();
    if (!c) { state.cameraMissing = true; state.camera = null; return false; }
    if (!c.enabled) {
      const was = !!state.camera?.enabled;
      if (my === refreshSeq) state.camera = c;
      return was && my === refreshSeq;
    }
    const ids = Object.keys(c.sections || {}).filter(s => c.sections[s].frames);
    const frames = await Promise.allSettled(ids.map(s => api.getCameraFrame(s)));
    if (my !== refreshSeq) return false;
    state.camera = c;                      // the words and the drawing change together
    state.cameraFrames = Object.fromEntries(ids.map((s, i) => [s, frames[i].status === "fulfilled" ? frames[i].value : null]));
    return true;
  } catch { return false; /* keep the last one; try again on the next refresh */ }
}

let historyLoaded = 0;

async function updateHistory(readings) {
  const sections = Object.keys(readings);
  if (Date.now() - historyLoaded > HISTORY_RELOAD_MS || sections.some(s => !state.history[s])) {
    // one section that fails (offline, too big to keep, an error) keeps its old list
    const lists = await Promise.allSettled(sections.map(s => api.getHistory(s, HISTORY_HOURS)));
    sections.forEach((s, i) => { state.history[s] = lists[i].status === "fulfilled" ? lists[i].value : (state.history[s] || []); });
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
// phone: the bottom bar holds the four daily pages; «المزيد» opens the rest
$("moreBtn").addEventListener("click", () => setMore(!document.body.classList.contains("more-open")));
$("navMore").addEventListener("click", e => { if (e.target.closest("a")) setMore(false); });
document.addEventListener("keydown", e => { if (e.key === "Escape") setMore(false); });
document.addEventListener("click", e => {
  if (document.body.classList.contains("more-open") && !e.target.closest(".sidebar")) setMore(false);
});
// a tab in the background doesn't poll (and doesn't keep the assistant "watched"); it catches up when shown
setInterval(() => { if (!document.hidden) refresh(); }, REFRESH_MS);
setInterval(() => { if (!document.hidden) loadHealth(); }, HEALTH_MS);
document.addEventListener("visibilitychange", () => { if (!document.hidden) { refresh(); loadHealth(); } });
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
  if (me.role === "admin") {                      // new account requests wait in «الإدارة»
    portal.call("GET", "/api/admin/requests").then(rows => {
      const n = (rows || []).filter(r => r.status === "pending").length;
      $("reqBadge").hidden = !n; $("reqBadge").textContent = n;
    }).catch(() => {});
  }
  $("meRole").textContent = [me.role_ar, me.customer?.name].filter(Boolean).join(" · ");
  setupMeMenu(me);
  document.querySelectorAll("[data-portal]").forEach(a => { a.hidden = false; });
  document.querySelectorAll("[data-role]").forEach(a => { a.hidden = a.dataset.role !== me.role; });
  document.querySelectorAll("[data-boss]").forEach(a => { a.hidden = !["owner", "admin"].includes(me.role); });
  document.querySelectorAll("#logout, [data-logout]").forEach(b => b.addEventListener("click", async () => {
    // entries logged without a connection must not vanish on sign-out: send them first, or ask
    await api.flushOutbox().catch(() => {});
    const left = api.pending().length;
    if (left && !await confirmBox({ title: "قيود لم تُرسل بعد",
      text: `${countAr(left, NOUN.record)} على هذا الجهاز لم تصل إلى المدجنة (لا اتصال). إن خرجت الآن ستُحذف.`,
      ok: "اخرج واحذفها", cancel: "ابقَ حتى تُرسل", danger: true })) return;
    try { await portal.logout(); } finally { api.clearCache(); location.href = "login.html"; }
  }));
}

// the look: soft cards for the things people act on or read as one unit (default), ?look=open = no cards; kept on this device
{
  const q = new URLSearchParams(location.search).get("look");
  if (q === "mixed" || q === "open") localStorage.setItem("fg-look", q);
  if (localStorage.getItem("fg-look") !== "open") document.body.classList.add("look-mixed");   // the default look
}

// the worker's screen (also the ?role=worker preview without a portal): no approvals, no impact
if (isWorker(state)) {
  document.body.classList.add("role-worker");
  document.querySelectorAll('[data-page="approvals"], [data-page="impact"], [data-boss]').forEach(a => { a.hidden = true; });
}

await chooseFarm();
show(currentPage());
refresh();
loadHealth();

// for the browser console while developing: fg.api.getEvents(), fg.state, …
window.fg = { api, state, refresh, portal };

watchBidi();   // numbers with units and English names keep their order inside Arabic lines

// ---------- the account icon in the header: initials, and a small menu ----------

function setupMeMenu(me) {
  const box = $("meMenu"), btn = $("meBtn"), pop = $("mePop");
  box.hidden = false;
  const paint = who => {
    $("meInitials").textContent = $("mePopInitials").textContent = initialsOf(who.name);
    $("mePopName").textContent = who.name;
    $("mePopRole").textContent = [who.role_ar, who.customer?.name].filter(Boolean).join(" · ");
  };
  paint(me);
  window.addEventListener("fg:me", e => { paint(e.detail); $("meName").textContent = e.detail.name; });
  const open = on => { pop.hidden = !on; btn.setAttribute("aria-expanded", String(on)); if (on) pop.querySelector("a:not([hidden]), button")?.focus(); };
  btn.addEventListener("click", e => { e.stopPropagation(); open(pop.hidden); });
  pop.addEventListener("click", e => { if (e.target.closest("a")) open(false); });
  document.addEventListener("click", e => { if (!pop.hidden && !box.contains(e.target)) open(false); });
  document.addEventListener("keydown", e => { if (e.key === "Escape" && !pop.hidden) { open(false); btn.focus(); } });
}
