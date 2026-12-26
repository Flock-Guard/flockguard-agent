"""End-to-end camera test (camera branch): the 3D house with a simulated top-view camera per section,
the real gateway over real MQTT, no LLM.

    cd sim/twin
    ../../gateway/.venv/bin/python test_camera_live.py         (about 3 minutes)

It starts its own broker (port 1896), house_node.py --camera at ×60 (one frame a house minute =
one a second), and the gateway in this process with a fresh database. It checks that:
  frames from every section reach the gateway, and GET /camera reads them
  frames carry numbers only: no image, and not the simulator's true count
  the live chicks, moving as the simulation moves them, are never flagged as still (45 min; a spot
  inside a crowd, where birds take turns, or at the edge of the picture, is only counted in still_unsure)
  a bird that goes down under section 2's camera is flagged after 30 house minutes, at its place,
  and the gateway sends the worker one task to check it
  on a cold night, with the stoves lit, section 1's camera sees the chicks crowd at the stove
Exit code 0 = every check passed.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
GATEWAY = HERE.parent.parent / "gateway"
BIN = "Scripts" if sys.platform == "win32" else "bin"
EXE = ".exe" if sys.platform == "win32" else ""
PORT = int(os.environ.get("CAMERA_TEST_PORT", "1896"))
SPEED = 60
ok = bad = 0


def check(cond, what, extra=""):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print(("  ok   " if cond else "  FAIL ") + what + (f"  ({extra})" if extra else ""), flush=True)


def until(fn, timeout=15.0, every=0.5):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = fn()
        except Exception:  # noqa: BLE001
            v = None
        if v:
            return v
        time.sleep(every)
    return None


def free(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    twin_py = HERE / ".venv" / BIN / ("python" + EXE)
    amqtt = HERE / ".venv" / BIN / ("amqtt" + EXE)
    if not free(PORT):
        print(f"port {PORT} is in use (set CAMERA_TEST_PORT)")
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="fg-camera-test-"))
    (tmp / "broker.yaml").write_text(
        f"listeners:\n  default:\n    type: tcp\n    bind: 127.0.0.1:{PORT}\n"
        "plugins:\n  amqtt.plugins.authentication.AnonymousAuthPlugin:\n    allow_anonymous: true\n")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"})
    procs = []
    try:
        procs.append(subprocess.Popen([str(amqtt), "-c", str(tmp / "broker.yaml")], env=env,
                                      stdout=open(tmp / "broker.log", "w"), stderr=subprocess.STDOUT))
        if not until(lambda: not free(PORT), 20):
            print("broker did not start")
            return 2
        procs.append(subprocess.Popen(
            [str(twin_py), "house_node.py", "--port", str(PORT), "--speed", str(SPEED), "--every", "60",
             "--warmup", "60", "--camera"],
            cwd=HERE, env=env, stdout=open(tmp / "node.log", "w", encoding="utf-8"), stderr=subprocess.STDOUT))

        cfg = tomllib.loads((HERE / "house.toml").read_text(encoding="utf-8"))
        secs = tuple(str(k) for k in range(1, int(cfg["house"]["sectors"]) + 1))
        age = int(cfg["flock"]["age_days"])
        os.environ.update({
            "FG_BUS": "mqtt", "FG_SECTIONS": ",".join(secs), "FG_MQTT_HOST": "127.0.0.1", "FG_MQTT_PORT": str(PORT),
            "FG_MQTT_USER": "", "FG_MQTT_PASSWORD": "",
            "FG_DB_PATH": str(tmp / "gateway.db"), "FG_BACKUP_DIR": str(tmp / "backups"),
            "FG_FLOCK_START": (dt.date.today() - dt.timedelta(days=age)).isoformat(),
            "FG_BIRDS_PER_SECTION": str(round(cfg["flock"]["birds"] / len(secs))),
            "FG_TANK_CAPACITY_L": str(cfg["tank"]["capacity_l"]),
            "FG_LLM_API_KEY": "", "FG_TELEGRAM_TOKEN": "", "FG_OWNER_CHAT_ID": "", "FG_WORKER_CHAT_ID": "",
            "FG_API_TOKEN": "", "FG_TIME_SCALE": str(SPEED),
            "FG_FAN_ROLE": "none", "FG_HEATER_LEVELS": str(int(cfg["heater"].get("levels", 1))),
        })
        for k in ("FG_SHARED_AIR", "FG_HEATER_SECTIONS", "FG_TANK_SECTIONS", "FG_WEATHER"):
            os.environ.pop(k, None)
        sys.path.insert(0, str(GATEWAY))
        sys.path.insert(0, str(HERE))
        import paho.mqtt.client as mqtt
        from fastapi.testclient import TestClient

        from flockguard.app import Gateway, create_api
        from flockguard.config import Config
        from gateway_link import SimWeather

        gw = Gateway(Config(), weather=SimWeather("127.0.0.1", PORT, cfg["outside"], "flockguard/house/state"))
        api = TestClient(create_api(gw))
        raw: dict[str, dict] = {}
        ctl = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="camera-test")
        ctl.on_message = lambda _c, _u, m: raw.__setitem__(m.topic, json.loads(m.payload))
        ctl.connect("127.0.0.1", PORT)
        ctl.subscribe("flockguard/+/camera")
        ctl.loop_start()

        def control(d):
            ctl.publish("flockguard/house/control", json.dumps(d), qos=1)

        def cam():
            return api.get("/camera").json()

        print("frames reach the gateway", flush=True)
        got = until(lambda: (lambda r: r if r["enabled"] and all(r["sections"][s]["frames"] >= 3 for s in secs) else None)(cam()), 60)
        check(bool(got), "GET /camera: frames from every section", got and {s: got["sections"][s]["frames"] for s in secs})
        fr = raw.get("flockguard/1/camera") or {}
        check(fr and not any(k in fr for k in ("image", "jpeg", "png", "sim_truth_n")),
              "a frame on MQTT has numbers only (no image, no simulator truth)", sorted(fr))
        r1 = (got or cam())["sections"]["1"]
        check(r1["view"]["stove_in_view"] and 10 < r1["view"]["area_m2"] < 16, "section 1's camera sees its stove",
              r1["view"])
        f = api.get("/camera/1/frame").json()
        check(isinstance(f.get("birds"), list) and f.get("stove"), "GET /camera/1/frame gives the detections")

        print("live chicks are not flagged as still (45 house minutes)", flush=True)
        flagged = []
        end = time.time() + 45 * 60 / SPEED
        while time.time() < end:
            flagged += [(s, x) for s in secs for x in cam()["sections"][s]["still"]]
            time.sleep(1)
        check(not flagged, "no live chick flagged", flagged[:3])

        print("a bird goes down under section 2's camera", flush=True)
        control({"down": True, "section": 2})
        hit = until(lambda: cam()["sections"]["2"]["still"], 40 * 60 / SPEED + 20, every=1)
        check(bool(hit), "flagged after 30 house minutes", hit)
        if hit:
            r2 = cam()["sections"]["2"]
            v = r2["view"]
            s0 = hit[0]
            check(v["x0"] <= s0["x"] <= v["x1"] and v["y0"] <= s0["y"] <= v["y1"] and s0["still_min"] >= 30,
                  "at a place inside the view, still ≥ 30 min", s0)
            check(len(hit) == 1, "only that one bird", len(hit))
            check(all("يحتاج نظرة" in t and "ميت" not in t and "مريض" not in t for t in r2["still_ar"]),
                  "worded as «needs a look», never a diagnosis", r2["still_ar"])
            out = gw.check_camera()
            rows = gw.db.conn.execute("SELECT device, section, value FROM actions WHERE device = 'worker_task'").fetchall()
            check(any(o.get("still") for o in out) and any(r[1] == "2" and "لم يتحرّك" in json.loads(r[2]) for r in rows),
                  "the gateway sends the worker one task to check it", [json.loads(r[2])[:70] for r in rows])
            check(not [o for o in gw.check_camera() if o.get("still")], "and doesn't send it twice")
        others = [x for s in ("1", "3") for x in cam()["sections"][s]["still"]]
        check(not others, "nothing flagged in sections 1 and 3", others[:2])

        print("cold night: the chicks huddle", flush=True)
        control({"scenario": "cold_night"})
        crowd = until(lambda: (lambda r: r if r["layout"] == "huddled" and r["confirmed"] else None)(cam()["sections"]["1"]),
                      90, every=1)
        r = crowd or cam()["sections"]["1"]
        check(bool(crowd), "section 1: huddled, confirmed by 3 frames",
              {k: r.get(k) for k in ("seen", "expected_if_even", "ratio", "nn_m", "layout")})
        check(r.get("sign") == "cold" and "برد" in (r.get("sign_ar") or ""), "read as a sign of cold", r.get("sign_ar"))
        st = gw.bus.device_state("1")
        print(f"    (stove level in section 1: {st.get('heater')}, reading {(gw.db.latest('1') or {}).get('temp')} °C)")
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
    print(f"\n{ok}/{ok + bad} checks passed  (logs in {tmp})")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
