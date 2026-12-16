"""The real AI agent in the simulated mock-up: the proposal's 3 goals and the monitor's events, recorded.

Start the simulation with the agent first (it needs FG_LLM_API_KEY in gateway/.env), then run this.
The 3D house (the team's twin, 3 sectors) with --house:

    .venv/bin/python run_local.py --agent --worker --monitor-s 20 --followup-min 3   (terminal 1)
    .venv/bin/python agent_demo.py --house                                          (terminal 2)

The mock-up as built:

    cd sim/twin
    .venv/bin/python run_local.py --mockup --worker --agent --monitor-s 20 --followup-min 3   (terminal 1)
    .venv/bin/python agent_demo.py                                              (terminal 2)

It talks to that stack like the owner would: goals with POST /goals, approvals with
POST /approvals/{id}, and it changes the simulated house through flockguard/mockup/control
(heat, ammonia, cold, a water drop, a power cut). The agent itself decides what to do.
Everything is written to out/agent-demo-<time>.md: every goal, each tool the agent called,
each action with its category (A/B/C/REJECT) and result, the approvals, what the worker did,
the device states, and the tokens used.

    --approve approve   approve every request after 20 s (default; the run never waits on you)
    --approve reject    reject them all (to show that nothing runs)
    --approve ask       leave them to you on the dashboard (it waits up to 10 min each)
    --only goal1,heat   run some steps only (names below)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent

GOAL1 = "قيّم حالة العنبر، واضبط التدفئة والتهوية حسب الحاجة، وأرسل لي تقريراً بالتوصيات"
GOAL2 = "فوج جديد يصل يوم الأحد. جهّز المدجنة."
GOAL3 = "راقب استهلاك الماء اليومي في المدجنة، وحدّد سبب انخفاضه، وأبلغني بما يلزم"

NORMAL = [{"outside": {"temp_c": 20, "rh": 55, "wind_ms": 1}}, {"wet_spot": False, "section": "2"},
          {"water_factor": 1.0, "section": "1"}, {"offline": False, "section": "2"}]

# name, Arabic title, what we do to the house, a goal to send (None = wait for the monitor), wait s
STEPS = [
    ("goal1", "الهدف 1: تقييم العنبر وضبط التدفئة والتهوية", [], GOAL1, 0),
    ("heat", "موجة حر: 34° بالخارج", [{"outside": {"temp_c": 34, "rh": 35, "wind_ms": 1}},
                                      {"inside_temp_c": 29}], None, 420),
    ("ammonia", "أمونيا وفرشة رطبة بالقسم 2", NORMAL[:1] + [{"wet_spot": True, "section": "2"},
                                                         {"inside_nh3_ppm": 32, "section": "2"}], None, 420),
    ("cold", "برد: 5° بالخارج", [{"wet_spot": False, "section": "2"}, {"outside": {"temp_c": 5, "rh": 70, "wind_ms": 3}},
                               {"inside_temp_c": 16}], None, 420),
    ("goal2", "الهدف 2: فوج جديد يوم الأحد", NORMAL[:1] + [{"inside_temp_c": 21}], GOAL2, 0),
    ("goal3", "الهدف 3: انخفاض استهلاك الماء (التنقيط للنصف)", [{"water_factor": 0.5, "section": "1"}], GOAL3, 0),
    ("power", "انقطاع كهرباء عقدة القسم 2", [{"water_factor": 1.0, "section": "1"}, {"offline": True, "section": "2"}],
     None, 360),
]

# the 3D house (house_node.py): its own scenarios; the monitor finds them, the agent decides
HOUSE_NORMAL = [{"scenario": "normal"}]
HOUSE_STEPS = [
    ("goal1", "الهدف 1: تقييم البيت وضبط التدفئة والتهوية", [], GOAL1, 0),
    ("heat", "حر: 31° بالخارج والشمس", [{"scenario": "heat"}], None, 480),
    ("wet_spot", "بقعة مي بالفرشة (أمونيا)", HOUSE_NORMAL + [{"scenario": "wet_spot"}], None, 480),
    ("cold_night", "ليلة باردة: 2° وريح شمالية", HOUSE_NORMAL + [{"scenario": "cold_night"}], None, 480),
    ("humid", "رطوبة عالية 98% بالخارج", HOUSE_NORMAL + [{"scenario": "humid"}], None, 420),
    ("goal2", "الهدف 2: فوج جديد يوم الأحد", HOUSE_NORMAL, GOAL2, 0),
    ("goal3", "الهدف 3: مراقبة استهلاك الماء", [], GOAL3, 0),
]


class Stack:
    STATE = "flockguard/mockup/state"
    CONTROL = "flockguard/mockup/control"

    def __init__(self, api: str, mqtt_port: int, token: str, house: bool = False):
        import paho.mqtt.client as mqtt

        if house:
            self.STATE, self.CONTROL = "flockguard/house/state", "flockguard/house/control"
        self.api, self.token = api.rstrip("/"), token
        self.state: dict = {}
        self.worker: list[dict] = []
        self._wseen: set = set()
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="agent-demo-" + uuid.uuid4().hex[:6])
        c.on_message = self._on
        c.connect("127.0.0.1", mqtt_port)
        c.subscribe([(self.STATE, 0), ("flockguard/mockup/worker", 0)])
        c.loop_start()
        self.c = c

    def _on(self, _c, _u, msg):
        try:
            d = json.loads(msg.payload)
        except ValueError:
            return
        if msg.topic.endswith("/state"):
            if msg.topic.startswith("flockguard/house/"):      # the 3D house: worker notes are in its events
                for e in d.get("events", []):
                    if e.get("kind") == "worker" and (e.get("t"), e.get("text")) not in self._wseen:
                        self._wseen.add((e.get("t"), e.get("text")))
                        self.worker.append({**e, "at": time.time()})
            self.state = d
        else:
            self.worker.append({**d, "at": time.time()})

    def control(self, data: dict):
        self.c.publish(self.CONTROL, json.dumps(data), qos=1)

    def http(self, method: str, path: str, body: dict | None = None, timeout: float = 30):
        req = urllib.request.Request(self.api + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json",
                                              **({"X-FG-Token": self.token} if self.token else {})})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"null")


class Approver(threading.Thread):
    """Answers approval requests like the owner would, per --approve."""

    def __init__(self, st: Stack, policy: str, delay_s: float = 20):
        super().__init__(daemon=True)
        self.st, self.policy, self.delay = st, policy, delay_s
        self.seen: dict[int, float] = {}
        self.decided: list[dict] = []
        self.stop = False

    def run(self):
        while not self.stop:
            try:
                for a in self.st.http("GET", "/approvals?status=pending"):
                    first = self.seen.setdefault(a["id"], time.time())
                    if self.policy != "ask" and time.time() - first >= self.delay:
                        res = self.st.http("POST", f"/approvals/{a['id']}", {"approve": self.policy == "approve"})
                        self.decided.append({"id": a["id"], "approve": self.policy == "approve", "result": res})
            except (urllib.error.URLError, OSError, ValueError):
                pass
            time.sleep(3)

    def pending(self) -> bool:
        try:
            return bool(self.st.http("GET", "/approvals?status=pending"))
        except (urllib.error.URLError, OSError, ValueError):
            return False


def detail(e: dict) -> dict:
    d = e.get("detail")
    try:
        return json.loads(d) if isinstance(d, str) else (d or {})
    except ValueError:
        return {"text": d}


def short(v, n: int = 160) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def devices_line(state: dict) -> str:
    out = []
    if isinstance(state.get("sectors"), list):                 # the 3D house
        for s in state["sectors"]:
            d, r = (s.get("devices") or {}).get("target") or {}, s.get("reading") or {}
            out.append(f"القطاع {s['id']}: {r.get('temp', '—')}° · {r.get('rh', '—')}% · NH₃ {r.get('nh3', '—')} · "
                       f"النوافذ {d.get('curtain', 0)}% · الدفاية {'تشغيل' if d.get('heater') else 'إطفاء'} · "
                       f"المراوح {d.get('fan', 0)}%" + (f" · رذاذ {d.get('mist')} ث" if d.get("mist") else "")
                       + (" · إنذار" if d.get("alarm") else ""))
        o = state.get("outside") or {}
        out.append(f"الخارج: {o.get('temp_c', '—')}° · {o.get('rh', '—')}%")
        return "\n".join("- " + x for x in out)
    for k, s in (state.get("sections") or {}).items():
        d = (s.get("devices") or {}).get("target") or {}
        r = s.get("reading") or {}
        node = "بلا كهرباء" if not s.get("online", True) else ("احتياطي" if s.get("mode") == "fallback" else "يعمل")
        out.append(f"القسم {k} ({node}): {r.get('temp', '—')}° · {r.get('rh', '—')}% · NH₃ {r.get('nh3', '—')} · "
                   f"المروحة {d.get('fan', 0)}% · الستارة {d.get('curtain', 0)}%"
                   + (f" · المدفأة {'تشغيل' if d.get('heater') else 'إطفاء'}" if s.get("has_heater") else "")
                   + (f" · رذاذ {d.get('mist')} ث" if d.get("mist") else "") + (" · إنذار" if d.get("alarm") else ""))
    for k, t in (state.get("tanks") or {}).items():
        out.append(f"الخزان: {t['level_l']:.2f} / {t['capacity_l']} لتر، الشرب ×{t['factor']}")
    return "\n".join("- " + x for x in out)


def wait_quiet(st: Stack, ap: Approver, since: float, wait_s: float, goal_sent: bool) -> None:
    """Until the agent's runs that started after `since` finished and no approval is pending."""
    end = time.time() + max(wait_s, 60)
    started = goal_sent
    while time.time() < end:
        ev = [e for e in st.http("GET", "/events?hours=1") if e["ts"] >= since]
        got = sum(1 for e in ev if e["kind"] == "goal_received")
        done = sum(1 for e in ev if e["kind"] in ("goal_finished", "goal_step_limit"))
        started = started or got > 0
        if started and got and done >= got and not ap.pending():
            time.sleep(5)            # the worker and the device acks settle
            return
        time.sleep(4)
    if ap.policy == "ask":
        extra = time.time() + 600
        while ap.pending() and time.time() < extra:
            time.sleep(5)


