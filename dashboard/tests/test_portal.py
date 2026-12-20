"""The portal's rules, over real HTTP, against fake gateways (standard library only).

    cd dashboard && python -m unittest tests.test_portal -v
"""
from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from portal.db import PortalDB, check_password, hash_password  # noqa: E402
from portal.server import make_handler  # noqa: E402

HERE = Path(__file__).resolve().parent.parent


class FakeGateway(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *a):
        pass

    def _reply(self, data, status=200):
        b = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self.seen.append(("GET", self.path, self.headers.get("X-FG-Token"), self.server.name))
        if self.path.startswith("/guidance"):
            return self._reply({"age_days": 7, "target_temp_c": 29})
        if self.path.startswith("/readings"):
            return self._reply({"1": {"ts": 1, "temp": 28.5, "ok": 1}})
        if self.path.startswith("/report"):
            return self._reply({"report_id": None, "text": "📋 التقرير\nالموافقات: 0\nالذكاء الاصطناعي: 3 استدعاء، 900 رمز",
                                "data": {"age_days": 7, "llm": {"calls": 3, "cost_usd": 0.01}}})
        if self.path.startswith("/llm"):
            return self._reply({"calls": 3})
        if self.path.startswith("/events"):
            return self._reply([{"id": 1, "kind": "llm_usage"}, {"id": 2, "kind": "deviation"}])
        self._reply([])

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        FakeGateway.last_body = self.rfile.read(n)
        self.seen.append(("POST", self.path, self.headers.get("X-FG-Token"), self.server.name))
        self._reply({"ok": True, "code": "approved"})


def serve(handler, name=""):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    srv.name = name
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


