"""Wires everything together: bus -> database -> monitor loop -> agent -> actions,
plus a small HTTP API (FastAPI) for the web dashboard and for testing."""
from __future__ import annotations

import datetime as dt
import json
import logging
import threading
import time

from .plain import strip_pages
from . import reference as ref
from . import arabic as ar
from .tg_format import bullets
from . import flock_log
from . import house
from . import report
from .actions import WORKER_DEVICES, ActionRunner
from .agent import Agent, OpenAICompatLLM
from .bus import MqttBus, SimBus
from .config import Config
from .db import DB
from .notify import ConsoleNotifier, TelegramNotifier
from .safety import Context
from .tools import Toolbox
from .weather import FixedWeather, OpenMeteo

log = logging.getLogger("flockguard")


def llm_error_kind(e: Exception) -> str:
    """Why the language model failed, in words the health strip can show: credit, key, network, other."""
    status = getattr(e, "status_code", None)
    text = str(e).lower()
    if status == 402 or "insufficient" in text or "balance" in text or "quota" in text:
        return "credit"
    if status in (401, 403):
        return "key"
    name = type(e).__name__.lower()
    if "connection" in name or "timeout" in name or status in (502, 503, 504):
        return "network"
    return "other"


URGENT_LEVELS = ("critical", "fault")   # never held back by the follow-up wait
# for picking the worst level when one goal covers several sections
MAX_GOAL_CHARS = 2000   # longer goals are refused (422) before they reach the model
SEVERITY = {"warm": 1, "cool": 1, "air": 2, "hot": 3, "cold": 3, "critical": 5, "fault": 4}
# Which way the temperature is off. Heat after cold (or cold after heat) is a new problem, often the
# last action overshooting: it is not held back by that action's follow-up wait.
TEMP_SIDE = {"warm": "heat", "hot": "heat", "cold": "cold", "cool": "cold"}


