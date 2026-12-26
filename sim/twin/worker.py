"""Simulated farm worker: carries out the AI agent's worker tasks inside the 3D house.

The gateway sends worker tasks (device "worker_task", free text) to the worker on Telegram; it
never sees them done. This process plays the worker: it reads new tasks from the gateway
(GET /actions), and does them one at a time in simulated time:

  walk to the section                              --walk-min
  fix a leaking drinker      (drinker/nipple/leak, خط الشرب/تسريب ...)     --fix-min   → leak off
  replace wet litter         (replace/remove ... litter, فرشة جديدة ...)  --litter-min → litter dry
  anything else is a check: the worker looks and writes down what he sees   --check-min

The task text is matched by keywords, so the agent's own words decide what gets done: a task
that only says "check the sensor" does not stop a leak. Every step goes to the house event log
(the 3D viewer shows it). After a repair the worker tells the agent what he did, through
POST /goals, as the owner would relay it (--no-report to skip).

    .venv\\Scripts\\python worker.py                       (house on 1884, gateway on 8002)
    .venv/bin/python worker.py --mockup                   the two-section mock-up (mockup_node.py)

On the mock-up (--mockup) the jobs are those of the real box:
  open the drip / check the drinkers (drinker, drip, water line, ...)  → water back to normal
  refill the tank            (refill, fill the tank, عبّي الخزان ...)     → tank full
  replace wet litter         (as above)                                 → wet spot off
  fix the sensor             (sensor, thermometer, حساس ...)             → sensor fault cleared
  fix a device               (stuck fan, curtain motor, ...)            → device fault cleared
  isolate the section        (isolate, separate, عزل ...)               → noted (a hand job)
  anything else is a check.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
import urllib.request

import paho.mqtt.client as mqtt

LEAK = re.compile(r"drinker|nipple|drip|water line|water leak|خط الشرب|تسريب|تسرب|نبل|حلمة|المشرب|مشارب|التنقيط|تنقيط", re.I)
# the litter verb must be near the word "litter" (فرشة): «استبدل الحساس» is not a litter job
LITTER = re.compile(r"(replace|remove|change|fresh|dry)\w*\W+(\w+\W+){0,6}?litter|litter\W+(\w+\W+){0,4}?(replace|remov)"
                    r"|(استبدل|بدل|غير|أزل|ازل|شيل|تغيير|تبديل|اسحب|اقلب|قلب|أضف|اضف|افرش)\W+(\w+\W+){0,2}?ال?فرش"
                    r"|ال?فرش[ةه]?\W+(\w+\W+){0,2}?(ال)?(جديد|ناشف|جاف|رطب|مبلول|مبتل)", re.I)
# a real drinker job: a leak or the drip, not "the litter under the drinkers"
LEAK_ONLY = re.compile(r"drinker|nipple|drip|leak|تسريب|تسرب|نبل|حلمة|التنقيط|تنقيط|خط الشرب|ضغط", re.I)
REFILL = re.compile(r"refill|fill (up )?the tank|top up|empty tank|tank (is )?(low|empty)"
                    r"|عب[يئ]|املأ|املا|تعبئة|اشحن الخزان|الخزان (فاضي|فارغ|منخفض)|مستوى الخزان منخفض", re.I)
SENSOR = re.compile(r"sensor|thermometer|probe|حساس|الحساسات|مستشعر|ميزان الحرارة", re.I)
DEVICE = re.compile(r"(fan|curtain|heater|stove|mist|nozzle|alarm|motor|servo|relay)\w*\W+(\w+\W+){0,4}?"
                    r"(stuck|broken|fault|not (moving|working|respond))|(stuck|broken|faulty)\W+(\w+\W+){0,3}?"
                    r"(fan|curtain|heater|stove|motor)"
                    r"|(مروح|ستار|مدفا|مدفأ|دفاي|محرك|سيرفو).{0,20}(عطل|معطل|واقف|عالق|علق|لا تعمل|ما بتشتغل|لا تتحرك|ما بتتحرك|لا ترد)"
                    r"|(عطل|معطل).{0,20}(المروح|الستار|المدفا|المدفأ|الدفاي|المحرك)", re.I)
# spreading the chicks: a verb of spreading near a word for the chicks (a worker task, or his own round)
SPREAD = re.compile(r"(spread|distribut|redistribut|scatter|herd|move)\w*\W+(\w+\W+){0,4}?(chick|bird|flock)"
                    r"|(وزع|وزّع|توزيع|فرق|فرّق|نشر|ابعد|بعّد)\W*(\w+\W+){0,3}?(ال)?(صوص|صيصان|طيور|فراخ|دجاج|كتاكيت)", re.I)
ISOLATE = re.compile(r"isolat|separate the section|عزل|اعزل|افصل القسم", re.I)
WATER = re.compile(r"(?<!\w)(الماء|المي|الميه|المياه|مياه|الشرب|شرب)(?!\w)")
TASHKEEL = re.compile(r"[\u064B-\u0652\u0640]")      # vowel marks and tatweel: «عبّئ» = «عبئ»


def plain(text: str) -> str:
    return TASHKEEL.sub("", text)


def jobs_for_mockup(text: str) -> list[str]:
    text = plain(text)
    out = []
    litter = LITTER.search(text)
    # «اقلب الفرشة المبتلة تحت المشارب» is a litter job, not a drinker one (16 Dec: every litter task
    # showed as «إصلاح المشرب»); a drinker job also with litter needs a leak / drip / line word
    if (LEAK.search(text) or WATER.search(text)) and (not litter or LEAK_ONLY.search(text)):
        out.append("fix_drip")
    if REFILL.search(text):
        out.append("refill")
    if litter:
        out.append("replace_litter")
    if SENSOR.search(text):
        out.append("fix_sensor")
    if DEVICE.search(text):
        out.append("fix_device")
    if ISOLATE.search(text):
        out.append("isolate")
    return out or ["check"]


def jobs_for(text: str) -> list[str]:
    """The 3D house: the mock-up's jobs, where a water task is fix_leak (a leaking nipple that wets
    the litter, or a clogged line / half-closed valve that cuts the water)."""
    jobs = ["fix_leak" if j == "fix_drip" else j for j in jobs_for_mockup(text)]
    if SPREAD.search(plain(text)):
        jobs = [j for j in jobs if j != "check"] + ["spread"]
    return jobs


def _headers() -> dict:
    """The gateway's POST /goals needs X-FG-Token when it has FG_API_TOKEN (run_local.py passes it)."""
    import os
    h = {"Content-Type": "application/json"}
    if os.environ.get("FG_API_TOKEN"):
        h["X-FG-Token"] = os.environ["FG_API_TOKEN"]
    return h


