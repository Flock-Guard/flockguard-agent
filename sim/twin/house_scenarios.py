"""v2: run weather scenarios on the 3D house and record how the AI agent reacts.

Needs, on the same broker:
    .venv\\Scripts\\amqtt -c broker_house.yaml                                       (port 1884)
    .venv\\Scripts\\python house_node.py --port 1884 --speed 10
    <gateway venv>\\python gateway_link.py --house --fresh --port 1884 --api-port 8002
and, to watch it, .venv\\Scripts\\python viewer3d\\server.py --mqtt-port 1884 --gateway http://127.0.0.1:8002

    .venv\\Scripts\\python house_scenarios.py                      cold_night, humid, wet_spot
    .venv\\Scripts\\python house_scenarios.py --cases humid --minutes 40

For each case the house is reset (normal, settled), the scenario is applied, and the house runs
--minutes of simulated time. Every few seconds it samples the sector means, the devices and
the chick behaviour; at the end it reads what the gateway decided. Approval requests
(category B/C) are answered by --approvals after --approval-delay real seconds, like an owner
on Telegram. Output: out/house_scenarios/<case>.json and report.md.
"""
from __future__ import annotations

import argparse
import json
import queue
import sys
import threading
import time
import urllib.request
from pathlib import Path

import paho.mqtt.client as mqtt

import observer as obs
import worker as wk

HERE = Path(__file__).resolve().parent
OUT = HERE / "out" / "house_scenarios"

CASES = {
    "normal": "طبيعي: يوم شتوي رطب، الخارج 12° ورطوبة 90% (حالة ضابطة: لازم الوكيل ما يعمل شي كبير)",
    "cold_night": "ليلة باردة: الخارج 2° ورطوبة 85% وريح شمالية 4 م/ث",
    "humid": "رطوبة عالية: يوم دافئ رطب، الخارج 24° ورطوبة 97% وريح خفيفة",
    "wet_spot": "بقعة مي: مشرب يسرّب في القطاع 2",
    "draft": "تيار هواء: الخارج 8° وريح شمالية قوية 9 م/ث",
    "heat": "حر: الخارج 31° ورطوبة 40%",
}
STATUS_AR = {"done": "نُفّذ", "waiting_approval": "ينتظر موافقة", "rejected_by_rules": "رفضته القواعد",
             "rejected_by_owner": "رفضه المالك", "device_refused": "رفضه الجهاز", "device_no_ack": "لا رد من الجهاز"}


class Link:
    def __init__(self, host, port):
        self.latest = None
        self.lock = threading.Lock()
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"house-scenarios-{int(time.time())}")
        c.on_connect = lambda cl, *_: cl.subscribe("flockguard/house/state")
        c.on_message = self._msg
        c.connect(host, port)
        c.loop_start()
        self.c = c

    def _msg(self, _c, _u, m):
        try:
            d = json.loads(m.payload)
        except ValueError:
            return
        with self.lock:
            self.latest = d

    def state(self):
        with self.lock:
            return self.latest

    def control(self, data):
        self.c.publish("flockguard/house/control", json.dumps(data), qos=1)


def http(api, method, path, body=None):
    req = urllib.request.Request(api + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers=wk._headers())
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def sample(st) -> dict:
    out = {"t_min": round(st["t"] / 60, 2), "sectors": []}
    for s in st["sectors"]:
        b = s["behaviour"]
        out["sectors"].append({
            "id": s["id"], "mean": s["mean"], "reading": s["reading"], "devices": s["devices"]["target"],
            "actual": s["devices"]["actual"], "chicks": b.get("state"), "probs": b.get("probs"),
            "felt_c": b.get("felt_c"), "near_heater": b.get("near_heater"),
            "wet_m2": wk.Worker.wet_m2(st, s["id"], 0.3)})
    out["leak"] = bool((st.get("wet_spot") or {}).get("on"))
    return out


