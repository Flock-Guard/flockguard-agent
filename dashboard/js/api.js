// Gateway API client. Every request the dashboard makes goes through here.
// The contract is docs/contracts.md (section 2). Requests use paths on the same
// origin: the gateway serves the dashboard on the Pi, and dev_server.py forwards
// them to the gateway while developing.
//
// Several farms (#54): dev_server.py --farms lists them at /farms and forwards
// /farms/<id>/... to that farm's gateway. setFarm() puts every later request on
// one farm. When the gateway serves the dashboard itself there is no /farms and
// the paths stay as they are.

let BASE = "";
export const OFFLINE = "لا اتصال بالمدجنة";

/** Farms behind this dashboard: [{id, name, kind: "real"|"sim", note, viewer_port, online}],
 *  or null when there is only the one gateway that serves the page. */
export async function getFarms() {
  let res, list;
  try {
    ({ res, data: list } = await send("GET", "/farms", undefined, TIMEOUT_MS.GET));
  } catch {
    // no connection to the server in front: the last list this phone saw keeps the page on the same house
    const kept = cacheGet("/farms");
    if (kept) setOnline(false);
    return kept ? kept.data : null;
  }
  if (!res.ok) return null;
  if (!(Array.isArray(list) && list.length)) return null;
  cachePut("/farms", list);
  return list;
}

/** The path prefix of the farm shown ("" with a single gateway). */
export function base() { return BASE; }

/** Send every following request to this farm's gateway. */
export function setFarm(id) {
  BASE = id ? `/farms/${encodeURIComponent(id)}` : "";
}

// The Pi's clock decides when a reading is old and when an approval expires, and
// a phone's clock can be minutes off it (the Pi may have no internet for NTP).
// Every response carries the gateway's Date header; keep the difference and use
// serverNow() wherever the dashboard compares a time from the gateway with "now".
let serverOffsetMs = 0;

/** "Now" on the gateway's clock, as a Date. */
export function serverNow() {
  return new Date(Date.now() + serverOffsetMs);
}

// The farm's time zone, as minutes from UTC, from GET /health (null until known: then the phone's own).
let farmOffsetMin = null;
export function farmOffset() { return farmOffsetMin; }
export function setFarmOffset(min) { if (Number.isFinite(min)) farmOffsetMin = min; }

function noteServerDate(res, sentAt) {
  const d = Date.parse(res.headers.get("Date") || "");
  if (Number.isNaN(d)) return;
  // The header has whole seconds; ignore differences a round trip can explain.
  const local = (sentAt + Date.now()) / 2;
  const off = d + 500 - local;
  if (Math.abs(off - serverOffsetMs) > 1500) serverOffsetMs = Math.abs(off) < 1500 ? 0 : off;
}

// ---------- weak network (the final is judged in a hall with a weak network) ----------
// Every request has a time limit, so a page never hangs on a dead connection; a timeout counts
// as "no connection". After each successful GET the answer is kept on the phone (localStorage,
// "fg-cache:<path>"), and when the gateway can't be reached the page shows that copy and says
// how old it is. The worker's entries (the flock log and «تم» on a task) wait in an outbox on
// the phone and go out in order when the connection is back. Approvals, goals, house settings
// and deletes never wait: they need the gateway now, so they fail with a clear message.
const TIMEOUT_MS = { GET: 12_000, POST: 20_000 };
const GOAL_TIMEOUT_MS = 200_000;          // the agent thinks for a while; longer than the portal's 180 s, so the portal answers first
const CACHE_PREFIX = "fg-cache:";
const CACHE_MAX_CHARS = 300_000;          // big answers (two days of history) are not kept
const OUTBOX_KEY = "fg-outbox";
const RETRY_MS = 30_000;
export const OFFLINE_RETRY = "لا يوجد اتصال، حاول مرة أخرى";

const net = { online: true, since: null, lastGood: null };

function store() { try { return window.localStorage; } catch { return null; } }

/** {online, since (ms, when the connection was lost), lastGood (ms, the newest data shown), outbox (count)} */
export function netState() {
  return { ...net, outbox: outbox().length };
}

