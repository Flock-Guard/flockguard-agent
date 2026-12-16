"""Replay a test scenario (gateway/scenarios/*.csv) with one command.

    python -m flockguard.scenario list
    python -m flockguard.scenario run heatwave              # on the simulator
    python -m flockguard.scenario run heatwave --mqtt <pi>  # on the mock-up

Simulator: a fresh in-memory gateway gets the scenario's readings as history
(the last row is "now", or end_minute), the outside weather from the file and
the flock age, then runs one monitoring cycle.  With FG_LLM_API_KEY set the
real agent reacts; without it you see the detection and the rules engine.

MQTT: the readings are published to flockguard/<section>/readings like the
ESP32 would, paced in time (--speed 60 = one scenario minute per second).  The
real gateway and the real actuators react.  Set the gateway's weather and
flock age for the scenario yourself (FG_WEATHER=fixed, FG_FIXED_WEATHER,
FG_FLOCK_START); the command prints the values.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent / "scenarios"


def load(name: str) -> tuple[dict, list[dict]]:
    path = DIR / f"{name}.csv"
    if not path.exists():
        raise SystemExit(f"no scenario '{name}'. Try: python -m flockguard.scenario list")
    meta, lines = {}, []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            k, _, v = line[1:].partition(":")
            meta[k.strip()] = v.strip()
        elif line.strip():
            lines.append(line)
    rows = []
    for r in csv.DictReader(lines):
        rows.append({"minute": int(r["minute"]), "section": r["section"],
                     **{k: float(r[k]) for k in ("temp", "rh", "co2", "nh3", "tank_l")},
                     "ok": r["ok"].strip().lower() == "true"})
    return meta, rows


def kv(text: str) -> dict:
    out = {}
    for part in text.split():
        k, _, v = part.partition("=")
        out[k] = float(v)
    return out


def names() -> list[str]:
    return sorted(p.stem for p in DIR.glob("*.csv"))


# -- simulator replay -----------------------------------------------------------
def run_sim(name: str, llm=None, quiet: bool = False):
    from .app import Gateway
    from .bus import SimBus
    from .config import Config
    from .db import DB
    from .notify import ConsoleNotifier
    from .weather import FixedWeather

    meta, rows = load(name)
    out = kv(meta.get("outside", "temp=24"))
    cfg = Config()
    sections = sorted({r["section"] for r in rows})
    cfg.sections = sections
    cfg.report_hour = 99                                   # no daily report during a replay
    bus = SimBus(sections, outside_temp=out.get("temp", 24))
    bus.tick = lambda minutes=1.0: None                    # readings come only from the file
    for s in sections:
        bus.state[s]["devices"].update({k: int(v) for k, v in kv(meta.get("devices", "")).items()})
    if llm is None and cfg.llm_api_key:
        from .agent import OpenAICompatLLM
        llm = OpenAICompatLLM(cfg.llm_base_url, cfg.llm_api_key, cfg.llm_model)
    gw = Gateway(cfg, bus=bus, notifier=ConsoleNotifier(), db=DB(":memory:"), llm=llm,
                 weather=FixedWeather(temp=out.get("temp", 24), wind_kmh=out.get("wind_kmh", 10),
                                      rain_mm=out.get("rain_mm", 0)))
    age = float(meta.get("age", 21))
    gw.age_days = lambda: age
    end = int(meta.get("end_minute", max(r["minute"] for r in rows)))
    now = time.time()
    for r in rows:
        gw.db.add_reading(r["section"], r, ts=now - (end - r["minute"]) * 60)
    triggered = gw.monitor_once()
    result = {"name": name, "meta": meta, "triggered": triggered,
              "deviations": [json.loads(e["detail"]) | {"section": e["section"]}
                             for e in gw.db.events(kind="deviation")],
              "actions": gw.db.actions(), "approvals": gw.db.approvals(),
              "messages": gw.notifier.sent, "water": {s: gw.tools.water_today(s) for s in sections},
              "gateway": gw}
    if not quiet:
        _print(result, agent=gw.agent is not None)
    return result


def _print(res: dict, agent: bool) -> None:
    m = res["meta"]
    print(f"\n== {res['name']}: {m.get('title', '')}  (age {m.get('age')} d, outside {m.get('outside')})")
    print(f"   expected: {m.get('expect', '-')}")
    for d in res["deviations"]:
        print(f"-> deviation section {d['section']}: {d['level']}: {'; '.join(d['problems'])}")
    if not res["deviations"]:
        print("-> no deviation")
    for s, w in res["water"].items():
        if w["alert"]:
            print(f"-> water alert section {s}: {'; '.join(w['alert_reasons'])}")
    if not agent:
        print("   (no FG_LLM_API_KEY: the agent did not run; detection and rules only)")
    for t in res["triggered"]:
        print(f"\n   agent (section {t['section']}): {t['result'].get('answer', '')}")
    for a in reversed(res["actions"]):
        print(f"   action #{a['id']} [{a['category']}] s{a['section']} {a['device']}={a['value']} -> {a['status']}")
    for msg in res["messages"]:
        print(f"   [{msg['to']}] {msg['text'][:200]}")


# -- MQTT replay ------------------------------------------------------------------
def run_mqtt(name: str, host: str, port: int, speed: float) -> None:
    import paho.mqtt.client as mqtt

    meta, rows = load(name)
    out = kv(meta.get("outside", "temp=24"))
    start = (dt.date.today() - dt.timedelta(days=int(float(meta.get("age", 21))))).isoformat()
    print(f"== {name}: {meta.get('title', '')}\n   expected: {meta.get('expect', '-')}")
    print(f"   gateway settings for this scenario: FG_WEATHER=fixed "
          f"FG_FIXED_WEATHER={out.get('temp', 24)},{out.get('wind_kmh', 10)},{out.get('rain_mm', 0)} "
          f"FG_FLOCK_START={start}")
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"flockguard-scenario-{os.getpid()}")
    c.connect(host, port)
    c.loop_start()
    step = 60.0 / speed
    t0, first = time.time(), rows[0]["minute"]
    for r in rows:
        wait = t0 + (r["minute"] - first) * step - time.time()
        if wait > 0:
            time.sleep(wait)
        payload = {k: r[k] for k in ("temp", "rh", "co2", "nh3", "tank_l", "ok")}
        c.publish(f"flockguard/{r['section']}/readings", json.dumps(payload), qos=0)
        print(f"   minute {r['minute']:>5} s{r['section']} {payload}", flush=True)
    c.loop_stop()
    c.disconnect()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m flockguard.scenario", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("name")
    r.add_argument("--mqtt", metavar="HOST", help="publish to this MQTT broker instead of the simulator")
    r.add_argument("--port", type=int, default=1883)
    r.add_argument("--speed", type=float, default=60.0, help="scenario minutes per real minute (MQTT)")
    a = p.parse_args(argv)
    if a.cmd == "list":
        for n in names():
            meta, _ = load(n)
            print(f"{n:<20} {meta.get('title', '')}")
        return
    if a.mqtt:
        run_mqtt(a.name, a.mqtt, a.port, a.speed)
    else:
        from .__main__ import _load_dotenv
        _load_dotenv()
        run_sim(a.name)


if __name__ == "__main__":
    sys.exit(main())