def wait_t(link, cond, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        st = link.state()
        if st and cond(st):
            return st
        time.sleep(0.2)
    raise SystemExit("house node not answering on flockguard/house/state")


def approver(args, log, stop):
    seen: dict[int, float] = {}
    while not stop.is_set():
        try:
            for a in http(args.api, "GET", "/approvals?status=pending"):
                first = seen.setdefault(a["id"], time.time())
                if args.approvals != "ignore" and time.time() - first >= args.approval_delay:
                    ok = args.approvals == "approve"
                    r = http(args.api, "POST", f"/approvals/{a['id']}", {"approve": ok, "by": "house_scenarios"})
                    log.append({"approval": a["id"], "action_id": a.get("action_id"), "request": a,
                                "decision": "approved" if ok else "rejected", "result": r.get("message")})
        except Exception as e:  # noqa: BLE001  the gateway may be busy; try again
            print("approver:", e, flush=True)
        stop.wait(2)


def run_case(args, link, name, cam=None, man=None) -> dict:
    print(f"\n=== {name}: {CASES[name]}", flush=True)
    # every case starts from the configured flock age (a change on the viewer's age slider must not leak in)
    link.control({"age_days": int(args.age)})
    time.sleep(0.5)
    link.control({"reset": True})
    wait_t(link, lambda st: st["t"] < 30)
    cam_stop = threading.Event()
    if cam:
        cam.reset()
        cam.reports = []
        time.sleep(1)
        threading.Thread(target=cam.run, args=(cam_stop,), daemon=True).start()
    if man:
        man.reset()
        man.log = []
        threading.Thread(target=man.run, args=(cam_stop,), daemon=True).start()
    link.control({"speed": args.speed, "scenario": name})
    t0_wall = time.time()
    samples, log, stop = [], [], threading.Event()
    threading.Thread(target=approver, args=(args, log, stop), daemon=True).start()
    last_print = 0.0
    try:
        while True:
            st = link.state()
            if st:
                samples.append(sample(st))
                if st["t"] / 60 - last_print >= 5:
                    last_print = st["t"] / 60
                    line = "  ".join(f"S{x['id']} {x['mean']['temp']:.1f}° {x['mean']['rh']:.0f}% "
                                     f"NH3 {x['mean']['nh3']:.0f} c{x['devices']['curtain']} h{x['devices']['heater']} "
                                     f"[{x['chicks']}]" for x in samples[-1]["sectors"])
                    print(f"  {st['t'] / 60:5.1f} min  {line}", flush=True)
                if st["t"] / 60 >= args.minutes:
                    break
            time.sleep(args.sample_s)
    finally:
        stop.set()
        cam_stop.set()
    if cam:
        while cam.busy.locked():       # let a report in flight finish
            time.sleep(1)
    actions = [a for a in http(args.api, "GET", "/actions") if a["ts"] >= t0_wall]
    events = [e for e in http(args.api, "GET", "/events?hours=2") if e.get("ts", 0) >= t0_wall] \
        if args.events else []
    actions.sort(key=lambda a: a["ts"])
    for a in actions:   # sim minute of each decision, from the wall clock
        a["t_min"] = round((a["ts"] - t0_wall) * args.speed / 60, 1)
    result = {"case": name, "title": CASES[name], "speed": args.speed, "minutes": args.minutes,
              "samples": samples, "actions": actions, "approvals": log,
              "camera": list(cam.reports) if cam else None, "worker": list(man.log) if man else None,
              "events": events,
              "house_events": (link.state() or {}).get("events", [])}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}{tag(cam, man)}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def tag(cam, man) -> str:
    return ("" if cam else "_no_camera") + ("_worker" if man else "")