class Gateway:
    def __init__(self, cfg: Config, *, bus=None, notifier=None, weather=None, llm=None, db: DB | None = None):
        self.cfg = cfg
        self.db = db or DB(cfg.db_path)
        self.bus = bus or (MqttBus(cfg.mqtt_host, cfg.mqtt_port, cfg.sections,
                                                  user=cfg.mqtt_user, password=cfg.mqtt_password) if cfg.bus == "mqtt"
                           else SimBus(cfg.sections))
        self.notifier = notifier or (TelegramNotifier(cfg.telegram_token, cfg.owner_chat_id, cfg.worker_chat_id)
                                     if cfg.telegram_token and cfg.owner_chat_id else ConsoleNotifier())
        if weather is None and cfg.weather == "fixed":
            t, w, r = (float(x) for x in cfg.fixed_weather.split(","))
            weather = FixedWeather(temp=t, wind_kmh=w, rain_mm=r)
        self.weather = weather or (OpenMeteo(cfg.latitude, cfg.longitude) if cfg.bus == "mqtt" or cfg.llm_api_key
                                   else FixedWeather())
        self.bus.on_reading(self._store_reading)
        self._restore_device_state()
        self.profile = self._load_profile()
        self.runner = ActionRunner(self.db, self.bus, self.notifier, self.context, cfg.approval_timeout_min)
        self.runner.on_expired = self.reassess_after_expiry
        self.runner.device_mode = lambda dev, sec: house.device_mode(self.profile, dev, sec)
        self._normal_since: dict[str, float] = {}   # section -> since when it reads normal
        self._reasked: dict[tuple, float] = {}       # (section, device) -> when a request for it last expired
        self.tools = Toolbox(self.db, self.runner, self.weather, self.notifier, lambda: self.age_days(), cfg.sections,
                             target_provider=lambda: self.target_override(), birds=cfg.birds_per_section,
                             tank_capacity_l=cfg.tank_capacity_l, tank_low_fraction=cfg.tank_low_fraction,
                             latest_provider=lambda s: self.latest(s),
                             tank_map=cfg.tank_map(), house=self.house_facts(),
                             telegram=isinstance(self.notifier, TelegramNotifier),
                             flock_log_provider=lambda: flock_log.summary(self))
        if llm is None and cfg.llm_api_key:
            llm = OpenAICompatLLM(cfg.llm_base_url, cfg.llm_api_key, cfg.llm_model)
        self.agent = Agent(llm, self.tools, self.db) if llm else None
        self._last_trigger: dict[str, float] = {}
        self._last_level: dict[str, str] = {}      # level of the last trigger per section
        self._repeats: dict[str, int] = {}         # agent runs in a row for the same unchanged level
        self._last_side: dict[str, str] = {}       # heat/cold of the last trigger, kept through "normal"
        self._reached: dict[str, bool] = {}        # the agent was told this section reached the target
        self._purge: dict[str, dict] = {}          # humidity purge per section: phase idle/heat/vent
        self._last_viewer = 0.0                    # last request from an open page (X-FG-Viewer)
        # the language model's last answer: ok, or why it failed (for the health strip)
        self.llm_state: dict = {"last_ok": None, "last_error": None, "error_kind": None, "error_ts": None}
        self._idle_logged = 0.0
        self._stop = threading.Event()

    # -- health (the dashboard's strip) and the demo reset ---------------------------------
    def health(self) -> dict:
        """Is each part working? For people: what still works when something is down."""
        now = time.time()
        secs = {}
        for s in self._sections():
            r = self.db.latest(s)
            secs[s] = {"age_s": round(now - r["ts"]) if r else None, "ok": bool(r and r.get("ok", 1))}
        ages = [v["age_s"] for v in secs.values() if v["age_s"] is not None]
        newest = min(ages) if ages else None
        bus_ok = getattr(self.bus, "connected", True)
        stale = self.stale_s()
        readings = ("none" if newest is None else "stale" if newest > stale
                    else "partial" if len(ages) < len(secs) or max(ages) > stale else "ok")
        w = self.weather
        om = w if isinstance(w, OpenMeteo) else getattr(w, "om", None)
        if om is None:
            weather = {"state": "offline_source", "source": "fixed" if isinstance(w, FixedWeather) else "simulation"}
        elif om.last_error and om.using_stale:
            weather = {"state": "stale", "source": "open-meteo", "last_ok_s": round(now - om.last_ok) if om.last_ok else None}
        elif om.last_error:
            weather = {"state": "down", "source": "open-meteo", "error": om.last_error}
        else:
            weather = {"state": "ok" if om.last_ok else "unknown", "source": "open-meteo",
                       "last_ok_s": round(now - om.last_ok) if om.last_ok else None}
        st = self.llm_state
        if self.agent is None:
            llm = {"state": "off"}
        elif st["last_error"] and (not st["last_ok"] or st["error_ts"] > st["last_ok"]):
            llm = {"state": "down", "kind": st["error_kind"], "since_s": round(now - st["error_ts"])}
        else:
            llm = {"state": "ok" if st["last_ok"] else "unknown",
                   "last_ok_s": round(now - st["last_ok"]) if st["last_ok"] else None}
        return {"gateway": {"state": "ok", "time": now}, "bus": {"state": "ok" if bus_ok else "down",
                "kind": "mqtt" if isinstance(self.bus, MqttBus) else "sim"},
                "readings": {"state": readings, "newest_s": newest, "sections": secs},
                "weather": weather, "llm": llm,
                "agent": {"watched": self.watched(), "needs_viewer": self.cfg.agent_needs_viewer},
                "rules": {"state": "ok"}, "demo": self.cfg.demo}

    def demo_reset(self) -> dict:
        """FG_DEMO only: a clean start for the next judge. Open approvals and tasks are closed (kept in the
        log as cancelled), the rate limits and the monitor's memory start again, the target goes back to
        the handbook, and the simulated house is told to reset."""
        now = time.time()
        out = self.db.demo_reset(now)
        for d in (self._normal_since, self._reasked, self._last_trigger, self._last_level, self._repeats,
                  self._last_side, self._reached, self._purge):
            d.clear()
        self.runner._reminded.clear()
        sim = False
        client = getattr(self.bus, "client", None)
        if client is not None:
            import json as _json
            for topic in ("flockguard/house/control", "flockguard/sim/control"):
                client.publish(topic, _json.dumps({"reset": True}), qos=1)
            sim = True
        self.db.log("demo_reset", None, **out, sim=sim)
        return {**out, "sim_reset": sim}

    # -- the owner's house profile ---------------------------------------------------
    def _load_profile(self) -> dict:
        """The saved profile, else FG_HOUSE_PROFILE (a ready demo profile), else one built from the env."""
        base = house.default_profile(self.cfg)
        saved = self.db.get_setting(house.KEY)
        configured = saved is not None
        if saved is None:
            seed = house.load_seed(house.seed_path())
            if seed is not None:
                saved, configured = seed, True
        p = base
        if saved:
            try:
                p = house.validate(saved, base, self._sections())
            except house.ProfileError as e:
                log.warning("house profile ignored: %s", e)
                configured = False
        p["configured"] = configured
        house.apply(self.cfg, p)
        return p

    def _sections(self) -> list[str]:
        return [x.strip() for x in self.cfg.sections if x.strip()]

    def save_profile(self, new: dict) -> dict:
        """The owner's setup wizard / settings page. Raises house.ProfileError (Arabic) if a value is wrong."""
        cur = {k: v for k, v in self.profile.items() if k != "configured"}
        p = house.validate(new, cur, self._sections())
        self.db.set_setting(house.KEY, p)
        p["configured"] = True
        house.apply(self.cfg, p)
        self.profile = p
        self.tools.house = self.house_facts()
        self.tools.birds = self.cfg.birds_per_section
        self.tools.tank_capacity_l = self.cfg.tank_capacity_l
        self.tools.retune_tank()
        self.db.log("house_profile_saved", None, summary_ar=house.summary_ar(p))
        return p

    def house_facts(self) -> list[str]:
        """What the agent is told about this house: the owner's profile, then the layout facts from env."""
        facts = house.facts(self.profile) if self.profile.get("configured") else []
        return facts + self.cfg.house_profile()

    # -- storage ----------------------------------------------------------------
    def _store_reading(self, section: str, r: dict) -> None:
        self.db.add_reading(section, r)
        if isinstance(r.get("state"), dict):          # device state in every reading (#1, point 5)
            self.db.set_device_state(section, r["state"], source="reading")

    def _restore_device_state(self) -> None:
        """After a restart the rules engine must not think every device is off."""
        saved = {s: self.db.device_state(s) for s in self.cfg.sections}
        saved = {s: d for s, d in saved.items() if d}
        if saved and hasattr(self.bus, "restore_state"):
            self.bus.restore_state(saved)
            self.db.log("device_state_restored", None, devices=saved)

    def backup_if_due(self) -> str | None:
        """One dated copy of the database per day (newest 7 kept)."""
        today = dt.date.today().isoformat()
        if self.db.in_memory or not self.cfg.backup_dir or self.db.get_setting("last_backup") == today:
            return None
        dest = self.db.backup_daily(self.cfg.backup_dir)     # if this fails, the next loop tries again
        self.db.set_setting("last_backup", today)
        self.db.set_setting("last_backup_file", dest)
        self.db.log("backup", None, file=dest)
        return dest

    # -- context for the rules engine -----------------------------------------
    def age_days(self) -> float:
        if not self.cfg.flock_start_date:
            return 21.0
        start = dt.date.fromisoformat(self.cfg.flock_start_date)
        return float((dt.date.today() - start).days)

    def target_override(self) -> float | None:
        """Owner-approved target temperature (set_target_temp, category C), or None."""
        v = self.db.get_setting("target_temp_c")
        return float(v) if v is not None else None

    def target_temp(self) -> float:
        t = self.target_override()
        return t if t is not None else ref.target_temp(self.age_days())

    def stale_s(self) -> float:
        """Readings older than this mean the node is silent (power cut, lost link)."""
        return max(180.0, 3.0 * self.cfg.monitor_period_s)

    def latest(self, section: str) -> dict | None:
        """Latest reading; a silent node's last reading is marked ok=false so no
        equipment is moved on stale data."""
        r = self.db.latest(section)
        if r and time.time() - r["ts"] > self.stale_s():
            r = {**r, "ok": 0, "stale_min": round((time.time() - r["ts"]) / 60, 1)}
        return r

    def context(self, section: str | None) -> Context:
        return Context(reading=self.latest(section) if section else None, age_days=self.age_days(),
                       outside=self.weather.now(), devices=self.bus.device_state(section) if section else {},
                       target_temp=self.target_temp(),
                       recent=self.db.recent_actions(section, time.time() - 7200) if section else [],   # 2 h: task kinds
                       heater_sections=tuple(self.cfg.heaters()), section=section,
                       heater_levels=self.cfg.heater_levels, has_fans=self.cfg.fan_role != "none",
                       time_scale=self.cfg.time_scale,
                       absent=tuple(d for d in ("heater", "curtain", "mist", "alarm")
                                    if house.device_mode(self.profile, d, section) == "none"))

    # -- humidity purge -----------------------------------------------------------
    def purge_step(self, s: str) -> bool:
        """Too-humid air in the cold (16 Dec): store a little heat, then ventilate. The stove goes up one
        level at a time until the house is purge_rise_c above the target; then the windows open to
        purge_open_pct and the stored heat covers what the ventilation takes; they close again when the
        air is 5 points under the limit, the house is back at the target, or purge_vent_max_min is up.
        No agent run and no worker task: fixed code, every step through the rules (source "purge").
        Returns True while the purge owns the section (hold_step waits)."""
        c = self.cfg
        if not c.humid_purge or (c.heaters() and s not in c.heaters()):
            return False
        st = self._purge.setdefault(s, {"phase": "idle", "since": 0.0, "end": 0.0})
        r = self.latest(s)
        bad = not r or not r.get("ok", True) or r.get("stale_min") or r.get("temp") is None or r.get("rh") is None
        now, scale = time.time(), c.time_scale
        if bad:
            if st["phase"] == "vent":                  # no trustworthy reading: close the windows again
                self._purge_cmd(s, "curtain", c.purge_close_pct, "sensor fault during the humidity purge")
            if st["phase"] != "idle":
                st.update(phase="idle", end=now)
            return False
        temp, rh, t = r["temp"], r["rh"], self.target_temp()
        hi = ref.rh_range(self.age_days())[1]
        dev = self.bus.device_state(s)
        if st["phase"] == "idle":
            if hi is None or rh <= hi or now - st["end"] < c.purge_gap_min * 60 / scale:
                return False
            out = (self.weather.now() or {}).get("temp")
            if out is not None and out >= temp:
                return False                           # warm outside: ordinary ventilation, the agent's job
            cur0 = dev.get("heater")
            st.update(phase="heat", since=now, heater0=int(float(cur0)) if cur0 is not None else None)
            self.db.log("humidity_purge", s, phase="start", temp=round(temp, 1), rh=round(rh), target=round(t, 1),
                        rh_limit=hi)
        if st["phase"] == "heat":
            if rh <= hi - 2:                           # the air dried by itself while heating: no need to ventilate
                st.update(phase="idle", end=now)      # (16 Dec: the twin logged «الرطوبة 47% فوق 70%» while heating)
                self.db.log("humidity_purge", s, phase="dry_already", temp=round(temp, 1), rh=round(rh), target=round(t, 1))
                return False
            if temp >= t + c.purge_rise_c:
                res = self._purge_cmd(s, "curtain", c.purge_open_pct,
                                      f"تهوية الرطوبة: الرطوبة {rh:.0f}% فوق {hi:g}%، والعنبر {temp:.1f} °م فيه مخزون حراري، فتح النوافذ إلى {c.purge_open_pct:g}%")
                if str(res.get("status", "")) in ("done", "executing"):
                    st.update(phase="vent", since=now)
                else:
                    st.update(phase="idle", end=now)
                return st["phase"] == "vent"
            if now - st["since"] > c.purge_heat_max_min * 60 / scale:
                st.update(phase="idle", end=now)       # the stove could not build the reserve: try later
                self.db.log("humidity_purge", s, phase="gave_up", temp=round(temp, 1), rh=round(rh), target=round(t, 1))
                return False
            cur = dev.get("heater")
            top = c.heater_levels
            gap = c.hold_step_min * 60 / scale
            if cur is not None and int(float(cur)) < top and \
                    not any(a["device"] == "heater" for a in self.db.recent_actions(s, now - gap)):
                new = int(float(cur)) + 1
                self._purge_cmd(s, "heater", new,
                                f"تهوية الرطوبة: الرطوبة {rh:.0f}% فوق {hi:g}%، رفع الدفاية إلى المستوى {new} لتخزين حرارة قبل فتح النوافذ")
            return True
        # vent
        # keep the windows open while the stored heat lasts (closing as soon as the air dries let the stove's
        # lag push the house to +2.3 °C on the twin, 16 Dec); close early only when the air is well dry
        if rh <= hi - 12 or temp <= t + 0.2 or now - st["since"] >= c.purge_vent_max_min * 60 / scale:
            self._purge_cmd(s, "curtain", c.purge_close_pct,
                            f"تهوية الرطوبة انتهت: الرطوبة {rh:.0f}%، والعنبر {temp:.1f} °م، إغلاق النوافذ إلى {c.purge_close_pct:g}%")
            st.update(phase="idle", end=now)
            return False
        # while venting, spend the stored heat: the stove steps back toward where it was before the purge
        # (on the twin on 16 Dec it stayed at 3 and the house overshot to 29 °C with the windows open)
        cur, h0 = dev.get("heater"), st.get("heater0")
        gap = c.hold_step_min * 60 / scale
        if cur is not None and h0 is not None and int(float(cur)) > h0 and temp > t and \
                not any(a["device"] == "heater" for a in self.db.recent_actions(s, now - gap)):
            new = int(float(cur)) - 1
            self._purge_cmd(s, "heater", new, f"تهوية الرطوبة: النوافذ مفتوحة، خفض الدفاية إلى المستوى {new} لصرف المخزون الحراري")
        return True

    def _purge_cmd(self, s: str, device: str, value, reason: str) -> dict:
        res = self.runner.propose({"section": s, "device": device, "value": value, "reason": reason, "source": "purge"})
        r = self.latest(s) or {}
        self.db.log("humidity_purge", s, phase=f"{device}={value:g}", temp=r.get("temp"), rh=r.get("rh"),
                    status=res.get("status"), reasons_ar=res.get("reasons_ar"))
        return res

    # -- hold control -----------------------------------------------------------
    def hold_step(self, s: str) -> dict | None:
        """Keep a section at its target between agent runs: move its stove ONE level toward the
        target when it is more than the deadband off, then give the stove FG_HOLD_STEP_MIN (house
        time) to act before the next step. Found on the 3D house on 15 Dec: the agent was only called
        outside the normal band, so it heated 15 -> 34 °C and then cooled back to 20 °C. This works
        like a thermostat in small steps; each step still goes through the rules engine."""
        if not self.cfg.hold_control or (self.cfg.heaters() and s not in self.cfg.heaters()):
            return None
        if house.device_mode(self.profile, "heater", s) != "auto":
            return None          # a stove fed by hand: the agent asks the worker, the gateway doesn't nudge it
        reading = self.latest(s)
        if not reading or not reading.get("ok", True) or reading.get("stale_min") or reading.get("temp") is None:
            return None
        cur = self.bus.device_state(s).get("heater")
        if cur is None:
            return None
        temp, t, band, top = reading["temp"], self.target_temp(), self.cfg.hold_deadband_c, self.cfg.heater_levels
        cur = int(float(cur))
        if temp < t - band and cur < top:
            new, verb = cur + 1, "رفع"
        elif temp > t + band and cur > 0:
            new, verb = cur - 1, "خفض"
        else:
            return None
        gap = self.cfg.hold_step_min * 60 / self.cfg.time_scale
        if any(a["device"] == "heater" for a in self.db.recent_actions(s, time.time() - gap)):
            return None                              # the last stove change (ours or the agent's) is still acting
        hour = 3600 / self.cfg.time_scale
        if any(a["device"] == "heater" and str(a.get("status", "")).startswith("device_")
               for a in self.db.recent_actions(s, time.time() - hour)):
            return None    # the stove refused or didn't answer (out for the summer, or broken): no retrying
        lvl = f"المستوى {new}" if top > 1 else ("تشغيل" if new else "إطفاء")
        reason = (f"تثبيت الحرارة على المستهدف: القسم {s} {temp:.1f} °م والمستهدف {t:.1f} °م، "
                  f"{verb} الدفاية درجة واحدة إلى {lvl}")
        res = self.runner.propose({"section": s, "device": "heater", "value": new, "reason": reason,
                                   "source": "hold"})
        self.db.log("hold_step", s, temp=round(temp, 1), target=round(t, 1), heater_from=cur, heater_to=new,
                    status=res.get("status"), reasons_ar=res.get("reasons_ar"))
        return {"section": s, "level": "hold", "result": {"status": res.get("status"), "heater": new}}

    # -- goals ----------------------------------------------------------------
    # -- agent only while someone watches (FG_AGENT_NEEDS_VIEWER) --------------------
    def saw_viewer(self) -> None:
        self._last_viewer = time.time()

    def watched(self) -> bool:
        """True when the monitor may call the agent: always on a real farm; with
        FG_AGENT_NEEDS_VIEWER only while a dashboard or 3D page was open in the last
        FG_VIEWER_WINDOW_S seconds (wall-clock: it is about tokens, not house time)."""
        return not self.cfg.agent_needs_viewer or time.time() - self._last_viewer < self.cfg.viewer_window_s

    def _note_idle(self, sections: list[str]) -> None:
        if time.time() - self._idle_logged >= 600:          # at most one event every 10 minutes
            self._idle_logged = time.time()
            self.db.log("agent_idle", None, sections=sections)

    def run_goal(self, goal: str, source: str = "owner") -> dict:
        """Run the agent. If it can't run (no model configured, the model's service down or
        refusing, a run cap) the answer says so with "unavailable": True, and the monitor
        falls back to safe steps in a critical state; nothing here raises."""
        if self.agent is None:
            return {"answer": "no language model configured (set FG_LLM_API_KEY)", "trace": [], "unavailable": True}
        if source == "monitor" and not self.watched():
            self._note_idle([])
            return {"answer": "the agent waits for an open page (FG_AGENT_NEEDS_VIEWER)", "trace": [],
                    "unavailable": True, "idle": True}
        try:
            res = self.agent.run(goal, source)
            self.llm_state.update(last_ok=time.time(), last_error=None, error_kind=None)
        except Exception as e:                       # e.g. DeepSeek unreachable: the monitor must go on
            log.warning("agent run failed: %s", e)
            self.llm_state.update(last_error=type(e).__name__, error_kind=llm_error_kind(e), error_ts=time.time())
            self.db.log("agent_unavailable", None, source=source, error=type(e).__name__, goal=goal[:200])
            return {"answer": f"the agent could not run ({type(e).__name__})", "trace": [], "unavailable": True}
        if res.get("skipped"):
            self.db.log("agent_unavailable", None, source=source, error="skipped", goal=goal[:200])
            res = {**res, "unavailable": True}
        return res

    def reassess_after_expiry(self, ap: dict, act: dict) -> dict:
        """A request expired with no answer in a state that is not critical (owner's choice, 16 Dec):
        the requested action never runs, but the agent looks at the section again at once. If the problem
        is gone it does nothing; if not, it takes the closest step the rules allow without approval and
        may ask for the original action once more. A request that expires a second time within 3 hours
        is not asked again: the answer says what still needs the owner."""
        sec, dev = act.get("section"), act.get("device")
        value = (act.get("action") or {}).get("value")
        key, now = (str(sec), str(dev)), time.time()
        again = now - self._reasked.get(key, 0) < 3 * 3600
        self._reasked[key] = now
        goal = (f"Approval request #{ap['id']} expired with no answer from the owner: {dev} = {value} in section "
                f"{sec} (your reason then: {(act.get('reason') or '')[:200]}). It was NOT done. Re-assess section "
                f"{sec} now from fresh readings. If the problem is gone, do nothing and say so. If it remains, take "
                f"the closest smaller, reversible step that the rules allow without approval. "
                + ("This request already expired once in the last 3 hours: do NOT ask the owner's approval for it "
                   "again; say in your answer what still needs his decision." if again else
                   "You may ask the owner's approval for the original action one more time if it is still needed."))
        self.db.log("approval_reassess", sec, approval_id=ap["id"], second_time=again)
        res = self.run_goal(goal, source="monitor")
        if res.get("answer") and not res.get("unavailable"):
            self.notifier.send(f"🔁 **بعد انتهاء مهلة الطلب #{ap['id']} · القسم {sec}**\n{res['answer']}", to="owner")
        return res

    def _fallback_if_agent_down(self, section: str, level: str, result: dict) -> None:
        """Critical state and the agent didn't run: the same safe steps as the emergency rule."""
        if level != "critical" or not result.get("unavailable"):
            return
        ctx = self.context(section)
        problems = ref.classify_state(ctx.reading, ctx.age_days, ctx.target_temp, lang="ar")[1]
        steps = self.runner.safe_steps(section, ctx, problems, "safe steps: critical state and the agent could not run",
                                       "الوكيل الذكي غير متاح الآن")
        done_ar = [f"{ar.device(s['device'])}" + ("" if s["device"] == "worker_task" else f" {ar.value(s['device'], s['value'])}")
                   + f" ({ar.status(s['status'])})" for s in steps]
        self.db.log("emergency_fallback", section, cause="agent_unavailable", problems=problems,
                    steps=[f"{s['device']}={s['value']} ({s['status']})" for s in steps], steps_ar=done_ar)
        self.notifier.send(f"🚨 **حالة حرجة · القسم {section}**\n{bullets(problems)}\n\n"
                           f"الوكيل الذكي غير متاح الآن، فنفّذت البوابة خطوات آمنة فقط:\n{bullets(done_ar)}", to="owner")

    # -- scheduled jobs ---------------------------------------------------------
    def _once_per_day(self, key: str) -> bool:
        """True the first time it is called on a given local date for `key`."""
        today = dt.date.today().isoformat()
        if self.db.get_setting(key) == today:
            return False
        self.db.set_setting(key, today)
        return True

    def daily_report_if_due(self, now: dt.datetime | None = None) -> dict | None:
        now = now or dt.datetime.now()
        if now.hour < self.cfg.report_hour or not self._once_per_day("last_daily_report"):
            return None
        rep = report.daily_report(self)
        self.notifier.send(rep["text"], to="owner")
        return rep

    def check_water(self) -> list[dict]:
        """Water drop (proposal goal 3): once a day per section, after at least
        3 hours of data today, alert the owner and give the agent the goal."""
        out = []
        for s in self.cfg.sections:
            w = self.tools.water_today(s)
            if not w["alert"] or w["hours"] < 3 or not self._once_per_day(f"water_alert_{s}"):
                continue
            why = "; ".join(w["alert_reasons"])
            why_ar = "؛ ".join(w["alert_reasons_ar"])
            self.db.log("water_drop", s, **{k: w[k] for k in ("today_l", "yesterday_same_hours_l", "vs_expected_low")})
            self.notifier.send(f"💧 **تنبيه الماء · القسم {s}**\n{bullets(w['alert_reasons_ar'])}\n\nالوكيل يبحث عن السبب.", to="owner")
            goal = (f"Water alert for section {s}: {why}. Find the likely cause from the tank level and the "
                    f"readings, send the worker a task to check the drinkers, and tell me what is needed.")
            out.append({"section": s, "water": w, "result": self.run_goal(goal, source="monitor")})
        return out

    # -- monitoring loop (works without the chat interface) -------------------
    def monitor_once(self) -> list[dict]:
        self.bus.tick(self.cfg.monitor_period_s / 60)
        self.runner.expire_due()
        for job in (self.backup_if_due, self.daily_report_if_due, self.check_water):
            try:
                job()
            except Exception:
                log.exception("scheduled job %s failed", job.__name__)
        triggered = []
        watched = self.watched()
        idle = []                                  # sections left for later: nobody is watching
        due = []                                   # (section, level, problems) that start the agent now
        reached = []                               # (section, temp, target, side): ease off to hold the target
        for s in self.cfg.sections:
            purging = False
            try:
                purging = self.purge_step(s)       # logged as "humidity_purge" events, not an agent run
            except Exception:
                log.exception("humidity purge failed for section %s", s)
            if not purging:
                try:
                    self.hold_step(s)              # logged as a "hold_step" event, not an agent run
                except Exception:
                    log.exception("hold step failed for section %s", s)
            reading = self.latest(s)
            level, problems = ref.classify_state(reading, self.age_days(), self.target_override())
            problems_ar = ref.classify_state(reading, self.age_days(), self.target_override(), lang="ar")[1]
            if reading and reading.get("stale_min"):
                problems = [f"no readings for {reading['stale_min']:.0f} min (power cut or lost connection)"]
                problems_ar = [f"لا قراءات منذ {reading['stale_min']:.0f} دقيقة (انقطاع كهرباء أو اتصال)"]
            if level == "air" and self.cfg.humid_purge and problems and \
                    all(p.startswith("RH ") and " is above " in p for p in problems):
                continue                           # too humid only: the humidity purge handles it, no agent run
            if level == "normal":
                # only a section normal for 30 min starts over: ammonia flickering around its limit
                # (20.1, 19.9, 20.4 ...) reset the backoff and called the agent every 15 min (16 Dec)
                since = self._normal_since.setdefault(s, time.time())
                if time.time() - since >= 1800 / self.cfg.time_scale:
                    self._repeats[s] = 0
                    self._last_level.pop(s, None)
                # Hold the target: after acting on heat (or cold), the moment the temperature reaches
                # the target the agent is asked to ease off, before it overshoots to the other side
                # (heat-wave run, 15 Dec: cooling took 31 °C down to 16 °C with no one asked).
                side, temp, t = self._last_side.get(s), (reading or {}).get("temp"), self.target_temp()
                if side and not self._reached.get(s) and temp is not None and \
                        (temp <= t if side == "heat" else temp >= t):
                    self._reached[s] = True
                    reached.append((s, temp, t, side))
                continue
            if not watched and level not in ("critical", "fault"):
                idle.append(s)                     # not recorded: the agent reacts as soon as a page opens
                continue
            self._normal_since.pop(s, None)
            last, prev = self._last_trigger.get(s, 0), self._last_level.get(s)
            urgent = level in URGENT_LEVELS and prev not in URGENT_LEVELS
            worse = prev is not None and SEVERITY.get(level, 0) > SEVERITY.get(prev, 0)
            # The other side of the target (e.g. cooling for "hot" took the house down to "cold", seen
            # in the heat-wave run on 15 Dec: it fell for minutes while the 15-minute wait ran).
            side, prev_side = TEMP_SIDE.get(level), self._last_side.get(s)
            if side is None and level == "critical" and (reading or {}).get("temp") is not None:
                dt = reading["temp"] - self.target_temp()     # critical heat or critical cold
                side = "heat" if dt > ref.TEMP_BAND else "cold" if dt < -ref.TEMP_BAND else None
            flipped = side is not None and prev_side is not None and side != prev_side
            # An earlier action gets its follow-up time (15 min) before we ask the agent again.
            # The same mild problem that doesn't change (e.g. dry air the whole day) waits longer
            # each time: 15, 30, 60, 120, then every 240 min (on the simulation on 14 Dec, dry air
            # in 3 sections called the agent 12 times an hour and sent the owner 8 messages).
            # A section that got worse (or went critical / fault) is never held back: a power cut
            # right after a small "cold" alert must not wait (found on the simulation, 13 Dec).
            repeats = self._repeats.get(s, 0) if level == prev and level not in URGENT_LEVELS else 0
            wait = self.cfg.followup_after_min * 60 * min(2 ** repeats, 16) / self.cfg.time_scale
            if time.time() - last < wait and not (urgent or worse or flipped):
                continue
            self._repeats[s] = repeats + 1 if level == prev else 0
            self._last_trigger[s] = time.time()
            self._last_level[s] = level
            if side:
                self._last_side[s] = side
                self._reached[s] = False
            if flipped:
                follow = (f" (the last alert here was {prev_side}; the last action may have overshot: "
                          f"undo or reduce it before adding more)")
            else:
                follow = " (still abnormal after the last action: escalate)" if last else ""
            self.db.log("deviation", s, level=level, problems=problems, problems_ar=problems_ar)
            if level in ("critical", "fault"):
                icon = "🚨" if level == "critical" else "⚠️"
                self.notifier.send(f"{icon} **تنبيه القسم {s}**\n{bullets(problems_ar)}")
            due.append((s, level, problems, follow))
        # One airspace (the mock-up): a climate problem belongs to the whole house, so the agent
        # runs once for it, not once per section (two runs fought over the same fans). A fault
        # (sensor or power) stays per node: it is that node's hardware.
        house = [d for d in due if d[1] != "fault"] if self.cfg.shared_air else []
        if len(house) > 1:
            worst = max(house, key=lambda d: SEVERITY.get(d[1], 0))[1]
            parts = "; ".join(f"section {s}: level={lv}; {'; '.join(pr)}{fo}" for s, lv, pr, fo in house)
            goal = (f"Monitoring alert for the whole house (one shared airspace, sections "
                    f"{', '.join(d[0] for d in house)}): {parts}. Assess the house and bring it back within "
                    f"the safe range for the flock age; act once for the shared air.")
            result = self.run_goal(goal, source="monitor")
            triggered += [{"section": d[0], "level": d[1], "result": result} for d in house]
            for d in house:
                self._fallback_if_agent_down(d[0], d[1], result)
            due = [d for d in due if d not in house]
        if idle:
            self._note_idle(idle)
        if reached and not watched:
            for s, temp, t, side in reached:      # the hold control eases the stove; ask again later
                self._reached[s] = False
            reached = []
        if reached:
            secs = ", ".join(r[0] for r in reached)
            parts = "; ".join(f"section {s}: {temp:.1f} °C, target {t:.1f} °C (you acted on {side})"
                              for s, temp, t, side in reached)
            whole = " (one shared airspace: act once for the house)" if self.cfg.shared_air and len(reached) > 1 else ""
            goal = (f"Target reached in section {secs}{whole}: {parts}. Hold it at the target: ease off what "
                    f"was turned on for that problem (fans, curtains, mist, or heater) so the temperature "
                    f"settles there and does not overshoot to the other side; keep the minimum ventilation.")
            for s, temp, t, side in reached:
                self.db.log("target_reached", s, temp=round(temp, 1), target=round(t, 1), side=side)
            result = self.run_goal(goal, source="monitor")
            triggered += [{"section": r[0], "level": "target", "result": result} for r in reached]
        for s, level, problems, follow in due:
            goal = (f"Monitoring alert for section {s}: level={level}; {'; '.join(problems)}{follow}. "
                    f"Assess the section and bring it back within the safe range for the flock age.")
            result = self.run_goal(goal, source="monitor")
            triggered.append({"section": s, "level": level, "result": result})
            self._fallback_if_agent_down(s, level, result)
        return triggered

    def start(self) -> None:
        self.notifier.start(self.runner.decide, on_goal=lambda text: self.run_goal(text, source="telegram"),
                            on_flock=lambda text, role: flock_log.handle_text(self, text, role))

        if hasattr(self.bus, "heartbeat"):
            def beat():
                while not self._stop.wait(30):
                    try:
                        self.bus.heartbeat()
                    except Exception:
                        log.warning("heartbeat failed", exc_info=True)
            threading.Thread(target=beat, daemon=True, name="heartbeat").start()

        def loop():
            while not self._stop.is_set():
                try:
                    self.monitor_once()
                except Exception:
                    log.exception("monitor loop error")
                self._stop.wait(max(1.0, self.cfg.monitor_period_s / self.cfg.time_scale))

        threading.Thread(target=loop, daemon=True, name="monitor").start()

    def stop(self) -> None:
        self._stop.set()