function setOnline(online, dataTime) {
  if (dataTime && (!net.lastGood || dataTime > net.lastGood)) net.lastGood = dataTime;
  if (online === net.online) return;
  net.online = online;
  net.since = online ? null : Date.now();
  window.dispatchEvent(new CustomEvent("fg-net", { detail: netState() }));
}

function cacheGet(key) {
  try {
    const v = JSON.parse(store()?.getItem(CACHE_PREFIX + key) || "null");
    return v && typeof v.t === "number" ? v : null;
  } catch { return null; }
}

function cachePut(key, data) {
  const st = store();
  if (!st) return;
  try {
    const text = JSON.stringify({ t: Date.now(), data });
    if (text.length > CACHE_MAX_CHARS) { st.removeItem(CACHE_PREFIX + key); return; }
    st.setItem(CACHE_PREFIX + key, text);
  } catch { /* the phone's storage is full: the page just has no copy */ }
}

/** Forget every kept answer and the outbox (on sign-out: another person may use this phone). */
export function clearCache() {
  const st = store();
  if (!st) return;
  try {
    for (const k of Object.keys(st)) if (k.startsWith(CACHE_PREFIX)) st.removeItem(k);
    st.removeItem(OUTBOX_KEY);
  } catch { /* nothing kept */ }
}

/** One fetch with a time limit. Resolves {res, data}; throws ApiError(0) when the gateway can't be reached. */
async function send(method, url, body, timeoutMs) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  const opts = { method, cache: "no-store", headers: {}, signal: ctl.signal };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const offline = () => new ApiError(0, method === "GET" ? OFFLINE : OFFLINE_RETRY);
  const sentAt = Date.now();
  let res, text;
  try {
    res = await fetch(url, opts);
    text = await res.text();
  } catch {
    throw offline();             // no network, or the time limit passed
  } finally {
    clearTimeout(timer);
  }
  if (res.status === 502 || res.status === 504) throw offline();   // the server in front could not reach the gateway
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  noteServerDate(res, sentAt);
  return { res, data };
}

/** The gateway's (or the portal's) Arabic reason, when it sent one as text. */
function detailOf(data) {
  const d = data && typeof data === "object" ? data.detail : null;
  return typeof d === "string" && /[\u0600-\u06FF]/.test(d) ? d : "";
}

function failure(res, data) {
  const detail = detailOf(data);
  if (res.status === 401 || res.status === 403) {
    // The gateway has FG_API_TOKEN set and this page may not write (or the proxy is read-only).
    return new ApiError(res.status, detail || "لا تملك صلاحية لهذا من هنا", detail);
  }
  // never English or "HTTP 500" in front of a farmer: the gateway's Arabic text, or a plain Arabic line by status
  const raw = data && typeof data.detail === "string" && /[\u0600-\u06FF]/.test(data.detail) ? data.detail : null;
  const plain = res.status === 404 ? "غير موجود (ربما حُذف أو انتهى)" : res.status === 409 ? "تغيّر هذا للتو، حدّث الصفحة"
    : res.status === 422 || res.status === 400 ? "تحقّق من القيم المكتوبة" : res.status === 429 ? "طلبات كثيرة، انتظر قليلاً"
    : res.status >= 500 ? `خطأ في جهاز المدجنة (${res.status})، حاول بعد قليل` : `تعذّر الطلب (${res.status})`;
  return new ApiError(res.status, detail || raw || plain, detail);
}

