"""End-to-end test: the real gateway and the agent loop against the 3D house (3 sections), over real MQTT.

    cd sim/twin
    ../../gateway/.venv/bin/python test_house.py            (Windows: ..\\..\\gateway\\.venv\\Scripts\\python)

The 3D house (house_node.py, the team's twin) now has everything the mock-up has, for three
sections: fans, mist, curtains (windows), a heater per sector, an alarm, a water tank per sector,
the ESP32 safety layer, status with Last Will per board, heartbeat fallback, and the worker.

It starts its own broker (port 1895) and house_node.py from sim/twin/.venv, and the gateway in this
process with a fresh database. It does not read gateway/.env: the agent loop runs with ScriptedLLM
(the same Agent, tools and rules as with DeepSeek, but the model's turns are written here), no
Telegram, and a test API token. About three minutes. Exit code 0 = every check passed.

What it checks:
    readings, device state, tank level and online status from every section
    the agent: a goal → get_readings → get_guidance → propose_action → the fans move in the house
    the monitor finds a hot sector by itself and runs the agent, which acts on that sector
    an A action is confirmed within 5 s; a reversal is blocked and never reaches the node
    the ESP32 layer: mist > 300 s, mist at RH >= 80 %, curtain >= 5 %, >= 35 °C fans + alarm
    an approval (C) needs the API token, and runs only after the owner approves
    an unresponsive device gives no_ack; a sensor fault (ok=false) blocks equipment commands
    an approval that expires in a critical state: only the safe steps run
    no heartbeat: every board runs its fallback thermostat, and back when the heartbeat returns
    power cut on one sector: Last Will "offline", no commands; the worker restores it
    water: the tanks follow the gateway's Aviagen expectation; a blocked drinker line, a refill,
    a broken sensor and a stuck fan are put right by the worker after the agent's task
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
PORT = int(os.environ.get("HOUSE_TEST_PORT", "1895"))
TOKEN = "test-" + uuid.uuid4().hex[:12]
FALLBACK_S = 8
SECS = ()                     # from house.toml, set in main()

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
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="house-test-" + uuid.uuid4().hex[:6])
        c.on_message = self._on
        c.connect("127.0.0.1", PORT)
        c.subscribe([("flockguard/house/state", 0), ("flockguard/+/status", 1),
                     ("flockguard/+/ack", 1), ("flockguard/+/cmd", 1)])
        c.loop_start()
        self.c = c

    def _on(self, _c, _u, msg):
        parts = msg.topic.split("/")
        try:
            if msg.topic == "flockguard/house/state":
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
        return next((x for x in self.state.get("sectors", []) if str(x["id"]) == str(s)), {})

    def control(self, data: dict):
        self.c.publish("flockguard/house/control", json.dumps(data), qos=1)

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
        print(f"port {PORT} is in use (set HOUSE_TEST_PORT)")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="fg-house-test-"))
    (tmp / "broker.yaml").write_text(
        f"listeners:\n  default:\n    type: tcp\n    bind: 127.0.0.1:{PORT}\n"
        "plugins:\n  amqtt.plugins.authentication.AnonymousAuthPlugin:\n    allow_anonymous: true\n")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"})
    procs: list[subprocess.Popen] = []
    gw = None
    beating = threading.Event()
    try:
        print(f"broker on {PORT}, 3D house node, gateway (logs in {tmp})", flush=True)
        procs.append(subprocess.Popen([str(amqtt), "-c", str(tmp / "broker.yaml")], env=env,
                                      stdout=open(tmp / "broker.log", "w"), stderr=subprocess.STDOUT))
        if not until(lambda: not free(PORT), 20):
            print("broker did not start")
            return 2
        procs.append(subprocess.Popen(
            [str(twin_py), "house_node.py", "--port", str(PORT), "--speed", "5", "--every", "10",
             "--warmup", "10", "--state-hz", "2", "--fallback-s", str(FALLBACK_S)],
            cwd=HERE, env=env, stdout=open(tmp / "node.log", "w", encoding="utf-8"), stderr=subprocess.STDOUT))

        # -- the real gateway, in this process, without gateway/.env --------------------------
        import tomllib
        cfg = tomllib.loads((HERE / "house.toml").read_text(encoding="utf-8"))
        global SECS
        SECS = tuple(str(k) for k in range(1, int(cfg["house"]["sectors"]) + 1))
        age = int(cfg["flock"]["age_days"])
        os.environ.update({
            "FG_BUS": "mqtt", "FG_SECTIONS": ",".join(SECS), "FG_MQTT_HOST": "127.0.0.1", "FG_MQTT_PORT": str(PORT),
            "FG_MQTT_USER": "", "FG_MQTT_PASSWORD": "",
            "FG_DB_PATH": str(tmp / "gateway.db"), "FG_BACKUP_DIR": str(tmp / "backups"),
            "FG_FLOCK_START": (dt.date.today() - dt.timedelta(days=age)).isoformat(),
            "FG_BIRDS_PER_SECTION": str(round(cfg["flock"]["birds"] / len(SECS))),
            "FG_TANK_CAPACITY_L": str(cfg["tank"]["capacity_l"]),
            "FG_LLM_API_KEY": "", "FG_TELEGRAM_TOKEN": "", "FG_OWNER_CHAT_ID": "", "FG_WORKER_CHAT_ID": "",
            "FG_API_TOKEN": TOKEN,
        })
        for k in ("FG_SHARED_AIR", "FG_HEATER_SECTIONS", "FG_TANK_SECTIONS", "FG_WEATHER"):
            os.environ.pop(k, None)        # the house: each sector its own stove and tank
        # the 15 Dec design, as gateway_link.py sets it: no fans (the windows ventilate), stove levels 0..3
        os.environ["FG_FAN_ROLE"] = "none" if int(cfg["fans"]["count"]) == 0 else "ventilation"
        os.environ["FG_HEATER_LEVELS"] = str(int(cfg["heater"].get("levels", 1)))
        sys.path.insert(0, str(GATEWAY))
        sys.path.insert(0, str(HERE))
        from fastapi.testclient import TestClient

        from flockguard.agent import Agent, ScriptedLLM
        from flockguard.app import Gateway, create_api
        from flockguard.config import Config
        from gateway_link import SimWeather

        conf = Config()
        gw = Gateway(conf, weather=SimWeather("127.0.0.1", PORT, cfg["outside"], "flockguard/house/state"))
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

        def read(section, key):
            return (gw.db.latest(section) or {}).get(key)

        def settle(section, temp):
            w.control({"inside_temp_c": temp, "section": int(section)})
            return until(lambda: read(section, "temp") is not None and abs(read(section, "temp") - temp) < 1.5, 20)

        tgt = gw.target_temp()

        # 1. readings ------------------------------------------------------------------------
        print("\n1. readings and status", flush=True)
        check(until(lambda: all(gw.db.latest(s) for s in SECS), 60), "readings from every section reach the gateway")
        check(all(read(s, "tank_l") is not None for s in SECS), "every section reads its own tank",
              ", ".join(f"{s}:{read(s, 'tank_l')}" for s in SECS))
        check(until(lambda: all(gw.bus.device_state(s).get("fan") is not None for s in SECS), 15),
              "device state (fans, mist, curtain, heater, alarm) in the readings", f"{gw.bus.device_state('1')}")
        check(until(lambda: all(gw.bus.status.get(s) == "online" for s in SECS), 15),
              "every board online (status topic, retained)", f"{gw.bus.status}")
        check(until(lambda: w.state.get("outside"), 10) and gw.weather.now()["temp"] == round(w.state["outside"]["temp_c"], 1),
              "the gateway's weather is the house's outside air", f"{gw.weather.now()}")
        water = api.get("/water?section=1").json()
        check(isinstance(water, dict) and water, "GET /water answers for the house", json.dumps(water)[:120])

        # 2. the agent loop on a goal ----------------------------------------------------------
        print("\n2. the agent: goal → tools → action in the house", flush=True)
        # a mild day: at 12 °C or below, opening the windows is C (owner approval), which is part 1's rules check
        w.control({"outside": {"temp_c": 18.0}})
        until(lambda: gw.weather.now()["temp"] == 18.0, 10)
        settle("2", tgt + 3.0)
        gw.agent = Agent(ScriptedLLM([
            {"tool_calls": [("get_readings", {})]},
            {"tool_calls": [("get_guidance", {})]},
            {"tool_calls": [("propose_action", {"section": "2", "device": "curtain", "value": 30,
                                                 "reason": "الحرارة أعلى من المستهدف بثلاث درجات",
                                                 "expected_effect": "تنزل الحرارة خلال ربع ساعة"})]},
            {"content": "فتحت نوافذ القطاع 2 إلى 30%."},
        ]), gw.tools, gw.db)
        out = api.post("/goals", json={"goal": "قيّم حالة العنبر واضبط التهوية"}, headers={"X-FG-Token": TOKEN}).json()
        steps = [detail(e) for e in gw.db.events(1, kind="agent_step")]
        tools_used = [s.get("tool") for s in steps]
        check(tools_used[:3] == ["get_readings", "get_guidance", "propose_action"], "the agent's steps are logged",
              ", ".join(tools_used))
        check(steps and steps[-1].get("status") == "done", "propose_action: windows to 30 % is A and confirmed by the node",
              f"{steps[-1] if steps else None}")
        check(until(lambda: node_target("2", "curtain") == 30, 5), "sector 2's windows are now set to 30 %")
        check(until(lambda: w.sec("2")["devices"]["actual"]["curtain"] > 15, 20), "and they open in the simulation",
              f"actual {w.sec('2')['devices']['actual']['curtain']}")
        check("30" in (out.get("answer") or ""), "the owner gets the agent's answer", (out.get("answer") or "")[:80])

        # 3. the monitor finds a problem by itself and runs the agent --------------------------
        print("\n3. the monitor runs the agent on a hot sector", flush=True)
        w.control({"outside": {"temp_c": 22.0}})
        settle("3", tgt + 4.5)
        gw.agent = Agent(ScriptedLLM([
            {"tool_calls": [("get_readings", {"section": "3"})]},
            {"tool_calls": [("propose_action", {"section": "3", "device": "curtain", "value": 30,
                                                 "reason": "حر بالقطاع 3 والخارج أبرد", "expected_effect": "تهوية"})]},
            {"content": "فتحت نوافذ القطاع 3."},
        ]), gw.tools, gw.db)
        trig = gw.monitor_once()
        goals = [detail(e) for e in gw.db.events(1, kind="goal_received") if detail(e).get("source") == "monitor"]
        check(goals and "3" in goals[-1].get("goal", ""), "the monitor sent the agent a goal for sector 3",
              (goals[-1].get("goal", "") if goals else str(trig))[:100])
        check(until(lambda: node_target("3", "curtain") == 30, 8), "the agent opened sector 3's windows to 30 %",
              f"{node_target('4', 'curtain')}")
        gw.agent = None

        # 4. rules engine ---------------------------------------------------------------------
        print("\n4. rules engine", flush=True)
        n = len(w.cmds)
        res = propose("2", "fan", 80)
        time.sleep(1.5)
        check(res.get("status") == "rejected_by_rules" and "no fans" in " ".join(res.get("reasons", []))
              and not cmds_to("2", "fan", n), "this house has no fans: a fan command is refused by the rules, never sent",
              "; ".join(res.get("reasons", []))[:100])
        res = propose("2", "curtain", 45)
        check(res.get("status") == "done", "windows 30 % → 45 % (still opening) runs", f"{res.get('status')}")
        ack_ms = (gw.db.get_action(res.get("action_id")) or {}).get("ack_ms")
        check(ack_ms is not None and ack_ms < 5000, "ack within 5 s", f"{ack_ms} ms")
        n = len(w.cmds)
        res = propose("2", "curtain", 30)
        time.sleep(1.5)
        check(res.get("status") == "rejected_by_rules" and not cmds_to("2", "curtain", n),
              "closing the windows again within 5 min is rejected and never reaches the node",
              "; ".join(res.get("reasons", []))[:100])

        # 5. the ESP32 layer on its own ------------------------------------------------------
        print("\n5. ESP32 safety layer (commands straight to the node)", flush=True)
        a = w.raw_cmd("3", "mist", 400)
        check(a and a["status"] == "refused" and "300" in a.get("reason", ""), "mist 400 s is refused",
              (a or {}).get("reason", "no ack"))
        a = w.raw_cmd("3", "curtain", 0)
        check(a and a["status"] == "done" and a["state"]["curtain"] == 5, "curtain 0 % is held at 5 %",
              f"{(a or {}).get('state')}")
        w.control({"inside_rh": 86, "section": 3})
        check(until(lambda: (read("3", "rh") or 0) >= 80, 15), "sector 3 reads RH >= 80 %", f"rh={read('3', 'rh')}")
        a = w.raw_cmd("3", "mist", 60)
        check(a and a["status"] == "refused", "the node refuses mist at RH >= 80 %", (a or {}).get("reason", "no ack"))
        n = len(w.cmds)
        res = propose("3", "mist", 60)
        time.sleep(1.5)
        check(res.get("status") == "rejected_by_rules" and not cmds_to("3", "mist", n),
              "the rules engine refuses the same mist first, nothing sent", "; ".join(res.get("reasons", []))[:100])
        w.control({"inside_rh": 60, "section": 3})

        # 6. approval (C) with the API token ------------------------------------------------
        print("\n6. owner approval (C) and the API token", flush=True)
        res = propose("1", "notify_vet", "الشرب نازل بالقطاع 1")
        apid = res.get("approval_id")
        check(res.get("status") == "waiting_approval", "informing the vet waits for the owner", f"{res.get('status')}")
        r = api.post(f"/approvals/{apid}", json={"approve": True})
        check(r.status_code == 401, "approving without X-FG-Token is refused", f"HTTP {r.status_code}")
        r = api.post(f"/approvals/{apid}", json={"approve": True}, headers={"X-FG-Token": TOKEN})
        body = r.json() if r.status_code == 200 else {}
        check(r.status_code == 200 and body.get("code") == "approved", "approving with the token runs it",
              f"HTTP {r.status_code} {body.get('code')}")
        r = api.post(f"/approvals/{apid}", json={"approve": True}, headers={"X-FG-Token": TOKEN})
        check(r.status_code == 409, "a second decision on the same request is refused", f"HTTP {r.status_code}")

        # 7. unresponsive device, heater per sector ---------------------------------------------
        print("\n7. heater, and a device with no confirmation", flush=True)
        settle("3", tgt - 2.5)
        w.control({"fault": {"section": 3, "target": "heater", "mode": "unresponsive"}})
        time.sleep(1)
        def stove3():
            d = api.get("/readings").json()["3"].get("devices") or {}
            d = json.loads(d) if isinstance(d, str) else d
            return int(float(d.get("heater", 0)))
        up = min(3, stove3() + 1)                  # the stove moves one level at a time (rule since 15 Dec)
        res = propose("3", "heater", up, "برد")
        check(res.get("status") == "device_no_ack", f"stove one level up (to {up}) with no ack is not counted as done",
              f"{res.get('category')}/{res.get('status')}")
        w.control({"fault": {"section": 3, "target": "heater", "mode": None}})
        time.sleep(1)
        up = min(3, stove3() + 1)
        res = propose("3", "heater", up, "برد")
        check(res.get("status") == "done", f"sector 3's own stove goes one level up (to {up})",
              f"{res.get('category')}/{res.get('status')}")
        check(until(lambda: w.sec("3")["devices"]["actual"]["heater"] > up - 0.7, 40),
              "and it heats up toward that level in the simulation", f"heater {w.sec('3')['devices']['actual']['heater']}")
        res = propose("3", "heater", 0 if up >= 2 else 3, "برد")
        check(res.get("status") == "rejected_by_rules", "a jump of two levels while cold is refused",
              f"{res.get('category')}/{res.get('status')}")

        # 8. sensor fault ----------------------------------------------------------------------
        print("\n8. sensor fault", flush=True)
        w.control({"fault": {"section": 2, "target": "C2", "mode": "dead"}})
        check(until(lambda: read("2", "ok") in (0, False), 15), "sector 2 sends ok=false (its SCD41 is dead)")
        n = len(w.cmds)
        res = propose("2", "fan", 90)
        time.sleep(1.5)
        check(res.get("status") == "rejected_by_rules" and not cmds_to("2", "fan", n),
              "no equipment command on a faulty sensor", "; ".join(res.get("reasons", []))[:100])

        # 9. >= 35 °C on the node ------------------------------------------------------------
        print("\n9. 35 °C rule on the node", flush=True)
        w.control({"inside_temp_c": 37.0, "section": 1})
        check(until(lambda: node_target("1", "curtain") == 100 and node_target("1", "alarm") == 1
                    and node_target("1", "heater") == 0, 20),
              "the board opens every window, puts the stove out and sounds the alarm by itself", f"{w.sec('1').get('devices', {}).get('target')}")
        a = w.raw_cmd("1", "fan", 50)
        check(a and a["status"] == "refused", "the board refuses to lower the fans", (a or {}).get("reason", "no ack"))
        until(lambda: (read("1", "temp") or 0) >= 35, 15)
        gw.monitor_once()
        dev = [detail(e) for e in gw.db.events(1, kind="deviation") if str(e.get("section")) == "1"]
        level = dev[-1].get("level") if dev else None
        check(level == "critical", "the gateway's monitor sees a critical state", f"level={level}")

        # 10. emergency rule -----------------------------------------------------------------
        print("\n10. approval expires in a critical state", flush=True)
        res = propose("1", "notify_vet", "حرارة عالية جداً في القطاع 1")
        apid = res.get("approval_id")
        with gw.db._lock:            # the 30 minutes, shortened: this request is already due
            gw.db.conn.execute("UPDATE approvals SET expires_at=? WHERE id=?", (time.time() - 1, apid))
            gw.db.conn.commit()
        gw.runner.expire_due()
        ap = gw.db.get_approval(apid) or {}
        emerg = gw.db.events(1, kind="emergency_fallback")
        steps = detail(emerg[-1]).get("steps", []) if emerg else []
        check(ap.get("status") == "expired" and emerg and all(s.split("=")[0] in ("alarm", "worker_task", "fan", "curtain", "heater") for s in steps),
              "the expired request never runs; only safe steps did", "; ".join(steps)[:150])
        w.control({"inside_temp_c": tgt, "section": 1})

        # 11. heartbeat lost -----------------------------------------------------------------
        print("\n11. gateway heartbeat lost", flush=True)
        beating.clear()
        check(until(lambda: all((w.sec(s).get("node") or {}).get("mode") == "fallback" for s in SECS), FALLBACK_S + 15),
              f"after {FALLBACK_S} s without heartbeat every board runs its fallback thermostat")
        beating.set()
        check(until(lambda: all((w.sec(s).get("node") or {}).get("mode") == "normal" for s in SECS), 10),
              "heartbeat back: every board returns to normal")

        # 12. power cut on one sector ----------------------------------------------------------
        print("\n12. power cut on sector 3", flush=True)
        w.control({"offline": True, "section": 3})
        check(until(lambda: gw.bus.status.get("3") == "offline", 15), "Last Will: sector 3 reported offline", f"{gw.bus.status}")
        last = (gw.db.latest("3") or {}).get("id")
        l1 = (gw.db.latest("1") or {}).get("id")
        time.sleep(3)
        check((gw.db.latest("3") or {}).get("id") == last, "no more readings from sector 3")
        check(until(lambda: (gw.db.latest("1") or {}).get("id") != l1, 10), "the other sectors keep working")
        gw.stale_s = lambda: 2.0               # the gateway's 3 minutes, shortened for the test
        time.sleep(2.5)
        res = propose("3", "fan", 80)
        check(res.get("status") == "rejected_by_rules", "a silent board gets no equipment commands",
              "; ".join(res.get("reasons", []))[:100])

        # 13. the worker -----------------------------------------------------------------------
        print("\n13. simulated worker (worker.py, 3D house)", flush=True)
        import argparse

        from worker import Worker

        class TestWorker(Worker):
            def _get(self, path):                 # the API in this process, not over HTTP
                return api.get(path).json()
        wk = TestWorker(argparse.Namespace(host="127.0.0.1", port=PORT, api="", every_s=0.5, walk_min=0.05,
                                           fix_min=0.05, litter_min=0.05, check_min=0.05, no_report=True))

        def work(cond, seconds=25):
            def go():
                wk.poll()
                wk.step()
                return cond()
            return until(go, seconds)

        def last_note():
            return (wk.log[-1]["text"] if wk.log else "no worker log")[:120]
        res = propose("3", "worker_task", "تفقّد عقدة القطاع 3، ما عم توصل قراءاتها")
        check(res.get("status") == "done", "worker task: check sector 3's board", f"{res.get('status')}")
        check(work(lambda: gw.bus.status.get("3") == "online"), "the worker puts the power back: sector 3 online", last_note())
        check(until(lambda: (gw.db.latest("3") or {}).get("id") != last, 15), "readings from sector 3 again")
        gw.stale_s = lambda: 180.0
        w.control({"water_factor": 0.5, "section": 1})
        until(lambda: (w.sec("1").get("tank") or {}).get("factor") == 0.5, 5)
        res = propose("1", "worker_task", "تفقّد خط الشرب في القطاع 1، الشرب أقل من المتوقع")
        check(work(lambda: (w.sec("1").get("tank") or {}).get("factor") == 1.0),
              "the worker clears the blocked drinker line: water back to normal", last_note())
        lvl = (w.sec("1").get("tank") or {}).get("level_l", 0)
        res = propose("1", "worker_task", "عبّي خزان القطاع 1")
        check(work(lambda: (w.sec("1").get("tank") or {}).get("level_l", 0) >= cfg["tank"]["capacity_l"] - 0.01),
              "the worker refills the tank", f"{lvl:.1f} → {(w.sec('1').get('tank') or {}).get('level_l')} L")
        res = propose("2", "worker_task", "افحص حساس الحرارة والرطوبة في القطاع 2")
        check(work(lambda: read("2", "ok") in (1, True), 30), "the worker fixes the sensor: sector 2 reads ok again", last_note())
        w.control({"fault": {"section": 3, "target": "fan", "mode": "stuck"}})
        until(lambda: (w.sec("3").get("devices") or {}).get("faults", {}).get("fan"), 5)
        res = propose("3", "worker_task", "المروحة معطلة بالقطاع 3، صلّحها")
        check(work(lambda: not (w.sec("3").get("devices") or {}).get("faults", {}).get("fan")),
              "the worker fixes the stuck fan", last_note())

        # 14. water follows the gateway's Aviagen expectation ----------------------------------
        print("\n14. water", flush=True)
        import importlib.util
        spec = importlib.util.spec_from_file_location("ref", GATEWAY / "flockguard" / "reference.py")
        ref = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ref)

        def house_now():
            """(litres in all the tanks, what the whole flock should drink per hour right now)."""
            st = w.state
            per = st.get("birds_per_agent", 1)
            exp = sum(ref.expected_water_l(age, sum(1 for v in st["chicks"]["sector"] if v == int(s)) * per, 1.0,
                                           w.sec(s)["mean"]["temp"])["mid"] for s in SECS)
            return sum((w.sec(s).get("tank") or {}).get("level_l", 0) for s in SECS), exp
        # the chicks walk between sectors, so one tank's share moves; the whole house's does not
        (l0, e0), t0 = house_now(), time.time()
        time.sleep(45)
        (l1_, e1) = house_now()
        per_h = (l0 - l1_) / ((time.time() - t0) / 3600)
        exp = (e0 + e1) / 2
        check(exp > 0 and abs(per_h - exp) < 0.1 * exp, "the flock drinks what the gateway expects (Aviagen, real time)",
              f"{per_h:.2f} L/h vs {exp:.2f} L/h for {w.state.get('birds')} birds")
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