class Client:
    def __init__(self, base):
        self.base, self.cookie = base, None

    def req(self, method, path, body=None, headers=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        r = urllib.request.Request(self.base + path, data=data, method=method)
        if body is not None:
            r.add_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            r.add_header(k, v)
        if self.cookie:
            r.add_header("Cookie", self.cookie)
        try:
            with urllib.request.urlopen(r, timeout=10) as res:
                status, text, hdrs = res.status, res.read(), res.headers
        except urllib.error.HTTPError as e:
            status, text, hdrs = e.code, e.read(), e.headers
        sc = hdrs.get("Set-Cookie")
        if sc:
            self.cookie = sc.split(";", 1)[0]
        try:
            return status, json.loads(text or b"null")
        except ValueError:
            return status, text

    def login(self, username, password):
        return self.req("POST", "/api/login", {"username": username, "password": password})


class PortalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        FakeGateway.seen = []
        cls.gwA, cls.urlA = serve(FakeGateway, "A")
        cls.gwB, cls.urlB = serve(FakeGateway, "B")
        cls.db = PortalDB(":memory:")
        cls.db.create_user("boss", "مدير", "admin", None, "admin-pass-1", must_change=False)
        cls.srv, cls.url = serve(make_handler(cls.db, HERE))

    @classmethod
    def tearDownClass(cls):
        for s in (cls.gwA, cls.gwB, cls.srv):
            s.shutdown()

    def first_login(self, username, temp, new="a-new-password"):
        c = Client(self.url)
        st, me = c.login(username, temp)
        self.assertEqual(st, 200, me)
        self.assertTrue(me["must_change"])
        st, _ = c.req("GET", "/farms")
        self.assertEqual(st, 403, "a temporary password must be changed first")
        st, me = c.req("POST", "/api/me/password", {"old": temp, "new": new})
        self.assertEqual(st, 200, me)
        return c

    def test_everything(self):
        admin = Client(self.url)
        # --- signing in
        self.assertEqual(admin.login("boss", "wrong")[0], 401)
        st, me = admin.login("boss", "admin-pass-1")
        self.assertEqual((st, me["role"], me["can"]["approve"]), (200, "admin", True))

        # --- two customers, each with an owner, farms and houses
        st, A = admin.req("POST", "/api/admin/customers", {"name": "عميل أ", "owner": {"username": "owner.a", "name": "مالك أ"}})
        self.assertEqual(st, 201, A)
        st, B = admin.req("POST", "/api/admin/customers", {"name": "عميل ب", "owner": {"username": "owner.b", "name": "مالك ب"}})
        self.assertEqual(st, 201, B)
        self.assertEqual(admin.req("POST", "/api/admin/customers", {"name": "x", "owner": {"username": "owner.a", "name": "y"}})[0], 409,
                         "one username, one account on the whole platform")
        _, fa1 = admin.req("POST", f"/api/admin/customers/{A['id']}/farms", {"name": "مزرعة أ1"})
        _, fa2 = admin.req("POST", f"/api/admin/customers/{A['id']}/farms", {"name": "مزرعة أ2"})
        _, fb1 = admin.req("POST", f"/api/admin/customers/{B['id']}/farms", {"name": "مزرعة ب1"})
        st, ha1 = admin.req("POST", f"/api/admin/farms/{fa1['id']}/houses", {"name": "عنبر 1", "gateway": self.urlA, "token": "SECRET-A"})
        self.assertEqual(st, 201, ha1)
        _, ha2 = admin.req("POST", f"/api/admin/farms/{fa2['id']}/houses", {"name": "عنبر 1", "gateway": self.urlA, "token": "SECRET-A"})
        _, hb1 = admin.req("POST", f"/api/admin/farms/{fb1['id']}/houses", {"name": "عنبر 1", "gateway": self.urlB, "token": "SECRET-B"})
        self.assertEqual(admin.req("POST", f"/api/admin/farms/{fa1['id']}/houses", {"name": "x", "gateway": "file:///etc/passwd"})[0], 400)

        # the token never goes to a browser
        st, detail = admin.req("GET", f"/api/admin/customers/{A['id']}")
        self.assertNotIn("SECRET", json.dumps(detail))
        self.assertTrue(detail["farms"][0]["houses"][0]["has_token"])
        st, houses = admin.req("GET", "/farms")
        self.assertEqual(len(houses), 3, "the admin sees every house")
        self.assertNotIn("SECRET", json.dumps(houses))
        self.assertFalse(any(h["read_only"] for h in houses), "the admin (the judges' account) acts on every house")
        self.assertEqual(admin.req("GET", f"/farms/h{hb1['id']}/readings")[0], 200)
        st, r = admin.req("POST", f"/farms/h{ha1['id']}/approvals/1", {"approve": True})
        self.assertNotEqual(st, 403, "the admin may approve too (the judges' account, 16 Dec)")

        # --- owner A
        ownerA = self.first_login("owner.a", A["password"])
        st, houses = ownerA.req("GET", "/farms")
        self.assertEqual(sorted(h["id"] for h in houses), sorted([f"h{ha1['id']}", f"h{ha2['id']}"]))
        self.assertFalse(houses[0]["read_only"])
        self.assertEqual(ownerA.req("GET", f"/farms/h{hb1['id']}/readings")[0], 404, "another customer's house is not found")
        self.assertEqual(ownerA.req("GET", f"/farms/h{ha1['id']}/readings")[0], 200)
        self.assertEqual(ownerA.req("GET", f"/farms/h{ha1['id']}/docs")[0], 404, "only the dashboard's gateway paths")
        # AI usage and cost are the platform admin's, not the owner's (or a worker's)
        self.assertEqual(ownerA.req("GET", f"/farms/h{ha1['id']}/llm/usage")[0], 404)
        st, rep = ownerA.req("GET", f"/farms/h{ha1['id']}/report?store=false")
        self.assertEqual(st, 200)
        self.assertNotIn("llm", rep["data"]); self.assertNotIn("الذكاء الاصطناعي", rep["text"]); self.assertIn("الموافقات", rep["text"])
        st, ev = ownerA.req("GET", f"/farms/h{ha1['id']}/events?hours=24")
        self.assertEqual([e["kind"] for e in ev], ["deviation"])
        self.assertEqual(admin.req("GET", f"/farms/h{ha1['id']}/llm/usage"), (200, {"calls": 3}))
        self.assertIn("الذكاء الاصطناعي", admin.req("GET", f"/farms/h{ha1['id']}/report")[1]["text"])
        FakeGateway.seen.clear()
        st, r = ownerA.req("POST", f"/farms/h{ha1['id']}/approvals/7", {"approve": True})
        self.assertEqual((st, r.get("code")), (200, "approved"))
        self.assertIn(("POST", "/approvals/7", "SECRET-A", "A"), FakeGateway.seen, "the portal adds the house's token")
        self.assertEqual(ownerA.req("POST", f"/farms/h{ha1['id']}/actions", {})[0], 404, "only approvals and goals are written")
        self.assertEqual(ownerA.req("GET", "/api/admin/customers")[0], 404, "the admin pages are not an owner's")

        # owner A adds a worker for farm A1 only
        st, w = ownerA.req("POST", "/api/team", {"username": "worker.a", "name": "عامل أ", "role": "worker", "farm_ids": [fa1["id"]]})
        self.assertEqual(st, 201, w)
        self.assertEqual(ownerA.req("POST", "/api/team", {"username": "worker.two", "name": "x", "farm_ids": [fb1["id"]]})[0], 404,
                         "a farm of another customer")
        st, team = ownerA.req("GET", "/api/team")
        self.assertEqual({p["username"] for p in team["people"]}, {"owner.a", "worker.a"})

        # --- the worker
        worker = self.first_login("worker.a", w["password"])
        st, houses = worker.req("GET", "/farms")
        self.assertEqual([h["id"] for h in houses], [f"h{ha1['id']}"], "only the farms the owner gave")
        self.assertEqual(worker.req("GET", f"/farms/h{ha2['id']}/readings")[0], 404)
        self.assertEqual(worker.req("GET", f"/farms/h{ha1['id']}/readings")[0], 200)
        self.assertEqual(worker.req("POST", f"/farms/h{ha1['id']}/approvals/7", {"approve": True})[0], 403, "a worker never approves")
        self.assertEqual(worker.req("POST", f"/farms/h{ha1['id']}/goals", {"goal": "x"})[0], 403)
        self.assertEqual(worker.req("GET", "/api/team")[0], 404)
        self.assertEqual(worker.req("GET", "/api/audit")[0], 404)
        # the flock log: a worker enters deaths, as "worker" whatever it claims; nothing else
        h1 = f"/farms/h{ha1['id']}/flock/entries"
        self.assertEqual(worker.req("POST", h1, {"kind": "mortality", "value": 3, "source": "owner"})[0], 200)
        self.assertEqual(json.loads(FakeGateway.last_body)["source"], "worker", "the portal sets the role")
        self.assertEqual(worker.req("POST", h1, {"kind": "fuel", "value": 9, "unit": "diesel_l"})[0], 403)
        self.assertEqual(worker.req("POST", h1 + "/1/delete", {})[0], 403, "only the owner deletes")
        self.assertEqual(ownerA.req("POST", h1, {"kind": "night_visit"})[0], 200)
        self.assertEqual(json.loads(FakeGateway.last_body)["source"], "owner")
        self.assertEqual(ownerA.req("POST", h1 + "/1/delete", {})[0], 200)
        st_admin_log = admin.req("POST", h1, {"kind": "mortality", "value": 1})
        self.assertNotEqual(st_admin_log[0], 403, "the admin may log too")
        self.assertEqual(json.loads(FakeGateway.last_body)["source"], "owner", "the admin logs as the owner")

        # weight samples: the worker weighs too, as "worker"
        st, _ = worker.req("POST", h1, {"kind": "weight", "weights": [410, 395, 430], "section": "2", "source": "owner"})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(FakeGateway.last_body)["source"], "worker")
        self.assertEqual(json.loads(FakeGateway.last_body)["weights"], [410, 395, 430])

        # worker tasks: owner, admin and worker press «تم»; only that path under /actions is written
        hp = f"/farms/h{ha1['id']}"
        FakeGateway.seen.clear()
        self.assertEqual(worker.req("POST", hp + "/actions/5/done", {"note": "x"})[0], 200)
        self.assertIn(("POST", "/actions/5/done", "SECRET-A", "A"), FakeGateway.seen, "forwarded with the house's token")
        self.assertEqual(json.loads(FakeGateway.last_body)["by"], "worker", "the portal says who confirmed, by role")
        self.assertEqual(ownerA.req("POST", hp + "/actions/6/done", {})[0], 200)
        self.assertNotEqual(admin.req("POST", hp + "/actions/7/done", {})[0], 403)
        self.assertEqual(json.loads(FakeGateway.last_body)["by"], "owner", "the admin confirms as the owner")
        self.assertEqual(worker.req("POST", hp + "/actions/5", {})[0], 404)
        self.assertEqual(ownerA.req("POST", hp + "/actions/x/done", {})[0], 404)

        # the house settings: everyone with the house reads them, only the owner (and the admin) saves
        self.assertEqual(worker.req("GET", hp + "/house")[0], 200)
        FakeGateway.seen.clear()
        self.assertEqual(worker.req("POST", hp + "/house", {"profile": {"birds": 10}})[0], 403, "a worker never changes the house")
        self.assertFalse([x for x in FakeGateway.seen if x[0] == "POST"], "nothing reached the gateway")
        self.assertEqual(ownerA.req("POST", hp + "/house", {"profile": {"birds": 1500}})[0], 200)
        self.assertIn(("POST", "/house", "SECRET-A", "A"), FakeGateway.seen)
        self.assertNotEqual(admin.req("POST", hp + "/house", {"profile": {"birds": 1500}})[0], 403)
        self.assertEqual(ownerA.req("POST", f"/farms/h{hb1['id']}/house", {"profile": {}})[0], 404, "another customer's house")
        acts = {a["action"] for a in ownerA.req("GET", "/api/audit")[1]}
        self.assertTrue({"house.saved", "task.done"} <= acts, acts)

        # «الأثر»: the owner and the admin; the worker gets 404 and nothing is forwarded
        FakeGateway.seen.clear()
        self.assertEqual(worker.req("GET", hp + "/impact?days=14")[0], 404)
        self.assertFalse([x for x in FakeGateway.seen if x[1].startswith("/impact")], "nothing reached the gateway")
        self.assertEqual(ownerA.req("GET", hp + "/impact?days=14")[0], 200)
        self.assertIn(("GET", "/impact?days=14", None, "A"), FakeGateway.seen)
        self.assertEqual(admin.req("GET", hp + "/impact?days=7")[0], 200)

        # system health: every role reads it
        for who in (worker, ownerA, admin):
            self.assertEqual(who.req("GET", hp + "/health")[0], 200)
        # «إعادة العرض»: the platform admin only; owners and workers don't even see the path
        FakeGateway.seen.clear()
        self.assertEqual(worker.req("POST", hp + "/demo/reset", {})[0], 404)
        self.assertEqual(ownerA.req("POST", hp + "/demo/reset", {})[0], 404)
        self.assertEqual(ownerA.req("GET", hp + "/demo/reset")[0], 404)
        self.assertFalse([x for x in FakeGateway.seen if x[1].startswith("/demo")], "nothing reached the gateway")
        self.assertEqual(admin.req("POST", hp + "/demo/reset", {})[0], 200)
        self.assertIn(("POST", "/demo/reset", "SECRET-A", "A"), FakeGateway.seen, "forwarded with the house's token")
        self.assertEqual(admin.req("GET", hp + "/demo/reset")[0], 404, "a reset is a POST only")
        acts = {a["action"] for a in admin.req("GET", "/api/audit")[1]}
        self.assertIn("demo.reset", acts)

        # the owner gives the worker farm A2 too, at once
        uid = w["id"]
        self.assertEqual(ownerA.req("POST", f"/api/team/{uid}", {"farm_ids": [fa1["id"], fa2["id"]]})[0], 200)
        self.assertEqual(len(worker.req("GET", "/farms")[1]), 2)

        # --- owner B cannot touch customer A's people
        ownerB = self.first_login("owner.b", B["password"])
        self.assertEqual(ownerB.req("POST", f"/api/team/{uid}", {"active": False})[0], 404)
        self.assertEqual(len(ownerB.req("GET", "/farms")[1]), 1)

        # --- always an active owner; nobody changes their own role or turns themselves off
        meA = ownerA.req("GET", "/api/me")[1]
        self.assertEqual(ownerA.req("POST", f"/api/team/{meA['id']}", {"active": False})[0], 400)
        self.assertEqual(ownerA.req("POST", f"/api/team/{meA['id']}", {"role": "worker"})[0], 400)
        self.assertEqual(admin.req("POST", f"/api/team/{meA['id']}?customer={A['id']}", {"active": False})[0], 400,
                         "the last owner stays")

        # --- a turned-off account is signed out at once
        self.assertEqual(ownerA.req("POST", f"/api/team/{uid}", {"active": False})[0], 200)
        self.assertEqual(worker.req("GET", "/farms")[0], 401)
        self.assertEqual(Client(self.url).login("worker.a", "a-new-password")[0], 401)

        # a reset gives a new temporary password and ends the old sessions
        self.assertEqual(ownerA.req("POST", f"/api/team/{uid}", {"active": True})[0], 200)
        st, r = ownerA.req("POST", f"/api/team/{uid}", {"reset_password": True})
        self.assertTrue(r["password"])
        self.first_login("worker.a", r["password"], new="another-password")

        # --- a suspended customer: its people are out until it is active again
        self.assertEqual(admin.req("POST", f"/api/admin/customers/{B['id']}", {"active": False})[0], 200)
        self.assertEqual(ownerB.req("GET", "/farms")[0], 401)
        self.assertEqual(Client(self.url).login("owner.b", "a-new-password")[0], 401)
        self.assertEqual(admin.req("POST", f"/api/admin/customers/{B['id']}", {"active": True})[0], 200)
        self.assertEqual(Client(self.url).login("owner.b", "a-new-password")[0], 200)

        # --- writes only from this site
        self.assertEqual(ownerA.req("POST", f"/farms/h{ha1['id']}/goals", {"goal": "x"}, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(ownerA.req("POST", "/api/team", raw=b"username=x", headers={"Content-Type": "application/x-www-form-urlencoded"})[0], 415)

        # --- the audit log names who did what
        st, audit = ownerA.req("GET", "/api/audit")
        acts = {a["action"] for a in audit}
        self.assertTrue({"team.added", "approval.decided", "team.changed"} <= acts, acts)

        # --- static pages are served; the gateway's docs never
        self.assertEqual(Client(self.url).req("GET", "/login.html")[0], 200)
        self.assertEqual(Client(self.url).req("GET", "/docs")[0], 404)
        self.assertEqual(Client(self.url).req("GET", "/farms")[0], 401)

    def test_login_attempts_are_limited(self):
        c = Client(self.url)
        codes = [c.login("nobody-here", "x" * 9)[0] for _ in range(9)]
        self.assertEqual(codes[:8], [401] * 8)
        self.assertEqual(codes[8], 429)

    def test_password_hash(self):
        h = hash_password("correct horse")
        self.assertTrue(check_password("correct horse", h))
        self.assertFalse(check_password("wrong horse", h))
        self.assertNotEqual(h, hash_password("correct horse"), "a new salt every time")


if __name__ == "__main__":
    unittest.main()