async function request(method, path, body, { queue } = {}) {
  const url = BASE + path;
  const timeout = path === "/goals" ? GOAL_TIMEOUT_MS : TIMEOUT_MS[method] || TIMEOUT_MS.POST;
  let res, data;
  try {
    ({ res, data } = await send(method, url, body, timeout));
  } catch (err) {
    setOnline(false);
    if (method === "GET") {
      const kept = cacheGet(url);
      if (kept) { net.lastGood = net.lastGood || kept.t; return kept.data; }   // the last copy that came, marked old by netState()
    } else if (queue) {
      addToOutbox({ method, path: url, body, t: Date.now(), label_ar: queue });
      return { queued: true };
    }
    throw err;
  }
  setOnline(true, Date.now());
  // Behind the portal a 401 means "sign in again" only when the portal itself says the SESSION ended
  // (header X-FG-Session: none); a 401/403 the gateway sends back through the portal is an error to show.
  if (res.status === 401 && document.body.dataset.portal === "1" && res.headers.get("X-FG-Session") === "none") {
    location.href = "login.html?expired=1&next=" + encodeURIComponent(location.search + location.hash);
    await new Promise(() => {});        // the page is leaving: keep the form as it is until then
  }
  if (!res.ok) throw failure(res, data);
  if (method === "GET") cachePut(url, data);
  if (outbox().length) setTimeout(flushOutbox, 0);
  return data;
}

// ---------- the outbox: the worker's entries made without a connection ----------
function outbox() {
  try {
    const list = JSON.parse(store()?.getItem(OUTBOX_KEY) || "[]");
    return Array.isArray(list) ? list : [];
  } catch { return []; }
}

function saveOutbox(list) {
  try { store()?.setItem(OUTBOX_KEY, JSON.stringify(list)); } catch { /* full: kept in memory only until reload */ }
}

function outboxEvent(extra = {}) {
  window.dispatchEvent(new CustomEvent("fg-outbox", { detail: { count: outbox().length, ...extra } }));
}

function addToOutbox(item) {
  const list = outbox();
  list.push(item);
  saveOutbox(list);
  outboxEvent();
}

/** What waits to be sent: [{method, path, body, t, label_ar}], oldest first. */
export function pending() {
  return outbox();
}

let flushing = false;

/** Send what waits, oldest first. Stops at the first item that still can't get through. */
export async function flushOutbox() {
  if (flushing || !outbox().length) return;
  // two tabs (the installed app and a browser tab) must not send the same entry twice
  if (navigator.locks && !flushOutbox.locked) {
    return navigator.locks.request("fg-outbox", { ifAvailable: true }, async lock => {
      if (!lock) return;
      flushOutbox.locked = true;
      try { await flushOutbox(); } finally { flushOutbox.locked = false; }
    });
  }
  flushing = true;
  let sent = 0, dropped = 0;
  try {
    for (;;) {
      const list = outbox();
      if (!list.length) break;
      const item = list[0];
      let res;
      try {
        ({ res } = await send(item.method, item.path, item.body, TIMEOUT_MS.POST));
      } catch {
        setOnline(false);
        break;                                   // still no connection: keep it, try later
      }
      setOnline(true, Date.now());
      if (res.status === 401 || (res.status >= 500)) break;   // signed out, or the gateway failed: keep it
      if (res.ok) sent++; else dropped++;        // 409 on «تم»: someone already confirmed it; 4xx: refused
      // remove THIS item (another tab may have changed the list meanwhile), never "the first one"
      saveOutbox(outbox().filter(x => !(x.t === item.t && x.path === item.path && x.method === item.method)));
    }
  } finally {
    flushing = false;
  }
  if (sent || dropped) outboxEvent({ sent, dropped });
}

window.addEventListener("online", () => flushOutbox());
setInterval(flushOutbox, RETRY_MS);

export class ApiError extends Error {
  constructor(status, message, detail = "") {
    super(message);
    this.status = status;   // 0 = gateway unreachable, 401/403 = writes not allowed here,
                            // 409 = approval expired or already decided, 422 = a value not allowed
    this.detail = detail;   // the gateway's own Arabic reason, or ""
  }
}

// --- readings ------------------------------------------------------------
// Rows look like {id, ts, section, temp, rh, co2, nh3, tank_l, ok}.
// The gateway sends ts in Unix seconds and ok as 0/1; normalise both here.
// A node silent for more than 3 minutes comes back with ok: 0 and stale_min.
// devices (JSON text, gateway schema v2): the equipment at the moment of the
// reading, e.g. {"fan": 60, "curtain": 30, "heater": 0, ...}; null if the node sent none.
function reading(r) {
  if (!r) return null;
  const devices = parseJson(r.devices);
  return { ...r, time: new Date(r.ts * 1000), ok: Boolean(r.ok),
           devices: devices && typeof devices === "object" ? devices : null };
}

