"""The agent: receives a GOAL (not a question), plans its own steps by calling
tools, and stops when the goal is handled.  Uses any OpenAI-compatible chat API
with tool calling (DeepSeek by default)."""
from __future__ import annotations

import datetime as dt
import json
import logging
from typing import Protocol

from .plain import no_pages, strip_pages
from .db import DB
from .step_text import action_details, found_ar
from .tools import Toolbox

log = logging.getLogger("flockguard.agent")

SYSTEM_PROMPT = """You are FlockGuard, an AI agent that manages the climate of small open-sided broiler houses.
You receive GOALS from the farm owner (often in Levantine/Jordanian Arabic) or from the monitoring loop.
Work like this:
1. Decide yourself which information you need and call the tools in the order you choose.
2. Always check data quality first (ok=false or missing data = do not move equipment; ask a worker to check the sensor).
   Ask a worker to check a sensor ONLY when ok=false, readings are missing, or two readings contradict each
   other; never as a routine step, and never because a value is merely out of range.
3. Compare readings with get_guidance limits for the flock age; use the weather forecast when outside air matters
   (open curtains only when outside is cooler than inside).
4. Act with propose_action. The rules engine decides the category: A runs now, B runs if pre-checks pass,
   C waits for the owner's approval, REJECT means pick an alternative. Never try to work around a rejection,
   and never propose the same rejected action again in this run: if the reason says to wait, tell the owner.
5. Never diagnose diseases or prescribe medicine. Notifying the vet is a category C action.
   Changing the flock's target temperature (set_target_temp) is also category C.
6. For a new flock, plan the preparation from new_flock_checklist in get_guidance: always propose
   set_target_temp with the chick target from the checklist (30 °C for whole-house brooding; category C, the
   owner approves it), plan the pre-heating time from the forecast, and send the checklist as worker tasks.
   For a drop in water intake, turn water_drop_checks into specific worker tasks.  Judge water only when
   get_history says water_judgement "judged"; otherwise say there is not enough data yet.
   When someone reports what the birds are doing (crowding, huddling, panting, noise), read chick_behaviour in
   get_guidance and act on it: the handbook calls behaviour a better guide than the sensors' average.
   These come from the Aviagen handbook; keep their page numbers in your report.
7. Finish with write_report when you acted or found a problem: what you found, what you did, and why (cite numbers).
8. A greeting, thanks or a question (what is the temperature, what did you do, why did you do X) gets an
   answer, not actions: do not move equipment or send worker tasks for it (the monitoring loop handles
   readings that are only out of the ideal range); act only if a reading is dangerous right now, and say so. For what was done or why, call get_recent_actions and answer
   from it; never guess past actions from the readings.
   For dead birds (نفوق) call get_flock_log: the dashboard and Telegram entries are there; never say there is
   no mortality record without calling it.
9. A worker task for the whole house is one task (on the section most concerned), not one per section:
   the rules allow 6 worker tasks per section an hour. If a task is refused for that limit, put it in your
   answer for the owner to pass on.
10. Approvals: tell the owner where to decide exactly as the context line says; do not name Telegram when
   it says Telegram is off.
11. If the goal names a section, device or thing this house does not have, say so and ask which one is
   meant; do not act on another section or device in its place.
12. Stoves: change a stove ONE level per action (bigger jumps up are refused unless the state is critical);
   the house needs minutes to react. The gateway also holds the target by itself (hold_step: one stove
   level at a time toward the target), so do not fight it: use the windows, mist and worker tasks for
   the rest, and say so when the stove is already being stepped.
13. Too-humid air in the cold (RH above the limit for the age) is handled by the gateway itself (humidity
   purge: it lifts the stove a little to store heat, then opens the windows briefly). Do not send worker
   tasks or move the stove or windows for humidity alone; say the purge is handling it.
   In the cold (outside at or below 12 °C) never open the windows wide for humid air or ammonia below its
   limit: ammonia under the limit is not an emergency, and a wide opening chills young chicks. Open more
   only when ammonia or CO2 is at or above its limit, and then in small steps (at most +20 % at a time).
14. Keep it short. The reason of propose_action is one or two short sentences with the key numbers. A worker
   task is ONE short instruction (at most 2 lines): what to do and where, not a checklist of questions.
15. The "[This house: ...]" line is the owner's own description of the farm: follow it. A device done BY
   HAND there: propose_action for it as usual; the result says "assigned" (a task the worker was given).
   Say the worker was asked, never that it was done, and don't repeat it while it is open. Never propose a
   device the house doesn't have; use what it has (or a worker_task) instead.
Never cite handbook page, table or figure numbers (no "ص 33", "p. 33", "Table 6.1") in anything you write: they mean nothing to the worker.
Reply to the owner in short formal Arabic (فصحى; never Syrian or other dialect words such as لازم، مش، هلق، بس، عم): the first line says what you did or decided, then at most 6 short lines.  Everything people read is Arabic too: the reason and
expected_effect of propose_action (shown in the owner's approval request), worker tasks, messages to
the vet and alerts.  Tool results stay in English for you."""