def record(st: Stack, ap: Approver, name: str, title: str, since: float, answer: str | None) -> list[str]:
    ev = sorted((e for e in st.http("GET", "/events?hours=1") if e["ts"] >= since), key=lambda e: e["ts"])
    acts = [a for a in st.http("GET", "/actions?limit=200") if (a.get("ts") or a.get("created_at") or 0) >= since]
    md = [f"## {title}", ""]
    goals = [detail(e) for e in ev if e["kind"] == "goal_received"]
    devs = [e for e in ev if e["kind"] == "deviation"]
    if devs:
        md.append("**ما رآه المراقب (كل 60 ث بلا أي محادثة):**")
        md += [f"- القسم {e['section']}: {detail(e).get('level')}: {short('؛ '.join(detail(e).get('problems', [])), 200)}"
               for e in devs]
        md.append("")
    for g in goals:
        md.append(f"**الهدف ({'المالك' if g.get('source') == 'owner' else 'المراقب'}):** {short(g.get('goal', ''), 400)}")
    md.append("")
    steps = [detail(e) for e in ev if e["kind"] == "agent_step"]
    if steps:
        md.append("**خطوات الوكيل (هو اختارها):**")
        md += [f"{i}. `{s.get('tool')}` {short(s.get('args', {}), 220)}" + (f" → {s['status']}" if s.get("status") else "")
               for i, s in enumerate(steps, 1)]
        md.append("")
    if acts:
        md += ["**الإجراءات:**", "", "| # | القسم | الجهاز | القيمة | الفئة | النتيجة |", "|---|---|---|---|---|---|"]
        for a in sorted(acts, key=lambda a: a["id"]):
            md.append(f"| {a['id']} | {a.get('section') or '—'} | {a.get('device')} | {short(a.get('value'), 70)} | "
                      f"{a.get('category')} | {a.get('status')} |")
        md.append("")
    rej = [detail(e) for e in ev if e["kind"] == "action_rejected"]
    if rej:
        md.append("**ما رفضه محرك القواعد ولماذا:**")
        md += [f"- {short('؛ '.join(r.get('reasons_ar') or r.get('reasons') or []), 240)}" for r in rej]
        md.append("")
    dec = [d for d in ap.decided if d["result"] and since <= ap.seen.get(d["id"], 0)]
    if dec:
        md.append("**الموافقات:**")
        md += [f"- طلب #{d['id']}: {'وافق' if d['approve'] else 'رفض'} المالك → {short(d['result'], 200)}" for d in dec]
        md.append("")
    work = [w for w in st.worker if w["at"] >= since]
    if work:
        md.append("**العامل (المحاكى):**")
        md += [f"- {short(w.get('text', ''), 200)}" for w in work]
        md.append("")
    answers = [detail(e).get("answer", "") for e in ev if e["kind"] == "goal_finished"]
    if answer:
        answers = [answer] + [a for a in answers if a != answer]
    for a in answers:
        if a:
            md += ["**رد الوكيل:**", "", "> " + a.strip().replace("\n", "\n> "), ""]
    toks = [detail(e) for e in ev if e["kind"] == "llm_usage"]
    if toks:
        pin = sum(t.get("prompt_tokens", 0) for t in toks)
        pout = sum(t.get("completion_tokens", 0) for t in toks)
        md.append(f"*استدعاءات النموذج: {len(toks)}، الرموز: {pin} داخلة و{pout} خارجة.*")
        md.append("")
    md += ["**حالة المجسّم بعدها:**", devices_line(st.state), ""]
    return md


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap_ = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap_.add_argument("--api", default="http://127.0.0.1:8002")
    ap_.add_argument("--mqtt-port", type=int, default=1884)
    ap_.add_argument("--approve", choices=("approve", "reject", "ask"), default="approve")
    ap_.add_argument("--only", default="", help="comma-separated step names: mock-up " + ", ".join(s[0] for s in STEPS)
                     + "; --house " + ", ".join(s[0] for s in HOUSE_STEPS))
    ap_.add_argument("--out", default=str(HERE / "out"))
    ap_.add_argument("--house", action="store_true", help="the 3D house (house_node.py) instead of the mock-up")
    args = ap_.parse_args()
    token = os.environ.get("FG_API_TOKEN", "")
    env = HERE.parents[1] / "gateway" / ".env"
    if not token and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("FG_API_TOKEN="):
                token = line.split("=", 1)[1].split("#")[0].strip()
    st = Stack(args.api, args.mqtt_port, token, house=args.house)
    steps = HOUSE_STEPS if args.house else STEPS
    try:
        st.http("GET", "/readings")
    except (urllib.error.URLError, OSError) as e:
        print(f"the gateway at {args.api} does not answer ({e}). Start: run_local.py --mockup --worker --agent")
        return 2
    time.sleep(2)
    if not st.state:
        print(f"no {st.STATE} on the broker: start run_local.py" + ("" if args.house else " --mockup"))
        return 2
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    ap = Approver(st, args.approve)
    ap.start()
    started = dt.datetime.now()
    where = ("البيت ثلاثي الأبعاد (30×12 م، 3 قطاعات، نوافذ كبيرة ودفايات بمستويات ورذاذ وصيصان، بلا مراوح)" if args.house else
             "المجسّم المحاكى بإعداد المجسّم كما انبنى (`gateway/profiles/mockup.env`)")
    md = [f"# الوكيل داخل المحاكاة: تشغيل {started:%Y-%m-%d %H:%M}", "",
          f"الوكيل الحقيقي (DeepSeek) مع البوابة الحقيقية و{where} عبر MQTT. "
          "الأهداف بالعربي متل ما بيكتبها المالك، والأحداث بتتغيّر بالمحاكاة "
          "والمراقب هو اللي بيكتشفها ويشغّل الوكيل لحاله. "
          f"الموافقات: {dict(approve='وافق المالك على كل طلب بعد 20 ثانية', reject='رفض المالك كل طلب', ask='قرّرها المالك من اللوحة')[args.approve]}.",
          "", "**البداية:**", devices_line(st.state), ""]
    for name, title, controls, goal, wait_s in steps:
        if only and name not in only:
            continue
        print(f"\n== {name}: {title}", flush=True)
        for c in controls:
            if "inside_temp_c" in c and "section" not in c and not args.house:
                for s in ("1", "2"):
                    st.control({**c, "section": s})
            else:
                st.control(c)
        time.sleep(3)
        since = time.time()
        answer = None
        if goal:
            try:
                res = st.http("POST", "/goals", {"goal": goal}, timeout=600)
                answer = res.get("answer", "")
                if "no language model" in answer:
                    print("the agent is off: put FG_LLM_API_KEY in gateway/.env and start run_local.py with --agent")
                    return 2
                print(f"   answer: {short(answer, 200)}", flush=True)
            except urllib.error.HTTPError as e:
                print(f"   goal failed: HTTP {e.code}", flush=True)
        wait_quiet(st, ap, since, wait_s, goal_sent=bool(goal))
        md += record(st, ap, name, title, since, answer)
        print(f"   recorded ({len(md)} lines so far)", flush=True)
    for c in (HOUSE_NORMAL if args.house else NORMAL):
        st.control(c)
    ap.stop = True
    md += ["---", f"انتهى {dt.datetime.now():%H:%M} ({(dt.datetime.now() - started).seconds // 60} دقيقة)."]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"agent-demo-{'house' if args.house else 'mockup'}-{started:%Y%m%d-%H%M}.md"
    path.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\nreport: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
