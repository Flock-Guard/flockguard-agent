"""Run the real FlockGuard gateway (and its AI agent) against the simulated node.

The gateway's code is not changed. This launcher only sets its settings and swaps
the weather source, so the agent sees the simulation's outside air instead of the
real forecast:

    cd sim/twin                                        (in the flockguard repo)
    ../../gateway/.venv/bin/python gateway_link.py             (Windows: ..\\..\\gateway\\.venv\\Scripts\\python)
    ../../gateway/.venv/bin/python gateway_link.py --no-llm    # no agent calls

run_local.py starts this together with the broker, the house, the 3D viewer and the dashboard.

Settings used (they win over gateway/.env; everything else, like the DeepSeek key, comes from .env):
    FG_BUS=mqtt, FG_SECTIONS=1, broker 127.0.0.1:1883
    FG_FLOCK_START = today - age_days from config.toml (so both use the same target temperature)
    FG_MONITOR_PERIOD_S=10, FG_FOLLOWUP_MIN=1 (faster than the defaults 60 s / 15 min; --monitor-s, --followup-min)
    --max-runs-per-hour / --max-runs-per-day cap the agent runs (language-model tokens); 0 = no cap
    FG_DB_PATH = out/gateway_sim.db (separate from the gateway's own database)
    FG_BIRDS_PER_SECTION and FG_TANK_CAPACITY_L from the config (flock.birds, tank.capacity_l)
    Telegram off: approvals and alerts are printed in this console; approve from the
    dashboard or POST /approvals/{id}. Pass --telegram to use the .env Telegram settings.
API on http://127.0.0.1:8000 (the dashboard's dev_server.py proxies to it).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import threading
import time
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_GATEWAY = HERE.parents[1] / "gateway"   # flockguard/gateway in the same repo


class SimWeather:
    """Outside air as the simulation has it, read from flockguard/sim/state."""

    def __init__(self, host: str, port: int, fallback: dict, topic: str = "flockguard/sim/state"):
        import paho.mqtt.client as mqtt

        self._row = self._to_row(fallback)
        self._lock = threading.Lock()
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="flockguard-gateway-weather")
        c.on_message = self._on_message
        c.on_connect = lambda cl, *a: cl.subscribe(topic)
        c.connect(host, port)
        c.loop_start()
        self._client = c

    @staticmethod
    def _to_row(out: dict) -> dict:
        return {"time": "now", "temp": round(float(out["temp_c"]), 1), "rh": round(float(out["rh"])),
                "wind_kmh": round(float(out["wind_ms"]) * 3.6, 1), "rain_mm": 0.0}

    on_age = None                  # callback(age_days): the house's flock age changed (viewer age slider)
    on_speed = None                # callback(speed): the house's time speed changed (×1, ×5, ×30 …)

    def _on_message(self, _c, _u, msg):
        try:
            st = json.loads(msg.payload)
            out = st["outside"]
        except (ValueError, KeyError):
            return
        with self._lock:
            self._row = self._to_row(out)
        speed = st.get("speed")
        if self.on_speed and isinstance(speed, (int, float)) and speed != getattr(self, "_speed", None):
            self._speed = speed
            self.on_speed(speed)
        age = st.get("age_days")
        if self.on_age and isinstance(age, (int, float)) and age != getattr(self, "_age", None):
            self._age = age
            self.on_age(age)

    def now(self) -> dict:
        with self._lock:
            return dict(self._row)

    def forecast(self, hours: int = 72) -> list[dict]:
        return [self.now() for _ in range(hours)]


class RealForecast:
    """--real-weather: the agent's forecast is the real Open-Meteo forecast for the farm (FG_LAT/FG_LON),
    a real external call; the first hour is the outside air the simulated house has now (its own
    sensors). Without internet it falls back to the simulation's weather, so the demo still runs."""

    def __init__(self, sim: SimWeather, lat: float, lon: float):
        from flockguard.weather import OpenMeteo
        self.sim, self.om = sim, OpenMeteo(lat, lon)

    def now(self) -> dict:
        return self.sim.now()

    def forecast(self, hours: int = 72) -> list[dict]:
        try:
            rows = [{**r, "source": "Open-Meteo"} for r in self.om.forecast(hours)]
        except Exception as e:                                 # noqa: BLE001  (offline: keep running)
            print(f"[weather] Open-Meteo unavailable ({type(e).__name__}): using the simulation's weather", flush=True)
            return [{**r, "source": "simulation (offline)"} for r in self.sim.forecast(hours)]
        if rows:
            rows[0] = {**self.sim.now(), "time": rows[0]["time"], "source": "house now"}
        return rows

    def start_house_from_real(self, control_topic: str) -> None:
        """Start the simulated house with the real outside air at the farm (one Open-Meteo call)."""
        try:
            r = self.om.now()
        except Exception:                                      # noqa: BLE001
            r = None
        if not r:
            print("[weather] Open-Meteo unavailable: the house keeps its configured outside air", flush=True)
            return
        out = {"temp_c": r["temp"], "rh": r["rh"], "wind_ms": round(float(r["wind_kmh"]) / 3.6, 1)}
        if r.get("wind_dir") is not None:      # the house has a north and a south wall: the nearer side
            out["wind_from"] = "south" if 90 < float(r["wind_dir"]) < 270 else "north"
        self.sim._client.publish(control_topic, json.dumps({"outside": out}))
        print(f"[weather] house outside air from Open-Meteo now: {out}", flush=True)

    def follow_real(self, control_topic: str, every_s: float = 3600.0) -> None:
        """Keep the simulated house's outside air on the real weather: once now, then every hour,
        so the weather card, the agent's forecast and the house agree (owner's choice, 16 Dec)."""
        def loop():
            # again after 1 and 5 minutes: a house that was still starting missed the first one
            # (the control message is not retained)
            for wait in (60, 240):
                self.start_house_from_real(control_topic)
                time.sleep(wait)
            while True:
                self.start_house_from_real(control_topic)
                time.sleep(every_s)
        threading.Thread(target=loop, daemon=True, name="real-weather").start()


