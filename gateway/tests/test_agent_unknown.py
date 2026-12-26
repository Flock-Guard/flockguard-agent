"""Questions outside the working cases (23 Dec, sim/twin/agent_unknown.py, 31 inputs with the real agent).

Reading every answer found: «سجّل 3 نفوق» was answered «سجّلت» with nothing written (the agent had no
tool for it); «اطلب علف من المورد» promised the supplier would be told (there is no such link); «بياناتي
وين بتروح؟» said nothing leaves the farm (the readings go to the AI model); Amman's weather was the farm's
forecast; the weight at day 35 came from general knowledge, not the Aviagen table; «زرق» was read as
blue; «الضو» as the stoves; «زيد شوي» raised every stove. So: log_flock_entry, get_guidance(age), and
prompt rules 20-25."""
from flockguard.agent import SYSTEM_PROMPT, ScriptedLLM
from flockguard import reference as ref

from test_gateway import make_gw


def test_owner_deaths_from_the_chat_are_written_to_the_flock_log():
    gw = make_gw(llm=ScriptedLLM([
        {"tool_calls": [("log_flock_entry", {"kind": "mortality", "count": 3, "section": "2"}),
                        ("log_flock_entry", {"kind": "mortality", "count": 3, "section": "2"})]},
        {"content": "سجّلت 3 نفوق في القسم 2."}]), age=7)
    out = gw.run_goal("سجّل 3 نفوق بالقسم 2")
    assert out["answer"].startswith("سجّلت")
    rows = [e for e in gw.tools.call("get_flock_log", {})["entries"] if e["kind"] == "mortality"]
    assert len(rows) == 1, "the same thing said twice in one run is written once"
    assert rows[0]["value"] == 3 and rows[0]["section"] == "2" and rows[0]["source"] == "assistant:owner"


def test_weight_sample_from_the_chat_uses_the_same_checks():
    gw = make_gw(age=7)
    gw.tools.goal_source = "telegram"
    ok = gw.tools.call("log_flock_entry", {"kind": "weight", "weights_g": [200, 210, 195, 220, 205]})
    assert ok["status"] == "logged"
    bad = gw.tools.call("log_flock_entry", {"kind": "weight", "weights_g": [200, 9]})
    assert "error" in bad and "غير معقول" in bad["error"]
    assert "error" in gw.tools.call("log_flock_entry", {"kind": "mortality", "count": 2, "section": "9"})
    assert "error" in gw.tools.call("log_flock_entry", {"kind": "fuel", "count": 2})


def test_the_monitor_and_the_camera_never_log_deaths():
    gw = make_gw(age=7)
    for src in ("monitor", "camera"):
        gw.tools.goal_source = src
        assert "error" in gw.tools.call("log_flock_entry", {"kind": "mortality", "count": 1, "section": "1"})
    assert not [e for e in gw.tools.call("get_flock_log", {})["entries"] if e["kind"] == "mortality"]


def test_guidance_for_another_age_reads_the_handbook_table():
    gw = make_gw(age=7)
    g = gw.tools.call("get_guidance", {"age": 35})
    assert g["body_weight_g"] == round(ref.body_weight_g(35)) == 2295     # Performance Objectives 2022, day 35
    assert "35" in g["note"]
    assert gw.tools.call("get_guidance", {})["body_weight_g"] == 211
    assert "error" in gw.tools.call("get_guidance", {"age": 70})


def test_prompt_rules_for_questions_outside_the_data():
    p = SYSTEM_PROMPT
    assert "not in the system's data" in p and "general knowledge" in p          # rule 20
    assert "Never say something was done" in p and "log_flock_entry" in p       # rule 21
    assert "without reading them in this run" in p and "«النظام»" in p
    assert "ask ONE short question" in p                                        # rule 22
    assert "زرق = droppings" in p and "the lights, not the stoves" in p          # rule 23
    assert "DeepSeek" in p and "10-22" in p                                     # rule 24
    assert "Off-topic" in p                                                     # rule 25
