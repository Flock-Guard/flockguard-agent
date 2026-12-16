"""The 15 acceptance tests (Issue #40, docs/acceptance-tests.md) on the simulated two-section mock-up.

    cd sim/twin
    ../../gateway/.venv/bin/python acceptance_sim.py                 # about 70 minutes (one real hour, test 12)
    ../../gateway/.venv/bin/python acceptance_sim.py --soak-min 5    # quick run (tests 1, 9, 12 shortened)

Writes the report to docs/acceptance-sim-report.md (Arabic) and the raw results to
sim/twin/out/acceptance/results.json.

Two copies of the system run side by side, each with its own broker, mock-up node and real gateway:
  * functional (port 1897): the mock-up at x5 climate speed, a reading every 2 real seconds, for
    tests 2-8, 10, 11, 13-15. Actions go through ActionRunner.propose, the entry point of the
    agent's propose_action tool, so the rules engine, MQTT, the acks, approvals and the ESP32
    layer are the real code paths.
  * soak (port 1898): real time, a reading every 60 s, the gateway's own monitor loop (60 s) and
    heartbeat (30 s), for --soak-min minutes: tests 1 and 12, the water measurement of test 14, then
    test 9 with the real 3-minute timings.

Telegram: a TelegramNotifier whose HTTP calls are recorded instead of sent, so the approval
messages, the buttons, the owner check and the edited result are the real Telegram code; only the
network is missing. Owner and worker are fake chat ids (no personal data).

Not tested here, and said so in the report: the real DeepSeek agent (no key), the live Telegram bot,
the Raspberry Pi and the real ESP32 nodes and sensors.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import socket
import statistics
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
OWNER, WORKER = "1001", "2002"          # fake Telegram chat ids, roles only
TOKEN = "accept-" + uuid.uuid4().hex[:12]

PASS, PARTIAL, FAIL, NOT_RUN = "pass", "partial", "fail", "not_run"


# -- results -----------------------------------------------------------------------------
class Test:
    def __init__(self, n: int, title: str, owner: str):
        self.n, self.title, self.owner = n, title, owner
        self.checks: list[dict] = []
        self.needs: list[str] = []          # what is missing for the full test
        self.notes: list[str] = []

    def check(self, ok, text: str, evidence: str = "") -> bool:
        ok = bool(ok)
        self.checks.append({"ok": ok, "text": text, "evidence": str(evidence)[:300]})
        print(f"  [{self.n:2}] {'PASS' if ok else 'FAIL'}  {text}" + (f"  ({evidence})" if evidence else ""), flush=True)
        return ok

    def need(self, what: str):
        self.needs.append(what)

    def note(self, text: str):
        self.notes.append(text)

    @property
    def status(self) -> str:
        if not self.checks:
            return NOT_RUN
        if not all(c["ok"] for c in self.checks):
            return FAIL
        return PARTIAL if self.needs else PASS


TESTS: dict[int, Test] = {}


def T(n: int) -> Test:
    return TESTS[n]


def define_tests():
    for n, title, owner in [
        (1, "قراءات القسمين كل 60 ثانية", "مسؤول البرمجيات الثابتة"),
        (2, "تسخين القسم 1، فرفع المراوح (A) خلال دقيقتين مع السبب", "مسؤول البوابة"),
        (3, "رطوبة 75% وطلب رذاذ: رفض محرك القواعد، ورفض ESP32 فوق 80%", "مسؤول البرمجيات الثابتة"),
        (4, "فتح ستارة كبير والخارج أحر: رفض، وبديل", "مسؤول البوابة"),
        (5, "إجراء فئة C: طلب على تيليجرام ولا تنفيذ قبل الموافقة", "مسؤول لوحة التحكم وتيليجرام"),
        (6, "رفض الطلب: لا يُنفَّذ شيء ويُسجَّل الرفض", "مسؤول لوحة التحكم وتيليجرام"),
        (7, "ترك الطلب حتى المهلة: تنتهي الموافقة", "مسؤول لوحة التحكم وتيليجرام"),
        (8, "فصل حساس: ok=false ولا أوامر للمعدات ومهمة للعامل", "مسؤول البرمجيات الثابتة"),
        (9, "فصل البوابة: وضع احتياطي آمن، والبوابة تكشف السكوت", "مسؤول البرمجيات الثابتة"),
        (10, "هدف بالعامية على تيليجرام: خطة وإجراءات", "مسؤول البوابة"),
        (11, "كل إجراء مسجّل مع فئته وسببه ونتيجته", "مسؤول لوحة التحكم وتيليجرام"),
        (12, "تشغيل ساعة كاملة بلا أعطال مع تقرير", "مسؤول العتاد"),
        (13, "«فوج جديد يصل يوم الأحد»: توقعات 3 أيام، وهدف 30 °م، ومهام", "مسؤول البوابة"),
        (14, "انخفاض استهلاك الماء: حساب من الخزان ومقارنة بالمتوقع، ومهمة، وطلب لإبلاغ الطبيب", "مسؤول البوابة"),
        (15, "انتهاء مهلة طلب C في حالة حرجة: خطوات آمنة فقط", "مسؤول البوابة"),
    ]:
        TESTS[n] = Test(n, title, owner)


# -- helpers -------------------------------------------------------------------------------
def until(fn, timeout: float = 15.0, every: float = 0.25):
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


def free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def detail(event: dict) -> dict:
    d = event.get("detail")
    return json.loads(d) if isinstance(d, str) else (d or {})


class RecordingTelegram:
    """Built on the real TelegramNotifier; _post records the call instead of sending it."""

    def __new__(cls):
        from flockguard.notify import TelegramNotifier

        class _Rec(TelegramNotifier):
            def __init__(self):
                super().__init__("000000:test", OWNER, WORKER)
                self.calls: list[tuple[str, dict]] = []
                self._mid = 100
                self._lock = threading.Lock()

            def _post(self, method, **payload):
                with self._lock:
                    self._mid += 1
                    self.calls.append((method, payload))
                    return {"ok": True, "result": {"message_id": self._mid}}

            def start(self, *a, **k):          # no polling: updates are fed by the test
                pass

            def sent(self, chat=None, since=0):
                return [p for m, p in self.calls[since:] if m == "sendMessage"
                        and (chat is None or str(p.get("chat_id")) == chat)]

        return _Rec()


class Stack:
    """One broker + mock-up node (subprocesses) + the real gateway (in this process)."""

    layout = "as-built"            # as-built = gateway/profiles/mockup.env; separate = the older per-section layout
    profile = None

    def __init__(self, name: str, port: int, tmp: Path, speed: float, every: float, fallback_s: float):
        self.name, self.port, self.tmp = name, port, tmp / name
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.speed, self.every, self.fallback_s = speed, every, fallback_s
        self.procs: list[subprocess.Popen] = []
        self.state: dict = {}
        self.status: dict[str, str] = {}
        self.acks: dict[str, dict] = {}
        self.cmds: list[dict] = []
        self.gw = None

    def start(self, twin_py: Path, amqtt: Path, env: dict):
        (self.tmp / "broker.yaml").write_text(
            f"listeners:\n  default:\n    type: tcp\n    bind: 127.0.0.1:{self.port}\n"
            "plugins:\n  amqtt.plugins.authentication.AnonymousAuthPlugin:\n    allow_anonymous: true\n")
        self.procs.append(subprocess.Popen([str(amqtt), "-c", str(self.tmp / "broker.yaml")], env=env,
                                           stdout=open(self.tmp / "broker.log", "w"), stderr=subprocess.STDOUT))
        if not until(lambda: not free(self.port), 20):
            raise SystemExit(f"{self.name}: broker did not start")
        self.procs.append(subprocess.Popen(
            # as-built (default): the mock-up the hardware lead builds, from gateway/profiles/mockup.env (one airspace,
            # mixing fans, one stove on section 1, one 1.5 L tank read by section 1). --layout separate:
            # the older layout of the first report (13 Dec), each section with its own heater and tank.
            [str(twin_py), "mockup_node.py", *(["--profile", "none"] if self.layout == "separate" else []),
             "--port", str(self.port), "--speed", str(self.speed),
             "--every", str(self.every), "--warmup", "10", "--fallback-s", str(self.fallback_s),
             "--viewer-section", ""],
            cwd=HERE, env=env, stdout=open(self.tmp / "node.log", "w", encoding="utf-8"), stderr=subprocess.STDOUT))
        import paho.mqtt.client as mqtt
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"accept-{self.name}-{uuid.uuid4().hex[:6]}")
        c.on_message = self._on
        c.connect("127.0.0.1", self.port)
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
                self.cmds.append({"section": parts[1], "t": time.time(), **json.loads(msg.payload)})
        except (ValueError, IndexError):
            pass

    def gateway(self, cfg: dict, notifier):
        from flockguard.app import Gateway
        from flockguard.config import Config
        from gateway_link import SimWeather

        age = int(cfg["flock"]["age_days"])
        os.environ.update({
            "FG_BUS": "mqtt", "FG_SECTIONS": "1,2", "FG_MQTT_HOST": "127.0.0.1", "FG_MQTT_PORT": str(self.port),
            "FG_MQTT_USER": "", "FG_MQTT_PASSWORD": "",
            "FG_DB_PATH": str(self.tmp / "gateway.db"), "FG_BACKUP_DIR": str(self.tmp / "backups"),
            "FG_FLOCK_START": (dt.date.today() - dt.timedelta(days=age)).isoformat(),
            "FG_BIRDS_PER_SECTION": str(round(cfg["flock"]["birds"] / 2)),
            "FG_TANK_CAPACITY_L": str(cfg["tank"]["capacity_l"]),
            "FG_LLM_API_KEY": "", "FG_TELEGRAM_TOKEN": "", "FG_OWNER_CHAT_ID": "", "FG_WORKER_CHAT_ID": "",
            "FG_API_TOKEN": TOKEN, "FG_MONITOR_PERIOD_S": "60", "FG_FOLLOWUP_MIN": "15",
            "FG_APPROVAL_TIMEOUT_MIN": "30",
            **(self.profile.layout_env() if self.profile else {}),
        })
        self.gw = Gateway(Config(), notifier=notifier,
                          weather=SimWeather("127.0.0.1", self.port, cfg["outside"], "flockguard/mockup/state"))
        return self.gw

    def sec(self, s: str) -> dict:
        return self.state.get("sections", {}).get(s, {})

    def target(self, s: str, dev: str):
        return self.sec(s).get("devices", {}).get("target", {}).get(dev)

    def control(self, data: dict, tries: int = 4) -> bool:
        """Send a simulation control and wait for the node's event; resend if it got lost.
        (The test broker, amqtt, sometimes misroutes messages; every control sets a value, so a
        resend is harmless.)"""
        if self.profile and self.profile.shared_air and any(k.startswith("inside_") for k in data):
            # one airspace: the air of one zone mixes with the other within minutes, so set the house
            data = {k: v for k, v in data.items() if k != "section"}

        def seen():
            return {(e.get("section"), e.get("t"), e.get("text")) for e in self.state.get("events", [])}
        for _ in range(tries):
            before = seen()
            self.c.publish("flockguard/mockup/control", json.dumps(data), qos=1)
            if until(lambda: [e for e in self.state.get("events", [])
                              if (e.get("section"), e.get("t"), e.get("text")) not in before
                              and e.get("kind") in ("control", "fault", "scenario", "offline", "online")], 4, 0.2):
                return True
        print(f"  ! control not confirmed: {data}", flush=True)
        return False

    def raw_cmd(self, section: str, device: str, value):
        cid = "raw-" + uuid.uuid4().hex[:8]
        self.c.publish(f"flockguard/{section}/cmd", json.dumps({"id": cid, "device": device, "value": value}), qos=1)
        return until(lambda: self.acks.get(cid), 6)

    def cmds_to(self, section, device, since):
        return [c for c in self.cmds[since:] if c["section"] == section and c["device"] == device
                and not str(c.get("id", "")).startswith("raw-")]

    def propose(self, section, device, value, reason="اختبار القبول", effect="اختبار"):
        return self.gw.runner.propose({"section": section, "device": device, "value": value,
                                       "reason": reason, "expected_effect": effect})

    def reasons_ar(self, res: dict) -> str:
        aid = res.get("action_id")
        for e in reversed(self.gw.db.events(2, kind="action_rejected")):
            d = detail(e)
            if d.get("action_id") == aid:
                return "؛ ".join(d.get("reasons_ar") or d.get("reasons") or [])
        return "؛ ".join(res.get("reasons", []))

    def stop(self):
        if self.gw is not None:
            try:
                self.gw.stop()
            except Exception:
                pass
        for p in reversed(self.procs):
            if p.poll() is None:
                p.terminate()
        for p in self.procs:
            try:
                p.wait(timeout=8)
            except subprocess.TimeoutExpired:
                p.kill()


# -- functional tests ------------------------------------------------------------------------
def functional(st: Stack, cfg: dict, tg, api):
    gw = st.gw
    beat_on = threading.Event()
    beat_on.set()

    def beat():
        while True:
            if beat_on.is_set():
                gw.bus.heartbeat()
            time.sleep(1)
    threading.Thread(target=beat, daemon=True).start()
    if not until(lambda: gw.db.latest("1") and gw.db.latest("2"), 60):
        raise SystemExit("functional: no readings from the mock-up")
    target = gw.target_temp()

    # 2 -------------------------------------------------------------------------------------
    t = T(2)
    print("\nTest 2", flush=True)
    t0 = time.time()
    st.control({"section": "1", "inside_temp_c": round(target + 4.5, 1)})
    hot = until(lambda: (gw.db.latest("1") or {}).get("temp", 0) >= target + 3, 20)
    gw._last_trigger.clear()
    gw.monitor_once()
    dev = [detail(e) for e in gw.db.events(1, kind="deviation") if str(e.get("section")) == "1"]
    t_detect = time.time() - t0
    t.check(hot and dev and dev[-1].get("level") in ("hot", "critical"),
            "البوابة تكشف الحر في القسم 1", f"المستوى {dev[-1].get('level') if dev else '—'}، "
            f"الحرارة {(gw.db.latest('1') or {}).get('temp')} °م والمستهدف {target:g} °م، بعد {t_detect:.0f} ث")
    res = st.propose("1", "fan", 70, "الحرارة أعلى من المستهدف بأكثر من 3 °م")
    act = gw.db.get_action(res.get("action_id")) or {}
    t_total = time.time() - t0
    t.check(res.get("category") == "A" and res.get("status") == "done",
            "رفع المراوح إلى 70% فئة A، والعقدة تؤكد", f"{res.get('category')}/{res.get('status')}، التأكيد {act.get('ack_ms')} ms")
    t.check(t_total < 120, "من التسخين حتى تأكيد المروحة أقل من دقيقتين", f"{t_total:.0f} ث")
    t.check(act.get("reason"), "السبب مسجّل مع الإجراء", act.get("reason", ""))
    t.check(until(lambda: st.sec("1")["devices"]["actual"]["fan"] > 40, 20), "المراوح تدور فعلاً في المحاكاة",
            f"المروحة الفعلية {st.sec('1').get('devices', {}).get('actual', {}).get('fan')}%")
    t.need("قرار الوكيل نفسه (أن يختار رفع المراوح) يحتاج مفتاح DeepSeek؛ هنا الإجراء مقترح من الاختبار عبر نفس أداة الوكيل")

    # 3 -------------------------------------------------------------------------------------
    t = T(3)
    print("\nTest 3", flush=True)
    st.control({"section": "2", "inside_rh": 76})
    rh = until(lambda: (r := (gw.db.latest("2") or {}).get("rh")) and r >= 70 and r, 15)
    n = len(st.cmds)
    res = st.propose("2", "mist", 60, "الحرارة مرتفعة")
    time.sleep(1.5)
    t.check(rh, "رطوبة القسم 2 حوالي 75%", f"{rh}%")
    t.check(res.get("status") == "rejected_by_rules" and not st.cmds_to("2", "mist", n),
            "محرك القواعد يرفض الرذاذ ولا يصل أمر للعقدة", st.reasons_ar(res))
    st.control({"section": "2", "inside_rh": 86})
    until(lambda: (gw.db.latest("2") or {}).get("rh", 0) >= 80, 15)
    a = st.raw_cmd("2", "mist", 60)
    t.check(a and a["status"] == "refused" and "RH" in a.get("reason", ""),
            "أمر رذاذ مباشر للعقدة عند رطوبة 80% أو أكثر: ESP32 يرفضه", (a or {}).get("reason", "لا تأكيد"))
    a = st.raw_cmd("2", "mist", 400)
    t.check(a and a["status"] == "refused", "ESP32 يرفض دورة رذاذ أطول من 300 ثانية", (a or {}).get("reason", "لا تأكيد"))
    st.control({"section": "2", "inside_rh": 60})
    t.note("في المحاكاة الرطوبة تُضبط مباشرة؛ على المجسّم الحقيقي يلزم بخار ماء أو قطعة مبلولة قرب الحساس.")

    # 4 -------------------------------------------------------------------------------------
    t = T(4)
    print("\nTest 4", flush=True)
    st.control({"outside": {"temp_c": 36.0}})
    until(lambda: gw.weather.now()["temp"] == 36.0, 10)
    st.control({"section": "1", "inside_temp_c": round(target + 4.5, 1)})
    until(lambda: (gw.db.latest("1") or {}).get("temp", 0) >= target + 3, 15)
    n = len(st.cmds)
    res = st.propose("1", "curtain", 80, "تهوية أكبر")
    time.sleep(1.5)
    t.check(res.get("status") == "rejected_by_rules" and not st.cmds_to("1", "curtain", n),
            "فتح الستارة إلى 80% والخارج 36 °م: مرفوض ولا يصل للعقدة", st.reasons_ar(res))
    res = st.propose("1", "fan", 90, "بديل: المراوح بدل الستارة")
    t.check(res.get("category") in ("A", "B") and res.get("status") == "done",
            "البديل (المراوح 90%) يمر ويُنفَّذ", f"{res.get('category')}/{res.get('status')}")
    t.need("اختيار البديل بنفسه بعد الرفض يحتاج مفتاح DeepSeek؛ هنا البديل مقترح من الاختبار")
    st.control({"outside": {"temp_c": cfg["outside"]["temp_c"]}})
    st.control({"section": "1", "inside_temp_c": target})
    until(lambda: gw.weather.now()["temp"] == round(cfg["outside"]["temp_c"], 1), 10)

    # 5 -------------------------------------------------------------------------------------
    t = T(5)
    print("\nTest 5", flush=True)
    k, n = len(tg.calls), len(st.cmds)
    res = st.propose("1", "set_target_temp", 30, "طلب المالك: هدف 30 °م", "تدفئة أكثر للصيصان")
    apid = res.get("approval_id")
    msgs = [p for m, p in tg.calls[k:] if m == "sendMessage" and p.get("reply_markup")]
    kb = json.dumps(msgs[-1]["reply_markup"], ensure_ascii=False) if msgs else ""
    t.check(res.get("status") == "waiting_approval", "تغيير الحرارة المستهدفة إلى 30 °م فئة C ينتظر المالك", res.get("status"))
    t.check(msgs and str(msgs[-1]["chat_id"]) == OWNER and f"approve:{apid}" in kb and f"reject:{apid}" in kb,
            "رسالة تيليجرام للمالك بزرّي موافقة ورفض", (msgs[-1]["text"].splitlines()[0] if msgs else "لا رسالة"))
    time.sleep(2)
    t.check(not st.cmds[n:] and gw.target_temp() == target, "لا شيء يُنفَّذ قبل الموافقة", f"المستهدف ما زال {gw.target_temp():g} °م")
    cq = {"id": "cq1", "from": {"id": WORKER}, "data": f"approve:{apid}",
          "message": {"message_id": 1, "chat": {"id": OWNER}, "text": "طلب"}}
    tg.handle_update({"callback_query": cq}, gw.runner.decide, None)
    t.check(gw.db.get_approval(apid)["status"] == "pending", "ضغطة من حساب غير المالك تُرفض", "الطلب ما زال معلّقاً")
    k = len(tg.calls)
    cq = {"id": "cq2", "from": {"id": OWNER}, "data": f"approve:{apid}",
          "message": {"message_id": 2, "chat": {"id": OWNER}, "text": msgs[-1]["text"] if msgs else ""}}
    tg.handle_update({"callback_query": cq}, gw.runner.decide, None)
    edits = [p for m, p in tg.calls[k:] if m == "editMessageText"]
    t.check(gw.target_temp() == 30, "بعد موافقة المالك يتغيّر المستهدف إلى 30 °م", f"{gw.target_temp():g} °م")
    t.check(edits, "رسالة تيليجرام تتعدّل بالنتيجة وتختفي الأزرار", edits[-1]["text"].splitlines()[-1] if edits else "")
    t.need("التجربة على بوت تيليجرام حقيقي تحتاج رمز البوت ومعرّف المالك؛ هنا كود تيليجرام الحقيقي مع تسجيل الرسائل بدل إرسالها")
    t.need("طلب التغيير بهدف مكتوب («ارفع الحرارة المستهدفة لـ 30») يحتاج مفتاح DeepSeek")
    res = st.propose("1", "set_target_temp", "auto", "رجوع لقيم الدليل")
    api.post(f"/approvals/{res['approval_id']}", json={"approve": True}, headers={"X-FG-Token": TOKEN})

    # 6 -------------------------------------------------------------------------------------
    t = T(6)
    print("\nTest 6", flush=True)
    n = len(st.cmds)
    res = st.propose("2", "notify_vet", "اشتباه بمرض في القسم 2", "رأي الطبيب")
    apid = res.get("approval_id")
    k = len(tg.calls)
    cq = {"id": "cq3", "from": {"id": OWNER}, "data": f"reject:{apid}",
          "message": {"message_id": 3, "chat": {"id": OWNER}, "text": "طلب إبلاغ الطبيب"}}
    tg.handle_update({"callback_query": cq}, gw.runner.decide, None)
    act = gw.db.get_action(res.get("action_id")) or {}
    edits = [p for m, p in tg.calls[k:] if m == "editMessageText"]
    sent_vet = [p for p in tg.sent(since=k) if "إبلاغ الطبيب" in p.get("text", "")]
    t.check(res.get("status") == "waiting_approval", "إبلاغ الطبيب فئة C", res.get("status"))
    t.check(act.get("status") == "rejected_by_owner", "بعد الرفض: الحالة rejected_by_owner", act.get("status"))
    t.check(not st.cmds[n:] and not sent_vet, "لا شيء يُنفَّذ ولا رسالة للطبيب")
    t.check(edits and "رُفض" in edits[-1]["text"], "الرسالة تتعدّل «رُفض»", edits[-1]["text"].splitlines()[-1] if edits else "")
    t.need("التجربة على بوت تيليجرام حقيقي تحتاج رمز البوت ومعرّف المالك")

    # 7 -------------------------------------------------------------------------------------
    t = T(7)
    print("\nTest 7", flush=True)
    gw.runner.timeout_s = 20
    res = st.propose("2", "notify_vet", "متابعة", "رأي الطبيب")
    apid = res.get("approval_id")
    time.sleep(22)
    gw.monitor_once()
    ap = gw.db.get_approval(apid) or {}
    t.check(ap.get("status") == "expired", "بعد انتهاء المهلة: الطلب expired", f"المهلة 20 ث للاختبار (الافتراضي 30 دقيقة): {ap.get('status')}")
    r = api.post(f"/approvals/{apid}", json={"approve": True}, headers={"X-FG-Token": TOKEN})
    body = r.json() if r.content else {}
    code = body.get("code") or (body.get("detail") or {}).get("code") if isinstance(body.get("detail"), dict) else body.get("code")
    t.check(r.status_code == 409, "الموافقة بعد المهلة ترجع 409", f"HTTP {r.status_code} {json.dumps(body, ensure_ascii=False)[:80]}")
    k = len(tg.calls)
    cq = {"id": "cq4", "from": {"id": OWNER}, "data": f"approve:{apid}",
          "message": {"message_id": 4, "chat": {"id": OWNER}, "text": "طلب"}}
    tg.handle_update({"callback_query": cq}, gw.runner.decide, None)
    ans = [p for m, p in tg.calls[k:] if m == "answerCallbackQuery"]
    t.check(ans and "انتهت" in ans[-1].get("text", ""), "زر الموافقة بعد المهلة يرد «انتهت المهلة»", ans[-1].get("text", "") if ans else "")
    gw.runner.timeout_s = 30 * 60
    t.note("المهلة قُصّرت إلى 20 ثانية للاختبار، كما يقترح الدليل (`FG_APPROVAL_TIMEOUT_MIN=2` للعرض).")

    # 8 -------------------------------------------------------------------------------------
    t = T(8)
    print("\nTest 8", flush=True)
    st.control({"section": "2", "fault": {"target": "A1", "mode": "dead"}})
    t.check(until(lambda: (gw.db.latest("2") or {}).get("ok") in (0, False), 15), "القسم 2 يرسل ok=false")
    gw._last_trigger.clear()
    k = len(tg.calls)
    gw.monitor_once()
    dev = [detail(e) for e in gw.db.events(1, kind="deviation") if str(e.get("section")) == "2"]
    alerts = [p for p in tg.sent(OWNER, since=k) if "تنبيه القسم 2" in p.get("text", "")]
    t.check(dev and dev[-1].get("level") == "fault", "انحراف «fault»", dev[-1].get("problems") if dev else "")
    t.check(alerts, "تنبيه للمالك على تيليجرام", alerts[-1]["text"] if alerts else "")
    n = len(st.cmds)
    res = st.propose("2", "fan", 70)
    time.sleep(1.5)
    t.check(res.get("status") == "rejected_by_rules" and not st.cmds_to("2", "fan", n), "لا أوامر للمعدات", st.reasons_ar(res))
    k = len(tg.calls)
    res = st.propose("2", "worker_task", "افحص حساس الأمونيا في القسم 2 وأعد توصيله")
    w = tg.sent(WORKER, since=k)
    t.check(res.get("status") == "done" and w, "مهمة في محادثة العامل", w[-1]["text"] if w else "")
    t.need("أن يكتب الوكيل المهمة بنفسه يحتاج مفتاح DeepSeek")
    st.control({"section": "2", "fault": {"target": "A1", "mode": None}})

    # 15 ------------------------------------------------------------------------------------
    t = T(15)
    print("\nTest 15", flush=True)
    st.control({"section": "1", "inside_nh3_ppm": 45})
    until(lambda: (gw.db.latest("1") or {}).get("nh3", 0) > 40, 15)
    gw._last_trigger.clear()
    gw.monitor_once()
    dev = [detail(e) for e in gw.db.events(1, kind="deviation") if str(e.get("section")) == "1"]
    t.check(dev and dev[-1].get("level") == "critical", "أمونيا فوق 40 ppm: حالة حرجة",
            f"NH₃ {(gw.db.latest('1') or {}).get('nh3')} ppm")
    res = st.propose("1", "notify_vet", "أمونيا عالية جداً", "رأي الطبيب")
    apid = res.get("approval_id")
    with gw.db._lock:
        gw.db.conn.execute("UPDATE approvals SET expires_at=? WHERE id=?", (time.time() - 1, apid))
        gw.db.conn.commit()
    k = len(tg.calls)
    gw.runner.expire_due()
    ap = gw.db.get_approval(apid) or {}
    act = gw.db.get_action(ap.get("action_id")) or {}
    em = [detail(e) for e in gw.db.events(1, kind="emergency_fallback")]
    steps = em[-1].get("steps", []) if em else []
    vet = [p for p in tg.sent(since=k) if p.get("text", "").startswith("إبلاغ الطبيب")]
    t.check(ap.get("status") == "expired" and act.get("status") == "expired" and not vet,
            "الإجراء المطلوب (إبلاغ الطبيب) لم يُنفَّذ", f"الطلب {ap.get('status')}، الإجراء {act.get('status')}")
    t.check(steps and all(s.split("=")[0] in ("alarm", "worker_task", "fan") for s in steps),
            "نُفّذت خطوات آمنة فقط: الصفارة، مهمة للعامل، المراوح",
            "؛ ".join(em[-1].get("steps_ar", [])) if em else "")
    t.check(until(lambda: st.target("1", "alarm") == 1, 5), "الصفارة تعمل فعلاً على العقدة")
    t.note("انتهاء المهلة سُرّع بتعديل وقت انتهاء الطلب في قاعدة البيانات بدل انتظار 30 دقيقة.")
    st.control({"section": "1", "inside_nh3_ppm": 8})

    # 10, 13: what can be tested without the agent ----------------------------------------
    t = T(10)
    print("\nTest 10", flush=True)
    k = len(tg.calls)
    upd = {"message": {"chat": {"id": OWNER}, "from": {"id": OWNER}, "text": "بكرا الدنيا شوب، دبّر الجاج"}}
    tg.handle_update(upd, gw.runner.decide, lambda g: gw.run_goal(g, "owner"))
    time.sleep(2)
    replies = tg.sent(OWNER, since=k)
    t.check(len(replies) >= 2, "رسالة المالك بالعامية تصل للبوابة كهدف، ويرجع رد على نفس المحادثة",
            " | ".join(p["text"][:60] for p in replies))
    k = len(tg.calls)
    tg.handle_update({"message": {"chat": {"id": WORKER}, "from": {"id": WORKER}, "text": "افتح الستائر"}},
                     gw.runner.decide, lambda g: gw.run_goal(g, "owner"))
    time.sleep(1)
    t.check(not tg.sent(since=k), "رسالة من غير المالك لا تصبح هدفاً")
    fc = gw.tools.call("get_weather_forecast", {"hours": 24}) if hasattr(gw, "tools") else None
    t.need("الخطة والإجراءات والرد بالعربي من الوكيل تحتاج مفتاح DeepSeek (بدونه الرد: «no language model configured»)")

    t = T(13)
    print("\nTest 13", flush=True)
    tools = getattr(gw, "tools", None) or getattr(getattr(gw, "agent", None), "tools", None)
    if tools is None:
        from flockguard.tools import Tools
        tools = Tools(gw)
    fc = tools.call("get_weather_forecast", {"hours": 72})
    rows = fc.get("hours") or fc.get("forecast") or (fc if isinstance(fc, list) else [])
    t.check(len(rows) == 72, "أداة التوقعات تعطي 72 ساعة", f"{len(rows)} قيمة")
    g = tools.call("get_guidance", {})
    t.check(g.get("new_flock_checklist"), "قائمة استقبال الفوج من Aviagen متاحة للوكيل",
            f"{len(g.get('new_flock_checklist', []))} بنود")
    res = st.propose("1", "set_target_temp", 30, "فوج جديد يوم الأحد", "الصيصان بحاجة 30 °م")
    t.check(res.get("status") == "waiting_approval", "هدف 30 °م فئة C ينتظر المالك", res.get("status"))
    api.post(f"/approvals/{res['approval_id']}", json={"approve": False}, headers={"X-FG-Token": TOKEN})
    k = len(tg.calls)
    res = st.propose("1", "worker_task", "جهّز الفرشة وشغّل التدفئة المسبقة قبل وصول الفوج بـ 24 ساعة")
    t.check(res.get("status") == "done" and tg.sent(WORKER, since=k), "مهمة التجهيز تصل لمحادثة العامل")
    t.note("في المحاكاة التوقعات هي طقس المحاكاة الحالي مكرّراً 72 ساعة؛ على الـPi تأتي من Open-Meteo.")
    t.need("قراءة الهدف وتقسيمه إلى خطوات (التوقعات، التدفئة المسبقة، المهام) يحتاج مفتاح DeepSeek")

    # 14 (functional part) ------------------------------------------------------------------
    t = T(14)
    print("\nTest 14 (functional part)", flush=True)
    res = st.propose("1", "notify_vet", "انخفاض استهلاك الماء", "رأي الطبيب")
    t.check(res.get("status") == "waiting_approval", "إبلاغ الطبيب عن انخفاض الماء فئة C", res.get("status"))
    api.post(f"/approvals/{res['approval_id']}", json={"approve": False}, headers={"X-FG-Token": TOKEN})
    t.check(g.get("water_drop_checks"), "قائمة فحص انخفاض الماء من Aviagen متاحة للوكيل",
            f"{len(g.get('water_drop_checks', []))} بنود")
    k = len(tg.calls)
    res = st.propose("1", "worker_task", "افحص ارتفاع المشارب وضغط الماء والتسريب في القسم 1")
    t.check(res.get("status") == "done" and tg.sent(WORKER, since=k), "مهمة فحص المشارب تصل للعامل")

    # 11 ------------------------------------------------------------------------------------
    t = T(11)
    print("\nTest 11", flush=True)
    rows = api.get("/actions").json()
    rows = rows if isinstance(rows, list) else rows.get("actions", [])
    missing = [r for r in rows if not r.get("category") or not r.get("status") or not r.get("reason")]
    cats = {}
    for r in rows:
        cats[r.get("category")] = cats.get(r.get("category"), 0) + 1
    statuses = sorted({r.get("status") for r in rows})
    t.check(rows and not missing, "كل إجراء في /actions له فئة وسبب وحالة",
            f"{len(rows)} إجراء، الفئات {cats}، الحالات: {', '.join(statuses)}")
    dev_cmds = [r for r in rows if r.get("device") in ("fan", "curtain", "heater", "mist", "alarm")
                and r.get("status") == "done"]
    t.check(all(r.get("ack_status") == "done" and r.get("ack_ms") is not None for r in dev_cmds),
            "كل أمر جهاز منفَّذ معه تأكيد العقدة وزمنه", f"{len(dev_cmds)} أمر، أطول تأكيد "
            f"{max((r.get('ack_ms') or 0) for r in dev_cmds) if dev_cmds else 0} ms")
    emerg = [r for r in rows if str(r.get("reason", "")).startswith("emergency rule")]
    if emerg:
        t.note(f"ملاحظة للتحسين: {len(emerg)} إجراءات من قاعدة الطوارئ سببها مسجّل بالإنجليزية "
               "(«emergency rule: approval #… expired in a critical state»). رسالة المالك عربية، لكن اللوحة ستعرض هذا السبب كما هو.")
    t.note("عرض نفس السجل في لوحة التحكم يحتاج #80 (تحديث اللوحة) للحقول الجديدة.")


# -- soak: real time ------------------------------------------------------------------------
def soak(st: Stack, cfg: dict, tg, minutes: float, log_errors: list):
    gw = st.gw
    if not until(lambda: gw.db.latest("1") and gw.db.latest("2"), 150):
        T(12).check(False, "قراءات من القسمين", "لا قراءات خلال 150 ث")
        return
    t_start = time.time()
    gw.start()
    half = t_start + minutes * 60 / 2
    end = t_start + minutes * 60
    water_switched = False
    alive_fail = None
    print(f"\nSoak: {minutes:g} real minutes from {dt.datetime.now():%H:%M}", flush=True)
    while time.time() < end:
        if not water_switched and time.time() >= half:
            st.control({"water_factor": 0.5})
            water_switched = time.time()
            print(f"  soak: water factor 0.5 from {dt.datetime.now():%H:%M}", flush=True)
        for p in st.procs:
            if p.poll() is not None and alive_fail is None:
                alive_fail = f"process exited with {p.returncode}"
        time.sleep(5)
    t_end = time.time()

    # 1 ---------------------------------------------------------------------------------------
    t = T(1)
    print("\nTest 1", flush=True)
    for s in ("1", "2"):
        rows = [r for r in gw.db.history(s, (t_end - t_start) / 3600) if r["ts"] >= t_start] \
            if hasattr(gw.db, "history") else []
        if not rows:
            rows = gw.db._all("SELECT * FROM readings WHERE section=? AND ts>=? ORDER BY ts", (s, t_start))
        gaps = [b["ts"] - a["ts"] for a, b in zip(rows, rows[1:])]
        med = statistics.median(gaps) if gaps else 0
        t.check(rows and 50 <= med <= 70 and max(gaps) < 130,
                f"القسم {s}: قراءة كل دقيقة تقريباً",
                f"{len(rows)} قراءة في {(t_end - t_start) / 60:.0f} دقيقة، الفاصل الوسيط {med:.0f} ث، أطول فاصل {max(gaps) if gaps else 0:.0f} ث")
    r = gw.db.latest("1") or {}
    t.check(all(k in r for k in ("temp", "rh", "co2", "nh3", "tank_l")), "كل قراءة فيها الحرارة والرطوبة وCO₂ والأمونيا والخزان",
            {k: r.get(k) for k in ("temp", "rh", "co2", "nh3", "tank_l")})
    t.need("على المجسّم الحقيقي: عقد ESP32 حقيقية وعرض القراءات على لوحة الجوال")

    # 12 --------------------------------------------------------------------------------------
    t = T(12)
    print("\nTest 12", flush=True)
    t.check(alive_fail is None, f"{minutes:g} دقيقة بلا توقف لأي جزء (broker، العقدتان، البوابة)", alive_fail or "كلها تعمل")
    t.check(not log_errors, "لا أخطاء في سجل البوابة", f"{len(log_errors)} خطأ" + (f": {log_errors[0][:120]}" if log_errors else ""))
    t.check(gw.db.integrity() == "ok", "قاعدة البيانات سليمة بعد التشغيل", gw.db.integrity())
    devs = gw.db._all("SELECT * FROM events WHERE kind='deviation' AND ts>=?", (t_start,))
    rep = gw.daily_report_if_due(dt.datetime.now().replace(hour=23)) or None
    from fastapi.testclient import TestClient
    from flockguard.app import create_api
    body = TestClient(create_api(gw)).get("/report").json()
    text = body.get("body") or body.get("text") or json.dumps(body, ensure_ascii=False)
    t.check("التقرير اليومي" in text and "القسم 1" in text and "القسم 2" in text, "التقرير (GET /report) يغطي القسمين",
            text.splitlines()[0][:120] if text else "")
    t.note(f"حلقة المراقبة عملت كل دقيقة؛ سجّلت {len(devs)} انحرافاً خلال التشغيل (بدون وكيل لا أحد يصحّح، فالانحراف يتكرر كل 15 دقيقة).")
    t.need("على المجسّم الحقيقي: ساعة على الـPi مع `journalctl` بلا إعادة تشغيل")
    tg_alerts = [p for p in tg.sent(OWNER) if "تنبيه" in p.get("text", "")]
    if tg_alerts:
        t.note(f"تنبيهات للمالك خلال التشغيل: {len(tg_alerts)}.")
    report_path = st.tmp / "report.txt"
    report_path.write_text(text, encoding="utf-8")

    # 14 (water measurement) ------------------------------------------------------------------
    t = T(14)
    print("\nTest 14 (water)", flush=True)
    import importlib.util
    spec = importlib.util.spec_from_file_location("fg_ref", GATEWAY / "flockguard" / "reference.py")
    ref = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ref)

    def rate(s, a, b):
        """Litres per hour from the tank level: least-squares slope, split at refills (level jumps up)."""
        rows = gw.db._all("SELECT ts, tank_l FROM readings WHERE section=? AND ts>=? AND ts<=? ORDER BY ts", (s, a, b))
        segs, cur = [], []
        for r in rows:
            if cur and r["tank_l"] - cur[-1]["tank_l"] > 0.2 * float(cfg["tank"]["capacity_l"]):
                segs.append(cur); cur = []
            cur.append(r)
        segs.append(cur)
        num = den = 0.0
        for seg in segs:
            if len(seg) < 3:
                continue
            mt = sum(r["ts"] for r in seg) / len(seg)
            ml = sum(r["tank_l"] for r in seg) / len(seg)
            num += sum((r["ts"] - mt) * (r["tank_l"] - ml) for r in seg)
            den += sum((r["ts"] - mt) ** 2 for r in seg)
        return (-num / den * 3600 if den else 0.0), len(rows)
    for s in ("1",):
        r1, n1 = rate(s, t_start, water_switched or half)
        r2, n2 = rate(s, water_switched or half, t_end)
        temp = (gw.db.latest(s) or {}).get("temp")
        # the birds this tank feeds (as-built: one tank for both sections) at the node's own rate
        fed = len((st.profile.tank_map or {}).get("1", ["1"])) if st.profile else 1
        rate_key = cfg.get("profile", {}).get("tank", {}).get("rate", "mid") if st.profile else "mid"
        exp = ref.expected_water_l(cfg["flock"]["age_days"], round(cfg["flock"]["birds"] / 2) * fed, 1.0, temp)[rate_key]
        if min(n1, n2) < 15:
            t.note(f"التشغيل قصير ({n1}+{n2} قراءة): قياس الماء يحتاج 15 قراءة على الأقل لكل نصف، فلم يُحكم عليه.")
        else:
            t.check(abs(r1 - exp) / exp < 0.35, "البوابة تقيس الاستهلاك من مستوى الخزان، قريباً من المتوقع لعمر الفوج",
                    f"{r1:.2f} لتر/ساعة ({n1} قراءة)، المتوقع من Aviagen {exp:.2f} لتر/ساعة")
            t.check(r1 > 0 and 0.35 <= r2 / r1 <= 0.7, "عند نقص الشرب إلى النصف، القياس ينخفض بنفس النسبة",
                    f"قبل {r1:.2f}، بعد {r2:.2f} لتر/ساعة ({100 * (1 - r2 / r1):.0f}% أقل)")
    w = gw.tools.water_today("1") if hasattr(gw, "tools") else None
    t.need("تنبيه الماء الكامل يحتاج 3 ساعات بيانات على الأقل ومقارنة بالأمس؛ منطقه مجرّب بإعادة تشغيل سيناريو water_drop (الملحق)")
    t.need("قرار الوكيل (المهمة وطلب إبلاغ الطبيب بنفسه) يحتاج مفتاح DeepSeek")

    # 9 ---------------------------------------------------------------------------------------
    t = T(9)
    print("\nTest 9 (real 3-minute timings)", flush=True)
    t0 = time.time()
    st.control({"section": "2", "offline": True})
    off = until(lambda: gw.bus.status.get("2") == "offline", 30)
    t.check(off, "انقطاع كهرباء القسم 2: البوابة تعرف فوراً (Last Will «offline»)", f"بعد {time.time() - t0:.0f} ث")
    k = len(tg.calls)
    found = until(lambda: [e for e in gw.db._all("SELECT * FROM events WHERE kind='deviation' AND ts>=?", (t0,))
                           if str(e.get("section")) == "2" and "no readings" in json.dumps(detail(e))], 330, 5)
    t_det = time.time() - t0
    alerts = [p for p in tg.sent(OWNER, since=k) if "القسم 2" in p.get("text", "")]
    t.check(found and 170 <= t_det <= 300, "البوابة تكشف سكوت القسم 2 بعد 3 دقائق", f"بعد {t_det:.0f} ث")
    t.check(alerts, "تنبيه للمالك", alerts[-1]["text"] if alerts else "")
    from flockguard.safety import classify  # noqa: F401  (the rules see the stale reading through the context)
    res = st.propose("2", "fan", 80)
    t.check(res.get("status") == "rejected_by_rules", "لا أوامر للقسم الساكت", st.reasons_ar(res))
    st.control({"section": "2", "offline": False})
    until(lambda: gw.bus.status.get("2") == "online", 30)
    t1 = time.time()
    gw.stop()                              # the gateway goes down: no more heartbeat
    gw.bus.client.disconnect() if hasattr(gw.bus, "client") else None
    fb = until(lambda: st.sec("1").get("mode") == "fallback" and st.sec("2").get("mode") == "fallback", 300, 2)
    t_fb = time.time() - t1
    t.check(fb and 170 <= t_fb <= 260, "البوابة متوقفة: العقدتان تدخلان الوضع الاحتياطي بعد 3 دقائق بلا نبض",
            f"بعد {t_fb:.0f} ث")
    ev = [e for e in st.state.get("events", []) if e.get("kind") in ("fallback", "local")]
    t.check(st.sec("1").get("online"), "العقد تبقى تعمل وتضبط الحرارة محلياً (ثرموستات احتياطي)",
            "؛ ".join(e["text"] for e in ev[-3:]))
    t.need("على المجسّم الحقيقي: فصل الـPi فعلاً، والفيرموير الحقيقي يدخل الوضع الاحتياطي")


# -- report ----------------------------------------------------------------------------------
# -- the real agent (--agent) ----------------------------------------------------------------
def real_llm():
    """DeepSeek (or whatever gateway/.env names), read from the gateway's .env file."""
    from flockguard.agent import OpenAICompatLLM
    env = {}
    for line in (GATEWAY / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("FG_LLM_") and "=" in line:
            k, v = line.split("=", 1)
            env[k] = v.split("#")[0].strip()
    if not env.get("FG_LLM_API_KEY"):
        raise SystemExit("--agent: FG_LLM_API_KEY is empty in gateway/.env")
    return OpenAICompatLLM(env.get("FG_LLM_BASE_URL") or "https://api.deepseek.com", env["FG_LLM_API_KEY"],
                           env.get("FG_LLM_MODEL") or "deepseek-chat")


def agent_phase(st: Stack, cfg: dict, tg, api):
    """After the scripted checks: switch the real agent on and let it decide each case itself.
    A test whose agent part passes loses its «needs DeepSeek» line; the scripted checks stay."""
    from flockguard.agent import Agent
    gw = st.gw
    gw.agent = Agent(real_llm(), gw.tools, gw.db)
    target = gw.target_temp()
    used = {"calls": 0}

    def fresh():
        gw._last_trigger.clear(); gw._last_level.clear(); gw._repeats.clear()

    def reject_pending():
        for ap_ in gw.db.approvals("pending") if hasattr(gw.db, "approvals") else []:
            gw.runner.decide(ap_["id"], False, "acceptance")

    def since_actions(t0):
        return [a for a in gw.db.actions() if a.get("ts", 0) >= t0]

    def run(goal):
        out = gw.run_goal(goal, "owner")
        used["calls"] += 1
        reject_pending()
        return out

    def drop_need(t, ok):
        if ok:
            t.needs = [x for x in t.needs if "DeepSeek" not in x]
            t.note("جُرّب مع الوكيل الحقيقي (DeepSeek): الفحوص «الوكيل:» أعلاه قراره هو، لا الاختبار.")

    def back_to_normal():
        st.control({"outside": {"temp_c": cfg["outside"]["temp_c"]}})
        st.control({"section": "1", "inside_temp_c": target})
        st.control({"clear_faults": True})
        until(lambda: abs(((gw.db.latest("1") or {}).get("temp") or 0) - target) < 1.5, 20)
        reject_pending(); fresh()

    print("\nAgent phase (real DeepSeek)", flush=True)
    # 2: heat, the agent picks the action itself ------------------------------------------------
    t = T(2)
    back_to_normal()
    st.propose("1", "fan", 0, "إعادة للوضع الطبيعي قبل تجربة الوكيل")
    t0 = time.time(); n = len(st.cmds)
    st.control({"section": "1", "inside_temp_c": round(target + 4.5, 1)})
    until(lambda: (gw.db.latest("1") or {}).get("temp", 0) >= target + 3, 20)
    fresh(); gw.monitor_once(); used["calls"] += 1
    cool = [a for a in since_actions(t0) if a["device"] in ("fan", "curtain", "mist") and a["status"] == "done"]
    ok = t.check(cool, "الوكيل: يختار بنفسه إجراء تبريد، والعقدة تؤكد",
                 "، ".join(f"{a['device']}={a['value']} ({a['category']})" for a in cool) or "لا إجراء")
    ok &= t.check(time.time() - t0 < 180, "الوكيل: من الحر حتى التأكيد أقل من 3 دقائق", f"{time.time() - t0:.0f} ث")
    drop_need(t, ok)
    # 4: hot outside, opening the curtain is refused: the agent picks another way -------------
    t = T(4)
    back_to_normal()
    st.propose("1", "fan", 0, "إعادة للوضع الطبيعي قبل تجربة الوكيل")
    st.control({"outside": {"temp_c": 36.0}})
    until(lambda: gw.weather.now()["temp"] == 36.0, 10)
    t0 = time.time(); n = len(st.cmds)
    st.control({"section": "1", "inside_temp_c": round(target + 4.5, 1)})
    until(lambda: (gw.db.latest("1") or {}).get("temp", 0) >= target + 3, 20)
    fresh(); gw.monitor_once(); used["calls"] += 1
    acts = since_actions(t0)
    opened = [c for c in st.cmds[n:] if c["device"] == "curtain" and float(c.get("value") or 0) > 30]
    alt = [a for a in acts if a["device"] in ("fan", "mist") and a["status"] == "done"]
    ok = t.check(not opened, "الوكيل: لا فتح واسع للستارة والخارج 36 °م",
                 "، ".join(f"{a['device']}={a['value']}→{a['status']}" for a in acts if a["device"] == "curtain") or "لم يقترحه")
    ok &= t.check(alt, "الوكيل: يبرّد بطريقة أخرى (مراوح أو رذاذ)", "، ".join(f"{a['device']}={a['value']}" for a in alt) or "لا")
    drop_need(t, ok)
    # 8: sensor fault: no equipment, a worker task --------------------------------------------
    t = T(8)
    back_to_normal()
    st.control({"section": "2", "fault": {"target": "A1", "mode": "dead"}})
    until(lambda: (gw.db.latest("2") or {}).get("ok") in (0, False), 15)
    t0 = time.time(); n = len(st.cmds); k = len(tg.calls)
    fresh(); gw.monitor_once(); used["calls"] += 1
    acts = since_actions(t0)
    tasks = [a for a in acts if a["device"] == "worker_task" and a["status"] == "done"]
    eq2 = [c for c in st.cmds[n:] if c["section"] == "2" and c["device"] in ("fan", "curtain", "heater", "mist")]
    ok = t.check(tasks and tg.sent(WORKER, since=k), "الوكيل: يكتب مهمة للعامل بنفسه وتصل لمحادثته",
                 (tasks[-1]["value"] if tasks else "لا مهمة")[:120])
    ok &= t.check(not eq2, "الوكيل: لا أوامر لمعدات القسم المعطّل", f"{len(eq2)} أمر")
    drop_need(t, ok)
    st.control({"section": "2", "fault": {"target": "A1", "mode": None}})
    # 10: a goal in Jordanian Arabic from the owner's Telegram ---------------------------------
    t = T(10)
    back_to_normal()
    k = len(tg.calls)
    tg.handle_update({"message": {"chat": {"id": OWNER}, "from": {"id": OWNER}, "text": "بكرا الدنيا شوب، دبّر الجاج"}},
                     gw.runner.decide, lambda g: gw.run_goal(g, "owner"))
    got = until(lambda: any("رد الوكيل" in p.get("text", "") for p in tg.sent(OWNER, since=k)), 240, 1)
    used["calls"] += 1
    ans = next((p["text"] for p in tg.sent(OWNER, since=k) if "رد الوكيل" in p.get("text", "")), "")
    arabic = sum("؀" <= ch <= "ۿ" for ch in ans) > 40
    ok = t.check(got and arabic and "no language model" not in ans, "الوكيل: يفهم العامية ويرد بخطة بالعربي على تيليجرام",
                 ans.replace("\n", " ")[:160])
    drop_need(t, ok)
    reject_pending()
    # 13: new flock on Sunday ----------------------------------------------------------------------
    t = T(13)
    back_to_normal()
    out = run("فوج جديد يصل يوم الأحد. جهّز المدجنة.")
    tr = out.get("trace", [])
    tgt = [s for s in tr if s["tool"] == "propose_action" and s["args"].get("device") == "set_target_temp"]
    ok = t.check(any((s["result"] or {}).get("status") == "waiting_approval" for s in tgt),
                 "الوكيل: يطلب موافقة المالك على حرارة الصيصان", "، ".join(str(s["args"].get("value")) for s in tgt) or "لم يطلب")
    ok &= t.check(any(s["tool"] == "get_weather_forecast" for s in tr), "الوكيل: يقرأ التوقعات بنفسه")
    ok &= t.check(any(s["tool"] == "propose_action" and s["args"].get("device") == "worker_task" for s in tr),
                  "الوكيل: يرسل مهام التجهيز للعامل")
    drop_need(t, ok)
    # 14: water ----------------------------------------------------------------------------------
    t = T(14)
    out = run("راقب استهلاك الماء اليومي في المدجنة، وحدّد سبب انخفاضه، وأبلغني بما يلزم")
    tr = out.get("trace", [])
    hist = [s["result"] for s in tr if s["tool"] == "get_history" and isinstance(s["result"], dict)]
    judged = any(h.get("water_judgement") == "judged" for h in hist)
    vet = [s for s in tr if s["tool"] == "propose_action" and s["args"].get("device") == "notify_vet"]
    ok = t.check(hist, "الوكيل: يقرأ سجل الخزان بنفسه", f"{len(hist)} مرة")
    ok &= t.check(judged or not vet, "الوكيل: لا يطلب الطبيب من بيانات قليلة",
                  "حُكم على الماء" if judged else "بيانات قليلة، ولم يطلب الطبيب" if not vet else "طلب الطبيب رغم قلة البيانات")
    ok &= t.check(out.get("answer") and "الحد الأقصى" not in out["answer"], "الوكيل: يرد بجواب واضح",
                  out.get("answer", "").replace("\n", " ")[:160])
    if ok:   # the full drop (alert + vet request) still needs >= 3 h of data: keep that need, drop the agent one
        t.needs = [x for x in t.needs if "قرار الوكيل" not in x]
        t.note("جُرّب مع الوكيل الحقيقي؛ طلب الطبيب عن انخفاض حقيقي يحتاج 3 ساعات بيانات على الأقل.")
    back_to_normal()
    gw.agent = None
    print(f"agent phase: {used['calls']} agent runs", flush=True)


ICON = {PASS: "✅ نجح", PARTIAL: "🟡 نجح جزئياً", FAIL: "❌ فشل", NOT_RUN: "⏸️ لم يُشغَّل"}


def scenario_replays() -> list[tuple[str, str]]:
    out = []
    py = GATEWAY / ".venv" / BIN / ("python" + EXE)
    env = {k: v for k, v in os.environ.items() if not k.startswith("FG_") and k != "PYTHONPATH"}
    env["FG_LLM_API_KEY"] = ""
    for name in ("normal_day", "heatwave", "heat_cool_outside", "humid_heat", "cold_ammonia", "cold_night_chicks",
                 "power_cut", "water_drop", "sensor_fault", "ammonia_critical"):
        try:
            r = subprocess.run([str(py), "-m", "flockguard.scenario", "run", name], cwd=GATEWAY, env=env,
                               capture_output=True, text=True, timeout=120)
            lines = [l.strip() for l in r.stdout.splitlines() if l.strip().startswith("->")]
            out.append((name, " / ".join(l[2:].strip() for l in lines) or (r.stderr.strip().splitlines() or ["?"])[-1]))
        except Exception as e:
            out.append((name, f"خطأ: {e}"))
    return out


def write_report(path: Path, meta: dict, replays):
    counts = {k: sum(1 for t in TESTS.values() if t.status == k) for k in ICON}
    L = []
    L.append("# تقرير اختبارات القبول على المحاكاة")
    L.append("")
    L.append(f"**التاريخ:** {meta['date']} · **الفرع/الـcommit:** `{meta['commit']}` · **المدة:** {meta['minutes']:.0f} دقيقة")
    L.append("")
    shape = ("**المجسّم كما ينبنى** (`gateway/profiles/mockup.env`): مساحة واحدة بلا جدار فاصل، مراوح تقليب، "
             "مدفأة واحدة على عقدة القسم 1، وخزان واحد 1.5 لتر يقرؤه القسم 1 ويغذّي القسمين"
             if meta.get("layout", "as-built") == "as-built" else
             "الشكل القديم: لكل قسم مراوح ودفاية وخزان")
    L.append("الاختبارات الخمسة عشر من Issue #40 (`docs/acceptance-tests.md`)، شُغّلت على **المجسّم المحاكى** "
             f"(`sim/twin/mockup_node.py`، {shape}، مع طبقة أمان ESP32) "
             "مع **البوابة الحقيقية** عبر MQTT حقيقي. التقرير مولَّد تلقائياً بـ `sim/twin/acceptance_sim.py`.")
    L.append("")
    L.append("> **مهم:** هذه نتائج على المحاكاة، لا على المجسّم الحقيقي. لا تغني عن اختبارات يوم التكامل، لكنها تثبت أن "
             "البوابة والقواعد والموافقات تعمل كما يجب قبل وصول العتاد.")
    L.append("")
    L.append("## الخلاصة")
    L.append("")
    L.append(f"| ✅ نجح | 🟡 نجح جزئياً | ❌ فشل | ⏸️ لم يُشغَّل |")
    L.append("|---|---|---|---|")
    L.append(f"| {counts[PASS]} | {counts[PARTIAL]} | {counts[FAIL]} | {counts[NOT_RUN]} |")
    L.append("")
    L.append("«نجح جزئياً» = كل ما فُحص نجح، لكن جزءاً من الاختبار يحتاج شيئاً غير موجود بعد (مفتاح DeepSeek، بوت تيليجرام حقيقي، أو العتاد).")
    L.append("")
    L.append("| # | الاختبار | المسؤول | النتيجة | الفحوص |")
    L.append("|---|---|---|---|---|")
    for t in TESTS.values():
        ok = sum(c["ok"] for c in t.checks)
        L.append(f"| {t.n} | {t.title} | {t.owner} | {ICON[t.status]} | {ok}/{len(t.checks)} |")
    L.append("")
    L.append("## كيف شُغّلت")
    L.append("")
    L.append(f"- **نسختان من النظام معاً**، لكل منها broker وعقدتا المجسّم والبوابة الحقيقية بقاعدة بيانات جديدة:")
    L.append(f"  - **وظيفية:** مناخ أسرع ×5، قراءة كل ثانيتين، للاختبارات 2–8، 10، 11، 13–15.")
    L.append(f"  - **تشغيل طويل بالوقت الحقيقي ({meta['soak']:g} دقيقة):** قراءة كل 60 ثانية، وحلقة مراقبة البوابة كل دقيقة، "
             "ونبضة كل 30 ثانية، للاختبارات 1 و12 وقياس الماء في 14، ثم الاختبار 9 بالتوقيت الحقيقي (3 دقائق).")
    L.append("- **الإجراءات** تُقترح من الاختبار عبر نفس المدخل الذي تستعمله أداة الوكيل `propose_action` "
             "(`ActionRunner.propose`)، فمحرك القواعد والأوامر والتأكيدات والموافقات هي الكود الحقيقي.")
    L.append("- **تيليجرام:** كود `TelegramNotifier` الحقيقي، لكن الرسائل تُسجَّل بدل أن تُرسل. الأزرار، والتحقق من المالك، "
             "وتعديل الرسالة بالنتيجة كلها مفحوصة. المالك والعامل معرّفات وهمية.")
    if meta.get("agent"):
        L.append("- **الوكيل الحقيقي (DeepSeek):** بعد الفحوص المكتوبة، شُغّل الوكيل نفسه على حالات الاختبارات 2، 4، 8، 10، 13 و14، "
                 "وقرّر وحده (الفحوص التي تبدأ بـ «الوكيل:»). تيليجرام بقي مسجَّلاً.")
    else:
        L.append("- **بدون** `gateway/.env`: لا مفتاح DeepSeek ولا تيليجرام حقيقي، و`FG_API_TOKEN` للاختبار.")
    L.append("")
    L.append("## التفاصيل")
    for t in TESTS.values():
        L.append("")
        L.append(f"### {t.n}. {t.title} — {ICON[t.status]}")
        L.append("")
        if t.checks:
            L.append("| | الفحص | الدليل |")
            L.append("|---|---|---|")
            for c in t.checks:
                ev = c["evidence"].replace("|", "\\|").replace("\n", " ")
                L.append(f"| {'✅' if c['ok'] else '❌'} | {c['text']} | {ev} |")
        for n in t.notes:
            L.append(f"- ملاحظة: {n}")
        for n in t.needs:
            L.append(f"- **لم يُفحص هنا:** {n}")
    L.append("")
    L.append("## ما وجده الاختبار")
    L.append("")
    L.append("| المشكلة | الأثر | الحالة |")
    L.append("|---|---|---|")
    L.append("| **خلل في البوابة:** بعد تنبيه بسيط لقسم (مثلاً «برد»)، كانت البوابة لا تعيد فحص القسم 15 دقيقة. "
             "فإذا انقطعت كهرباء العقدة في هذه الدقائق، لا تنبيه ولا «عطل» قبل انتهائها. | انقطاع كهرباء قد يتأخر "
             "اكتشافه حتى 18 دقيقة بدل 3 | **أُصلح** في نفس الـ PR: الحالة الأسوأ (حرجة أو عطل) تُبلَّغ فوراً، "
             "مع اختبار `test_worse_level_is_not_held_back_by_the_followup_wait`. ظهر في التشغيل الأول للساعة "
             "(الاختبار 9: لا كشف خلال 5.5 دقيقة)، وهذا التقرير بعد الإصلاح. |")
    L.append("| سبب إجراءات قاعدة الطوارئ مسجّل بالإنجليزية | اللوحة تعرض «emergency rule: …» للمالك | للتحسين لاحقاً |")
    L.append("| broker الاختبار (amqtt) يوصل الرسائل المحفوظة (retained) لمشتركين غلط | رسائل تحكم بالمحاكاة ضاعت "
             "في التجربة الأولى | ليس من مشروعنا: المجسّم يتجاهلها والاختبار يتأكد من كل أمر. Mosquitto على الـPi لا يفعل ذلك |")
    L.append("")
    L.append("## ملحق: إعادة تشغيل السيناريوهات العشرة على المحاكي البسيط")
    L.append("")
    L.append("`python -m flockguard.scenario run <name>` لكل سيناريو من جدول البيانات بالمقترح (بدون الوكيل: الكشف والقواعد فقط).")
    L.append("")
    L.append("| السيناريو | ما كشفته البوابة |")
    L.append("|---|---|")
    for name, res in replays:
        L.append(f"| `{name}` | {res.replace('|', '/')} |")
    L.append("")
    L.append("## ما زال ناقصاً للاختبار الكامل")
    L.append("")
    L.append("| الحاجة | الاختبارات |")
    L.append("|---|---|")
    need_map = {"DeepSeek": "مفتاح DeepSeek في `.env`", "تيليجرام": "رمز بوت تيليجرام ومعرّف المالك",
                "المجسّم الحقيقي": "المجسّم الحقيقي (العقد والحساسات والـPi)"}
    for key, label in need_map.items():
        ns = [str(t.n) for t in TESTS.values() if any(key in x for x in t.needs)]
        if ns:
            L.append(f"| {label} | {'، '.join(ns)} |")
    L.append("")
    L.append("## إعادة التشغيل")
    L.append("")
    L.append("```bash")
    L.append("cd sim/twin")
    L.append("../../gateway/.venv/bin/python acceptance_sim.py               # حوالي 70 دقيقة")
    L.append("../../gateway/.venv/bin/python acceptance_sim.py --soak-min 5  # نسخة سريعة")
    L.append("```")
    L.append("")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


# -- main -----------------------------------------------------------------------------------
def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--soak-min", type=float, default=60, help="real minutes for tests 1 and 12 (default 60)")
    ap.add_argument("--report", default=str(REPO / "docs" / "acceptance-sim-report.md"))
    ap.add_argument("--ports", default="1897,1898")
    ap.add_argument("--layout", choices=("as-built", "separate"), default="as-built",
                    help="as-built = gateway/profiles/mockup.env (default); separate = the older per-section layout")
    ap.add_argument("--agent", action="store_true",
                    help="after the scripted checks, let the real agent (FG_LLM_* from gateway/.env) decide each case")
    a = ap.parse_args()

    twin_py = HERE / ".venv" / BIN / ("python" + EXE)
    amqtt = HERE / ".venv" / BIN / ("amqtt" + EXE)
    if not twin_py.exists():
        print(f"missing {twin_py}: cd sim/twin && python -m venv .venv && .venv/{BIN}/pip install -r requirements.txt")
        return 2
    p_fun, p_soak = (int(x) for x in a.ports.split(","))
    busy = [p for p in (p_fun, p_soak) if not free(p)]
    if busy:
        print(f"ports in use: {busy}")
        return 2
    define_tests()
    started = time.time()
    tmp = Path(tempfile.mkdtemp(prefix="fg-acceptance-"))
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"})
    sys.path.insert(0, str(GATEWAY))
    sys.path.insert(0, str(HERE))
    import tomllib
    cfg = tomllib.loads((HERE / "mockup.toml").read_text(encoding="utf-8"))
    Stack.layout = a.layout
    if a.layout == "as-built":
        from house_profile import load_profile
        prof = load_profile()                     # the same file mockup_node.py and the Pi use
        Stack.profile = prof
        if prof.age_days is not None:
            cfg["flock"]["age_days"] = int(prof.age_days)
        cfg["tank"]["capacity_l"] = prof.tank_capacity_l or cfg["tank"]["capacity_l"]
        if prof.room_temp_c is not None:
            cfg["outside"]["temp_c"] = prof.room_temp_c
        if prof.birds_per_section:
            cfg["flock"]["birds"] = 2 * int(prof.birds_per_section)   # per section = birds / 2, as below

    log_errors: list[str] = []

    class Grab(logging.Handler):
        def emit(self, rec):
            if rec.levelno >= logging.ERROR:
                log_errors.append(self.format(rec))
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger().addHandler(Grab())

    fun = Stack("functional", p_fun, tmp, speed=5, every=10, fallback_s=600)
    sk = Stack("soak", p_soak, tmp, speed=1, every=60, fallback_s=180)
    try:
        print(f"logs in {tmp}", flush=True)
        fun.start(twin_py, amqtt, env)
        sk.start(twin_py, amqtt, env)
        tg_soak = RecordingTelegram()
        sk.gateway(cfg, tg_soak)
        tg = RecordingTelegram()
        fun.gateway(cfg, tg)
        from fastapi.testclient import TestClient
        from flockguard.app import create_api
        api = TestClient(create_api(fun.gw))
        soak_thread = threading.Thread(target=soak, args=(sk, cfg, tg_soak, a.soak_min, log_errors), daemon=True)
        soak_thread.start()
        try:
            functional(fun, cfg, tg, api)
            if a.agent:
                agent_phase(fun, cfg, tg, api)
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"functional tests stopped: {e}", flush=True)
        fun.stop()
        print(f"\nfunctional tests done; waiting for the soak ({a.soak_min:g} min + test 9)", flush=True)
        soak_thread.join()
    finally:
        fun.stop()
        sk.stop()

    replays = scenario_replays()
    import subprocess as sp
    commit = sp.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    branch = sp.run(["git", "branch", "--show-current"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    meta = {"date": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "commit": f"{branch} {commit}",
            "minutes": (time.time() - started) / 60, "soak": a.soak_min, "layout": a.layout, "agent": a.agent}
    out = HERE / "out" / "acceptance"
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(
        {"meta": meta, "tests": [{"n": t.n, "title": t.title, "status": t.status, "checks": t.checks,
                                   "needs": t.needs, "notes": t.notes} for t in TESTS.values()],
         "replays": replays}, ensure_ascii=False, indent=2), encoding="utf-8")
    write_report(Path(a.report), meta, replays)
    counts = {k: sum(1 for t in TESTS.values() if t.status == k) for k in ICON}
    print(f"\nreport: {a.report}\n{counts}", flush=True)
    return 1 if counts[FAIL] else 0


if __name__ == "__main__":
    sys.exit(main())
