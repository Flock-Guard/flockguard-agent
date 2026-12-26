// Portal API (accounts, customers, farms, houses, people). Only when the dashboard runs
// behind the portal (python -m portal serve); with dev_server.py there is no /api/me and
// the dashboard works as before, with no sign-in.

export class PortalError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

export async function call(method, path, body) {
  const opts = { method, cache: "no-store", headers: {}, credentials: "same-origin" };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 15_000);     // a weak network must not hang the page
  opts.signal = ctl.signal;
  let res, text;
  try { res = await fetch(path, opts); text = await res.text(); }
  catch { throw new PortalError(0, "لا يوجد اتصال بالخادم"); }
  finally { clearTimeout(timer); }
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (res.status === 401 && path !== "/api/me" && path !== "/api/login" && !location.pathname.endsWith("login.html")) {
    // the session ended (signed out elsewhere, account turned off, 14 days): sign in again
    location.href = "login.html?expired=1&next=" + encodeURIComponent(location.search + location.hash);
  }
  if (!res.ok) throw new PortalError(res.status, (data && data.detail) || `HTTP ${res.status}`);
  return data;
}

/** The signed-in person, null if not signed in, or undefined when there is no portal. */
export async function me() {
  try {
    const who = await call("GET", "/api/me");
    keep(who);
    return who;
  } catch (e) {
    if (e.status === 401) { keep(null); return null; }
    if (e.status === 403) return null;      // must change the temporary password
    if (e.status === 404) return undefined;  // dev_server.py: no portal, no sign-in
    // no connection or a server error: the person who signed in on this phone, else the sign-in page;
    // never the no-portal mode (that would show approvals and settings to anyone)
    return kept() || null;
  }
}

const ME_KEY = "fg-cache:/api/me";
function kept() { try { return JSON.parse(localStorage.getItem(ME_KEY) || "null"); } catch { return null; } }
function keep(who) { try { who ? localStorage.setItem(ME_KEY, JSON.stringify(who)) : localStorage.removeItem(ME_KEY); } catch { /* not kept */ } }

export const logout = () => call("POST", "/api/logout", {});
