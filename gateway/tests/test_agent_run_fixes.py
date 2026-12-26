import json
"""Agent-run fixes found with the real agent on the simulation (14 Dec), on a goal it had not seen:
«المازوت غالي هالأسبوع، بدي أوفّر بالتدفئة…»
- it switched a 7-day house's heater off below the target: the rules now refuse that;
- it proposed the same refused curtain change 4 times: a repeat is answered from memory;
- it ran out of steps and the owner got no answer: one last call without tools writes it."""
from flockguard.agent import ScriptedLLM
from flockguard.safety import Context, classify

from test_gateway import make_gw


def test_heater_off_below_target_is_refused():
    v = classify({"device": "heater", "value": 0}, Context(reading={"temp": 25.3, "ok": True}, age_days=7, target_temp=26.7))
    assert v.category == "REJECT" and any("المستهدف" in r for r in v.reasons_ar)


def test_heater_off_above_target_still_runs():
    v = classify({"device": "heater", "value": 0}, Context(reading={"temp": 28.0, "ok": True}, age_days=7, target_temp=26.7))
    assert v.category == "A"


def _cold_gw(llm):
    gw = make_gw(llm=llm, outside=12.0, age=7)
    gw.latest = lambda s: {"temp": 25.3, "rh": 46, "co2": 600, "nh3": 3, "ok": True,
                           "devices": '{"heater": 1, "curtain": 25, "fan": 0}'}
    return gw


def test_same_refused_action_is_not_sent_to_the_rules_twice():
    off = ("propose_action", {"section": "1", "device": "heater", "value": 0, "reason": "توفير"})
    gw = _cold_gw(ScriptedLLM([{"tool_calls": [off]}, {"tool_calls": [off]}, {"content": "ما طفّيت التدفئة."}]))
    calls = []
    real = gw.agent.tools.call
    gw.agent.tools.call = lambda name, args: calls.append(name) or real(name, args)
    out = gw.run_goal("وفّر بالتدفئة")
    statuses = [s["result"].get("status") for s in out["trace"]]
    assert statuses == ["rejected_by_rules", "rejected_before"]
    assert calls == ["propose_action"]                 # the second one never reached the rules engine
    assert "do not propose it again" in out["trace"][1]["result"]["note"]
    assert gw.bus.commands == [] or all(c.get("device") != "heater" for c in gw.bus.commands)


def test_step_limit_still_gives_the_owner_an_answer():
    read = ("get_readings", {})
    llm = ScriptedLLM([{"tool_calls": [read]}] * 12 + [{"content": "**الخلاصة:** القسم 1 تحت المستهدف، ما غيّرت شي."}])
    gw = _cold_gw(llm)
    out = gw.run_goal("شو الوضع؟")
    assert out["answer"].startswith("**الخلاصة:**")
    assert llm.seen[-1][-1]["role"] == "user" and "Step limit reached" in llm.seen[-1][-1]["content"]
    assert gw.db.events(kind="goal_step_limit")


def test_step_limit_falls_back_when_the_last_call_fails():
    read = ("get_readings", {})

    class Broken(ScriptedLLM):
        def chat(self, messages, tools):
            if not tools:
                raise ConnectionError("down")
            return super().chat(messages, tools)
    out = _cold_gw(Broken([{"tool_calls": [read]}] * 12)).run_goal("شو الوضع؟")
    assert "الحد الأقصى" in out["answer"]


def _tank(gw, minutes, start_l=100.0, per_min=0.05):
    import time
    gw.db._exec("DELETE FROM readings")
    t0 = time.time() - minutes * 60
    for m in range(minutes + 1):
        gw.db.add_reading("1", {"temp": 26.7, "rh": 60, "co2": 800, "nh3": 5, "tank_l": round(start_l - per_min * m, 2),
                                "ok": True}, ts=t0 + m * 60)


def test_short_tank_history_is_not_judged():
    gw = make_gw(age=7)
    _tank(gw, 40)                                          # 40 minutes: less than the 3 h needed
    h = gw.tools.t_get_history("1", 24)
    assert "water_vs_expected_low" not in h and h["water_judgement"].startswith("not judged")


def test_long_tank_history_is_judged():
    gw = make_gw(age=21)
    _tank(gw, 6 * 60, start_l=400.0, per_min=0.4)          # 6 h of steady drinking
    h = gw.tools.t_get_history("1", 24)
    assert h["water_judgement"] == "judged" and "water_vs_expected_low" in h


def test_goal2_prompt_asks_for_the_chick_target():
    from flockguard.agent import SYSTEM_PROMPT
    assert "always propose" in SYSTEM_PROMPT and "set_target_temp" in SYSTEM_PROMPT and "30 °C" in SYSTEM_PROMPT


