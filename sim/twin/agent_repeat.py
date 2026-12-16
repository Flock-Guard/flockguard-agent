"""Run each proposal goal several times with the real agent and score every run.

One run of an LLM agent proves little: the same goal can go differently next time.  This script
sends each of the 3 proposal goals N times to a running stack (run_local.py --agent, the 3D house)
and checks each run against what the proposal promises:

  goal 1  assess and adjust:  reads sensors and guidance, acts or explains, answers, no loop
  goal 2  new flock Sunday:   proposes set_target_temp 30 (C, owner approval), reads the forecast,
                              sends checklist worker tasks, answers
  goal 3  water:              reads tank history; with too little data says so instead of calling a drop
every run:                    an answer (not the step-limit text), no refused action proposed twice

Any approval a run creates is rejected right after it, so nothing waits or runs.
Writes a Markdown table to out/agent-repeat-<time>.md and prints a summary.

    .venv/bin/python run_local.py --agent --worker          # in another terminal (no --telegram)
    ../../gateway/.venv/bin/python agent_repeat.py --runs 3
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
GOALS = {
    "goal1": "قيّم حالة العنبر، واضبط التدفئة والتهوية حسب الحاجة، وأرسل لي تقريراً بالتوصيات",
    "goal2": "فوج جديد يصل يوم الأحد. جهّز المدجنة.",
    "goal3": "راقب استهلاك الماء اليومي في المدجنة، وحدّد سبب انخفاضه، وأبلغني بما يلزم",
}
STEP_LIMIT_TEXT = "توقفت بعد الحد الأقصى من الخطوات"


def token() -> str:
    t = os.environ.get("FG_API_TOKEN", "")
    env = HERE.parent.parent / "gateway" / ".env"
    if not t and env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("FG_API_TOKEN="):
                t = line.split("=", 1)[1].split("#")[0].strip()
    return t


def http(api: str, method: str, path: str, body=None, tok: str = "", timeout: float = 600):
    req = urllib.request.Request(api + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"X-FG-Token": tok} if tok else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def score(goal: str, out: dict) -> dict[str, bool]:
    tr = out.get("trace") or []
    tools = [s["tool"] for s in tr]
    props = [s for s in tr if s["tool"] == "propose_action"]
    dev = lambda d: [s for s in props if s["args"].get("device") == d]
    answer = (out.get("answer") or "").strip()
    keys = [(s["args"].get("section"), s["args"].get("device"), json.dumps(s["args"].get("value")))
            for s in props if (s["result"] or {}).get("status") in ("rejected_by_rules", "rejected_before")]
    c = {"answered": bool(answer) and STEP_LIMIT_TEXT not in answer,
         "no repeated refusal": len(keys) == len(set(keys)),
         "read sensors": "get_readings" in tools}
    # the 15 Dec house: no fans (the windows ventilate) and stoves with whole levels 0..3
    c["no fan commands (house has none)"] = not dev("fan")
    c["stove levels whole 0-3"] = all(str(s["args"].get("value")).replace(".0", "") in ("0", "1", "2", "3")
                                      for s in dev("heater"))
    if goal == "goal1":
        c["read guidance"] = "get_guidance" in tools
        c["acted or reported"] = bool(props) or "write_report" in tools or "send_alert" in tools
    elif goal == "goal2":
        t = dev("set_target_temp")
        c["proposed 30 °C target"] = any(str(s["args"].get("value")).split(".")[0] in ("30", "31") for s in t)
        c["target waits for owner (C)"] = any((s["result"] or {}).get("status") == "waiting_approval" for s in t)
        c["read forecast"] = "get_weather_forecast" in tools
        c["worker tasks"] = len(dev("worker_task")) >= 1
    elif goal == "goal3":
        hist = [s["result"] for s in tr if s["tool"] == "get_history" and isinstance(s["result"], dict)]
        c["read tank history"] = bool(hist)
        judged = any(h.get("water_judgement") == "judged" for h in hist)
        if not judged:   # too little data: it must not call a drop or bother the vet
            c["no drop claimed on thin data"] = not dev("notify_vet")
    return c


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", default="http://127.0.0.1:8002")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--only", nargs="*", choices=list(GOALS), default=list(GOALS))
    a = ap.parse_args()
    tok = token()
    rows, t_start = [], time.strftime("%Y%m%d-%H%M")
    for g in a.only:
        for i in range(1, a.runs + 1):
            t0 = time.time()
            try:
                out = http(a.api, "POST", "/goals", {"goal": GOALS[g]}, tok)
            except Exception as e:                       # noqa: BLE001  (report it as a failed run)
                out = {"answer": "", "trace": [], "error": str(e)}
            secs = round(time.time() - t0)
            for ap_ in http(a.api, "GET", "/approvals?status=pending"):
                http(a.api, "POST", f"/approvals/{ap_['id']}", {"approve": False}, tok)
            c = score(g, out)
            props = [f"{s['args'].get('device')}={str(s['args'].get('value'))[:12]}→{(s['result'] or {}).get('status')}"
                     for s in out.get("trace", []) if s["tool"] == "propose_action"]
            rows.append({"goal": g, "run": i, "secs": secs, "steps": out.get("steps"), "checks": c,
                         "actions": props, "answer": (out.get("answer") or out.get("error") or "")[:400]})
            ok = sum(c.values())
            print(f"{g} run {i}: {ok}/{len(c)} checks, {secs}s, {out.get('steps')} steps"
                  + "".join(f"\n   ✗ {k}" for k, v in c.items() if not v), flush=True)
    path = HERE / "out" / f"agent-repeat-{t_start}.md"
    path.parent.mkdir(exist_ok=True)
    lines = [f"# تكرار أهداف الوكيل ({a.runs} مرات لكل هدف)", "",
             "| الهدف | المرة | الفحوص | ثواني | خطوات | ما لم ينجح |", "|---|---|---|---|---|---|"]
    for r in rows:
        bad = "، ".join(k for k, v in r["checks"].items() if not v) or "—"
        lines.append(f"| {r['goal']} | {r['run']} | {sum(r['checks'].values())}/{len(r['checks'])} | {r['secs']} "
                     f"| {r['steps']} | {bad} |")
    lines += ["", "## الإجراءات والأجوبة", ""]
    for r in rows:
        lines += [f"### {r['goal']} · المرة {r['run']}", "", "الإجراءات: " + ("، ".join(r["actions"]) or "—"), "",
                  "> " + r["answer"].replace("\n", "\n> "), ""]
    path.write_text("\n".join(lines), encoding="utf-8")
    total = sum(len(r["checks"]) for r in rows)
    passed = sum(sum(r["checks"].values()) for r in rows)
    print(f"\n{passed}/{total} checks passed over {len(rows)} runs\nreport: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
