"""Run the FlockGuard portal (standard library only).

    cd dashboard
    python -m portal admin add <username> "<name>"     # the first platform admin (asks for a password)
    python -m portal serve                             # http://localhost:8800
    python -m portal serve --host 0.0.0.0 --secure     # behind HTTPS: the cookie is sent over HTTPS only
    python -m portal demo                              # a demo customer, farm and houses for the local simulation

The database is portal.db next to this folder (--db to change it). It holds the accounts and
each house's gateway token, so keep it out of git (*.db is ignored) and back it up.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

from .db import PortalDB, PortalError, new_password
from .server import make_handler

HERE = Path(__file__).resolve().parent.parent          # dashboard/


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m portal", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(HERE / "portal.db"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the portal")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8800)
    s.add_argument("--secure", action="store_true", help="the cookie only over HTTPS (behind a TLS proxy)")
    a = sub.add_parser("admin", help="platform admins")
    a.add_argument("action", choices=["add", "password"])
    a.add_argument("username")
    a.add_argument("name", nargs="?", default="")
    d = sub.add_parser("demo", help="demo customer for the local simulation (fake names)")
    d.add_argument("--sim-gateway", default="http://127.0.0.1:8002")
    d.add_argument("--viewer-port", type=int, default=8901)
    args = ap.parse_args(argv)
    db = PortalDB(args.db)

    if args.cmd == "admin":
        pw = getpass.getpass("password (8+ characters): ") if sys.stdin.isatty() else sys.stdin.readline().strip()
        try:
            if args.action == "add":
                db.create_user(args.username, args.name or args.username, "admin", None, pw, must_change=False)
                print(f"admin {args.username} added")
            else:
                u = db.one("SELECT id FROM users WHERE username = ? AND role = 'admin'", (args.username,))
                if not u:
                    raise SystemExit("no such admin")
                db.set_password(u["id"], pw, must_change=False)
                db.end_sessions(u["id"])
                print("password changed")
        except PortalError as e:
            raise SystemExit(e.message)
        return

    if args.cmd == "demo":
        import time
        if db.one("SELECT id FROM customers WHERE name = ?", ("مزارع الوادي (تجريبي)",)):
            raise SystemExit("the demo customer is already there")
        now = time.time()
        cid = db.run("INSERT INTO customers (name, phone, note, created) VALUES (?, '', ?, ?)",
                     ("مزارع الوادي (تجريبي)", "عميل تجريبي للمحاكاة، أسماء وهمية", now))
        f1 = db.run("INSERT INTO farms (customer_id, name, location, created) VALUES (?, ?, ?, ?)", (cid, "مزرعة التلة", "ريف حلب", now))
        f2 = db.run("INSERT INTO farms (customer_id, name, location, created) VALUES (?, ?, ?, ?)", (cid, "مزرعة النبعة", "درعا", now))
        db.run("INSERT INTO houses (customer_id, farm_id, name, kind, gateway, viewer_port, note, created) VALUES (?, ?, ?, 'sim', ?, ?, ?, ?)",
               (cid, f1, "العنبر 1", args.sim_gateway, args.viewer_port, "التوأم الرقمي", now))
        db.run("INSERT INTO houses (customer_id, farm_id, name, kind, gateway, note, created) VALUES (?, ?, ?, 'real', ?, ?, ?)",
               (cid, f2, "العنبر 1", "http://127.0.0.1:8010", "المجسّم", now))
        out = []
        for username, name, role in (("demo.owner", "المالك (تجريبي)", "owner"), ("demo.worker", "العامل (تجريبي)", "worker")):
            pw = new_password()
            uid = db.create_user(username, name, role, cid, pw)
            if role == "worker":
                db.run("INSERT INTO worker_farms (user_id, farm_id) VALUES (?, ?)", (uid, f1))
            out.append((username, pw, role))
        print("demo customer «مزارع الوادي (تجريبي)»: 2 farms, 2 houses")
        for u, p, r in out:
            print(f"  {r:6}  {u}  temporary password: {p}")
        return

    if not db.count_admins():
        print("no platform admin yet: python -m portal admin add <username> \"<name>\"", file=sys.stderr)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(db, HERE, args.secure))
    print(f"FlockGuard portal on http://{'localhost' if args.host in ('127.0.0.1', '0.0.0.0') else args.host}:{args.port}  (db {args.db})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
