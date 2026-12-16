"""Fixes from an evaluation with 25 new judge-style inputs on the 3D house (15 Dec, real agent):
- «شو عملت اليوم؟» and «ليش شغلت الرذاذ؟» were answered by guessing from the readings: the agent had
  no tool that reads its own actions. get_recent_actions reads them from the database;
- «مرحبا» closed every curtain and sent worker tasks: greetings and questions get an answer, not actions;
- with Telegram off (the simulation, the judge's run) it still said «وصلك طلب على تيليغرام»: the
  approvals channel now comes from the gateway's notifier;
- the same worker task was sent once per section, filling the 6-an-hour limit of section 1.
The prompt rules are checked as text here; the behaviour was checked again with the real agent."""
from flockguard.agent import SYSTEM_PROMPT, ScriptedLLM

from test_gateway import make_gw


def test_recent_actions_lists_what_was_done_and_refused():
    gw = make_gw(llm=ScriptedLLM([{"content": "x"}]), age=7)
    gw.runner.propose({"section": "1", "device": "fan", "value": 40, "reason": "تهوية"})
    gw.runner.propose({"section": "1", "device": "mist", "value": 400, "reason": "رطوبة"})    # over the 300 s limit
    gw.run_goal("شو الوضع؟")
    out = gw.tools.call("get_recent_actions", {"hours": 2})
    devices = {(a["device"], a["status"]) for a in out["actions"]}
    assert ("fan", "done") in devices
    assert any(d == "mist" and st == "rejected_by_rules" for d, st in devices)
    assert out["count_by_status"].get("done", 0) >= 1
    assert out["recent_goals"][0]["goal"] == "شو الوضع؟" and out["recent_goals"][0]["source"] == "owner"
    assert all(a["section"] == "1" for a in gw.tools.call("get_recent_actions", {"section": "1"})["actions"])
    assert "get_recent_actions" in [s["function"]["name"] for s in gw.tools.schemas]


def test_recent_actions_on_an_empty_house_says_so():
    gw = make_gw()
    out = gw.tools.call("get_recent_actions", {})
    assert out["actions"] == [] and "instead of guessing" in out["note"]


def test_approvals_channel_follows_the_notifier():
    gw = make_gw(llm=ScriptedLLM([{"content": "تمام"}]))       # ConsoleNotifier: Telegram is off
    assert gw.tools.telegram is False
    propose = next(s for s in gw.tools.schemas if s["function"]["name"] == "propose_action")["function"]["description"]
    assert "approvals page (Telegram is off here)" in propose and "on Telegram," not in propose
    seen = []
    real = gw.agent.llm.chat
    gw.agent.llm.chat = lambda messages, tools: seen.append(messages[1]["content"]) or real(messages, tools)
    gw.run_goal("مرحبا")
    assert "Telegram is off here" in seen[0]
    gw.tools.telegram = True
    propose = next(s for s in gw.tools.schemas if s["function"]["name"] == "propose_action")["function"]["description"]
    assert "on Telegram or the dashboard" in propose


def test_prompt_rules_from_the_evaluation():
    assert "A greeting, thanks or a question" in SYSTEM_PROMPT and "get_recent_actions" in SYSTEM_PROMPT
    assert "not one per section" in SYSTEM_PROMPT
    assert "first line says what you did or decided" in SYSTEM_PROMPT
    assert "do not act on another section or device in its place" in SYSTEM_PROMPT   # «افتح ستارة القسم 5»