try:  # request bodies for the HTTP API (module level so FastAPI can resolve them)
    from pydantic import BaseModel

    class Goal(BaseModel):
        goal: str

    class Decision(BaseModel):
        approve: bool
        by: str = "dashboard"

    class FlockEntry(BaseModel):
        kind: str
        value: float = 1
        section: str | None = None
        day: str | None = None
        unit: str | None = None
        note: str | None = None
        flock: str = "current"
        source: str = "dashboard"
        weights: list[float] | None = None     # kind "weight": each bird of the sample, in grams
        client_id: str | None = None           # made by the phone: the same entry sent twice is stored once

    class HouseIn(BaseModel):
        profile: dict

    class Done(BaseModel):
        note: str | None = None
        by: str = "worker"
except ImportError:  # pragma: no cover - pydantic comes with fastapi
    pass


def create_api(gw: Gateway):
    from fastapi import Depends, FastAPI, Header, HTTPException

    api = FastAPI(title="FlockGuard gateway")

    @api.middleware("http")
    async def note_viewer(request, call_next):
        # The dashboard and the 3D page add X-FG-Viewer through their proxies; scripts don't.
        if request.headers.get("x-fg-viewer"):
            gw.saw_viewer()
        return await call_next(request)

    @api.get("/agent")
    def agent_status():
        return {"configured": gw.agent is not None, "needs_viewer": gw.cfg.agent_needs_viewer,
                "watched": gw.watched(), "viewer_window_s": gw.cfg.viewer_window_s,
                # wall-clock seconds since a dashboard or 3D page last asked (the twin's viewer uses it
                # to put an unwatched house back to x1)
                "viewer_idle_s": round(time.time() - gw._last_viewer)}

    def need_token(x_fg_token: str | None = Header(default=None)):
        if gw.cfg.api_token and x_fg_token != gw.cfg.api_token:
            raise HTTPException(401, "missing or wrong X-FG-Token")

    @api.get("/readings")
    def readings():
        return {s: gw.latest(s) for s in gw.cfg.sections}

    @api.get("/readings/{section}")
    def history(section: str, hours: float = 6):
        return gw.db.history(section, hours)

    @api.post("/goals", dependencies=[Depends(need_token)])
    def goal(g: Goal):
        text = (g.goal or "").strip()
        # an empty goal used to run the agent anyway (tokens and actions for nothing); a huge one
        # would only cost tokens (found trying unexpected inputs, 14 Dec)
        if not text:
            raise HTTPException(422, "الهدف فارغ: اكتب ما تريده من الوكيل، مثلاً «قيّم حالة العنبر».")
        if len(text) > MAX_GOAL_CHARS:
            raise HTTPException(422, f"الهدف طويل جداً ({len(text)} حرف، الحد {MAX_GOAL_CHARS}). اختصره.")
        return gw.run_goal(text)

    @api.get("/actions")
    def actions():
        """Each worker item (a worker task, or a command for a device this house works by hand) carries
        todo (still open), task_ar (what to do) and confirmed_at."""
        out = []
        for a in strip_pages(gw.db.actions()):   # older texts may cite pages
            worker = a["device"] in WORKER_DEVICES and a["status"] == "done"
            if a["status"] == "assigned" or worker or a.get("confirmed_at"):
                try:
                    d = json.loads(a.get("detail") or "{}")
                except ValueError:
                    d = {}
                a["task_ar"] = d.get("task_ar") or (str(d.get("value") or "") if worker else None)
                a["todo"] = a["status"] == "assigned" or (worker and not a.get("confirmed_at"))
            out.append(a)
        return out

    @api.post("/actions/{action_id}/done", dependencies=[Depends(need_token)])
    def action_done(action_id: int, d: Done | None = None):
        d = d or Done()
        out = gw.runner.confirm(action_id, by=d.by if d.by in ("worker", "owner") else "worker", note=d.note)
        if not out["ok"]:
            raise HTTPException(out["code"], out["message"])
        return {"id": action_id, "status": "done"}

    @api.get("/impact")
    def impact(days: int = 14):
        """The impact measures per day for the dashboard's «الأثر» page (only what was measured or entered)."""
        return report.impact(gw, days)

    @api.get("/health")
    def health():
        """Gateway, device bus, readings, weather, language model: working or not (the dashboard's strip)."""
        return gw.health()

    @api.post("/demo/reset", dependencies=[Depends(need_token)])
    def demo_reset():
        if not gw.cfg.demo:
            raise HTTPException(404, "إعادة العرض متاحة في المحاكاة فقط")
        return gw.demo_reset()

    @api.get("/house")
    def house_get():
        """The owner's house profile (setup wizard). configured=false until the owner saves it once."""
        p = dict(gw.profile)
        return {"configured": p.pop("configured", False), "sections": gw._sections(), "profile": p,
                "summary_ar": house.summary_ar(p)}

    @api.post("/house", dependencies=[Depends(need_token)])
    def house_post(h: HouseIn):
        try:
            gw.save_profile(h.profile)
        except house.ProfileError as e:
            raise HTTPException(422, e.ar)
        return house_get()

    @api.get("/approvals")
    def approvals(status: str | None = None):
        """Each approval carries its action, so a client never needs /actions to show it."""
        out = []
        for ap in gw.db.approvals(status):
            act = gw.db.get_action(ap["action_id"]) or {}
            a = act.get("action", {})
            out.append({**ap, "action": {"section": act.get("section"), "device": act.get("device"),
                                         "value": a.get("value"), "reason": a.get("reason", ""),
                                         "expected_effect": a.get("expected_effect", ""),
                                         "category": act.get("category"), "status": act.get("status")}})
        return out

    @api.post("/approvals/{approval_id}", dependencies=[Depends(need_token)])
    def decide(approval_id: int, d: Decision):
        out = gw.runner.decide(approval_id, d.approve, d.by)
        if not out["ok"]:
            raise HTTPException(409, out["message"])
        return out

    @api.get("/events")
    def events(hours: float = 24, kind: str | None = None):
        return strip_pages(gw.db.events(hours, kind))   # older texts may cite pages

    @api.get("/db")
    def db_status():
        """Schema version, journal mode, size, row counts, last backup, device state."""
        return {**gw.db.status(), "device_state": gw.db.device_state_rows()}

    @api.get("/report")
    def daily(store: bool = True, hours: float = 24):
        """Build the daily report now (the same one sent to Telegram each morning).
        store=false: don't log it as an event (the dashboard's live view)."""
        return report.daily_report(gw, hours=max(1.0, min(hours, 168.0)), store=store)

    @api.get("/flock")
    def flock_summary():
        """The flock log: deaths, night visits, fuel and electricity entered by people (impact measures)."""
        return flock_log.summary(gw)

    @api.post("/flock/entries", dependencies=[Depends(need_token)])
    def flock_add(e: FlockEntry):
        try:
            return flock_log.add(gw, e.kind, e.value, e.source, section=e.section, day=e.day,
                                 unit=e.unit, note=e.note, flock=e.flock, weights=e.weights,
                                 client_id=e.client_id)
        except flock_log.FlockLogError as err:
            raise HTTPException(422, str(err))

    @api.post("/flock/entries/{entry_id}/delete", dependencies=[Depends(need_token)])
    def flock_delete(entry_id: int):
        if not gw.db.delete_flock_entry(entry_id):
            raise HTTPException(404, "القيد غير موجود أو حُذف من قبل")
        return {"ok": True, "summary": flock_log.summary(gw)}

    @api.get("/weather")
    def weather_forecast(hours: int = 72):
        """The outside forecast the agent uses (Open-Meteo, or the fixed weather of a demo)."""
        res = gw.tools.t_get_weather_forecast(max(1, min(int(hours), 72)))
        if "error" in res:
            raise HTTPException(503, res["error"])
        w = gw.tools.weather
        source = "open-meteo" if isinstance(w, OpenMeteo) else "fixed" if isinstance(w, FixedWeather) else "simulation"
        # the demo wraps Open-Meteo (sim/twin --real-weather) and marks its rows; label it by what it returned
        if any(h.get("source") == "Open-Meteo" for h in res.get("hours", [])):
            source = "open-meteo"
        return {"source": source, **res}

    @api.get("/llm/usage")
    def usage(hours: float = 24):
        """Tokens (and cost, if prices are set) used by the agent."""
        return report.llm_usage(gw, hours)

    @api.get("/guidance")
    def guidance(age: float | None = None):
        """The targets and limits for the flock's age; ?age=N shows another age (no owner override)."""
        if age is not None:
            if not 0 <= age <= 56:
                raise HTTPException(422, "العمر بين 0 و56 يوماً")
            return {**ref.guidance(age, None), "preview": True,
                    "tank_capacity_l": gw.cfg.tank_capacity_l, "tank_low_fraction": gw.cfg.tank_low_fraction}
        return {**ref.guidance(gw.age_days(), gw.target_override()),
                "tank_capacity_l": gw.cfg.tank_capacity_l, "tank_low_fraction": gw.cfg.tank_low_fraction}

    @api.get("/water")
    def water(section: str | None = None):
        if section is not None:
            if section not in gw.cfg.sections:
                raise HTTPException(404, f"unknown section {section}")
            return gw.tools.water_today(section)
        return {s: gw.tools.water_today(s) for s in gw.cfg.sections}

    return api
