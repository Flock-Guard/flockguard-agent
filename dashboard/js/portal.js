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
  let res;
  try { res = await fetch(path, opts); } catch { throw new PortalError(0, "لا يوجد اتصال بالخادم"); }
  const text = await res.text();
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
    return await call("GET", "/api/me");
  } catch (e) {
    if (e.status === 401) return null;
    if (e.status === 403) return null;      // must change the temporary password
    return undefined;                        // dev_server.py: no portal, no sign-in
  }
}

export const logout = () => call("POST", "/api/logout", {});
