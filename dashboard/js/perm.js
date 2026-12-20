// Who may do what on this page. The server in front decides for real (the portal checks the role on
// every request, dev_server.py --read-only refuses every POST); this only hides buttons that would fail.
//
//   approve, goal, house, energy   the owner (and the platform admin); dev_server.py unless read-only
//   log (deaths, weights), done    the owner, the admin and the worker; dev_server.py unless read-only

export function role(state) {
  if (state.me) return state.me.role;                 // admin | owner | worker
  return state.readOnly ? "viewer" : "owner";         // dev_server.py: no sign-in
}

export function can(state, what) {
  const r = role(state);
  const boss = r === "owner" || r === "admin";
  switch (what) {
    case "approve":
    case "goal":
    case "house":
    case "energy":
      return boss;
    case "log":
    case "done":
      return boss || r === "worker";
    default:
      return false;
  }
}

/** "المالك" / "العامل" for the person looking, used in sentences like «بانتظار العامل». */
export function isWorker(state) {
  return role(state) === "worker";
}