/** Latest reading per section: {"1": reading|null, "2": ...} */
export async function getReadings() {
  const data = await request("GET", "/readings");
  const out = {};
  for (const [section, r] of Object.entries(data)) out[section] = reading(r);
  return out;
}

/** History for one section, oldest first. */
export async function getHistory(section, hours = 24) {
  const rows = await request("GET", `/readings/${encodeURIComponent(section)}?hours=${hours}`);
  return rows.map(reading);
}

/** Targets and limits for the flock's age:
 *  {age_days, target_temp_c, target_source, normal_band_c:[lo,hi], nh3_max_ppm,
 *   co2_max_ppm, mist_allowed_below_rh, expected_water_ml_per_bird_day,
 *   water_drop_alert_fraction, tank_capacity_l, tank_low_fraction, source, verified_values} */
export function getGuidance() {
  return request("GET", "/guidance");
}

/** Water since local midnight, per section, computed by the gateway (the same
 *  number the agent and the daily report use):
 *  {"1": {today_l, refills_today, hours, yesterday_same_hours_l, drop_fraction,
 *         expected_l:{low,mid,high,birds}, vs_expected_low, alert, alert_reasons,
 *         tank_l, tank_capacity_l, tank_fraction, tank_low, note?}, ...} */
export function getWater() {
  return request("GET", "/water");
}

// --- agent ---------------------------------------------------------------
/** Send a goal to the agent: {answer, trace, steps}. Slow (the model thinks). */
export function sendGoal(goal) {
  return request("POST", "/goals", { goal });
}

/** The goals people typed, oldest first, each with the agent's steps and its answer:
 *  {goals: [{t, goal, source, status: running|done|unavailable|unknown, steps:[{t, tool, found_ar, status,
 *  category, category_ar, rule_ar}], answer, reason_ar, done_t}]}. null on an older gateway or for a worker (404). */
export async function getGoalChat(limit = 10) {
  try {
    return await request("GET", `/goals/chat?limit=${encodeURIComponent(limit)}`);
  } catch (err) {
    if (err.status === 404 || err.status === 405) return null;
    throw err;
  }
}

/** The last hours per section as coloured stretches plus markers:
 *  {hours, from, to, levels_ar, sections: {"1": {segments:[{from, to, level, level_ar}], marks:[{t, kind, device, text_ar, category, action_id}]}}}.
 *  null on an older gateway (404). */
export async function getTimeline(hours = 24) {
  try {
    return await request("GET", `/timeline?hours=${encodeURIComponent(hours)}`);
  } catch (err) {
    if (err.status === 404 || err.status === 405) return null;
    throw err;
  }
}

// --- actions and approvals ----------------------------------------------
// Action rows: {id, ts, section, device, value(JSON text), category A|B|C|REJECT,
//               status, reason, detail(JSON text of the full proposal)}
// Device commands also carry cmd_id, ack_status (done | refused | no_ack),
// acked_at and ack_ms (how long the node took to confirm; the contract says < 5 s).
function action(a) {
  return {
    ...a,
    time: new Date(a.ts * 1000),
    value: parseJson(a.value),
    detail: parseJson(a.detail) || {},
  };
}

export async function getActions() {
  return (await request("GET", "/actions")).map(action);
}

/** Approval rows: {id, ts, action_id, expires_at, status, decided_by, decided_at,
 *  action:{section, device, value, reason, expected_effect, category, status}}.
 *  status is pending | approved | rejected | expired. action is null when the
 *  gateway could not find it (an older gateway sends no action at all). */
export async function getApprovals(status) {
  const q = status ? `?status=${encodeURIComponent(status)}` : "";
  const rows = await request("GET", "/approvals" + q);
  return rows.map(ap => ({
    ...ap,
    action: ap.action && ap.action.device ? { ...ap.action, value: parseJson(ap.action.value) } : null,
    time: new Date(ap.ts * 1000),
    expires: new Date(ap.expires_at * 1000),
    decided: ap.decided_at ? new Date(ap.decided_at * 1000) : null,
  }));
}

