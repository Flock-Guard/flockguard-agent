"""End-to-end test: the real gateway against the simulated two-section mock-up, over real MQTT.

    cd sim/twin
    ../../gateway/.venv/bin/python test_mockup.py            (Windows: ..\\..\\gateway\\.venv\\Scripts\\python)

It starts its own broker (port 1894) and mockup_node.py from sim/twin/.venv, and the gateway
in this process with a fresh database in a temporary folder. It does not read gateway/.env:
no AI agent (no DeepSeek tokens), no Telegram, and a test API token. Actions are proposed
through the same entry point the agent's propose_action tool uses (ActionRunner.propose),
so the rules engine, the MQTT commands, the acks, the approvals and the ESP32 layer are all
the real code paths. About two minutes. Exit code 0 = every check passed.

What it checks (proposal section 5 and the acceptance tests in docs/acceptance-tests.md):
    readings, device state, tank level and online status from both sections
    an A action reaches the node and is confirmed within 5 s
    the rules engine blocks a reversal, and blocked commands never reach the node
    the ESP32 layer refuses mist > 300 s and mist at RH >= 80 %, and keeps the curtain >= 5 %
    an approval (C) needs the API token, and runs only after the owner approves
    an unresponsive device gives no_ack, and the action is not counted as done
    a sensor fault (ok=false) blocks equipment commands
    >= 35 °C: the node turns all fans and the alarm on by itself, and refuses to lower them
    an approval that expires in a critical state: only the safe steps run
    no heartbeat: the node goes to its fallback thermostat, and back when the heartbeat returns
    power cut: Last Will "offline", the silent node is a fault, no commands; back "online"
"""
from __future__ import annotations

import datetime as dt
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
GATEWAY = REPO / "gateway"
BIN = "Scripts" if sys.platform == "win32" else "bin"
EXE = ".exe" if sys.platform == "win32" else ""
PORT = int(os.environ.get("MOCKUP_TEST_PORT", "1894"))
TOKEN = "test-" + uuid.uuid4().hex[:12]
FALLBACK_S = 8

results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> bool:
    results.append((bool(ok), name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""), flush=True)
    return bool(ok)


def until(fn, timeout: float = 15.0, every: float = 0.25):
    """fn() until it returns something truthy, or None after timeout."""
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = fn()
        except Exception:
            v = None
        if v:
            return v
        time.sleep(every)
    return None


class Watch:
    """The test's own MQTT client: the node's simulation state, statuses, raw commands."""

    def __init__(self):
        import paho.mqtt.client as mqtt

        self.state: dict = {}
        self.status: dict[str, str] = {}
        self.acks: dict[str, dict] = {}
        self.cmds: list[dict] = []
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="mockup-test-" + uuid.uuid4().hex[:6])
        c.on_message = self._on
        c.connect("127.0.0.1", PORT)
        c.subscribe([("flockguard/mockup/state", 0), ("flockguard/+/status", 1),
                     ("flockguard/+/ack", 1), ("flockguard/+/cmd", 1)])
        c.loop_start()
        self.c = c

    def _on(self, _c, _u, msg):
        parts = msg.topic.split("/")
        try:
            if msg.topic == "flockguard/mockup/state":
                self.state = json.loads(msg.payload)
            elif parts[2] == "status":
                self.status[parts[1]] = msg.payload.decode()
            elif parts[2] == "ack":
                d = json.loads(msg.payload)
                self.acks[d.get("id", "")] = d
            elif parts[2] == "cmd":
                self.cmds.append({"section": parts[1], **json.loads(msg.payload)})
        except (ValueError, IndexError):
            pass

    def sec(self, s: str) -> dict:
        return self.state.get("sections", {}).get(s, {})

    def control(self, data: dict):
        self.c.publish("flockguard/mockup/control", json.dumps(data), qos=1)

    def raw_cmd(self, section: str, device: str, value) -> dict | None:
        """A command straight to the node, past the gateway: what the ESP32 layer alone does."""
        cid = "raw-" + uuid.uuid4().hex[:8]
        self.c.publish(f"flockguard/{section}/cmd", json.dumps({"id": cid, "device": device, "value": value}), qos=1)
        return until(lambda: self.acks.get(cid), 6)