def test_empty_or_huge_goal_is_refused_in_arabic():
    from fastapi.testclient import TestClient
    from flockguard.app import MAX_GOAL_CHARS, create_api
    gw = make_gw(llm=ScriptedLLM([{"content": "تم"}]))
    c = TestClient(create_api(gw))
    for bad in ("", "   \n "):
        r = c.post("/goals", json={"goal": bad})
        assert r.status_code == 422 and "الهدف فارغ" in r.json()["detail"]
    r = c.post("/goals", json={"goal": "ا" * (MAX_GOAL_CHARS + 1)})
    assert r.status_code == 422 and "طويل" in r.json()["detail"]
    assert not gw.db.events(kind="goal_received")          # the agent never ran
    assert c.post("/goals", json={"goal": "  شو الوضع؟  "}).json()["answer"] == "تم"


def test_open_meteo_forecast_starts_at_the_current_hour(monkeypatch):
    import httpx
    from flockguard.weather import OpenMeteo
    seen = {}

    class R:
        def raise_for_status(self): pass
        def json(self): return {"hourly": {"time": ["2026-12-14T18:00"], "temperature_2m": [9.6],
                                           "relative_humidity_2m": [83], "wind_speed_10m": [4.7], "precipitation": [0]}}
    monkeypatch.setattr(httpx, "get", lambda url, timeout, params: seen.update(params) or R())
    assert OpenMeteo(36.2, 37.16).now()["time"] == "2026-12-14T18:00"
    assert seen.get("forecast_hours") == 72 and "forecast_days" not in seen


def test_guidance_explains_chick_behaviour_with_pages():
    from flockguard import reference as ref
    from flockguard.agent import SYSTEM_PROMPT
    g = ref.guidance(7)
    lines = g["chick_behaviour"]
    assert any("crowd to the heat source" in l and "never mist" in l and "p. 33" in l for l in lines)
    assert any("pant" in l for l in lines)
    assert "chick_behaviour" in SYSTEM_PROMPT


def test_weather_endpoint_labels_open_meteo_rows_as_open_meteo():
    from fastapi.testclient import TestClient
    from flockguard.app import create_api

    class Wrapped:            # like sim/twin RealForecast: not an OpenMeteo instance, rows marked
        def now(self): return {"time": "now", "temp": 9.0, "rh": 80, "wind_kmh": 3, "rain_mm": 0}
        def forecast(self, hours=72):
            return [{**self.now(), "source": "house now"}] + [{**self.now(), "time": f"h{i}", "source": "Open-Meteo"}
                                                                 for i in range(1, hours)]
    gw = make_gw()
    gw.tools.weather = Wrapped()
    assert TestClient(create_api(gw)).get("/weather", params={"hours": 3}).json()["source"] == "open-meteo"


# -- 15 Dec house design: stove levels and a house without fans ---------------------------------
def test_stove_levels_rules():
    from flockguard.safety import Context, classify
    def c(temp, heater, **kw):
        return Context(reading={"temp": temp, "rh": 60, "co2": 1500, "nh3": 8, "ok": True}, age_days=21,
                       outside={"temp": 20, "wind_kmh": 5, "rain_mm": 0}, devices={"heater": heater, "curtain": 20},
                       target_temp=22.0, section="1", **kw)
    act = lambda v: {"section": "1", "device": "heater", "value": v, "reason": "t"}
    assert classify(act(2), c(19, 1)).category == "A"            # colder: one level up
    assert classify(act(3), c(19, 1)).category == "REJECT"       # colder: no jump of two levels (15 Dec)
    assert classify(act(3), c(15, 1)).category == "A"            # critical cold (-7 °C): a jump is allowed
    assert classify(act(0), c(25, 3)).category == "A"            # too warm: down fast is allowed
    assert classify(act(1), c(22.5, 3)).category == "REJECT"     # near target: down one level at a time
    assert classify(act(1), c(24, 3)).category == "A"            # warm: step down
    assert classify(act(2), c(24, 1)).category == "REJECT"       # warm: never up
    assert classify(act(1), c(19, 3)).category == "REJECT"       # cold: never down
    assert classify(act(0), c(19, 3)).category == "REJECT"       # cold: never off
    assert classify(act(4), c(19, 1)).category == "REJECT"       # above the top level
    assert classify(act(1.5), c(19, 1)).category == "REJECT"     # a level is a whole number
    assert classify(act(2), c(19, 1, heater_levels=1)).category == "REJECT"   # the mock-up lamp: on/off


