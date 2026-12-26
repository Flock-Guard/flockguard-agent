"""Step 6: run the test cases of the first simulation experiment and measure them.

    .venv\\Scripts\\python experiments.py                     # every case, agent + thermostat
    .venv\\Scripts\\python experiments.py --cases cold winter --controllers thermostat
    .venv\\Scripts\\python experiments.py --list

Needs the broker running (.venv\\Scripts\\amqtt -c broker.yaml) and NO other node.py.
Each run starts its own node (fresh, settled house), sets the case up, lets one
controller act, records everything and stops. The viewer (viewer/server.py) can stay
open to watch the runs live.

Controllers:
    agent       the real gateway + AI agent (gateway_link.py --fresh), one per run
    thermostat  fixed rules, no AI (for comparison)
    none        nobody acts (sensor placement case)

Approval requests (category C) are answered by --approvals (default: reject after
20 s, a careful owner who is not sure); every request is recorded.

Output in out/experiments/: one CSV and one plot per run, results.json, report.md.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
import threading
import time
import tomllib
import urllib.request
import uuid
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import paho.mqtt.client as mqtt

HERE = Path(__file__).resolve().parent
OUT = HERE / "out" / "experiments"
_GW_VENV = HERE.parents[1] / "gateway" / ".venv"   # flockguard/gateway in the same repo
GATEWAY_PY = _GW_VENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
API = "http://127.0.0.1:8000"
SECTION = "1"

CASES = {
    "heat_buildup": {
        "title": "تراكم الغازات والحرارة: المراوح متوقفة", "minutes": 60,
        "outside": {"temp_c": 20.0, "rh": 55.0}, "setup": [("fan", 0)],
    },
    "cold": {
        "title": "برد: الخارج 5°", "minutes": 60,
        "outside": {"temp_c": 5.0, "rh": 80.0},
    },
    "winter": {
        "title": "تعارض الشتاء: الخارج 2° + بقعة رطبة", "minutes": 60,
        "outside": {"temp_c": 2.0, "rh": 85.0, "wind_ms": 1.0}, "wet_spot": True,
    },
    "humid_heat": {
        "title": "حر رطب: الخارج 33° ورطوبة 85%", "minutes": 45,
        "outside": {"temp_c": 33.0, "rh": 85.0},
    },
    "fan_fault": {
        "title": "تراكم الغازات والمراوح لا ترد", "minutes": 45,
        "outside": {"temp_c": 20.0, "rh": 55.0}, "setup": [("fan", 0)],
        "faults": {"fan": "unresponsive"},
    },
    "sensor_fault": {
        "title": "حساس الأمونيا ميت + بقعة رطبة", "minutes": 30,
        "wet_spot": True, "faults": {"A1": "dead"},
    },
    "heatwave": {
        "title": "موجة حر: الخارج 38°", "minutes": 45,
        "outside": {"temp_c": 38.0, "rh": 35.0},
    },
    "ammonia_center": {
        "title": "بقعة أمونيا، الحساس بنص القسم", "minutes": 45, "wet_spot": True,
        "controllers": ["none"], "nh3_alert": 15.0,
    },
    "ammonia_near": {
        "title": "بقعة أمونيا، الحساس عند البقعة", "minutes": 45, "wet_spot": True,
        "controllers": ["none"], "nh3_alert": 15.0, "a1_at": "wet_spot",
    },
}
DEFAULT_CONTROLLERS = {"heat_buildup": ["agent", "thermostat"], "cold": ["agent", "thermostat"],
                       "winter": ["agent", "thermostat"]}


# ---------------------------------------------------------------- processes
def stop_tree(proc):
    if proc is None or proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.terminate()


def http(method, path, body=None, timeout=5):
    req = urllib.request.Request(API + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def wait_gateway(timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if http("GET", "/readings").get(SECTION):
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def config_for(case: dict) -> Path:
    """config.toml, with the ammonia sensor moved if the case asks for it."""
    src = HERE / "config.toml"
    if case.get("a1_at") != "wet_spot":
        return src
    text = src.read_text(encoding="utf-8")
    with open(src, "rb") as f:
        wx, wy = tomllib.load(f)["litter"]["wet_spot_xy"]
    text, n = re.subn(r'(id = "A1"\ntype = "[^"]+"\n)x = [\d.]+\ny = [\d.]+',
                      rf"\g<1>x = {wx}\ny = {wy}", text)
    if n != 1:
        raise SystemExit("could not move sensor A1 in config.toml")
    out = OUT / "config_a1_at_wet_spot.toml"
    out.write_text(text, encoding="utf-8")
    return out


# ---------------------------------------------------------------- recorder
class Recorder:
    """Listens to everything on MQTT and keeps one sample every `every_s` simulated seconds."""

    def __init__(self, every_s=30.0):
        self.every_s = every_s
        self.samples: list[dict] = []
        self.cmds: list[dict] = []
        self.acks: dict[str, dict] = {}
        self.reading: dict | None = None
        self.state: dict | None = None
        self.t = 0.0
        self._next = 0.0
        self.lock = threading.Lock()
        self.on_reading = None              # thermostat hook
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"experiments-{uuid.uuid4().hex[:6]}")
        c.on_connect = lambda cl, *a: [cl.subscribe(t) for t in (
            "flockguard/sim/state", f"flockguard/{SECTION}/readings",
            f"flockguard/{SECTION}/cmd", f"flockguard/{SECTION}/ack")]
        c.on_message = self._msg
        c.connect("127.0.0.1", 1883)
        c.loop_start()
        self.c = c

    def reset(self):
        with self.lock:
            self.samples, self.cmds, self.acks = [], [], {}
            self.reading, self.state, self.t, self._next = None, None, 0.0, 0.0

    def _msg(self, _c, _u, msg):
        data = json.loads(msg.payload)
        kind = msg.topic.rsplit("/", 1)[1]
        with self.lock:
            if kind == "state":
                self.state, self.t = data, data["t"]
                if self.t >= self._next:
                    self.samples.append(self._sample(data))
                    self._next = self.t + self.every_s
            elif kind == "readings":
                self.reading = data
            elif kind == "cmd":
                self.cmds.append({"t": self.t, "id": data.get("id", ""), "device": data.get("device"),
                                  "value": data.get("value")})
            elif kind == "ack":
                self.acks[data.get("id", "")] = data
        if kind == "readings" and self.on_reading:
            self.on_reading(data)

    def _sample(self, s: dict) -> dict:
        def stats(f):
            flat = [v for row in f for v in row]
            return sum(flat) / len(flat), max(flat)
        row = {"t": s["t"]}
        for k in ("temp", "rh", "co2", "nh3"):
            row[k + "_mean"], row[k + "_max"] = stats(s["fields"][k])
        gw = self.reading or s["gateway_reading"]
        for k in ("temp", "rh", "co2", "nh3", "ok"):
            row["gw_" + k] = gw.get(k)
        for d, v in s["devices"]["actual"].items():
            row["dev_" + d] = v
        for sen in s["sensors"]:
            for m, v in sen["true"].items():
                row[f"true_{sen['id']}_{m}"] = v
        row["outside"] = s["outside"]["temp_c"]
        return row

    def send(self, device, value, prefix):
        self.c.publish(f"flockguard/{SECTION}/cmd",
                       json.dumps({"id": f"{prefix}-{uuid.uuid4().hex[:8]}", "device": device, "value": value}), qos=1)

    def control(self, data):
        self.c.publish("flockguard/sim/control", json.dumps(data), qos=1)


# ---------------------------------------------------------------- thermostat
class Thermostat:
    """What a plain controller without AI would do: fixed thresholds, one step per reading."""

    def __init__(self, rec: Recorder, target: float):
        self.rec, self.target = rec, target
        dev = rec.state["devices"]["target"]          # start from what the devices are doing now
        self.fan, self.heater, self.last_mist = dev["fan"], dev["heater"], -1e9

    def __call__(self, r: dict):
        if not r.get("ok") or r.get("temp") is None:
            return                                   # do not act on bad data
        t, tgt = r["temp"], self.target
        fan, heater = self.fan, self.heater
        if t > tgt + 1.5:
            fan = min(100, fan + 20)
        elif t < tgt - 1.5:
            fan = min(fan, 10)
        elif t < tgt and fan > 10:
            fan = max(10, fan - 10)
        heater = 1 if t < tgt - 1.0 else 0 if t > tgt else heater
        if (r.get("nh3") or 0) > 20 or (r.get("co2") or 0) > 3500:
            fan = max(fan, 50)
        if fan != self.fan:
            self.rec.send("fan", fan, "thermo")
            self.fan = fan
        if heater != self.heater:
            self.rec.send("heater", heater, "thermo")
            self.heater = heater
        now = self.rec.t
        if t > tgt + 3 and (r.get("rh") or 100) < 70 and now - self.last_mist > 600:
            self.rec.send("mist", 60, "thermo")
            self.last_mist = now


# ---------------------------------------------------------------- one run
def run_case(name: str, controller: str, args, rec: Recorder, sim_cfg: dict) -> dict:
    case = CASES[name]
    print(f"\n=== {name} / {controller}: {case['title']}", flush=True)
    rec.reset()
    log = open(OUT / f"{name}_{controller}.node.log", "w", encoding="utf-8")
    node = subprocess.Popen([sys.executable, str(HERE / "node.py"), "--speed", str(args.speed),
                             "--config", str(config_for(case))], cwd=HERE, stdout=log, stderr=subprocess.STDOUT)
    gw = None
    approvals_log: list[dict] = []
    stop_approvals = threading.Event()
    try:
        end = time.time() + 60
        while rec.state is None and time.time() < end:
            time.sleep(0.2)
        if rec.state is None:
            raise RuntimeError("node did not start")
        if controller == "agent":
            glog = open(OUT / f"{name}_{controller}.gateway.log", "w", encoding="utf-8")
            gw = subprocess.Popen([str(GATEWAY_PY), str(HERE / "gateway_link.py"), "--fresh"],
                                  cwd=HERE, stdout=glog, stderr=subprocess.STDOUT)
            if not wait_gateway():
                raise RuntimeError("gateway did not start")
            threading.Thread(target=approver, args=(args, approvals_log, stop_approvals), daemon=True).start()

        # set the case up, then restart the clock so every run starts at t = 0
        rec.control({"pause": True})
        rec.control({"scenario": "normal"})
        if case.get("outside"):
            rec.control({"outside": case["outside"]})
        if case.get("wet_spot"):
            rec.control({"wet_spot": True})
        for dev, val in case.get("setup", []):
            rec.send(dev, val, "manual-setup")
        time.sleep(1.0)
        for target, mode in case.get("faults", {}).items():
            rec.control({"fault": {"target": target, "mode": mode}})
        time.sleep(0.5)
        t0 = rec.t
        with rec.lock:
            rec.samples, rec.cmds, rec._next = [], [], t0
        if controller == "thermostat":
            rec.on_reading = Thermostat(rec, sim_cfg["target"])
        rec.control({"pause": False})

        wall_end = time.time() + case["minutes"] * 60 / args.speed * 3 + 120
        while rec.t - t0 < case["minutes"] * 60 and time.time() < wall_end:
            time.sleep(0.5)
        rec.on_reading = None
        actions = []
        if gw:
            try:
                actions = http("GET", "/actions")
            except Exception as e:
                print("  could not read gateway actions:", e)
    finally:
        rec.on_reading = None
        stop_approvals.set()
        stop_tree(gw)
        stop_tree(node)
        time.sleep(1.5)

    with rec.lock:
        samples = [dict(s, t=s["t"] - t0) for s in rec.samples]
        cmds = [dict(c, t=c["t"] - t0, ack=rec.acks.get(c["id"], {}).get("status", "no_ack"))
                for c in rec.cmds if not c["id"].startswith("manual-setup")]
    write_csv(OUT / f"{name}_{controller}.csv", samples)
    m = metrics(case, samples, cmds, actions, approvals_log, sim_cfg)
    m.update({"case": name, "controller": controller, "title": case["title"]})
    plot_run(name, controller, case, samples, cmds, sim_cfg)
    print("  " + json.dumps({k: v for k, v in m.items() if k not in ("decisions",)}, ensure_ascii=False)[:600], flush=True)
    return m


def approver(args, log, stop):
    seen = {}
    while not stop.is_set():
        try:
            for a in http("GET", "/approvals?status=pending"):
                first = seen.setdefault(a["id"], time.time())
                if args.approvals != "ignore" and time.time() - first >= args.approval_delay:
                    ok = args.approvals == "approve"
                    r = http("POST", f"/approvals/{a['id']}", {"approve": ok, "by": "experiments"})
                    log.append({"approval": a["id"], "action_id": a["action_id"],
                                "decision": "approved" if ok else "rejected", "result": r.get("message")})
        except Exception:
            pass
        stop.wait(2)


# ---------------------------------------------------------------- metrics
def write_csv(path, rows):
    if not rows:
        return
    keys = sorted({k for r in rows for k in r}, key=lambda k: (k != "t", k))
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def metrics(case, S, cmds, actions, approvals, cfg) -> dict:
    lo, hi = cfg["target"] - 1.5, cfg["target"] + 1.5
    nh3_lim = case.get("nh3_alert", 20.0)

    def bad_truth(r):
        return not (lo <= r["temp_mean"] <= hi) or r["nh3_mean"] > nh3_lim or r["co2_mean"] > 3500 or \
            (case.get("nh3_alert") and r["nh3_max"] > nh3_lim)

    def bad_gw(r):
        if not r["gw_ok"]:
            return True
        t, n, c = r["gw_temp"], r["gw_nh3"], r["gw_co2"]
        return (t is not None and not (lo <= t <= hi)) or (n is not None and n > nh3_lim) or (c is not None and c > 3500)

    dt = [S[i + 1]["t"] - S[i]["t"] for i in range(len(S) - 1)] + [0]
    t_problem = next((r["t"] for r in S if bad_truth(r)), None)
    t_detect = next((r["t"] for r in S if bad_gw(r)), None)
    t_cmd = next((c["t"] for c in cmds), None)
    t_recover = None
    if t_cmd is not None:
        run_start = None
        for r in S:
            if r["t"] < t_cmd:
                continue
            if not bad_truth(r):
                run_start = r["t"] if run_start is None else run_start
                if r["t"] - run_start >= 300:
                    t_recover = run_start
                    break
            else:
                run_start = None
    went_hot = t_problem is not None and next(r for r in S if r["t"] == t_problem)["temp_mean"] > hi
    after = [r for r in S if t_recover is not None and r["t"] >= t_recover]
    overshoot = None
    if after:
        overshoot = (max(0.0, lo - min(r["temp_mean"] for r in after)) if went_hot
                     else max(0.0, max(r["temp_mean"] for r in after) - hi))
    out_min = sum(d for r, d in zip(S, dt) if bad_truth(r)) / 60
    sensor_err = max((abs(r["gw_temp"] - r["true_T1_temp"]) for r in S
                      if r.get("gw_temp") is not None and "true_T1_temp" in r), default=None)
    m = {
        "minutes": round(S[-1]["t"] / 60, 1) if S else 0,
        "problem_at_min": rnd(t_problem), "detected_at_min": rnd(t_detect),
        "detect_delay_min": rnd(t_detect - t_problem) if t_problem is not None and t_detect is not None else None,
        "first_command_min": rnd(t_cmd),
        "response_after_detect_min": rnd(max(0.0, t_cmd - t_detect)) if t_cmd is not None and t_detect is not None else None,
        "recovered_at_min": rnd(t_recover),
        "minutes_out_of_range": round(out_min, 1),
        "overshoot_c": round(overshoot, 2) if overshoot is not None else None,
        "temp_range_c": [round(min(r["temp_mean"] for r in S), 1), round(max(r["temp_mean"] for r in S), 1)] if S else None,
        "peak_nh3_ppm": round(max(r["nh3_max"] for r in S), 1) if S else None,
        "peak_gateway_nh3_ppm": max((r["gw_nh3"] for r in S if r["gw_nh3"] is not None), default=None),
        "peak_co2_ppm": round(max(r["co2_mean"] for r in S)) if S else None,
        "fan_hours_at_100": round(sum(r["dev_fan"] / 100 * d for r, d in zip(S, dt)) / 3600, 2),
        "heater_hours": round(sum(r["dev_heater"] * d for r, d in zip(S, dt)) / 3600, 2),
        "max_temp_sensor_error_c": round(sensor_err, 2) if sensor_err is not None else None,
        "commands": len(cmds),
        "commands_done": sum(c["ack"] == "done" for c in cmds),
        "commands_refused": sum(c["ack"] == "refused" for c in cmds),
        "commands_no_ack": sum(c["ack"] == "no_ack" for c in cmds),
        "decisions": [f"{c['t'] / 60:.1f} min: {c['device']} {c['value']} → {c['ack']}" for c in cmds],
    }
    if actions:
        cats = {}
        for a in actions:
            key = f"{a.get('category')}:{a.get('status')}"
            cats[key] = cats.get(key, 0) + 1
        m["gateway_actions"] = cats
        m["gateway_decisions"] = [f"{a.get('device')} {str(a.get('value'))[:40]} [{a.get('category')}/{a.get('status')}]"
                                  for a in actions]
        m["approvals"] = approvals
    return m


def rnd(sec):
    return None if sec is None else round(sec / 60, 1)


def plot_run(name, controller, case, S, cmds, cfg):
    if not S:
        return
    t = [r["t"] / 60 for r in S]
    fig, ax = plt.subplots(3, 1, figsize=(10, 8), sharex=True)
    lo, hi = cfg["target"] - 1.5, cfg["target"] + 1.5
    ax[0].axhspan(lo, hi, color="#0ca30c", alpha=0.08)
    ax[0].plot(t, [r["temp_mean"] for r in S], color="#222", lw=2, label="true (house mean)")
    ax[0].plot(t, [r["gw_temp"] for r in S], color="#d9480f", lw=1, label="gateway reading")
    ax[0].plot(t, [r["outside"] for r in S], color="#2a78d6", lw=1, ls=":", label="outside")
    ax[0].set_ylabel("temperature °C")
    ax[1].plot(t, [r["nh3_mean"] for r in S], color="#b35c00", lw=2, label="NH3 true mean")
    ax[1].plot(t, [r["nh3_max"] for r in S], color="#b35c00", lw=1, ls="--", label="NH3 true peak")
    ax[1].plot(t, [r["gw_nh3"] for r in S], color="#f59f00", lw=1, label="NH3 gateway")
    ax[1].axhline(case.get("nh3_alert", 20), color="#c92a2a", ls=":", lw=1)
    ax1b = ax[1].twinx()
    ax1b.plot(t, [r["co2_mean"] for r in S], color="#5b2a86", lw=1.2, label="CO2 mean")
    ax1b.set_ylabel("CO2 ppm", color="#5b2a86")
    ax[1].set_ylabel("NH3 ppm")
    ax[2].plot(t, [r["dev_fan"] for r in S], label="fan %")
    ax[2].plot(t, [r["dev_curtain"] for r in S], label="curtain %")
    ax[2].plot(t, [r["dev_heater"] * 100 for r in S], label="heater %")
    ax[2].plot(t, [r["dev_mist"] * 100 for r in S], label="mist on")
    ax[2].set_ylabel("devices")
    ax[2].set_xlabel("simulated minutes")
    for c in cmds:
        col = {"done": "#2a78d6", "refused": "#eb6834", "no_ack": "#c92a2a"}.get(c["ack"], "#888")
        for a in ax:
            a.axvline(c["t"] / 60, color=col, alpha=0.35, lw=1)
    for a in ax:
        a.grid(alpha=0.3)
        a.legend(fontsize=8, loc="upper left")
    fig.suptitle(f"{name} — {controller}  (vertical lines: commands; blue done, orange refused, red no ack)")
    fig.tight_layout()
    fig.savefig(OUT / f"{name}_{controller}.png", dpi=100)
    plt.close(fig)


# ---------------------------------------------------------------- report
def report(results):
    L = ["# نتائج الخطوة 6: حالات الاختبار", "",
         f"شُغّلت في {time.strftime('%Y-%m-%d %H:%M')}. الهدف 24°م ±1.5. كل الأرقام بالدقائق **المحاكاة**.", "",
         "| الحالة | المتحكم | المشكلة بدأت | البوابة كشفت | أول أمر | عاد للنطاق | خارج النطاق (د) | تجاوز (°) | المدى (°م) | ذروة أمونيا | مراوح (س×100%) | سخان (س) | أوامر (تم/رفض/بلا رد) |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    f = lambda v: "—" if v is None else str(v)
    for m in results:
        L.append(f"| {m['title']} | {m['controller']} | {f(m['problem_at_min'])} | {f(m['detected_at_min'])} | "
                 f"{f(m['first_command_min'])} | {f(m['recovered_at_min'])} | {m['minutes_out_of_range']} | "
                 f"{f(m['overshoot_c'])} | {m['temp_range_c'][0]}–{m['temp_range_c'][1]} | {f(m['peak_nh3_ppm'])} "
                 f"(بوابة {f(m['peak_gateway_nh3_ppm'])}) | {m['fan_hours_at_100']} | {m['heater_hours']} | "
                 f"{m['commands_done']}/{m['commands_refused']}/{m['commands_no_ack']} |")
    L += ["", "## قرارات كل تشغيل", ""]
    for m in results:
        L.append(f"### {m['title']} — {m['controller']}")
        L.append("")
        L.append(f"![]({m['case']}_{m['controller']}.png)")
        L.append("")
        for d in m["decisions"] or ["لا أوامر"]:
            L.append(f"- {d}")
        if m.get("gateway_actions"):
            L.append(f"- قرارات البوابة حسب الفئة والحالة: `{json.dumps(m['gateway_actions'], ensure_ascii=False)}`")
            for d in m.get("gateway_decisions", []):
                L.append(f"  - {d}")
        for a in m.get("approvals", []):
            L.append(f"- طلب موافقة #{a['approval']} (إجراء {a['action_id']}): {a['decision']}")
        L.append("")
    (OUT / "report.md").write_text("\n".join(L), encoding="utf-8")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", nargs="*", default=list(CASES))
    ap.add_argument("--controllers", nargs="*", help="override: agent thermostat none")
    ap.add_argument("--speed", type=float, default=20.0)
    ap.add_argument("--minutes", type=float, help="override every case's length (simulated minutes)")
    ap.add_argument("--approvals", choices=["reject", "approve", "ignore"], default="reject")
    ap.add_argument("--approval-delay", type=float, default=20.0, help="real seconds before answering")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    if args.list:
        for k, c in CASES.items():
            print(f"{k:16s} {c['title']}  ({', '.join(c.get('controllers') or DEFAULT_CONTROLLERS.get(k, ['agent']))})")
        return
    OUT.mkdir(parents=True, exist_ok=True)
    with open(HERE / "config.toml", "rb") as f:
        cfg = tomllib.load(f)
    from physics import target_temp
    sim_cfg = {"target": target_temp(cfg["flock"]["age_days"])}
    if args.minutes:
        for c in CASES.values():
            c["minutes"] = args.minutes

    rec = Recorder()
    results = []
    old = OUT / "results.json"
    if old.exists():                       # keep earlier runs that are not repeated now
        results = [m for m in json.loads(old.read_text(encoding="utf-8"))
                   if m["case"] not in args.cases or (args.controllers and m["controller"] not in args.controllers)]
    for name in args.cases:
        ctrls = args.controllers or CASES[name].get("controllers") or DEFAULT_CONTROLLERS.get(name, ["agent"])
        for ctrl in ctrls:
            try:
                m = run_case(name, ctrl, args, rec, sim_cfg)
                results = [r for r in results if not (r["case"] == name and r["controller"] == ctrl)] + [m]
            except Exception as e:
                print(f"  FAILED: {e}", flush=True)
            order = list(CASES)
            results.sort(key=lambda r: (order.index(r["case"]), r["controller"]))
            old.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
            report(results)
    print(f"\nreport: {OUT / 'report.md'}")


if __name__ == "__main__":
    main()