AUTO_SOURCES = ("monitor", "camera", "worker")


def limit_agent(agent, per_hour: int, per_day: int):
    """Cap the number of agent runs (each costs language-model tokens). Over the cap a run is skipped and
    answered with a note; the gateway code itself is not changed, only this instance's run().
    Two budgets of the same size: the automatic runs (monitor, camera, worker) and a person's goals.
    With one shared budget the monitor's alerts at x30 used it all up and a person's question was refused
    (23 Dec, recording the demo): a judge's surprise input must never be starved by the monitor."""
    run = agent.run
    lock = threading.Lock()
    times: dict[str, list[float]] = {"auto": [], "person": []}

    def limited(goal, source="owner"):
        now = time.time()
        kind = "auto" if source in AUTO_SOURCES else "person"
        with lock:
            ts = times[kind]
            ts[:] = [t for t in ts if now - t < 86400]
            hour = sum(1 for t in ts if now - t < 3600)
            if (per_hour and hour >= per_hour) or (per_day and len(ts) >= per_day):
                msg = (f"agent budget reached for {kind} runs ({hour}/{per_hour or '-'} this hour, "
                       f"{len(ts)}/{per_day or '-'} today): skipped")
                print(f"[budget] {source}: {msg}", flush=True)
                return {"answer": msg, "trace": [], "skipped": True}
            ts.append(now)
        return run(goal, source)

    agent.run = limited
    print(f"agent budget: {per_hour or 'no limit'} runs/hour, {per_day or 'no limit'} runs/day", flush=True)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default=str(DEFAULT_GATEWAY), help="path to flockguard/gateway")
    ap.add_argument("--config", default=str(HERE / "config.toml"))
    ap.add_argument("--host", default="127.0.0.1", help="MQTT broker")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--api-port", type=int, default=8000)
    ap.add_argument("--no-llm", action="store_true", help="run without the AI agent (no DeepSeek calls)")
    ap.add_argument("--real-weather", action="store_true",
                    help="the agent's forecast from Open-Meteo (FG_LAT/FG_LON); the 3D house takes the real outside air, every hour")
    ap.add_argument("--telegram", action="store_true", help="keep Telegram settings from .env")
    ap.add_argument("--db", default="", help="gateway database (default out/gateway_sim.db, out/gateway_house.db with --house)")
    ap.add_argument("--fresh", action="store_true", help="delete the database first")
    ap.add_argument("--monitor-s", type=int, default=10, help="seconds between the gateway's checks (gateway default 60)")
    ap.add_argument("--followup-min", type=int, default=5,
                    help="minutes before the gateway asks the agent again about the same section (gateway default 15)")
    ap.add_argument("--max-runs-per-hour", type=int, default=0, help="agent budget: runs per hour, 0 = no limit")
    ap.add_argument("--max-runs-per-day", type=int, default=0, help="agent budget: runs per 24 h, 0 = no limit")
    ap.add_argument("--lab-runs-per-hour", type=int, default=10,
                    help="agent runs per hour for the scenario page (lab.py), apart from the main house's budget")
    ap.add_argument("--lab-runs-per-day", type=int, default=50, help="the same, per 24 h")
    ap.add_argument("--sections", default="1", help="gateway sections, e.g. 1,2,3 for the house")
    ap.add_argument("--state-topic", default="flockguard/sim/state",
                    help="where the outside weather comes from (flockguard/house/state for house_node.py)")
    ap.add_argument("--house", action="store_true",
                    help="shortcut for the v2 house: --config house.toml, its sections (house.toml [house] sectors), --state-topic flockguard/house/state")
    ap.add_argument("--profile", default="",
                    help="with --mockup: gateway house profile (default gateway/profiles/mockup.env, 'none' = older layout)")
    ap.add_argument("--mockup", action="store_true",
                    help="shortcut for the two-section mock-up (mockup_node.py): --config mockup.toml --sections 1,2 "
                         "--state-topic flockguard/mockup/state")
    args = ap.parse_args()
    if args.house and args.mockup:
        raise SystemExit("--house or --mockup, not both")
    if args.house:
        import tomllib
        with open(HERE / "house.toml", "rb") as f:
            n = int(tomllib.load(f)["house"]["sectors"])
        args.config, args.sections, args.state_topic = (str(HERE / "house.toml"), ",".join(str(k) for k in range(1, n + 1)),
                                                        "flockguard/house/state")
    if args.mockup:
        args.config, args.sections, args.state_topic = str(HERE / "mockup.toml"), "1,2", "flockguard/mockup/state"

    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)
    age = int(cfg["flock"]["age_days"])
    prof = None
    if args.mockup and args.profile != "none":
        sys.path.insert(0, str(HERE))
        from house_profile import load_profile
        prof = load_profile(args.profile or None)
        if prof.age_days is not None:
            age = prof.age_days              # the same age, so the same target, as mockup_node.py
    db_path = Path(args.db) if args.db else HERE / "out" / ("gateway_house.db" if args.house else "gateway_mockup.db" if args.mockup else "gateway_sim.db")
    db_path.parent.mkdir(exist_ok=True)
    if args.fresh and db_path.exists():
        db_path.unlink()

    overrides = {
        "FG_BUS": "mqtt", "FG_SECTIONS": args.sections,
        "FG_MQTT_HOST": args.host, "FG_MQTT_PORT": str(args.port),
        "FG_FLOCK_START": (dt.date.today() - dt.timedelta(days=age)).isoformat(),
        "FG_MONITOR_PERIOD_S": str(args.monitor_s), "FG_FOLLOWUP_MIN": str(args.followup_min),
        "FG_DB_PATH": str(db_path),
        "FG_HOST": "127.0.0.1", "FG_PORT": str(args.api_port),
        "FG_DEMO": "1",                      # the admin's «إعادة العرض» button (POST /demo/reset)
    }
    # So the gateway's water figures (GET /water, the agent, the dashboard) match this house:
    # birds per section for the Aviagen expectation, and the real tank size for the tank %.
    n_sections = len(args.sections.split(","))
    if "birds" in cfg.get("flock", {}):
        overrides["FG_BIRDS_PER_SECTION"] = str(round(cfg["flock"]["birds"] / n_sections))
    if "capacity_l" in cfg.get("tank", {}):
        overrides["FG_TANK_CAPACITY_L"] = str(cfg["tank"]["capacity_l"])
    if args.house:
        # the house design: no fans means the windows are the only ventilation (fan commands refused),
        # and the stoves have levels 0..[heater] levels
        if int(cfg.get("fans", {}).get("count", 0)) == 0:
            overrides["FG_FAN_ROLE"] = "none"
        overrides["FG_HEATER_LEVELS"] = str(int(cfg.get("heater", {}).get("levels", 1)))
    if prof is not None:
        # the real mock-up's layout and tank, from the same file the gateway uses on demo day;
        # the weather stays the simulation's "outside" (the room), through SimWeather below
        overrides.update(prof.layout_env())
        print(f"profile {prof.path.name}: " + ", ".join(f"{k}={v}" for k, v in prof.layout_env().items()), flush=True)
    # The owner's house profile (the dashboard's setup wizard) for this simulated house, so the demo
    # starts configured; whatever the owner saves later on the dashboard is kept in the gateway's DB.
    if not os.environ.get("FG_HOUSE_PROFILE"):
        secs = [x.strip() for x in args.sections.split(",") if x.strip()]
        birds = int(cfg.get("flock", {}).get("birds", 350 * len(secs)))
        if prof is not None:                 # the mock-up as built: one lamp on section 1, mixing fans, one tank
            birds = int(prof.layout_env().get("FG_BIRDS_PER_SECTION", 2)) * len(secs)
            demo = {"house_type": "open", "birds": birds,
                    "heating": {"fuel": "electric", "mode": "auto", "levels": 1, "sections": secs[:1]},
                    "windows": {"mode": "auto"}, "fans": {"mode": "auto", "count": 2}, "mist": {"mode": "auto"},
                    "pads": {"mode": "none"}, "alarm": {"mode": "auto"},
                    "water": {"mode": "sensor", "capacity_l": float(prof.layout_env().get("FG_TANK_CAPACITY_L", 1.5)),
                              "sections": secs[:1]}}
        else:                                # the 3D house: windows ventilate, a stove per sector, a tank per sector
            fans = int(cfg.get("fans", {}).get("count", 0))
            demo = {"house_type": "open", "birds": birds,
                    "heating": {"fuel": "diesel", "mode": "auto",
                                "levels": int(cfg.get("heater", {}).get("levels", 3)), "sections": secs},
                    "windows": {"mode": "auto"}, "fans": {"mode": "auto" if fans else "none", "count": fans},
                    "mist": {"mode": "auto"}, "pads": {"mode": "none"}, "alarm": {"mode": "auto"},
                    "water": {"mode": "sensor", "capacity_l": float(cfg.get("tank", {}).get("capacity_l", 20)),
                              "sections": secs}}
        pf = db_path.with_name(db_path.stem + "_profile.json")
        pf.write_text(json.dumps(demo, ensure_ascii=False, indent=1), encoding="utf-8")
        overrides["FG_HOUSE_PROFILE"] = str(pf)
    if not args.telegram:
        overrides.update({"FG_TELEGRAM_TOKEN": "", "FG_OWNER_CHAT_ID": ""})
    if args.no_llm:
        overrides["FG_LLM_API_KEY"] = ""
    os.environ.update(overrides)

    gw_dir = Path(args.gateway)
    os.chdir(gw_dir)                       # so the gateway finds its .env
    sys.path.insert(0, str(gw_dir))
    import logging

    import uvicorn
    from flockguard.__main__ import _load_dotenv
    from flockguard.app import Gateway, create_api
    from flockguard.config import Config

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    # httpx logs every request URL at INFO, and Telegram URLs contain the bot token
    logging.getLogger("httpx").setLevel(logging.WARNING)
    _load_dotenv()                         # fills only what is not already set above
    conf = Config()
    weather = simw = SimWeather(args.host, args.port, cfg["outside"], args.state_topic)
    if args.real_weather:
        weather = RealForecast(weather, conf.latitude, conf.longitude)
        if args.house:
            weather.follow_real(args.state_topic.rsplit("/", 1)[0] + "/control")
    gw = Gateway(conf, weather=weather)
    print(f"gateway: MQTT {args.host}:{args.port}, sections {args.sections}, flock age {gw.age_days():.0f} days, "
          f"agent {'ON (' + conf.llm_model + ')' if gw.agent else 'OFF'}, "
          f"approvals {'Telegram' if conf.telegram_token else 'console'}, db {db_path}", flush=True)
    if gw.agent and (args.max_runs_per_hour or args.max_runs_per_day):
        limit_agent(gw.agent, args.max_runs_per_hour, args.max_runs_per_day)
    if args.house:
        control = args.state_topic.rsplit("/", 1)[0] + "/control"
        stored = gw.db.get_setting("flock_start_date")    # the flock's start date survives restarts
        first = [True]

        def follow_age(age):
            """The flock's age is counted from its start date (the chicks' arrival) and grows a day every
            day, also across restarts (owner's choice, 16 Dec). The house always starts at its configured
            age: on that first state a stored start date wins and the house is moved to the real age;
            with none stored, the house's age sets the start date once. After that the age is never
            set by hand: a house that drifts is moved back to the date's age."""
            if first[0]:
                first[0] = False
                if stored:
                    conf.flock_start_date = str(stored)
                    want = max(0, min(56, int(gw.age_days())))
                    if want != int(age):
                        simw._client.publish(control, json.dumps({"age_days": want}))
                        print(f"gateway: flock started {stored}, house moved to age {want} days", flush=True)
                    return
                first_start = (dt.date.today() - dt.timedelta(days=int(age))).isoformat()
                gw.db.set_setting("flock_start_date", first_start)   # first start of this house: its age
            elif conf.flock_start_date:
                # later the start date is fixed (owner's choice, 16 Dec): a house that drifts from the
                # date's age is moved back, nobody changes the age by hand
                want = max(0, min(56, int(gw.age_days())))
                if want != int(age):
                    simw._client.publish(control, json.dumps({"age_days": want}))
                return
            start = (dt.date.today() - dt.timedelta(days=int(age))).isoformat()
            if start == conf.flock_start_date:
                return
            conf.flock_start_date = start
            had = gw.target_override()
            if had is not None:
                gw.db.set_setting("target_temp_c", None)
            gw.db.log("flock_age_set", None, age_days=int(age), target=gw.target_temp(),
                      cleared_override=had)
            print(f"gateway: flock age now {int(age)} days, target {gw.target_temp():.1f} °C"
                  + (f" (owner target {had:g} °C cleared)" if had is not None else ""), flush=True)
        simw.on_age = follow_age

        def next_day():
            """At midnight the flock is a day older: the house (body weight, heat, water, target)
            follows the gateway's date-based age."""
            while True:
                time.sleep(60)
                have = getattr(simw, "_age", None)
                want = max(0, min(56, int(gw.age_days())))
                if have is not None and not first[0] and want != int(have):
                    simw._client.publish(control, json.dumps({"age_days": want}))
                    print(f"gateway: a new day, flock age {want} days", flush=True)
        threading.Thread(target=next_day, daemon=True, name="flock-age").start()

    def follow_speed(speed):
        """The house runs faster than the wall clock: the gateway's waits (the rules' 5-minute no-reversal,
        the hourly limits, the follow-up and the hold step) are in house minutes, so they shrink with it.
        Found on 15 Dec: at ×30 a 5-minute wait was 2.5 house hours and the house swung cold to hot."""
        conf.time_scale = max(1.0, float(speed))
        print(f"gateway: house speed ×{speed:g}, waits now in house time", flush=True)
    simw.on_speed = follow_speed
    # The bus is already listening. Wait for the first reading of every section, otherwise the
    # first monitor check sees an empty database and reports a sensor fault for the whole house.
    deadline = time.time() + 60
    while time.time() < deadline and not all(gw.db.latest(s) for s in conf.sections):
        time.sleep(0.5)
    missing = [s for s in conf.sections if not gw.db.latest(s)]
    print(f"first readings: {'all sections' if not missing else 'missing ' + ','.join(missing)}", flush=True)
    gw.start()
    api = create_api(gw)
    if args.house:                         # «تجربة السيناريوهات»: the agent for a house that runs in a visitor's browser
        sys.path.append(str(HERE))
        from lab import add_route
        add_route(api, conf, args.lab_runs_per_hour, args.lab_runs_per_day)
    uvicorn.run(api, host="127.0.0.1", port=args.api_port, log_level="warning")


if __name__ == "__main__":
    main()