def summary(r) -> list[str]:
    S = r["samples"]
    L = [f"## {r['case']} — {r['title']}", ""]
    first, last = S[0], S[-1]
    L.append("| القطاع | الحرارة بداية→نهاية (أدنى) | الرطوبة | NH3 | فرشة مبللة أعلى→نهاية | "
             "الستارة / الدفاية بالنهاية | الصيصان بداية→نهاية |")
    L.append("|---|---|---|---|---|---|---|")
    for i in range(len(last["sectors"])):
        a, b = first["sectors"][i], last["sectors"][i]
        tmin = min(s["sectors"][i]["mean"]["temp"] for s in S)
        rhmax = max(s["sectors"][i]["mean"]["rh"] for s in S)
        nh3max = max(s["sectors"][i]["mean"]["nh3"] for s in S)
        L.append(f"| {b['id']} | {a['mean']['temp']:.1f} → {b['mean']['temp']:.1f} ({tmin:.1f}) | "
                 f"{a['mean']['rh']:.0f} → {b['mean']['rh']:.0f} (أعلى {rhmax:.0f}) % | أعلى {nh3max:.0f} ppm | "
                 f"{max(s['sectors'][i].get('wet_m2', 0) for s in S):g} → {b.get('wet_m2', 0):g} م² | "
                 f"{b['devices']['curtain']} % / {'تعمل' if b['devices']['heater'] else 'مطفأة'} | "
                 f"{a['chicks']} → {b['chicks']} |")
    if r.get("camera") is not None:
        L += ["", "**ما بعتته الكاميرا للـ agent:**", ""]
        if not r["camera"]:
            L.append("- ولا شي.")
        for c in r["camera"]:
            L.append(f"- د{c['t_min']:g} · قسم {c['section']} · {c['kind']}")
    if r.get("worker") is not None:
        L += ["", "**العامل (worker.py):**", ""]
        if not r["worker"]:
            L.append("- ما وصله شي.")
        for w in r["worker"]:
            L.append(f"- د{w['t_min']:g} · {w['text']}")
        on = next((i for i, s in enumerate(S) if s.get("leak")), None)
        if on is not None:
            off = next((s["t_min"] for s in S[on:] if not s.get("leak")), None)
            L.append(f"- التسريب انسكّر بالدقيقة {off:g}." if off is not None else "- التسريب ضل شغّال لآخر الحالة.")
    L += ["", "**قرارات الـ agent:**", ""]
    if not r["actions"]:
        L.append("- لا قرارات.")
    for a in r["actions"]:
        try:
            v = json.loads(a["value"])
        except (TypeError, ValueError):
            v = a["value"]
        v = v if not isinstance(v, str) or len(v) < 90 else v[:90] + "…"
        L.append(f"- د{a['t_min']:g} · قسم {a['section']} · {a['device']} = {v} · فئة {a['category']} · "
                 f"{STATUS_AR.get(a['status'], a['status'])} — {(a.get('reason') or '')[:220]}")
    for p in r["approvals"]:
        L.append(f"- طلب موافقة #{p['approval']}: {p['decision']}")
    L.append("")
    return L


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default="cold_night,humid,wet_spot")
    ap.add_argument("--minutes", type=float, default=60.0, help="simulated minutes per case")
    ap.add_argument("--age", type=int, default=7, help="flock age (days) each case starts from")
    ap.add_argument("--speed", type=float, default=10.0)
    ap.add_argument("--sample-s", type=float, default=3.0, help="real seconds between samples")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1884)
    ap.add_argument("--api", default="http://127.0.0.1:8002")
    ap.add_argument("--approvals", choices=["reject", "approve", "ignore"], default="reject")
    ap.add_argument("--approval-delay", type=float, default=20.0)
    ap.add_argument("--events", action="store_true", help="also save the gateway event log")
    ap.add_argument("--no-observer", action="store_true", help="without the simulated camera (observer.py)")
    ap.add_argument("--no-worker", action="store_true", help="without the simulated worker (worker.py)")
    ap.add_argument("--out", default="", help="report file name (default report.md, report_no_camera.md)")
    obs.add_args(ap)
    wk.add_args(ap)
    args = ap.parse_args()
    link = Link(args.host, args.port)
    wait_t(link, lambda st: True)
    cam = None
    if not args.no_observer:
        cam = obs.Observer(argparse.Namespace(**{**vars(args), "api": args.api}))
    man = None if args.no_worker else wk.Worker(args)
    results = [run_case(args, link, c.strip(), cam, man) for c in args.cases.split(",") if c.strip()]
    link.control({"reset": True})
    L = ["# v2 — البيت ثلاثي الأبعاد: كيف يتحكم الـ agent بالبرد والرطوبة وبقعة المي", "",
         f"سرعة ×{args.speed:g}، {args.minutes:g} دقيقة محاكاة لكل حالة، طلبات الموافقة: {args.approvals}، "
         f"الكاميرا (observer.py): {'لا' if args.no_observer else 'نعم'}، "
         f"العامل (worker.py): {'لا' if args.no_worker else 'نعم'}. "
         "البيت 60×12 م، 4 قطاعات، بلا مراوح: نوافذ (ستارة) ودفاية 8 kW لكل قطاع. "
         "الحرارة الهدف لعمر 7 أيام 26.7°.", ""]
    for r in results:
        L += summary(r)
    out = OUT / (args.out or f"report{tag(cam, man)}.md")
    out.write_text("\n".join(L), encoding="utf-8")
    print(f"\nreport: {out}", flush=True)


if __name__ == "__main__":
    main()
