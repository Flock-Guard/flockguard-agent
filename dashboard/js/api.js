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
export const OFFLINE = "لا يوجد اتصال بالبوابة";

/** Farms behind this dashboard: [{id, name, kind: "real"|"sim", note, viewer_port, online}],
 *  or null when there is only the one gateway that serves the page. */
export async function getFarms() {
  try {
    const res = await fetch("/farms", { cache: "no-store" });
    if (!res.ok) return null;
    const list = await res.json();
    return Array.isArray(list) && list.length ? list : null;
  } catch {
    return null;
  }
}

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

function noteServerDate(res, sentAt) {
  const d = Date.parse(res.headers.get("Date") || "");
  if (Number.isNaN(d)) return;
  // The header has whole seconds; ignore differences a round trip can explain.
  const local = (sentAt + Date.now()) / 2;
  const off = d + 500 - local;
  if (Math.abs(off - serverOffsetMs) > 1500) serverOffsetMs = Math.abs(off) < 1500 ? 0 : off;
}

async function request(method, path, body) {
  const opts = { method, cache: "no-store", headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  let res;
  const sentAt = Date.now();
  try {
    res = await fetch(BASE + path, opts);
  } catch (err) {
    throw new ApiError(0, OFFLINE);
  }
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (res.status === 502 || res.status === 504) {
    throw new ApiError(0, OFFLINE);   // dev_server.py could not reach the gateway
  }
  noteServerDate(res, sentAt);
  if (res.status === 401 && document.body.dataset.portal === "1") {
    location.href = "login.html?expired=1&next=" + encodeURIComponent(location.search + location.hash);
  }
  if (res.status === 401 || res.status === 403) {
    // The gateway has FG_API_TOKEN set and this page may not write (or the proxy is read-only).
    throw new ApiError(res.status, (data && typeof data.detail === "string" && data.detail) || "الموافقة غير مسموحة من هنا، استعمل تيليجرام");
  }
  if (!res.ok) {
    const msg = (data && data.detail) || `HTTP ${res.status}`;
    throw new ApiError(res.status, msg);
  }
  return data;
}

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;   // 0 = gateway unreachable, 401/403 = writes not allowed here,
                            // 409 = approval expired or already decided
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

/** {kind: mortality|night_visit|fuel|electricity, value, section?, day?, unit?, note?, flock?: "current"|"past-N"} */
export function addFlockEntry(entry) {
  return request("POST", "/flock/entries", entry);
}

export function deleteFlockEntry(id) {
  return request("POST", `/flock/entries/${id}/delete`, {});
}