/** Approve or reject. Throws ApiError 409 if it expired or was already decided,
 *  401/403 if this page may not write. The token, when the gateway needs one, is
 *  added by the server in front of the dashboard, never kept in the browser. */
export function decide(approvalId, approve) {
  return request("POST", `/approvals/${approvalId}`, { approve, by: "dashboard" });
}

// --- event log -----------------------------------------------------------
// Event rows: {id, ts, kind, section, detail(JSON text)}. Kinds the gateway logs:
// deviation, water_drop, action_executed, action_rejected, target_changed,
// message_sent, approval_requested, approval_granted, approval_rejected,
// approval_expired, emergency_fallback, goal_received, goal_finished,
// goal_step_limit, tool_call, llm_usage, report
export async function getEvents(hours = 24, kind) {
  const q = `?hours=${hours}` + (kind ? `&kind=${encodeURIComponent(kind)}` : "");
  const rows = await request("GET", "/events" + q);
  return rows.map(e => ({ ...e, time: new Date(e.ts * 1000), detail: parseJson(e.detail) || {} }));
}

function parseJson(v) {
  if (typeof v !== "string") return v;
  try { return JSON.parse(v); } catch { return v; }
}

// --- report, weather, system ---------------------------------------------
/** Today's numbers (the daily report, built now and not logged): {text, data:{sections, actions, approvals, acks, llm, …}} */
export function getReport(hours = 24) {
  return request("GET", `/report?store=false&hours=${hours}`);
}

/** The outside forecast the agent uses: {source, hours:[{time, temp, rh, wind_kmh, rain_mm}]} */
export function getWeather(hours = 72) {
  return request("GET", `/weather?hours=${hours}`);
}

/** The top-view camera (camera branch): {enabled, sections:{id:{layout, sign, still, view, …}}}; null = no camera support. */
export async function getCamera() {
  try { return await request("GET", "/camera"); }
  catch (err) { if (err.status === 404) return null; throw err; }
}

/** One section's last camera frame: {view, stove, birds:[[x, y], …]} (detections only, never an image). */
export function getCameraFrame(section) {
  return request("GET", `/camera/${encodeURIComponent(section)}/frame`);
}

/** Database health: schema, journal, size, rows, last backup, device state. */
export function getDbStatus() {
  return request("GET", "/db");
}

/** Agent (language model) calls and tokens over the last hours. */
export function getLlmUsage(hours = 24) {
  return request("GET", `/llm/usage?hours=${hours}`);
}

// --- flock log (impact measures entered by people) -------------------------
/** {flock, age_days, birds, mortality:{today, flock, pct, by_section, last7, past_avg}, night_visits:{week, flock},
 *  fuel:{unit: amount}, electricity_kwh, past:[…], entries:[{id, day, kind, section, value, unit, source, note}]} */
export function getFlock() {
  return request("GET", "/flock");
}

/** {kind: mortality|night_visit|fuel|electricity, value, section?, day?, unit?, note?, flock?: "current"|"past-N"}.
 *  Without a connection it waits in the outbox and resolves {queued: true}. */
export function addFlockEntry(entry) {
  // An id made here, once: if the answer is lost on a weak network and the outbox sends the
  // entry again, the gateway sees the same id and stores it only once.
  const withId = entry.client_id ? entry : { ...entry, client_id: newId() };
  return request("POST", "/flock/entries", withId, { queue: flockLabel(entry) });
}

export function newId() {
  if (globalThis.crypto && crypto.randomUUID) return crypto.randomUUID();
  return Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 12);
}

function flockLabel(e) {
  if (e.kind === "weight") { const n = (e.weights || []).length;   // labels.js imports this file, so the agreement is written out here
    return `عيّنة وزن (${n === 1 ? "طير واحد" : n === 2 ? "طيرين" : n % 100 >= 3 && n % 100 <= 10 ? n + " طيور" : n + " طيراً"})`; }
  if (e.kind === "mortality") return `نفوق ${e.value}` + (e.section ? ` في القسم ${e.section}` : "");
  return "قيد في سجل الفوج";
}

