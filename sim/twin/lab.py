"""«تجربة السيناريوهات»: the house runs in the visitor's browser (viewer3d/lab/); only the agent runs here.

house_numbers()  GET /api/lab of the 3D page's server: house.toml and the Aviagen numbers of every age, so the
                 browser's house uses the same numbers as house.py.
ask_agent()      POST /lab/agent on the twin's gateway (add_route, called by gateway_link.py): the browser sends its
                 readings, and the real agent, tools and rules work on them in a gateway that lives in memory for
                 this one answer. Its commands go back to that browser. Nothing touches the main house, its
                 database, its broker or Telegram.
"""
import dataclasses
import datetime as dt
import json
import math
import threading
import time
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAX_AGE = 42
MAX_BODY = 200_000


def house_numbers() -> dict:
    from physics import REF
    cfg = tomllib.loads((HERE / "house.toml").read_text(encoding="utf-8"))
    return {"house": {k: v for k, v in cfg.items() if k != "camera"},
            "ages": [{"target": REF.target_temp(a), "weight_g": round(REF.body_weight_g(a), 1),
                      "water_ml": REF.expected_water_ml(a)["mid"]} for a in range(MAX_AGE + 1)],
            "water_per_c": REF.WATER_PER_DEG_C, "water_base_c": REF.WATER_BASE_TEMP_C}


# ---------------------------------------------------------------- the agent (gateway's Python)
class BadSnapshot(ValueError):
    pass


def _num(v, lo: float, hi: float, what: str, none: bool = False):
    if v is None and none:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise BadSnapshot(f"{what}: number {lo:g}..{hi:g} expected")
    return v


def _reading(r: dict) -> dict:
    lim = {"temp": (-40, 80), "rh": (0, 100), "co2": (0, 50000), "nh3": (0, 1000), "tank_l": (0, 10000)}
    return {**{k: _num(r.get(k), *b, k, none=True) for k, b in lim.items()}, "ok": r.get("ok") is True}


def clean(snap: dict, sections: int) -> dict:
    """Only bounded numbers get through: the text the agent reads is written here, never by the browser."""
    if not isinstance(snap, dict) or not isinstance(snap.get("sections"), list) or len(snap["sections"]) != sections:
        raise BadSnapshot(f"{sections} sections expected")
    out, secs = snap.get("outside") or {}, []
    for q in snap["sections"]:
        d = q.get("devices") or {}
        hist = q.get("history") or []
        if not isinstance(hist, list) or len(hist) > 80:
            raise BadSnapshot("history too long")
        secs.append({"hot": q.get("hot") is True, "reading": _reading(q.get("reading") or {}),
                     "devices": {k: round(_num(d.get(k), 0, hi, k)) for k, hi in
                                 (("curtain", 100), ("heater", 3), ("alarm", 1), ("mist", 300))},
                     "history": [{"min_ago": _num(h.get("min_ago"), 0, 1440, "min_ago"), **_reading(h)} for h in hist]})
    return {"age_days": int(_num(snap.get("age_days"), 0, MAX_AGE, "age_days")),
            "birds": int(_num(snap.get("birds"), 0, 5000, "birds")),
            "target_temp": _num(snap.get("target_temp"), 15, 36, "target_temp", none=True),
            "summer": snap.get("season") == "summer",
            "outside": {"temp_c": _num(out.get("temp_c"), -40, 60, "temp_c"), "rh": _num(out.get("rh"), 0, 100, "rh"),
                        "wind_ms": _num(out.get("wind_ms"), 0, 40, "wind_ms")}, "sections": secs}


class LabBus:
    """The devices of the browser's house: a command is answered as the ESP32 would, and kept for the browser."""

    def __init__(self, snap: dict):
        self.snap = snap
        self.state = {str(i): dict(q["devices"]) for i, q in enumerate(snap["sections"], 1)}
        self.commands: list[dict] = []

    def on_reading(self, handler):
        pass

    def tick(self, minutes=1.0):
        pass

    def device_state(self, section):
        return dict(self.state.get(str(section), {}))

    def send_command(self, section, device, value):
        st = self.state.get(str(section))
        no = lambda why: {"id": "lab", "status": "refused", "reason": why}
        if st is None or device not in st:
            return no("this section has no such device")
        q = self.snap["sections"][int(section) - 1]
        r, v = q["reading"], float(value)
        if device == "heater" and v > 0 and self.snap["summer"]:
            return no("summer: the coal stoves are out of the house in summer (no heating)")
        if device == "mist" and v > 0 and not self.snap["summer"]:
            return no("winter: the misting line is drained in winter (no cooling)")
        if device == "mist" and v > 0 and not (r["rh"] is not None and r["rh"] < 80):
            return no("ESP32 safety layer: RH >= 80%")
        hot = q["hot"] or (r["temp"] or 0) >= 35          # the board keeps the rule until the reading is under 34 C
        if hot and ((device == "curtain" and v < 100) or (device == "heater" and v > 0) or (device == "alarm" and not v)):
            return no("ESP32 safety layer: >= 35 C, windows stay open, the stove off and the alarm on")
        st[device] = max(5.0, v) if device == "curtain" else v
        self.commands.append({"section": int(section), "device": device, "value": st[device]})
        return {"id": "lab", "status": "done", "state": dict(st)}