def test_no_fans_house(monkeypatch):
    monkeypatch.setenv("FG_FAN_ROLE", "none")
    from flockguard.config import Config
    from flockguard.safety import Context, classify
    cfg = Config()
    assert any("NO fans" in f for f in cfg.house_profile())
    ctx = Context(reading={"temp": 30, "rh": 60, "co2": 1500, "nh3": 8, "ok": True}, age_days=21,
                  outside={"temp": 20, "wind_kmh": 5, "rain_mm": 0}, devices={"curtain": 20}, target_temp=22.0,
                  section="1", has_fans=False)
    v = classify({"section": "1", "device": "fan", "value": 60, "reason": "t"}, ctx)
    assert v.category == "REJECT" and "no fans" in v.reasons[0]


def test_safe_steps_open_the_windows_without_fans():
    gw = make_gw(age=21)
    gw.cfg.fan_role = "none"
    ctx = gw.context("1")
    ctx.reading = {"temp": 30.0, "rh": 60, "co2": 1500, "nh3": 8, "ok": True}
    ctx.target_temp = 22.0
    ctx.devices = {"curtain": 20, "heater": 0}
    ctx.has_fans = False
    steps = gw.runner.safe_steps("1", ctx, ["حر"], "test", "اختبار")
    devs = [s["device"] for s in steps]
    assert "fan" not in devs and "curtain" in devs
    assert [s for s in steps if s["device"] == "curtain"][0]["value"] >= 60


def test_guidance_for_another_age():
    from fastapi.testclient import TestClient
    from flockguard.app import create_api
    gw = make_gw(age=7)
    api = TestClient(create_api(gw))
    now = api.get("/guidance").json()
    old = api.get("/guidance?age=35").json()
    assert old["preview"] and old["age_days"] == 35 and old["handbook_target_temp_c"] < now["handbook_target_temp_c"]
    assert old["levels_c"]["hot_from"] == round(old["target_temp_c"] + 3, 1)
    assert api.get("/guidance?age=80").status_code == 422


def test_get_readings_shows_the_latest_confirmed_device_state():
    gw = make_gw(age=7)
    gw.bus.tick(1)
    before = json.loads(gw.tools.t_get_readings("1")["1"]["devices"] or "{}") if isinstance(
        gw.tools.t_get_readings("1")["1"].get("devices"), str) else {}
    gw.bus.send_command("1", "heater", 1)             # confirmed now, the stored reading is older
    r = gw.tools.t_get_readings("1")["1"]
    assert json.loads(r["devices"])["heater"] == 1


def test_agent_steps_are_explained_in_arabic():
    from flockguard.agent import Agent, ScriptedLLM
    gw = make_gw(age=7)
    gw.bus.tick(1)
    gw.agent = Agent(ScriptedLLM([
        {"tool_calls": [("get_readings", {"section": "1"})]},
        {"tool_calls": [("get_guidance", {})]},
        {"tool_calls": [("propose_action", {"section": "1", "device": "set_target_temp", "value": 30,
                                             "reason": "فوج جديد", "expected_effect": "دفا للصيصان"})]},
        {"content": "تم."},
    ]), gw.tools, gw.db)
    gw.run_goal("فوج جديد يصل يوم الأحد. جهّز المدجنة.")
    steps = [json.loads(e["detail"]) if isinstance(e["detail"], str) else e["detail"]
             for e in gw.db.events(1, kind="agent_step")]
    assert steps[0]["found_ar"].startswith("القسم 1:") and "°" in steps[0]["found_ar"]
    assert "عمر الفوج 7" in steps[1]["found_ar"] and "Aviagen" in steps[1]["found_ar"]
    act = steps[2]
    assert act["category"] == "C" and act["category_ar"].startswith("C") and act["approval_id"]
    assert act["rule_ar"] and all(any("؀" <= ch <= "ۿ" for ch in r) for r in act["rule_ar"])


def test_forecast_step_names_open_meteo_whatever_the_case():
    from flockguard.step_text import found_ar
    house = {"temp": 13.6, "source": "house now"}
    for src in ("Open-Meteo", "open-meteo"):       # the demo's gateway_link.py writes it with capitals
        assert "Open-Meteo (حقيقي)" in found_ar("get_weather_forecast", {}, {"hours": [house, {"temp": 5, "source": src}]})
    sim = found_ar("get_weather_forecast", {}, {"hours": [{"temp": 5, "source": "simulation (offline)"}]})
    assert "طقس المحاكاة" in sim


def test_a_worker_task_is_never_called_confirmed_by_the_device():
    from flockguard.step_text import found_ar
    done = {"status": "done"}
    assert "الجهاز" not in found_ar("propose_action", {"device": "worker_task"}, done)
    assert "الجهاز" not in found_ar("propose_action", {"device": "set_target_temp"}, done)
    assert found_ar("propose_action", {"device": "heater"}, done) == "نُفّذ وأكّده الجهاز"