export function deleteFlockEntry(id) {
  return request("POST", `/flock/entries/${id}/delete`, {});
}

// --- the house profile (how this house is built and run) --------------------------
/** {configured, sections:[…], profile:{house_type, birds, breed, heating:{fuel, mode, levels, sections},
 *   windows:{mode}, fans:{mode, count}, mist:{mode}, pads:{mode}, water:{mode, capacity_l, sections},
 *   alarm:{mode}, notes}}. Resolves null when the gateway is older and has no /house. */
export async function getHouse() {
  try {
    return await request("GET", "/house");
  } catch (err) {
    if (err.status === 404 || err.status === 405) return null;
    throw err;
  }
}

/** Save the profile (missing keys keep their value). 422 with an Arabic reason if a value is not allowed. */
export function saveHouse(profile) {
  return request("POST", "/house", { profile });
}

// --- «الإعدادات»: the flock and the alerts ---------------------------------------
/** {flock:{start_date, age_days, birds, target_c, handbook_target_c, owner_target, finished:[{id,start,end,birds}]},
 *   alerts:{report_on, report_hour, telegram:{bot, owner, worker}, approvals_via, approval_timeout_min}}.
 *  Resolves null when the gateway is older and has no /settings. */
export async function getSettings() {
  try {
    return await request("GET", "/settings");
  } catch (err) {
    if (err.status === 404 || err.status === 405) return null;
    throw err;
  }
}

/** «بدء فوج جديد»: the chicks' arrival date (today or before) and optionally the number of birds. 422 in Arabic.
 *  correct = the same flock, its date was entered wrong: its entries stay with it. */
export function startFlock(start_date, birds, correct = false) {
  return request("POST", "/settings/flock", { start_date, ...(birds ? { birds } : {}), ...(correct ? { correct } : {}) });
}

/** The daily report: {report_on, report_hour}. */
export function saveAlerts(alerts) {
  return request("POST", "/settings/alerts", alerts);
}

// --- worker tasks ---------------------------------------------------------------
/** Confirm that an open worker item (todo: true) was done; by = "worker" | "owner". 409 if it is not open any more.
 *  Without a connection it waits in the outbox and resolves {queued: true}. */
export function actionDone(id, by = "worker", note, label = "مهمة منجزة") {
  return request("POST", `/actions/${encodeURIComponent(id)}/done`, note ? { by, note } : { by }, { queue: label });
}

// --- system health and the demo -------------------------------------------------
/** Each part working or not: {gateway, bus, readings, weather, llm, agent, rules, demo}.
 *  Resolves null on an older gateway (404) that has no /health. Never served from the phone's copy:
 *  an old "all fine" must not show while there is no connection. */
export async function getHealth() {
  try {
    const { res, data } = await send("GET", BASE + "/health", undefined, TIMEOUT_MS.GET);
    if (res.status === 404 || res.status === 405) return null;
    if (!res.ok) throw failure(res, data);
    setOnline(true, Date.now());
    setFarmOffset(data?.gateway?.utc_offset_min);
    return data;
  } catch (err) {
    if (err.status === 0) setOnline(false);
    throw err;
  }
}

/** «إعادة العرض» (only when the gateway runs with FG_DEMO=1): closes open approvals and tasks and
 *  restarts the simulated house. {approvals, actions, tasks, sim_reset}. Never waits in the outbox. */
export function resetDemo() {
  return request("POST", "/demo/reset", {});
}

// --- impact (the proposal's Table 11 measures, as the gateway measured them) ------------
/** GET /impact?days=N (1..60): temperature hours outside the band per day, response time, actions,
 *  mortality, weight samples against the Aviagen curve, energy, night visits, and what is not measured
 *  yet. Resolves null on an older gateway (404). */
export async function getImpact(days = 14) {
  try {
    return await request("GET", `/impact?days=${encodeURIComponent(days)}`);
  } catch (err) {
    if (err.status === 404 || err.status === 405) return null;
    throw err;
  }
}
