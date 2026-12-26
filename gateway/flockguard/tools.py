"""The agent's tools (proposal Table 6).  Each tool = JSON schema for the model
+ a Python function.  The code defines WHAT the tools do and the safety limits;
the model decides WHICH tools to call and in WHAT order."""
from __future__ import annotations

import datetime as dt
import json
import time

from .plain import strip_pages
from . import reference as ref
from .actions import ActionRunner
from .arabic import count
from .db import DB


TANK_DEADBAND_L = 0.2   # level changes smaller than this are sensor noise (20 L tank)
TANK_REFILL_L = 0.5     # a rise bigger than this is a refill (20 L tank)
JUDGE_FACTOR = 20       # judge water only once the expected use is >= 20 x the noise band (error <= 5 %)


def tank_thresholds(capacity_l: float) -> tuple[float, float]:
    """Noise band and refill step scaled to the tank: 1 % and 20 % of its capacity, never more than
    the 20 L defaults. A 20 L tank keeps 0.2 / 0.5 L; the 1.5 L mock-up tank gets 0.015 / 0.3 L."""
    cap = capacity_l if capacity_l and capacity_l > 0 else 20.0
    return min(TANK_DEADBAND_L, round(cap * 0.01, 4)), min(TANK_REFILL_L, round(cap * 0.2, 4))
MIN_WATER_HOURS = 3     # judge water only with at least this many hours of data today


def _plain(v):
    """A stored action value (JSON text) back to a plain value."""
    try:
        return json.loads(v) if isinstance(v, str) else v
    except ValueError:
        return v


def water_consumed(rows: list[dict], deadband: float = TANK_DEADBAND_L,
                   refill: float = TANK_REFILL_L, sudden: float | None = None,
                   jumps: list | None = None) -> tuple[float, int]:
    """Consumption from tank level (proposal: start + refills - end).
    A fall of at least `deadband` below the last accepted level is
    consumption; a rise above `refill` is a refill; anything smaller is
    sensor noise, so noise up and down is not counted as water drunk.
    Readings with ok=false are skipped.
    A fall bigger than `sudden` litres between two readings is not drinking (16 Dec: a simulator
    restart reset a full 200 L tank to 110 L and the agent reported 6x the normal water): it is
    left out of the total and listed in `jumps` (a sensor jump, a tank swap or a burst pipe)."""
    used, refills, ref_l = 0.0, 0, None
    for r in rows:
        cur = r.get("tank_l")
        if cur is None or not r.get("ok", True):
            continue
        if ref_l is None:
            ref_l = cur
        elif cur > ref_l + refill:
            refills += 1
            ref_l = cur
        elif sudden and ref_l - cur > sudden:
            if jumps is not None:
                jumps.append({"from_l": round(ref_l, 1), "to_l": round(cur, 1), **(
                    {"time": dt.datetime.fromtimestamp(r["ts"]).strftime("%H:%M")} if r.get("ts") else {})})
            ref_l = cur
        elif ref_l - cur >= deadband:
            used += ref_l - cur
            ref_l = cur
    return round(used, 2), refills


def _weight_for_agent(w: dict) -> dict | None:
    """The latest weight sample (and the trend) for the agent; None if nobody weighed birds yet."""
    last = w.get("latest")
    if not last:
        return None
    hist = w.get("history") or []
    return {**{k: last.get(k) for k in ("day", "age_days", "n", "mean_g", "cv_pct", "uniformity_pct",
                                         "target_g", "diff_pct", "section")},
            "earlier": hist[-4:-1],
            "note": "weights are a sample the people weighed; the target is Aviagen Performance Objectives 2022. "
                    "Report it; don't change the target temperature from it."}