def ask_agent(snap: dict, conf, llm=None) -> dict:
    """One run of the real agent on the browser's house. conf: the twin gateway's Config (its key and layout)."""
    from flockguard import arabic, reference as ref
    from flockguard.app import Gateway
    from flockguard.db import DB
    from flockguard.notify import ConsoleNotifier
    from flockguard.step_text import found_ar
    from flockguard.weather import FixedWeather

    secs = [str(i) for i in range(1, len(conf.sections) + 1)]
    snap = clean(snap, len(secs))

    class Quiet(ConsoleNotifier):                # a trial's messages are not the farm's alerts: not in its log either
        def send(self, text, to="owner"):
            return True

        def request_approval(self, approval_id, text):
            return True

    cfg = dataclasses.replace(conf, db_path=":memory:", backup_dir="", bus="sim", sections=secs, agent_needs_viewer=False,
                              telegram_token="", owner_chat_id="", worker_chat_id="", time_scale=1.0, demo=False,
                              flock_start_date=(dt.date.today() - dt.timedelta(days=snap["age_days"])).isoformat())
    o, bus = snap["outside"], LabBus(snap)
    weather = FixedWeather(temp=o["temp_c"], wind_kmh=round(o["wind_ms"] * 3.6, 1), rh=o["rh"])
    gw = Gateway(cfg, bus=bus, notifier=Quiet(), weather=weather, llm=llm, db=DB(":memory:"))
    try:
        cfg.birds_per_section = gw.tools.birds = max(1, round(snap["birds"] / len(secs)))
        # the trial's tank level has no sensor noise, so drinking can be judged after 3 h (the tools' own minimum)
        # instead of 10. The tools count water from midnight: in the first hours of a day it is not judged.
        gw.tools.deadband = 0.05
        if snap["target_temp"] is not None:
            gw.db.set_setting("target_temp_c", snap["target_temp"])
        now, problems = time.time(), []
        for s, q in zip(secs, snap["sections"]):
            for h in sorted(q["history"], key=lambda h: -h["min_ago"]):
                if h["min_ago"] >= 1:
                    gw.db.add_reading(s, {k: v for k, v in h.items() if k != "min_ago"}, ts=now - 60 * h["min_ago"])
            gw.db.add_reading(s, {**q["reading"], "state": q["devices"]}, ts=now)
            level, why = ref.classify_state(q["reading"], gw.age_days(), gw.target_override())
            water = gw.tools.water_today(s, now)
            if water.get("alert"):
                why, level = why + ["water: " + "; ".join(water["alert_reasons"])], "water" if level == "normal" else level
            if level != "normal":
                problems.append(f"section {s}: level={level}; {'; '.join(why)}")
        if not problems:
            return {"status": "normal"}
        if gw.agent is None:
            return {"status": "off"}
        goal = (f"Monitoring alert: {'. '.join(problems)}. Assess these sections and bring them back within the safe "
                f"range for the flock age. (This is a visitor's trial house: approvals and worker tasks appear under your "
                f"answer on this same page, not on the dashboard, and the automatic humidity purge does not run here: "
                f"for high humidity act yourself.)")
        res = gw.run_goal(goal, source="monitor")
        if res.get("unavailable"):
            return {"status": "down"}
        steps, tasks = [], []
        for t in res["trace"]:
            r, a = t["result"] if isinstance(t["result"], dict) else {}, t["args"]
            steps.append(found_ar(t["tool"], a, r))
            if a.get("device") == "worker_task" and r.get("status") == "done":
                tasks.append({"section": int(a["section"]) if str(a.get("section")) in secs else None, "text": str(a.get("value"))})
        asks = []
        for ap in gw.db.approvals("pending"):
            act = gw.db.get_action(ap["action_id"])
            a = act["action"]
            asks.append({"section": int(act["section"]) if str(act["section"]) in secs else None, "device": act["device"],
                         "value": a.get("value"), "text": arabic.action(act["device"], a.get("value")),
                         "reason": str(a.get("reason") or "")})
        return {"status": "done", "answer": res["answer"], "steps": [s for s in steps if s], "commands": bus.commands,
                "tasks": tasks, "approvals": asks}
    finally:
        gw.db.close()


def add_route(api, conf, per_hour: int = 10, per_day: int = 50, llm=None) -> None:
    """POST /lab/agent, with its own budget: a visitor's trials never use up the main house's runs."""
    from fastapi import HTTPException, Request
    from fastapi.concurrency import run_in_threadpool
    runs, lock = [], threading.Lock()

    @api.post("/lab/agent")
    async def lab_agent(request: Request):
        body = await request.body()
        if conf.api_token and request.headers.get("x-fg-token") != conf.api_token:
            raise HTTPException(401, "missing or wrong X-FG-Token")
        if len(body) > MAX_BODY:
            raise HTTPException(413, "too large")
        with lock:
            runs[:] = [t for t in runs if time.time() - t < 86400]
            if len(runs) >= per_day or sum(time.time() - t < 3600 for t in runs) >= per_hour:
                return {"status": "busy"}
            runs.append(time.time())
            mine = runs[-1]
        out = {"status": "failed"}
        try:
            out = await run_in_threadpool(ask_agent, json.loads(body), conf, llm)
        except (ValueError, AttributeError, TypeError, OverflowError, RecursionError) as e:
            out = {"status": "bad"}
            raise HTTPException(422, f"bad snapshot: {str(e)[:200]}") from None
        finally:
            if out["status"] in ("normal", "off", "bad"):      # no model call was made: it costs nothing
                with lock:
                    if mine in runs:
                        runs.remove(mine)
        return out
