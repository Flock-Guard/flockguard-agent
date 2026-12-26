"""Runtime configuration, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass
class Config:
    # storage
    db_path: str = field(default_factory=lambda: _env("FG_DB_PATH", "flockguard.db"))
    # one dated copy a day (the newest 7 are kept); empty = no automatic backup
    backup_dir: str = field(default_factory=lambda: _env("FG_BACKUP_DIR", "backups"))
    # farm
    sections: list[str] = field(default_factory=lambda: _env("FG_SECTIONS", "1,2").split(","))
    flock_start_date: str = field(default_factory=lambda: _env("FG_FLOCK_START", ""))  # YYYY-MM-DD
    # birds per section, used for expected water (Aviagen feed x water:feed ratio).
    # 350 matches the simulated mock-up tank (3 L/h at day 21, ~24 °C); set the real count on a farm.
    birds_per_section: int = field(default_factory=lambda: int(_env("FG_BIRDS_PER_SECTION", "350")))
    camera_still_min: float = field(default_factory=lambda: float(_env("FG_CAMERA_STILL_MIN", "30")))
    # water tank in each section (the mock-up tank and the simulator refill at 20 L)
    tank_capacity_l: float = field(default_factory=lambda: float(_env("FG_TANK_CAPACITY_L", "20")))
    tank_low_fraction: float = field(default_factory=lambda: float(_env("FG_TANK_LOW_FRACTION", "0.25")))
    # house layout. The defaults match the simulator (each section has its own tank, heater and
    # exhaust fans); profiles/mockup.env sets them for the physical two-section mock-up.
    # FG_TANK_SECTIONS: "1:1,2" = the tank read by section 1 feeds sections 1 and 2 (water is judged on 1)
    tank_sections: str = field(default_factory=lambda: _env("FG_TANK_SECTIONS"))
    # FG_HEATER_SECTIONS: sections that have a heater, e.g. "1" (one stove); empty = every section
    heater_sections: str = field(default_factory=lambda: _env("FG_HEATER_SECTIONS"))
    # FG_FAN_ROLE: "ventilation" (exhaust fans), "mixing" (fans only stir the air; curtains ventilate)
    # or "none" (no fans at all: the windows/curtains are the only ventilation; fan commands are refused)
    fan_role: str = field(default_factory=lambda: _env("FG_FAN_ROLE", "ventilation"))
    # FG_HEATER_LEVELS: the stove's top level. 3 = levels 0 (off), 1, 2, 3 (full); 1 = on/off (the mock-up lamp)
    heater_levels: int = field(default_factory=lambda: max(1, int(_env("FG_HEATER_LEVELS", "3"))))
    # FG_SHARED_AIR: 1 = the sections share one open airspace (no dividing wall)
    shared_air: bool = field(default_factory=lambda: _env("FG_SHARED_AIR", "0") in ("1", "true", "yes"))
    # weather: "auto" (Open-Meteo with hardware or an LLM key) or "fixed" for scenario demos
    weather: str = field(default_factory=lambda: _env("FG_WEATHER", "auto"))
    fixed_weather: str = field(default_factory=lambda: _env("FG_FIXED_WEATHER", "24,10,0"))  # temp,wind_kmh,rain_mm
    latitude: float = field(default_factory=lambda: float(_env("FG_LAT", "36.20")))
    longitude: float = field(default_factory=lambda: float(_env("FG_LON", "37.16")))
    # device bus: "sim" (no hardware) or "mqtt"
    bus: str = field(default_factory=lambda: _env("FG_BUS", "sim"))
    mqtt_host: str = field(default_factory=lambda: _env("FG_MQTT_HOST", "localhost"))
    mqtt_port: int = field(default_factory=lambda: int(_env("FG_MQTT_PORT", "1883")))
    mqtt_user: str = field(default_factory=lambda: _env("FG_MQTT_USER"))
    mqtt_password: str = field(default_factory=lambda: _env("FG_MQTT_PASSWORD"))
    # language model (OpenAI-compatible endpoint; DeepSeek by default)
    llm_base_url: str = field(default_factory=lambda: _env("FG_LLM_BASE_URL", "https://api.deepseek.com"))
    llm_api_key: str = field(default_factory=lambda: _env("FG_LLM_API_KEY"))
    llm_model: str = field(default_factory=lambda: _env("FG_LLM_MODEL", "deepseek-chat"))
    # optional prices in USD per 1M tokens, only for the cost line in the report;
    # copy them from the provider's pricing page, empty = show tokens only
    llm_price_in: str = field(default_factory=lambda: _env("FG_LLM_PRICE_IN_PER_M"))
    llm_price_out: str = field(default_factory=lambda: _env("FG_LLM_PRICE_OUT_PER_M"))
    # write requests (POST /goals, POST /approvals) need header X-FG-Token when set
    api_token: str = field(default_factory=lambda: _env("FG_API_TOKEN"))
    # approvals
    telegram_token: str = field(default_factory=lambda: _env("FG_TELEGRAM_TOKEN"))
    owner_chat_id: str = field(default_factory=lambda: _env("FG_OWNER_CHAT_ID"))
    worker_chat_id: str = field(default_factory=lambda: _env("FG_WORKER_CHAT_ID"))  # empty = owner chat
    approval_timeout_min: int = field(default_factory=lambda: int(_env("FG_APPROVAL_TIMEOUT_MIN", "30")))
    # monitoring
    monitor_period_s: int = field(default_factory=lambda: int(_env("FG_MONITOR_PERIOD_S", "60")))
    report_hour: int = field(default_factory=lambda: int(_env("FG_REPORT_HOUR", "7")))   # daily report, local time
    followup_after_min: int = field(default_factory=lambda: int(_env("FG_FOLLOWUP_MIN", "15")))
    # Hold control: every check the gateway itself moves a stove ONE level toward the target when the
    # section is more than FG_HOLD_DEADBAND_C off it, at most once every FG_HOLD_STEP_MIN minutes per
    # section (the stove needs time to show its effect). Each step goes through the rules engine (A).
    hold_control: bool = field(default_factory=lambda: _env("FG_HOLD_CONTROL", "1") in ("1", "true", "yes"))
    hold_step_min: float = field(default_factory=lambda: float(_env("FG_HOLD_STEP_MIN", "10")))
    hold_deadband_c: float = field(default_factory=lambda: float(_env("FG_HOLD_DEADBAND_C", "0.5")))
    # Closing the windows when a section is cold and its air is good (23 Dec): the gateway itself closes them in
    # small steps down to FG_PURGE_CLOSE_PCT, one step every FG_HOLD_STEP_MIN, only while the ammonia is at or
    # under FG_CLOSE_NH3_PPM (a margin under the 20 ppm limit, so it doesn't undo a needed ventilation).
    cold_close: bool = field(default_factory=lambda: _env("FG_COLD_CLOSE", "1") in ("1", "true", "yes"))
    close_nh3_ppm: float = field(default_factory=lambda: float(_env("FG_CLOSE_NH3_PPM", "15")))
    # Humidity purge (16 Dec): a closed winter house gets too humid. The gateway raises the stove until the
    # house is FG_PURGE_RISE_C above the target (a heat reserve), opens the windows to FG_PURGE_OPEN_PCT, and
    # closes them again when the air is dry enough, the house cools to the target, or the time is up.
    humid_purge: bool = field(default_factory=lambda: _env("FG_HUMID_PURGE", "1") in ("1", "true", "yes"))
    purge_rise_c: float = field(default_factory=lambda: float(_env("FG_PURGE_RISE_C", "1.2")))
    purge_open_pct: float = field(default_factory=lambda: float(_env("FG_PURGE_OPEN_PCT", "25")))
    purge_close_pct: float = field(default_factory=lambda: float(_env("FG_PURGE_CLOSE_PCT", "5")))
    purge_gap_min: float = field(default_factory=lambda: float(_env("FG_PURGE_GAP_MIN", "30")))
    purge_vent_max_min: float = field(default_factory=lambda: float(_env("FG_PURGE_VENT_MAX_MIN", "20")))
    purge_heat_max_min: float = field(default_factory=lambda: float(_env("FG_PURGE_HEAT_MAX_MIN", "60")))
    # FG_TIME_SCALE: how fast the house's time runs compared with the wall clock (1 = a real farm).
    # The simulation sets it from its speed control, so the rules' waits (no reversal within 5 min,
    # the hourly limits), the follow-up wait, the hold step and the monitor period are in house time.
    time_scale: float = field(default_factory=lambda: max(1.0, float(_env("FG_TIME_SCALE", "1"))))
    # FG_AGENT_NEEDS_VIEWER=1 (the demo): the monitor calls the agent only while someone has the
    # dashboard or the 3D page open (they send X-FG-Viewer through their proxies), so an unwatched
    # demo spends no tokens. Goals typed by a person always run. The hold control, the rules and the
    # critical-state safe steps cost nothing and keep running. Off (0) on a real farm.
    agent_needs_viewer: bool = field(default_factory=lambda: _env("FG_AGENT_NEEDS_VIEWER", "0") in ("1", "true", "yes"))
    viewer_window_s: float = field(default_factory=lambda: float(_env("FG_VIEWER_WINDOW_S", "120")))
    # FG_DEMO=1 (set by the simulation's gateway_link): POST /demo/reset is allowed. Off on a real farm.
    demo: bool = field(default_factory=lambda: _env("FG_DEMO", "0") in ("1", "true", "yes"))

    # -- house layout helpers -------------------------------------------------
    def tank_map(self) -> dict[str, list[str]]:
        """{tank section: [sections it feeds]}; a section missing from every list has its own tank."""
        out: dict[str, list[str]] = {}
        for part in filter(None, (x.strip() for x in self.tank_sections.split(";"))):
            src, _, fed = part.partition(":")
            out[src.strip()] = [f.strip() for f in fed.split(",") if f.strip()] or [src.strip()]
        return out

    def heaters(self) -> list[str]:
        """Sections with a heater; empty list = every section."""
        return [x.strip() for x in self.heater_sections.split(",") if x.strip()]

    def house_profile(self) -> list[str]:
        """Short facts about this house for the agent (empty for the simulator's defaults)."""
        facts = []
        if self.shared_air:
            facts.append("The sections share one open airspace (no dividing wall), so their readings are similar: "
                         "treat a house-wide problem once, not once per section.")
        if self.fan_role == "mixing":
            facts.append("The fans only stir the air (there are no exhaust fans). To remove heat, ammonia or CO2, "
                         "open the curtains first; raise the fans to mix the air, not to ventilate.")
        if self.fan_role == "none":
            facts.append("This house has NO fans. The windows (device 'curtain', 0-100 % open) are the only "
                         "ventilation: open them to remove heat, moisture, ammonia or CO2, close them to keep heat in.")
        if self.heater_levels == 1:
            facts.append("The heater is on/off only: heater 0 = off, 1 = on.")

        elif self.heater_levels != 3:
            facts.append(f"The stoves have levels 0 (off) to {self.heater_levels} (full).")
        if self.heaters():
            facts.append(f"Only section(s) {', '.join(self.heaters())} have a heater (one stove for the house): "
                         f"send heater commands only there.")
        for src, fed in self.tank_map().items():
            if fed != [src]:
                facts.append(f"One water tank, read by section {src}, feeds sections {', '.join(fed)}: "
                             f"judge water on section {src} only.")
        return facts