READ_TOOLS = {"get_readings", "get_history", "get_guidance", "get_weather_forecast", "get_recent_actions",
              "get_flock_log"}


class LLM(Protocol):
    def chat(self, messages: list[dict], tools: list[dict]) -> dict: ...


class OpenAICompatLLM:
    def __init__(self, base_url: str, api_key: str, model: str):
        from openai import OpenAI

        # A weak network must not freeze a run for the library's default 10 minutes: 60 s a call, one retry.
        self.client = OpenAI(base_url=base_url, api_key=api_key, timeout=60.0, max_retries=1)
        self.model = model

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        r = self.client.chat.completions.create(model=self.model, messages=messages, temperature=0,
                                                **({"tools": tools} if tools else {}))
        m = r.choices[0].message
        u = getattr(r, "usage", None)
        return {
            "usage": {"prompt_tokens": getattr(u, "prompt_tokens", 0) or 0,
                      "completion_tokens": getattr(u, "completion_tokens", 0) or 0,
                      "cached_tokens": getattr(u, "prompt_cache_hit_tokens", 0) or 0} if u else None,
            "content": m.content or "",
            "tool_calls": [{"id": tc.id, "name": tc.function.name, "arguments": tc.function.arguments}
                           for tc in (m.tool_calls or [])],
        }