class Worker:
    STATE_TOPIC = "flockguard/house/state"
    CONTROL_TOPIC = "flockguard/house/control"

    def __init__(self, args):
        self.a = args
        self.state = None
        self.lock = threading.Lock()
        self.seen: set[int] = set()
        self.queue: list[dict] = []
        self.log: list[dict] = []
        self.busy = None              # (task, job, ends at sim s)
        self.crowd_since = None       # sim s since the chicks crowd at one stove while others are on
        self.last_round = -1e9        # sim s of his last spreading round
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"flockguard-worker-{int(time.time())}")
        c.on_connect = lambda cl, *_: cl.subscribe(self.STATE_TOPIC)
        c.on_message = self._msg
        c.connect(args.host, args.port)
        c.loop_start()
        self.c = c
        self.mark_seen()

    def _msg(self, _c, _u, m):
        try:
            d = json.loads(m.payload)
        except ValueError:
            return
        with self.lock:
            if self.state and d.get("t", 0) < self.state.get("t", 0) - 1:
                self.queue.clear()          # the simulation was reset: old jobs and times mean nothing now
                self.busy = None
            self.state = d

    def _get(self, path):
        with urllib.request.urlopen(self.a.api + path, timeout=15) as r:
            return json.loads(r.read())

    def mark_seen(self):
        """Ignore tasks that were already there (an earlier run)."""
        try:
            self.seen |= {a["id"] for a in self._get("/actions") if a.get("device") == "worker_task"}
        except Exception:  # noqa: BLE001
            pass

    def reset(self):
        self.queue.clear()
        self.busy = None
        self.mark_seen()

    def control(self, data):
        self.c.publish(self.CONTROL_TOPIC, json.dumps(data), qos=1)

    def note(self, section, text):
        self.control({"note": text, "kind": "worker", "section": section})
        t = self.state["t"] / 60 if self.state else 0
        self.log.append({"t_min": round(t, 1), "section": section, "text": text})
        print(f"[{t:6.1f} min] {text}", flush=True)

    # -- tasks ----------------------------------------------------------------------
    def poll(self):
        try:
            acts = self._get("/actions")
        except Exception as e:  # noqa: BLE001
            print(f"gateway error: {e}", flush=True)
            return
        for a in sorted(acts, key=lambda a: a["id"]):
            if a.get("device") not in self.TASK_DEVICES or a["id"] in self.seen or a.get("status") != "done":
                continue
            self.seen.add(a["id"])
            try:
                self.take(a)
            except Exception as e:  # noqa: BLE001  one odd task must not stop the worker (or run_local)
                print(f"task #{a.get('id')} skipped: {e}", flush=True)

    # worker_task, plus the C actions the gateway hands to the worker after the owner approved
    TASK_DEVICES = ("worker_task", "isolate_section", "feed_schedule")

    def take(self, a: dict):
        if True:
            try:
                text = json.loads(a["value"])
            except (ValueError, TypeError):
                text = str(a["value"])
            if a["device"] == "isolate_section":
                text = f"isolate the section: {text}"
            elif a["device"] == "feed_schedule":
                text = f"feed schedule: {text}"
            try:
                sec = int(str(a.get("section") or 0).strip())
            except ValueError:
                sec = 0                      # "all", "1,2": a house-wide task
            jobs = self.jobs_for(str(text))
            pending = {(q["section"], j) for q in self.queue for j in q["jobs"]}
            if self.busy:
                pending.add((self.busy[0]["section"], self.busy[1]))
            dup = [j for j in jobs if (sec, j) in pending]
            jobs = [j for j in jobs if (sec, j) not in pending]
            if not jobs:
                self.note(sec, f"S{sec} worker got task #{a['id']}: already on it")
                return
            self.queue.append({"id": a["id"], "section": sec, "text": str(text), "jobs": jobs})
            self.note(sec, f"S{sec} worker got task #{a['id']}: {', '.join(jobs)}"
                           + (" (rest already on it)" if dup else ""))

    @staticmethod
    def jobs_for(text):
        return jobs_for(text)

    def minutes(self, job):
        return {"spread": getattr(self.a, "spread_min", 5.0), "fix_leak": self.a.fix_min, "replace_litter": self.a.litter_min, "refill": self.a.fix_min,
                "fix_sensor": self.a.fix_min, "fix_device": self.a.fix_min}.get(job, self.a.check_min)

    def step(self):
        st = self.state
        if not st:
            return
        t = st["t"]
        while self.busy is None and self.queue:
            task = self.queue[0]
            job = task["jobs"].pop(0)
            if not task["jobs"]:
                self.queue.pop(0)
            if self.done_already(task["section"], job, st):
                continue
            walk = self.a.walk_min if task.get("walked") is None else 0
            task["walked"] = True
            self.busy = (task, job, t + (walk + self.minutes(job)) * 60)
            self.note(task["section"], f"S{task['section']} worker on task #{task['id']}: {job} "
                                       f"(~{walk + self.minutes(job):g} min)")
            if job == "spread":                  # the chicks move ahead of him while he walks
                self.control({"spread": {"seconds": (walk + self.minutes(job)) * 60, "section": task["section"]}})
        if self.busy is None and not self.queue and getattr(self.a, "rounds", True):
            self.round_if_crowded(st)
        if self.busy and t >= self.busy[2]:
            task, job, _ = self.busy
            self.busy = None
            self.finish(task, job, st)
            if not task["jobs"] and isinstance(task.get("id"), int):
                self.confirm(task["id"])

    def confirm(self, action_id: int):
        """Press «تمّ» on the dashboard: the gateway marks the task as confirmed by the worker."""
        if not self.a.api:
            return
        try:
            req = urllib.request.Request(f"{self.a.api}/actions/{action_id}/done", method="POST",
                                         data=json.dumps({"by": "worker"}).encode(), headers=_headers())
            urllib.request.urlopen(req, timeout=15).read()
        except Exception as e:  # noqa: BLE001  an older gateway has no /done, or it was already confirmed
            print(f"task #{action_id}: confirm not recorded ({e})", flush=True)

    CROWD_SHARE = 0.6        # one sector holds this share of the chicks (even = 1/3)...
    CROWD_MIN = 5.0          # ...for this many simulated minutes, while 2+ stoves are on
    ROUND_GAP_MIN = 30.0     # at most one spreading round in this time

    def crowded(self, st) -> int | None:
        """The sector the chicks crowd in while two or more stoves are on, or None."""
        secs = st.get("sectors") or []
        on = [x["id"] for x in secs if ((x.get("devices") or {}).get("actual") or {}).get("heater", 0) > 0.05]
        where = (st.get("chicks") or {}).get("sector") or []
        if len(on) < 2 or len(where) < 20:
            return None
        top = max(set(where), key=where.count)
        return top if where.count(top) / len(where) >= self.CROWD_SHARE else None

    def round_if_crowded(self, st):
        """His own round: the stoves came back on but the chicks stay crowded at one of them (they
        went to the first one lit). He walks through and spreads them, as a worker does (15 Dec)."""
        t = st["t"]
        s = self.crowded(st)
        if s is None:
            self.crowd_since = None
            return
        if self.crowd_since is None:
            self.crowd_since = t
        if t - self.crowd_since < self.CROWD_MIN * 60 or t - self.last_round < self.ROUND_GAP_MIN * 60:
            return
        self.last_round, self.crowd_since = t, None
        share = round(100 * (st["chicks"]["sector"].count(s) / len(st["chicks"]["sector"])))
        self.note(s, f"S{s} worker: {share} % of the chicks are crowded in sector {s} while other stoves "
                     f"are on; walking through the house to spread them")
        self.queue.append({"id": "round", "section": s, "text": "spread the chicks", "jobs": ["spread"],
                           "walked": True})

    def done_already(self, s, job, st) -> bool:
        """A repeated task for something already put right: the worker says so and moves on."""
        wet = st.get("wet_spot") or {}
        flow_ok = all((x.get("tank") or {}).get("factor", 1.0) >= 0.95 for x in st.get("sectors", []) if x["id"] == s)
        if job == "fix_leak" and flow_ok and not (wet.get("on") and self._sector_of(st, wet["xy"][0]) == s)                 and any(w["text"].startswith(f"S{s} worker: found a dripping") for w in self.log):
            self.note(s, f"S{s} worker: drinker already fixed")
            return True
        if job == "replace_litter" and self.wet_m2(st, s) < 1                 and any(w["text"].startswith(f"S{s} worker: removed the wet litter") for w in self.log):
            self.note(s, f"S{s} worker: litter already replaced")
            return True
        return False

    def finish(self, task, job, st):
        s = task["section"]
        if not s:                                # a house-wide task: the sector that needs it most
            s = self._worst(st, job)
        sec = next((x for x in st["sectors"] if x["id"] == s), None)
        wet = st.get("wet_spot") or {}
        leak_here = wet.get("on") and sec is not None and self._sector_of(st, wet["xy"][0]) == s
        tank = (sec or {}).get("tank") or {}
        node = (sec or {}).get("node") or {}
        if sec is not None and node.get("online") is False and job in ("check", "fix_device", "fix_sensor"):
            self.control({"offline": False, "section": s})
            msg = f"S{s} worker: the ESP32 box of section {s} had no power (its fuse had blown); replaced the fuse, it is back"
            self.note(s, msg)
            self.report(s, msg + ".")
            return
        if job == "fix_leak":
            done = []
            if leak_here:
                self.control({"wet_spot": False})
                done.append(f"found a dripping drinker nipple at x={wet['xy'][0]:g} m and fixed it "
                            "(the litter under it stays wet until it is replaced or dries)")
            if tank.get("factor", 1.0) < 0.95:
                self.control({"water_factor": 1.0, "section": s})
                done.append(f"the drinker line was partly blocked (about {round(tank['factor'] * 100)} % of the "
                            "normal flow); flushed it and opened the valve fully, water flows normally again")
            if done:
                msg = f"S{s} worker: " + "; ".join(done)
                self.note(s, msg)
                self.report(s, msg + ".")
            else:
                self.note(s, f"S{s} worker: drinkers and water line checked, no leak and the flow is normal")
            return
        if job == "refill":
            self.control({"refill": True, "who": "worker", "section": s})
            msg = f"S{s} worker: refilled the water tank to {tank.get('capacity_l', 0):g} L"
            self.note(s, msg)
            self.report(s, msg + ".")
            return
        if job == "fix_sensor":
            bad = {x["id"]: x["fault"] or "drifting" for x in (sec or {}).get("sensors", []) if x.get("fault") or x.get("drift")}
            if bad:
                for sid in bad:
                    self.control({"fault": {"section": s, "target": sid, "mode": None}})
                msg = (f"S{s} worker: sensor {', '.join(bad)} was {', '.join(bad.values())}; "
                       "reseated its cable and checked it against a hand thermometer, it reads right again")
                self.note(s, msg)
                self.report(s, msg + ".")
            else:
                self.note(s, f"S{s} worker: sensors checked against a hand thermometer, they read right")
            return
        if job == "fix_device":
            bad = ((sec or {}).get("devices") or {}).get("faults") or {}
            if bad:
                for dev in bad:
                    self.control({"fault": {"section": s, "target": dev, "mode": None}})
                msg = f"S{s} worker: {', '.join(bad)} was {', '.join(bad.values())}; fixed it"
                self.note(s, msg)
                self.report(s, msg + ".")
            else:
                self.note(s, f"S{s} worker: equipment checked, all of it works")
            return
        if job == "spread":
            on = sum(1 for x in st.get("sectors") or []
                     if ((x.get("devices") or {}).get("actual") or {}).get("heater", 0) > 0.05)
            msg = (f"S{s} worker: walked through the house and spread the chicks "
                   + (f"between the {on} stoves that are on" if on else "over the whole floor"))
            self.note(s, msg)
            if task.get("id") != "round":        # the agent asked for it: tell it, like the other jobs
                self.report(s, msg + ".")
            return
        if job == "isolate":
            self.note(s, f"S{s} worker: separated sector {s} with a plastic sheet (a hand job; nothing to switch)")
            return
        elif job == "replace_litter":
            if self.wet_m2(st, s) < 1:
                self.note(s, f"S{s} worker: the litter here is dry, nothing to replace")
                return
            self.control({"litter_replace": {"section": s}})
            msg = f"S{s} worker: removed the wet litter and spread dry litter"
            if leak_here and wet.get("on"):
                msg += " (the drinker above it is still leaking)"
            self.note(s, msg)
            self.report(s, msg + ".")
        else:
            self.note(s, f"S{s} worker checked: {self.seen_text(sec, st)}")

    def _worst(self, st, job) -> int:
        secs = st.get("sectors") or []
        if not secs:
            return 1
        key = {"refill": lambda x: (x.get("tank") or {}).get("level_l", 1e9),
               "fix_leak": lambda x: (x.get("tank") or {}).get("factor", 1.0) - (1 if self._sector_of(st, (st.get("wet_spot") or {}).get("xy", [0])[0]) == x["id"] and (st.get("wet_spot") or {}).get("on") else 0),
               "fix_sensor": lambda x: -sum(bool(y.get("fault") or y.get("drift")) for y in x.get("sensors", [])),
               "fix_device": lambda x: -len((x.get("devices") or {}).get("faults") or {}),
               "replace_litter": lambda x: -self.wet_m2(st, x["id"])}.get(job)
        off = [x["id"] for x in secs if (x.get("node") or {}).get("online") is False]
        if off and job in ("check", "fix_device", "fix_sensor"):
            return off[0]
        return min(secs, key=key)["id"] if key else 1

    @staticmethod
    def wet_m2(st, s, above=0.1) -> float:
        W = st["fields"].get("litter") or []
        g = st["grid"]
        sec_len = g["length"] / g["sectors"]
        c0, c1 = round((s - 1) * sec_len / g["cell_m"]), round(s * sec_len / g["cell_m"])
        return sum(v > above for row in W for v in row[c0:c1]) * g["cell_m"] ** 2

    @staticmethod
    def _sector_of(st, x):
        g = st["grid"]
        return min(g["sectors"], int(x // (g["length"] / g["sectors"])) + 1)

    @staticmethod
    def seen_text(sec, st) -> str:
        if not sec:
            return "nothing to report"
        d = sec.get("devices", {}).get("target", {})
        r = sec.get("reading") or {}
        b = sec.get("behaviour") or {}
        return (f"heater {'on' if d.get('heater') else 'off'}, curtain {d.get('curtain', 0)} % open, "
                f"thermometer {r.get('temp')} °C, chicks {b.get('state', '?')}")

    def report(self, section, msg):
        if self.a.no_report:
            return

        def run():
            goal = self.report_goal(section, msg)
            try:
                req = urllib.request.Request(self.a.api + "/goals", method="POST",
                                             data=json.dumps({"goal": goal, "source": "worker"}).encode(),
                                             headers=_headers())
                with urllib.request.urlopen(req, timeout=180) as r:
                    ans = json.loads(r.read())
                print(f"    agent: {str(ans.get('answer'))[:300]}", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"    gateway error: {e}", flush=True)
        threading.Thread(target=run, daemon=True).start()

    @staticmethod
    def report_goal(section, msg):
        return (f"Worker report, section {section}: {msg} Decide if anything else is needed. "
                f"Devices in this house, per section: curtain (0-100 %), heater (on/off), alarm, "
                f"fan (exhaust fans, 0-100 %), mist (cycle seconds, at most 300).")

    def run(self, stop: threading.Event | None = None):
        stop = stop or threading.Event()
        while not stop.is_set():
            self.poll()
            self.step()
            stop.wait(self.a.every_s)


class MockupWorker(Worker):
    """The worker of the two-section mock-up (mockup_node.py): the same task loop, the box's jobs."""
    STATE_TOPIC = "flockguard/mockup/state"
    CONTROL_TOPIC = "flockguard/mockup/control"

    @staticmethod
    def jobs_for(text):
        return jobs_for_mockup(text)

    def minutes(self, job):
        return {"fix_drip": self.a.fix_min, "replace_litter": self.a.litter_min, "refill": self.a.fix_min,
                "fix_sensor": self.a.fix_min, "fix_device": self.a.fix_min}.get(job, self.a.check_min)

    def note(self, section, text):
        t = self.state["t"] / 60 if self.state else 0
        self.log.append({"t_min": round(t, 1), "section": section, "text": text})
        print(f"[{t:6.1f} min] {text}", flush=True)
        self.c.publish("flockguard/mockup/worker", json.dumps({"t": t, "section": section, "text": text},
                                                               ensure_ascii=False), qos=1)

    def _sec(self, st, s):
        return (st.get("sections") or {}).get(str(s)) or {}

    def _tank(self, st, s):
        tanks = st.get("tanks") or {}
        name = self._sec(st, s).get("tank") or str(s)
        return name, tanks.get(name) or {}

    def done_already(self, s, job, st) -> bool:
        return False

    def finish(self, task, job, st):
        s = task["section"] or 1
        sec = self._sec(st, s)
        name, tank = self._tank(st, s)
        if job == "fix_drip":
            if tank.get("factor", 1.0) < 0.95:
                self.control({"water_factor": 1.0, "section": name})
                msg = (f"S{s} worker: the drip to the drinkers was {round(tank['factor'] * 100)} % open "
                       f"(partly blocked); cleaned it, water flows normally again")
                self.note(s, msg)
                self.report(s, msg + ".")
            else:
                self.note(s, f"S{s} worker: drinkers and drip checked, water flows normally")
        elif job == "refill":
            cap = tank.get("capacity_l")
            self.control({"refill": True, "who": "worker", "section": name})
            msg = f"S{s} worker: refilled the tank (read by section {name}) to {cap:g} L" if cap else \
                  f"S{s} worker: refilled the tank"
            self.note(s, msg)
            self.report(s, msg + ".")
        elif job == "replace_litter":
            if sec.get("wet_spot"):
                self.control({"wet_spot": False, "section": str(s)})
                msg = f"S{s} worker: removed the wet litter and spread dry litter"
                self.note(s, msg)
                self.report(s, msg + ".")
            else:
                self.note(s, f"S{s} worker: the litter here is dry, nothing to replace")
        elif job == "fix_sensor":
            bad = sec.get("sensor_faults") or {}
            if bad:
                for sid in bad:
                    self.control({"fault": {"target": sid, "mode": None}, "section": str(s)})
                msg = f"S{s} worker: sensor {', '.join(bad)} was {', '.join(bad.values())}; reseated its cable, it reads again"
                self.note(s, msg)
                self.report(s, msg + ".")
            else:
                self.note(s, f"S{s} worker: sensors checked, they read normally")
        elif job == "fix_device":
            bad = (sec.get("devices") or {}).get("faults") or {}
            if bad:
                for dev in bad:
                    self.control({"fault": {"target": dev, "mode": None}, "section": str(s)})
                msg = f"S{s} worker: {', '.join(bad)} was {', '.join(bad.values())}; fixed it"
                self.note(s, msg)
                self.report(s, msg + ".")
            else:
                self.note(s, f"S{s} worker: equipment checked, all of it works")
        elif job == "isolate":
            self.note(s, f"S{s} worker: separated section {s} with a sheet (a hand job; nothing to switch)")
        else:
            self.note(s, f"S{s} worker checked: {self.seen_text(sec, st)}")

    @staticmethod
    def seen_text(sec, st) -> str:
        if not sec:
            return "nothing to report"
        d = (sec.get("devices") or {}).get("target", {})
        r = sec.get("reading") or {}
        tank = sec.get("tank_l")
        return (f"fans {d.get('fan', 0)} %, curtain {d.get('curtain', 0)} % open, "
                f"heater {'on' if d.get('heater') else 'off'}, thermometer {r.get('temp')} °C, "
                f"RH {r.get('rh')} %" + (f", tank {tank:g} L" if tank is not None else ""))

    @staticmethod
    def report_goal(section, msg):
        return (f"Worker report, section {section}: {msg} Decide if anything else is needed. "
                f"This is the two-section mock-up: one open space, hanging fans that only stir the air, "
                f"curtains, one stove on section 1, misting, an alarm, one tank read by section 1.")


def add_args(ap):
    ap.add_argument("--walk-min", type=float, default=5.0, help="simulated minutes to reach the section")
    ap.add_argument("--fix-min", type=float, default=10.0, help="simulated minutes to fix a drinker")
    ap.add_argument("--litter-min", type=float, default=20.0, help="simulated minutes to replace litter")
    ap.add_argument("--check-min", type=float, default=5.0, help="simulated minutes for a check")
    ap.add_argument("--spread-min", type=float, default=5.0, help="simulated minutes to walk through and spread the chicks")
    ap.add_argument("--no-rounds", dest="rounds", action="store_false",
                    help="no rounds of his own (spreading chicks crowded at one stove)")
    ap.add_argument("--no-report", action="store_true", help="do not tell the agent after a repair")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Simulated worker: does the agent's worker tasks in the house")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1884)
    ap.add_argument("--api", default="http://127.0.0.1:8002")
    ap.add_argument("--every-s", type=float, default=2.0)
    ap.add_argument("--mockup", action="store_true", help="the two-section mock-up (mockup_node.py)")
    add_args(ap)
    a = ap.parse_args()
    print(f"worker: MQTT {a.host}:{a.port} ← tasks from {a.api}{' (mock-up)' if a.mockup else ''}", flush=True)
    try:
        (MockupWorker if a.mockup else Worker)(a).run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