class Toolbox:
    def __init__(self, db: DB, runner: ActionRunner, weather, notifier, age_provider, sections: list[str],
                 target_provider=lambda: None, birds: int = 350, tank_capacity_l: float = 20.0,
                 tank_low_fraction: float = 0.25, latest_provider=None, tank_map: dict | None = None,
                 house: list | None = None, telegram: bool = True, flock_log_provider=None, vision=None,
                 flock_add=None):
        self.db, self.runner, self.weather, self.notifier = db, runner, weather, notifier
        self.age = age_provider
        self.flock_log = flock_log_provider       # () -> flock_log.summary(gw), what people entered
        self.flock_add = flock_add                # (**kw) -> flock_log.add(gw, ...), the chat's log_flock_entry
        self.goal_source = "owner"                # who sent the running goal (set by Agent.run)
        self._logged: set = set()                 # entries written in this run (one entry per thing said)
        self.target = target_provider
        self.birds = birds
        self.tank_capacity_l, self.tank_low_fraction = tank_capacity_l, tank_low_fraction
        self.deadband, self.refill = tank_thresholds(tank_capacity_l)
        self.sudden = 0.25 * tank_capacity_l if tank_capacity_l else None   # one reading cannot drink a quarter tank
        self.latest = latest_provider or db.latest
        self.sections = sections
        self.tank_map = tank_map or {}      # {tank section: [sections it feeds]}
        self.house = house or []            # facts about this house for the agent
        self.telegram = telegram            # False: approvals and alerts only on the dashboard
        self.vision = vision                # vision.FlockView: the top-view camera (camera branch), or None

    def retune_tank(self) -> None:
        """The owner changed the tank size: recompute the noise band and the refill size."""
        self.deadband, self.refill = tank_thresholds(self.tank_capacity_l)
        self.sudden = 0.25 * self.tank_capacity_l if self.tank_capacity_l else None

    def birds_for(self, section: str) -> int:
        """Birds that drink from the tank this section reads."""
        return self.birds * len(self.tank_map.get(section, [section]))

    def tank_of(self, section: str) -> str | None:
        """The section whose tank feeds this one, if it is another section."""
        for src, fed in self.tank_map.items():
            if section in fed and src != section:
                return src
        return None

    # ---------------- schemas sent to the model ----------------
    @property
    def schemas(self) -> list[dict]:
        S = lambda name, desc, props, req=(): {"type": "function", "function": {
            "name": name, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": list(req)}}}
        sec = {"type": "string", "description": f"section id, one of {self.sections}"}
        where = ("on Telegram or the dashboard's approvals page" if self.telegram
                 else "on the dashboard's approvals page (Telegram is off here)")
        return [
            S("get_readings", "ESP32 Sensor API: latest reading of one section or all sections "
              "(temp °C, rh %, co2 ppm, nh3 ppm, tank_l litres in the water tank, ok=sensor health).",
              {"section": sec}),
            S("get_history", "Database API: readings of a section over the last N hours plus a summary "
              "(min/max/avg, water consumed from the tank level with refills removed, the same hours yesterday, "
              "and the water expected for the flock age from Aviagen: water_vs_expected_low < -0.10 is a drop).",
              {"section": sec, "hours": {"type": "number"}}, ("section", "hours")),
            S("get_guidance", "Poultry Reference Knowledge Base (Aviagen): targets and limits for the current flock "
              "age (target temperature, NH3/CO2 limits, RH range for the age, misting limit, the Aviagen body "
              "weight and feed for the age), the chick arrival "
              "checklist (new_flock_checklist) and what to check when water intake drops (water_drop_checks), and what the birds' behaviour means (chick_behaviour). "
              "Pass age to read the handbook values for another age (0..56 days), e.g. the expected weight at day 35.",
              {"age": {"type": "integer", "description": "optional, 0..56; default the flock's age now"}}),
            S("get_weather_forecast", "Open-Meteo API: hourly outside temperature, humidity, wind and rain.",
              {"hours": {"type": "integer", "description": "1..72 (3 days)"}}, ("hours",)),
            S("propose_action", "ESP32 Actuator Control / messages. The rules engine classifies the action: "
              f"A runs now, B runs only if pre-checks pass, C waits for the owner's approval {where}, "
              "REJECT means choose another action (the reasons say why). Devices: fan(0-100; refused if the house has no fans), heater(stove level: 0 = off, 1 = low, 2 = medium, 3 = full; use the lowest level that holds the target, step down before switching off; 0/1 only if the house facts say on/off), "
              "mist(seconds, max 300), curtain(0-100 % open), alarm(0/1), worker_task(text), feed_schedule(text), "
              "notify_vet(text), isolate_section(0/1, a task for the worker), "
              "(texts for people, such as worker_task, feed_schedule and notify_vet, in simple Arabic), "
              "set_target_temp(°C 18-34, or \"auto\" to return to the handbook target). "
              "Safety limits are fixed and cannot be changed. Do not repeat the same command or "
              "switch a device back and forth: commands are rate-limited.",
              {"section": sec, "device": {"type": "string"}, "value": {},
               "reason": {"type": "string", "description": "why, citing the readings; in simple Arabic, "
                                                            "the owner reads it"},
               "expected_effect": {"type": "string", "description": "in simple Arabic"}},
              ("section", "device", "value", "reason")),
            S("get_recent_actions", "Database API: what was actually done in this house in the last N hours, newest "
              "first: every proposed action with its time, section, device, value, rules category (A/B/C/REJECT), "
              "status (done, waiting_approval, rejected_by_rules, rejected_by_owner, expired, ...), the reason "
              "given and the device's ack; plus the recent goals and who sent them (owner, monitor, camera, worker). "
              "Use it for 'what did you do' and 'why did you do X' questions.",
              {"hours": {"type": "number", "description": "1..48, default 12"}, "section": sec}),
            S("get_flock_log", "Flock log: what people entered on the dashboard or Telegram for this flock: dead birds "
              "(today, the whole flock, % of the birds placed, by section, the last 7 days, the past flocks' average), "
              "the latest entries, and the latest weight sample (average, uniformity, the Aviagen weight for the age). "
              "Use it for any question about mortality (نفوق), weight (الوزن) or the flock's numbers; "
              "the sensors cannot count dead birds or weigh them.", {}),
            *([S("get_flock_view", "Top-view camera (one per section, over the stove; it sees only part of the "
                 "section): how close the chicks under it stand (huddled = a sign of cold, even, few = they are "
                 "elsewhere, unknown), how many it sees against an even spread (a description only, not a sign), and "
                 "any bird that hasn't moved for a long time (still). It cannot see heat (that shows at the walls). "
                 "Evidence only: compare it with get_readings and get_guidance.",
                 {"section": sec})] if self.vision is not None and self.vision.enabled else []),
            S("log_flock_entry", "Flock log: write what the OWNER just told you in this goal: dead birds he counted "
              "(kind mortality, count, section) or a weight sample (kind weight, each bird's weight in grams). "
              "Only numbers the owner gave in this goal, never from readings, the camera or your own estimate; "
              "one call per thing said. It is checked like the dashboard and Telegram entries; an error comes "
              "back in Arabic for you to pass on.",
              {"kind": {"type": "string", "enum": ["mortality", "weight"]},
               "count": {"type": "integer", "description": "mortality: dead birds"},
               "weights_g": {"type": "array", "items": {"type": "number"},
                             "description": "weight: each weighed bird in grams"},
               "section": sec,
               "day": {"type": "string", "description": "YYYY-MM-DD if not today (e.g. yesterday)"}},
              ("kind",)),
            S("send_alert", ("Telegram Bot API: send an alert message to the owner" if self.telegram else
                             "Alert to the owner (shown in the dashboard; Telegram is off here)")
              + " (write it in simple Arabic).",
              {"message": {"type": "string"}}, ("message",)),
            S("write_report", "Reporting Module: store a short report of what was found and done, with reasons.",
              {"title": {"type": "string"}, "body": {"type": "string"}}, ("title", "body")),
        ]

    # ---------------- implementations ----------------
    def call(self, name: str, args: dict) -> dict:
        fn = getattr(self, f"t_{name}", None)
        if fn is None:
            return {"error": f"unknown tool {name}"}
        try:
            out = fn(**args)
        except TypeError as e:
            out = {"error": f"bad arguments: {e}"}
        self.db.log("tool_call", args.get("section"), tool=name, args=args,
                    result=json.dumps(out, default=str, ensure_ascii=False)[:600])
        return out

    def t_get_readings(self, section: str | None = None) -> dict:
        secs = [section] if section else self.sections
        out = {}
        for s in secs:
            r = self.latest(s)
            # the stored reading's device state can be up to a minute old; the bus knows every
            # confirmed command since (found 15 Dec: the agent called a stove "on at level 2" that the
            # monitor had switched off seconds before, and its step-down was refused as heating)
            now = self.runner.bus.device_state(s) if r is not None else {}
            if now:
                r = {**r, "devices": json.dumps(now), "devices_note": "latest confirmed device state"}
            out[s] = r
        return out

    def t_get_history(self, section: str, hours: float = 6) -> dict:
        rows = self.db.history(section, hours)
        out: dict = {"section": section, "hours": hours, "n": len(rows)}
        if rows:
            for k in ("temp", "rh", "co2", "nh3"):
                vals = [r[k] for r in rows if r[k] is not None]
                if vals:
                    out[k] = {"min": min(vals), "max": max(vals), "avg": round(sum(vals) / len(vals), 2)}
            jumps: list = []
            used, refills = water_consumed(rows, self.deadband, self.refill, self.sudden, jumps)
            out["water_used_l"], out["tank_refills"] = used, refills
            if jumps:
                out["tank_sudden_drops"] = jumps
                out["tank_sudden_note"] = ("sudden falls of the tank level in one reading, NOT counted as drinking: "
                                           "a sensor jump, a tank swap or a simulator restart, or a burst pipe; "
                                           "mention them separately and ask for the tank to be checked only if one is recent")
            y = self.db._all("SELECT tank_l FROM readings WHERE section=? AND ts BETWEEN ? AND ? ORDER BY ts",
                             (section, time.time() - 86400 - hours * 3600, time.time() - 86400))
            if len(y) >= 2:
                out["water_used_same_hours_yesterday_l"] = water_consumed(y, self.deadband, self.refill, self.sudden)[0]
            span_h = (rows[-1]["ts"] - rows[0]["ts"]) / 3600
            if span_h > 0 and any(r["tank_l"] is not None for r in rows):
                avg_t = out.get("temp", {}).get("avg")
                exp = ref.expected_water_l(self.age(), self.birds_for(section), span_h, avg_t)
                out["water_expected_l"] = {**exp, "birds": self.birds_for(section), "hours": round(span_h, 2),
                                           "source": "Aviagen feed intake x water:feed 1.6-1.8, +6.5 %/°C above 21 °C"}
                # the same gates as water_today: a short or tiny sample says nothing about drinking
                # (found with the real agent, 14 Dec: it called a drop from 0.6 L vs 0.72 L in a fresh database)
                if span_h < MIN_WATER_HOURS:
                    out["water_judgement"] = (f"not judged: only {span_h:.1f} h of tank data (needs {MIN_WATER_HOURS} h); "
                                              f"do not report a water drop from this")
                elif exp["low"] < JUDGE_FACTOR * self.deadband:
                    out["water_judgement"] = (f"not judged: {exp['low']} L expected is too little for the tank sensor "
                                              f"(needs {round(JUDGE_FACTOR * self.deadband, 2)} L); ask for a longer "
                                              f"period or say there is not enough data yet")
                elif exp["low"] > 0:
                    out["water_vs_expected_low"] = round(used / exp["low"] - 1, 3)
                    out["water_judgement"] = "judged"
            out["last"] = rows[-1]
        return out

    def water_today(self, section: str, now: float | None = None) -> dict:
        """Water used since local midnight, compared with the same hours
        yesterday and with the Aviagen expectation for the flock age.  The
        dashboard (GET /water), the daily report and the agent all use this."""
        now = now or time.time()
        midnight = dt.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        rows = lambda a, b: self.db._all(
            "SELECT ts, temp, tank_l, ok FROM readings WHERE section=? AND ts>=? AND ts<=? ORDER BY ts", (section, a, b))
        today = rows(midnight, now)
        yest = rows((today[0]["ts"] if today else midnight) - 86400, now - 86400)
        jumps: list = []
        used, refills = water_consumed(today, self.deadband, self.refill, self.sudden, jumps)
        # compare only the hours we have data for (a restart or a gap must not look like a drop)
        covered_from = today[0]["ts"] if today else now
        out: dict = {"section": section, "today_l": used, "refills_today": refills,
                     "hours": round((now - covered_from) / 3600, 2)}
        if jumps:
            out["tank_sudden_drops"] = jumps
        y_used = water_consumed(yest, self.deadband, self.refill, self.sudden)[0] if len(yest) >= 2 else None
        temps = [r["temp"] for r in today if r["temp"] is not None]
        exp = ref.expected_water_l(self.age(), self.birds_for(section), out["hours"],
                                   sum(temps) / len(temps) if temps else None)
        out["expected_l"] = {**exp, "birds": self.birds_for(section)}
        long_enough = out["hours"] >= MIN_WATER_HOURS      # a few minutes of data say nothing about drinking
        # the tank sensor only sees changes bigger than its noise band: judge once the expected use is
        # big enough that this rounding cannot look like a drop (matters for small tanks like the mock-up)
        big_enough = exp["low"] >= JUDGE_FACTOR * self.deadband
        enough = long_enough and big_enough
        out["yesterday_same_hours_l"] = y_used
        out["drop_fraction"] = round(1 - used / y_used, 3) if y_used and enough else None
        out["vs_expected_low"] = round(used / exp["low"] - 1, 3) if exp["low"] > 0 and enough else None
        if not long_enough:
            out["note"] = f"water not judged: less than {MIN_WATER_HOURS} h of data today"
            out["note_ar"] = f"لا حكم على الماء: أقل من {count(MIN_WATER_HOURS, 'hour')} من البيانات اليوم"
        elif not big_enough:
            out["note"] = (f"water not judged yet: {exp['low']} L expected so far is too little for the tank "
                           f"sensor to measure reliably (needs {round(JUDGE_FACTOR * self.deadband, 2)} L)")
            out["note_ar"] = (f"لا حكم على الماء بعد: المتوقع حتى الآن {exp['low']} ل، أقل من أن يقيسه حساس الخزان "
                              f"بدقة (يلزم {round(JUDGE_FACTOR * self.deadband, 2)} ل)")
        drop_y = out["drop_fraction"] is not None and out["drop_fraction"] > ref.WATER_DROP_ALERT
        drop_e = out["vs_expected_low"] is not None and out["vs_expected_low"] < -ref.WATER_DROP_ALERT
        cur = self.latest(section)
        if cur is not None and not cur.get("ok", True):
            # no verdict on water while the node is faulty or silent: missing data is not "less drinking"
            drop_y = drop_e = False
            out["note"] = "water not judged: sensor fault or no recent readings"
            out["note_ar"] = "لا حكم على الماء: عطل في الحساس أو لا قراءات حديثة"
        fed_by = self.tank_of(section)
        if fed_by is not None:
            # this section drinks from another section's tank: water is judged there, not here
            drop_y = drop_e = False
            out["fed_by_section"] = fed_by
            out["note"] = f"water not judged here: this section drinks from the tank read by section {fed_by}"
            out["note_ar"] = f"لا حكم على الماء هنا: هذا القسم يشرب من الخزان الذي يقيسه القسم {fed_by}"
        out["alert"] = bool(drop_y or drop_e)
        out["alert_reasons"] = ([f"{out['drop_fraction']:.0%} less than the same hours yesterday"] if drop_y else []) + \
                               ([f"{-out['vs_expected_low']:.0%} below the Aviagen expectation"] if drop_e else [])
        out["alert_reasons_ar"] = (
            ([f"أقل بـ {out['drop_fraction']:.0%} من نفس الساعات أمس"] if drop_y else []) +
            ([f"أقل بـ {-out['vs_expected_low']:.0%} من المتوقع حسب Aviagen لعمر الفوج"] if drop_e else []))
        last = self.db.latest(section)
        tank = last.get("tank_l") if last else None
        out["tank_l"] = tank
        out["tank_capacity_l"] = self.tank_capacity_l
        out["tank_fraction"] = round(tank / self.tank_capacity_l, 3) if tank is not None and self.tank_capacity_l else None
        out["tank_low"] = out["tank_fraction"] is not None and out["tank_fraction"] < self.tank_low_fraction
        return out

    def t_get_guidance(self, age: int | None = None) -> dict:
        if age is not None:
            try:
                age = int(age)
            except (TypeError, ValueError):
                return {"error": "age must be a whole number of days"}
            if not 0 <= age <= 56:
                return {"error": "the handbook values cover days 0..56 only"}
            g = ref.guidance(age, None)     # another age: the handbook's values, no owner override
            g["note"] = (f"handbook values for day {age}; the flock is {self.age():.0f} days old now. "
                         "Not a prediction for this flock: compare with its own weight samples (get_flock_log).")
            return strip_pages(g)
        g = ref.guidance(self.age(), self.target())
        if self.house:
            g["house"] = self.house
        return strip_pages(g)          # the agent repeats what it reads: no page numbers for the worker

    def t_get_flock_log(self) -> dict:
        if self.flock_log is None:
            return {"error": "no flock log on this gateway"}
        s = self.flock_log()
        m = s.get("mortality", {})
        return {"age_days": round(s.get("age_days") or 0, 1), "birds_placed": s.get("birds"),
                "birds_per_section": s.get("birds_per_section"),
                "mortality": {k: m.get(k) for k in ("today", "flock", "pct", "by_section", "last7", "past_avg")},
                "night_visits": s.get("night_visits"),
                "entries": [e for e in s.get("entries", []) if e.get("kind") == "mortality"][:20],
                "weight": _weight_for_agent((s.get("weights") or {})),
                "note": "entries are the people's own counts; 'today' is today's date on the gateway"}

    def t_log_flock_entry(self, kind: str, count: int | None = None, weights_g: list | None = None,
                          section: str | None = None, day: str | None = None) -> dict:
        if self.flock_add is None:
            return {"error": "no flock log on this gateway"}
        if self.goal_source not in ("owner", "telegram"):
            return {"error": "only numbers a person gave in the goal are logged; this goal came from "
                             f"{self.goal_source}"}
        if kind == "mortality":
            if count is None:
                return {"error": "count is required for mortality"}
            kw = {"value": count}
        elif kind == "weight":
            if not weights_g:
                return {"error": "weights_g is required for a weight sample"}
            kw = {"value": 0, "weights": list(weights_g)}
        else:
            return {"error": "kind must be mortality or weight"}
        key = (kind, str(section or ""), str(day or ""), json.dumps(kw, sort_keys=True))
        if key in self._logged:
            return {"status": "already_logged", "note": "this entry was already written in this run"}
        from .flock_log import FlockLogError
        try:
            out = self.flock_add(kind=kind, source="assistant:owner", section=section, day=day,
                                 note="من المحادثة مع المساعد", **kw)
        except FlockLogError as e:
            return {"error": str(e), "error_ar": str(e)}
        self._logged.add(key)
        return {"status": "logged", "id": out.get("id"),
                "mortality_today": ((out.get("summary") or {}).get("mortality") or {}).get("today"),
                "note": "written to the flock log (source: owner via the assistant); the dashboard shows it"}

    def t_get_flock_view(self, section: str | None = None) -> dict:
        if self.vision is None or not self.vision.enabled:
            return {"error": "this house has no camera"}
        secs = [section] if section else self.sections
        out = {}
        for s in secs:
            if s not in self.sections:
                return {"error": f"unknown section {s}"}
            r = self.vision.reading(s)
            if not r["frames"]:
                out[s] = {"camera": "no frames from this section's camera"}
                continue
            v = r["view"]
            out[s] = {
                "stale": r["stale"],
                "camera_sees": f"{v['area_m2']} m2 = {round(v['share'] * 100)} % of the section"
                               + (", the stove is in view" if v["stove_in_view"] else ", the stove is not in view"),
                "birds_seen": r["seen"], "birds_if_spread_evenly": r["expected_if_even"], "ratio": r["ratio"],
                "neighbour_m": r["nn_m"], "layout": r["layout"], "confirmed_by_3_frames": r["confirmed"],
                "sign": r["sign"],
                "still_birds": [{"still_min": x["still_min"],
                                 "from_stove_m": (round(((x["x"] - v_s[0]) ** 2 + (x["y"] - v_s[1]) ** 2) ** 0.5, 1)
                                                  if (v_s := (self.vision.latest(s) or {}).get("stove")) else None)}
                                for x in r["still"]],
                "still_unsure": r["still_unsure"],
            }
        out["how_to_use"] = ("Camera signs are evidence, never a diagnosis, and never on their own a reason to move "
                             "equipment: the rules check every command against the sensors. If the chicks show cold "
                             "but the sensor reads the target, the air at bird level may be colder (draft, wet litter) "
                             "or the sensor may read high: send ONE worker task to check, and act on equipment only as "
                             "the readings allow. A still bird already gets a worker task from the gateway: never "
                             "call it dead or sick. Tell the owner about the camera only when it shows a confirmed "
                             "sign (sign set and confirmed_by_3_frames) or a still bird: how many birds happen to be "
                             "near the stove is no sign (comfortable chicks gather too, Handbook p. 33), so don't "
                             "call that crowding.")
        return out

    def t_get_weather_forecast(self, hours: int = 12) -> dict:
        try:
            return {"hours": self.weather.forecast(max(1, min(int(hours), 72)))}
        except Exception as e:
            return {"error": f"weather unavailable: {e}"}

    def t_propose_action(self, section: str, device: str, value=None, reason: str = "",
                         expected_effect: str = "") -> dict:
        return self.runner.propose({"section": section, "device": device, "value": value,
                                    "reason": reason, "expected_effect": expected_effect})

    def t_get_recent_actions(self, hours: float = 12, section: str | None = None) -> dict:
        hours = max(1.0, min(float(hours or 12), 48.0))
        since = time.time() - hours * 3600
        q = ("SELECT ts, section, device, value, category, status, reason, ack_status FROM actions WHERE ts>=?"
             + (" AND section=?" if section else "") + " ORDER BY id DESC LIMIT 40")
        rows = self.db._all(q, (since, section) if section else (since,))
        hm = lambda ts: dt.datetime.fromtimestamp(ts).strftime("%H:%M")
        acts = [{"time": hm(r["ts"]), "section": r["section"], "device": r["device"], "value": _plain(r["value"]),
                 "category": r["category"], "status": r["status"], "reason": (r["reason"] or "")[:200],
                 **({"ack": r["ack_status"]} if r["ack_status"] else {})} for r in rows]
        goals = []
        for e in self.db._all("SELECT ts, detail FROM events WHERE kind='goal_received' AND ts>=? ORDER BY id DESC LIMIT 15",
                              (since,)):
            d = json.loads(e["detail"] or "{}")
            goals.append({"time": hm(e["ts"]), "source": d.get("source"), "goal": str(d.get("goal", ""))[:160]})
        by_status: dict = {}
        for a in acts:
            by_status[a["status"]] = by_status.get(a["status"], 0) + 1
        return {"hours": hours, "section": section, "actions": acts, "count_by_status": by_status,
                "recent_goals": goals,
                "note": "only what is in the database; if the list is empty or short, say so instead of guessing. "
                        "recent_goals are earlier requests, already answered: do not answer them again"}

    def t_send_alert(self, message: str) -> dict:
        if self.notifier.send("🤖 **تنبيه من الوكيل**\n\n" + message, to="owner") is False:
            return {"status": "not_sent", "note": "Telegram could not be reached: the owner did not get this alert"}
        return {"status": "sent"}

    def t_write_report(self, title: str, body: str) -> dict:
        rid = self.db.log("report", None, title=title, body=body)
        return {"status": "saved", "report_id": rid}