class Agent:
    def __init__(self, llm: LLM, tools: Toolbox, db: DB, max_steps: int = 12):
        self.llm, self.tools, self.db, self.max_steps = llm, tools, db, max_steps

    def run(self, goal: str, source: str = "owner") -> dict:
        self.db.log("goal_received", None, goal=goal, source=source)
        now = dt.datetime.now()
        context = (f"[Gateway context — local time {now:%A %Y-%m-%d %H:%M}; "
                   f"flock age {self.tools.age():.0f} days]\n")
        if getattr(self.tools, "telegram", True):
            context += "[Approvals and alerts: Telegram and the dashboard]\n"
        else:
            context += "[Approvals: the dashboard's approvals page (Telegram is off here)]\n"
        house = getattr(self.tools, "house", None)
        if house:
            context += "[This house: " + " ".join(house) + "]\n"
        messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT},
                                {"role": "user", "content": context + goal}]
        trace: list[dict] = []
        rejected: dict[tuple, dict] = {}            # (section, device, value) -> the rules' answer, this run only
        # Repeat guards (16 Dec, goal 3 on the public viewer: 21 steps, ~10 of them repeats): the same read twice,
        # reworded worker tasks after the hourly task limit refused one, and a second report.
        seen_reads: dict[str, int] = {}              # tool+args -> the step that read it
        tasks_full: set[str] = set()                 # sections whose worker-task limit this hour is used up
        reported = False
        for step in range(self.max_steps):
            out = self.llm.chat(messages, self.tools.schemas)
            if out.get("usage"):
                self.db.log("llm_usage", None, source=source, step=step, **out["usage"])
            calls = out.get("tool_calls") or []
            if not calls:
                answer = no_pages(out.get("content", "") or "")
                self.db.log("goal_finished", None, goal=goal, answer=answer, steps=step)
                return {"answer": answer, "trace": trace, "steps": step}
            messages.append({"role": "assistant", "content": out.get("content") or None,
                             "tool_calls": [{"id": c["id"], "type": "function",
                                             "function": {"name": c["name"], "arguments": c["arguments"]}}
                                            for c in calls]})
            for c in calls:
                try:
                    args = strip_pages(json.loads(c["arguments"] or "{}"))   # alerts, reasons, tasks, reports
                except json.JSONDecodeError:
                    args = {}
                key = (str(args.get("section")), str(args.get("device")), json.dumps(args.get("value"), ensure_ascii=False)) \
                    if c["name"] == "propose_action" else None
                read_key = f"{c['name']}:{json.dumps(args, sort_keys=True, ensure_ascii=False)}" \
                    if c["name"] in READ_TOOLS else None
                repeat = None
                if read_key and read_key in seen_reads:
                    repeat = {"note": f"already read at step {seen_reads[read_key] + 1} of this run with the same "
                                      f"arguments; the data is in that result above. Do not read it again."}
                elif c["name"] == "write_report" and reported:
                    repeat = {"status": "skipped", "note": "a report was already written in this run; put anything "
                                                          "new in your final answer instead"}
                elif c["name"] == "propose_action" and args.get("device") == "worker_task" \
                        and str(args.get("section")) in tasks_full:
                    repeat = {"status": "rejected_before",
                              "note": "the worker-task limit for this section this hour is already used up (refused "
                                      "earlier in this run): do not propose more worker tasks for it; list them in "
                                      "your final answer for the owner to pass on"}
                if repeat is not None:
                    # answered from memory: no new step on the page, no new rules check
                    messages.append({"role": "tool", "tool_call_id": c["id"],
                                     "content": json.dumps(repeat, ensure_ascii=False)})
                    continue
                if read_key:
                    seen_reads[read_key] = step
                reported = reported or c["name"] == "write_report"
                if c["name"] == "propose_action":       # an action changes the house: fresh readings are new data
                    seen_reads = {k: v for k, v in seen_reads.items()
                                  if not k.startswith(("get_readings:", "get_recent_actions:"))}
                if key in rejected:
                    # the same refused action again: answer from memory instead of asking the rules engine again
                    result = {"status": "rejected_before", "reasons": rejected[key].get("reasons"),
                              "note": "this exact action was already rejected in this run; do not propose it again"}
                else:
                    result = self.tools.call(c["name"], args)
                    if key and isinstance(result, dict) and result.get("status") == "rejected_by_rules":
                        rejected[key] = result
                        if args.get("device") == "worker_task" and any(
                                "worker tasks in the last hour" in str(r) for r in result.get("reasons") or []):
                            tasks_full.add(str(args.get("section")))
                trace.append({"tool": c["name"], "args": args, "result": result})
                # one event per step, so runs started by the monitor loop can be shown and reported too
                self.db.log("agent_step", None, goal=goal[:200], source=source, step=step, tool=c["name"], args=args,
                            status=result.get("status") if isinstance(result, dict) else None,
                            found_ar=found_ar(c["name"], args, result),
                            **(action_details(result) if c["name"] == "propose_action" else {}))
                messages.append({"role": "tool", "tool_call_id": c["id"],
                                 "content": json.dumps(result, ensure_ascii=False, default=str)})
        # Out of steps: one last call with no tools, so the owner still gets a real answer.
        self.db.log("goal_step_limit", None, goal=goal)
        messages.append({"role": "user", "content": "Step limit reached. Do not call any tool. Write your final short "
                                                    "Arabic answer to the owner now: what you found, what you did, "
                                                    "what the rules refused and what is still open."})
        answer = ""
        try:
            out = self.llm.chat(messages, [])
            if out.get("usage"):
                self.db.log("llm_usage", None, source=source, step=self.max_steps, **out["usage"])
            answer = no_pages((out.get("content") or "").strip())
        except Exception:
            log.exception("final answer after the step limit failed")
        answer = answer or "توقفت بعد الحد الأقصى من الخطوات؛ راجع السجل."
        self.db.log("goal_finished", None, goal=goal, answer=answer, steps=self.max_steps, step_limit=True)
        return {"answer": answer, "trace": trace, "steps": self.max_steps}


class ScriptedLLM:
    """Deterministic stand-in for tests/offline demos: replays a list of turns.
    Each turn is either {"tool_calls":[(name, args), ...]} or {"content": "..."}."""

    def __init__(self, turns: list[dict]):
        self.turns = list(turns)
        self.seen: list[list[dict]] = []
        self._n = 0

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        self.seen.append(messages)
        if not self.turns:
            return {"content": "done", "tool_calls": []}
        t = self.turns.pop(0)
        calls = []
        for name, args in t.get("tool_calls", []):
            self._n += 1
            calls.append({"id": f"call_{self._n}", "name": name, "arguments": json.dumps(args)})
        return {"content": t.get("content", ""), "tool_calls": calls, "usage": t.get("usage")}