def detail(event: dict) -> dict:
    d = event.get("detail")
    return json.loads(d) if isinstance(d, str) else (d or {})


def free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    twin_py = HERE / ".venv" / BIN / ("python" + EXE)
    amqtt = HERE / ".venv" / BIN / ("amqtt" + EXE)
    if not twin_py.exists():
        print(f"missing {twin_py}: cd sim/twin && python -m venv .venv && .venv/{BIN}/pip install -r requirements.txt")
        return 2
    if not free(PORT):
        print(f"port {PORT} is in use (set MOCKUP_TEST_PORT)")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="fg-mockup-test-"))
    (tmp / "broker.yaml").write_text(
        f"listeners:\n  default:\n    type: tcp\n    bind: 127.0.0.1:{PORT}\n"
        "plugins:\n  amqtt.plugins.authentication.AnonymousAuthPlugin:\n    allow_anonymous: true\n")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"})
    procs: list[subprocess.Popen] = []
    gw = None
    beating = threading.Event()
    try:
        print(f"broker on {PORT}, mock-up node, gateway (logs in {tmp})", flush=True)
        procs.append(subprocess.Popen([str(amqtt), "-c", str(tmp / "broker.yaml")], env=env,
                                      stdout=open(tmp / "broker.log", "w"), stderr=subprocess.STDOUT))
        if not until(lambda: not free(PORT), 20):
            print("broker did not start")
            return 2
        procs.append(subprocess.Popen(
            [str(twin_py), "mockup_node.py", "--port", str(PORT), "--speed", "5", "--every", "10",
             "--warmup", "10", "--fallback-s", str(FALLBACK_S), "--viewer-section", ""],
            cwd=HERE, env=env, stdout=open(tmp / "node.log", "w", encoding="utf-8"), stderr=subprocess.STDOUT))

        # -- the real gateway, in this process, without gateway/.env --------------------------
        sys.path.insert(0, str(HERE))
        import tomllib

        from house_profile import load_profile
        prof = load_profile()                 # gateway/profiles/mockup.env, like mockup_node.py
        cfg = tomllib.loads((HERE / "mockup.toml").read_text(encoding="utf-8"))
        age = int(prof.age_days if prof.age_days is not None else cfg["flock"]["age_days"])
        cfg["tank"]["capacity_l"] = prof.tank_capacity_l or cfg["tank"]["capacity_l"]
        if prof.room_temp_c is not None:
            cfg["outside"]["temp_c"] = prof.room_temp_c
        os.environ.update({
            "FG_BUS": "mqtt", "FG_SECTIONS": "1,2", "FG_MQTT_HOST": "127.0.0.1", "FG_MQTT_PORT": str(PORT),
            "FG_MQTT_USER": "", "FG_MQTT_PASSWORD": "",
            "FG_DB_PATH": str(tmp / "gateway.db"), "FG_BACKUP_DIR": str(tmp / "backups"),
            "FG_FLOCK_START": (dt.date.today() - dt.timedelta(days=age)).isoformat(),
            **prof.layout_env(),              # one airspace, mixing fans, stove on 1, one tank read by 1
            "FG_LLM_API_KEY": "", "FG_TELEGRAM_TOKEN": "", "FG_OWNER_CHAT_ID": "", "FG_WORKER_CHAT_ID": "",
            "FG_API_TOKEN": TOKEN,
        })
        sys.path.insert(0, str(GATEWAY))
        sys.path.insert(0, str(HERE))
        from fastapi.testclient import TestClient

        from flockguard.app import Gateway, create_api
        from flockguard.config import Config
        from gateway_link import SimWeather

        conf = Config()
        gw = Gateway(conf, weather=SimWeather("127.0.0.1", PORT, cfg["outside"], "flockguard/mockup/state"))
        api = TestClient(create_api(gw))
        w = Watch()

        def beat():                       # the gateway's heartbeat, but under the test's control
            while True:
                if beating.is_set():
                    gw.bus.heartbeat()
                time.sleep(1)
        beating.set()
        threading.Thread(target=beat, daemon=True).start()

        def propose(section, device, value, reason="test"):
            return gw.runner.propose({"section": section, "device": device, "value": value,
                                       "reason": reason, "expected_effect": "test"})

        def node_target(section, device):
            return w.sec(section).get("devices", {}).get("target", {}).get(device)

        def cmds_to(section, device, since):
            return [c for c in w.cmds[since:] if c["section"] == section and c["device"] == device]

        # 1. readings ------------------------------------------------------------------------
        print("\n1. readings and status", flush=True)
        r = until(lambda: all(gw.db.latest(s) for s in ("1", "2")) and gw.db.latest("2"), 40)
        check(r, "readings from both sections reach the gateway database")
        r1 = gw.db.latest("1") or {}
        check(r1.get("tank_l") is not None, "section 1 reads the shared tank", f"tank_l={r1.get('tank_l')}")
        r2 = gw.db.latest("2") or {}
        check(r2.get("tank_l") is None, "section 2 has no level sensor (tank_l null)", f"tank_l={r2.get('tank_l')}")
        check(gw.tools.house and any("open airspace" in f for f in gw.tools.house),
              "the gateway knows the house layout (from the same profile)", "; ".join(gw.tools.house)[:120])
        check(until(lambda: gw.bus.device_state("1").get("fan") is not None, 10),
              "device state in the readings", f"{gw.bus.device_state('1')}")
        check(until(lambda: gw.bus.status.get("1") == "online" and gw.bus.status.get("2") == "online", 10),
              "both nodes online (status topic, retained)", f"{gw.bus.status}")
        check(until(lambda: w.state.get("outside"), 10) and gw.weather.now()["temp"] == round(cfg["outside"]["temp_c"], 1),
              "the gateway's weather is the simulation's outside air", f"{gw.weather.now()}")
        water = api.get("/water").json()
        check(isinstance(water, dict) and water, "GET /water answers for the mock-up", json.dumps(water)[:120])

        # 2. an A action ---------------------------------------------------------------------
        print("\n2. automatic action (A)", flush=True)
        res = propose("1", "fan", 60, "حرارة أعلى من المستهدف قليلاً")
        ack_ms = (gw.db.get_action(res.get("action_id")) or {}).get("ack_ms")
        check(res.get("category") == "A" and res.get("status") == "done",
              "fan 60 % is A and the node confirms it", f"{res.get('category')}/{res.get('status')}")
        check(ack_ms is not None and ack_ms < 5000, "ack within 5 s", f"{ack_ms} ms")
        check(until(lambda: node_target("1", "fan") == 60, 5), "the node's fan target is 60 %")
        check(until(lambda: w.sec("1")["devices"]["actual"]["fan"] > 30, 20),
              "the fans actually spin up in the simulation", f"actual {w.sec('1')['devices']['actual']['fan']}")

        # 3. the rules engine blocks, and nothing reaches the node ----------------------------
        print("\n3. rules engine", flush=True)
        res = propose("1", "fan", 80)
        check(res.get("status") == "done", "fan 80 % (still going up) runs", f"{res.get('status')}")
        n = len(w.cmds)
        res = propose("1", "fan", 40)
        time.sleep(1.5)
        check(res.get("status") == "rejected_by_rules", "turning the fans back down within 5 min is rejected",
              "; ".join(res.get("reasons", []))[:100])
        check(not cmds_to("1", "fan", n), "the rejected command never reaches the node")

        # 4. the ESP32 layer on its own ------------------------------------------------------
        print("\n4. ESP32 safety layer (commands straight to the node)", flush=True)
        a = w.raw_cmd("2", "mist", 400)
        check(a and a["status"] == "refused" and "300" in a.get("reason", ""), "mist 400 s is refused",
              (a or {}).get("reason", "no ack"))
        a = w.raw_cmd("2", "curtain", 0)
        check(a and a["status"] == "done" and a["state"]["curtain"] == 5, "curtain 0 % is held at 5 %",
              f"{(a or {}).get('state')}")
        w.control({"inside_rh": 86})          # one open airspace: the whole house
        check(until(lambda: (gw.db.latest("2") or {}).get("rh", 0) >= 80, 15), "section 2 reads RH >= 80 %",
              f"rh={(gw.db.latest('2') or {}).get('rh')}")
        a = w.raw_cmd("2", "mist", 60)
        check(a and a["status"] == "refused" and "RH" in a.get("reason", ""), "the node refuses mist at RH >= 80 %",
              (a or {}).get("reason", "no ack"))
        n = len(w.cmds)
        res = propose("2", "mist", 60)
        time.sleep(1.5)
        check(res.get("status") == "rejected_by_rules" and not cmds_to("2", "mist", n),
              "the rules engine refuses the same mist first, nothing sent", "; ".join(res.get("reasons", []))[:100])
        w.control({"inside_rh": 60})

        # 5. approval (C) with the API token ------------------------------------------------
        print("\n5. owner approval (C) and the API token", flush=True)
        w.control({"outside": {"temp_c": 5.0}})
        until(lambda: gw.weather.now()["temp"] == 5.0, 10)
        res = propose("2", "curtain", 40, "الهواء ثقيل")
        apid = res.get("approval_id")
        check(res.get("status") == "waiting_approval", "opening the curtain at 5 °C outside waits for the owner",
              f"{res.get('status')}")
        n = len(w.cmds)
        r = api.post(f"/approvals/{apid}", json={"approve": True})
        check(r.status_code == 401, "approving without X-FG-Token is refused", f"HTTP {r.status_code}")
        check(not cmds_to("2", "curtain", n), "nothing ran before the approval")
        r = api.post(f"/approvals/{apid}", json={"approve": True}, headers={"X-FG-Token": TOKEN})
        body = r.json() if r.status_code == 200 else {}
        check(r.status_code == 200 and body.get("code") == "approved", "approving with the token runs it",
              f"HTTP {r.status_code} {body.get('code')}")
        check(until(lambda: node_target("2", "curtain") == 40, 5), "the node's curtain target is 40 %")
        r = api.post(f"/approvals/{apid}", json={"approve": True}, headers={"X-FG-Token": TOKEN})
        check(r.status_code == 409, "a second decision on the same request is refused", f"HTTP {r.status_code}")

        # 6. unresponsive device -------------------------------------------------------------
        print("\n6. device with no confirmation", flush=True)
        w.control({"outside": {"temp_c": cfg["outside"]["temp_c"]}})   # the room again (test 5 set 5 °C)
        w.raw_cmd("2", "curtain", 5)                                     # and close the curtain it opened
        cold = gw.target_temp() - 2.5
        w.control({"inside_temp_c": cold})
        until(lambda: (gw.db.latest("1") or {}).get("temp", 99) < cold + 1 and (gw.db.latest("2") or {}).get("temp", 99) < cold + 1, 15)
        n = len(w.cmds)
        res = propose("2", "heater", 1, "برد")
        time.sleep(1.5)
        check(res.get("status") == "rejected_by_rules" and not cmds_to("2", "heater", n),
              "heater on section 2 is rejected: the one stove is on section 1", "; ".join(res.get("reasons", []))[:100])
        a = w.raw_cmd("2", "heater", 1)
        check(a and a["status"] == "refused" and "no heater" in a.get("reason", ""),
              "section 2's node refuses a heater command too", (a or {}).get("reason", "no ack"))
        w.control({"section": "1", "fault": {"target": "heater", "mode": "unresponsive"}})
        time.sleep(1)
        res = propose("1", "heater", 1, "برد")
        check(res.get("status") == "device_no_ack", "heater on with no ack is not counted as done",
              f"{res.get('category')}/{res.get('status')}")
        w.control({"section": "1", "fault": {"target": "heater", "mode": None}})
        time.sleep(1)
        t2 = w.sec("2")["true"]["temp"]
        res = propose("1", "heater", 1, "برد")
        check(res.get("status") == "done", "the stove on section 1 turns on", f"{res.get('category')}/{res.get('status')}")
        check(until(lambda: w.sec("2")["true"]["temp"] > t2 + 0.3, 40),
              "one open space: the stove on section 1 also warms section 2",
              f"section 2 {t2:.2f} → {w.sec('2')['true']['temp']:.2f} °C")
        a = w.raw_cmd("1", "heater", 0)

        # 7. sensor fault ----------------------------------------------------------------------
        print("\n7. sensor fault", flush=True)
        w.control({"section": "2", "fault": {"target": "A1", "mode": "dead"}})
        check(until(lambda: (gw.db.latest("2") or {}).get("ok") in (0, False), 15), "section 2 sends ok=false")
        n = len(w.cmds)
        res = propose("2", "fan", 70)
        time.sleep(1.5)
        check(res.get("status") == "rejected_by_rules" and not cmds_to("2", "fan", n),
              "no equipment command on a faulty sensor", "; ".join(res.get("reasons", []))[:100])
        res = propose("2", "worker_task", "افحص حساس الأمونيا في القسم 2")
        check(res.get("status") == "done", "a worker task is still allowed", f"{res.get('status')}")
        w.control({"section": "2", "fault": {"target": "A1", "mode": None}})

        # 8. >= 35 °C on the node ------------------------------------------------------------
        print("\n8. 35 °C rule on the node", flush=True)
        w.control({"outside": {"temp_c": 30.0}})
        w.control({"inside_temp_c": 37.0})    # one open airspace: the whole house
        check(until(lambda: w.sec("1").get("hot") and node_target("1", "fan") == 100 and node_target("1", "alarm") == 1, 20),
              "the node turns all fans and the alarm on by itself", f"{w.sec('1').get('devices', {}).get('target')}")
        check(until(lambda: gw.bus.device_state("1").get("fan") == 100, 15),
              "the gateway sees it in the next reading", f"{gw.bus.device_state('1')}")
        a = w.raw_cmd("1", "fan", 50)
        check(a and a["status"] == "refused", "the node refuses to lower the fans", (a or {}).get("reason", "no ack"))
        gw.monitor_once()
        dev = [detail(e) for e in gw.db.events(1, kind="deviation") if str(e.get("section")) == "1"]
        level = dev[-1].get("level") if dev else None
        check(level == "critical", "the gateway's monitor sees a critical state", f"level={level}")

        # 9. emergency rule: an approval expires in a critical state ---------------------------
        print("\n9. approval expires in a critical state", flush=True)
        res = propose("1", "notify_vet", "حرارة عالية جداً في القسم 1")
        apid = res.get("approval_id")
        check(res.get("status") == "waiting_approval", "informing the vet waits for the owner", f"{res.get('status')}")
        with gw.db._lock:            # the 30 minutes, shortened: this request is already due
            gw.db.conn.execute("UPDATE approvals SET expires_at=? WHERE id=?", (time.time() - 1, apid))
            gw.db.conn.commit()
        gw.runner.expire_due()
        ap = gw.db.get_approval(apid) or {}
        act = gw.db.get_action(ap.get("action_id")) or {}
        emerg = [e for e in gw.db.events(1, kind="emergency_fallback")]
        check(ap.get("status") == "expired" and act.get("status") == "expired",
              "the expired request itself never runs", f"approval {ap.get('status')}, action {act.get('status')}")
        steps = detail(emerg[-1]).get("steps", []) if emerg else []
        check(emerg and all(s.split("=")[0] in ("alarm", "worker_task", "fan") for s in steps),
              "only safe steps ran (alarm, worker task, more ventilation)", "; ".join(steps)[:150])
        w.control({"inside_temp_c": gw.target_temp()})
        w.control({"outside": {"temp_c": cfg["outside"]["temp_c"]}})
        until(lambda: not w.sec("1").get("hot"), 20)

        # 10. heartbeat lost -----------------------------------------------------------------
        print("\n10. gateway heartbeat lost", flush=True)
        beating.clear()
        check(until(lambda: w.sec("1").get("mode") == "fallback" and w.sec("2").get("mode") == "fallback",
                    FALLBACK_S + 10), f"after {FALLBACK_S} s without heartbeat both nodes run the fallback thermostat")
        beating.set()
        check(until(lambda: w.sec("1").get("mode") == "normal" and w.sec("2").get("mode") == "normal", 10),
              "heartbeat back: both nodes return to normal")

        # 11. power cut on one node ----------------------------------------------------------
        print("\n11. power cut on section 2", flush=True)
        w.control({"section": "2", "offline": True})
        check(until(lambda: gw.bus.status.get("2") == "offline", 15), "Last Will: section 2 reported offline",
              f"{gw.bus.status}")
        last = (gw.db.latest("2") or {}).get("id")
        time.sleep(3)
        check((gw.db.latest("2") or {}).get("id") == last, "no more readings from section 2")
        check((gw.db.latest("1") or {}).get("id") is not None and until(
            lambda: (gw.db.latest("1") or {}).get("id") != w.__dict__.setdefault("_l1", (gw.db.latest("1") or {}).get("id")), 10),
            "section 1 keeps working")
        gw.stale_s = lambda: 2.0               # the gateway's 3 minutes, shortened for the test
        time.sleep(2.5)
        n = len(w.cmds)
        res = propose("2", "fan", 80)
        check(res.get("status") == "rejected_by_rules", "a silent node gets no equipment commands",
              "; ".join(res.get("reasons", []))[:100])
        w.control({"section": "2", "offline": False})
        check(until(lambda: gw.bus.status.get("2") == "online", 15), "power back: section 2 online again")
        check(until(lambda: (gw.db.latest("2") or {}).get("id") != last, 15), "readings from section 2 again")

        # 12. the simulated worker does the worker tasks ---------------------------------------
        print("\n12. simulated worker (worker.py --mockup)", flush=True)
        import argparse

        from worker import MockupWorker

        class TestWorker(MockupWorker):
            def _get(self, path):                 # the API in this process, not over HTTP
                return api.get(path).json()
        wk = TestWorker(argparse.Namespace(host="127.0.0.1", port=PORT, api="", every_s=0.5, walk_min=0.05,
                                           fix_min=0.05, litter_min=0.05, check_min=0.05, no_report=True))

        def work(cond, seconds=20):
            def go():
                wk.poll()
                wk.step()
                return cond()
            return until(go, seconds)
        w.control({"section": "1", "water_factor": 0.5})
        until(lambda: (w.state.get("tanks") or {}).get("1", {}).get("factor") == 0.5, 5)
        res = propose("1", "worker_task", "تفقّد خط الشرب والتنقيط في القسم 1، الشرب أقل من المتوقع")
        check(res.get("status") == "done", "worker task: check the drinkers", f"{res.get('status')}")
        check(work(lambda: (w.state.get("tanks") or {}).get("1", {}).get("factor") == 1.0),
              "the worker opens the half-closed drip: water back to normal",
              (wk.log[-1]["text"] if wk.log else "no worker log")[:110])
        level = (w.state.get("tanks") or {}).get("1", {}).get("level_l", 0)
        res = propose("1", "worker_task", "عبّي الخزان")
        check(work(lambda: (w.state.get("tanks") or {}).get("1", {}).get("level_l", 0) >= cfg["tank"]["capacity_l"] - 0.01),
              "the worker refills the tank", f"{level:.3f} → {(w.state.get('tanks') or {}).get('1', {}).get('level_l')} L")
        w.control({"section": "2", "fault": {"target": "T1", "mode": "dead"}})
        check(until(lambda: (gw.db.latest("2") or {}).get("ok") in (0, False), 15), "section 2: temperature sensor dead")
        res = propose("2", "worker_task", "افحص حساس الحرارة في القسم 2")
        check(work(lambda: (gw.db.latest("2") or {}).get("ok") in (1, True), 30),
              "the worker fixes the sensor: section 2 reads ok again", (wk.log[-1]["text"] if wk.log else "")[:110])
    finally:
        beating.clear()
        if gw is not None:
            try:
                gw.stop()
            except Exception:
                pass
        for p in reversed(procs):
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=8)
            except subprocess.TimeoutExpired:
                p.kill()

    failed = [r for r in results if not r[0]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed" + (f", logs in {tmp}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
