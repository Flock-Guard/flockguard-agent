"""Action runner + approval engine.

Every action the agent proposes goes through propose():
    rules engine classifies it -> A/B executes now, C waits for the owner,
    REJECT is logged and returned so the agent can pick an alternative.
"""
from __future__ import annotations

import dataclasses
import logging
import time
from typing import Callable

from . import arabic as ar
from .tg_format import bullets, steps_list
from . import reference as ref
from .db import DB
from .safety import Context, Verdict, classify

EMERGENCY_FAN_STEP = 20   # % fan increase used by the emergency rule

DEVICE_COMMANDS = {"fan", "heater", "mist", "curtain", "alarm"}   # what the ESP32 knows (contract)

ContextProvider = Callable[[str | None], Context]


log = logging.getLogger("flockguard.actions")

class ActionRunner:
    def __init__(self, db: DB, bus, notifier, ctx_provider: ContextProvider, approval_timeout_min: int = 30):
        self.db, self.bus, self.notifier = db, bus, notifier
        self.ctx_provider = ctx_provider
        self.timeout_s = approval_timeout_min * 60
        # a reminder this long before a request expires (owner's choice, 16 Dec): 10 min, or half the time
        self.remind_s = min(600, self.timeout_s // 2)
        self._reminded: set[int] = set()
        # after an expiry in a state that is not critical: callback(approval, action) that asks the agent
        # to re-assess the section (set by the gateway); None = only the notice
        self.on_expired = None

    # -- entry point used by the agent tool ---------------------------------
    def propose(self, action: dict) -> dict:
        ctx = self.ctx_provider(action.get("section"))
        if action.get("source") == "purge" and ctx is not None:   # the gateway's own humidity purge only
            ctx = dataclasses.replace(ctx, purge=True)
        v: Verdict = classify(action, ctx)
        if v.category == "REJECT":
            aid = self.db.add_action(action, "REJECT", "rejected_by_rules")
            self.db.log("action_rejected", action.get("section"), action_id=aid, reasons=v.reasons,
                        reasons_ar=v.reasons_ar)
            return {"status": "rejected_by_rules", "action_id": aid, "reasons": v.reasons,
                    "reasons_ar": v.reasons_ar, "category": "REJECT", "hint": "choose a different action"}
        if v.category in ("A", "B"):
            aid = self.db.add_action(action, v.category, "executing")
            res = self._execute(aid, action)
            res.update({"category": v.category, "reasons": v.reasons, "reasons_ar": v.reasons_ar, "checks": v.checks})
            return res
        # category C -> human approval point
        # one open request per device and section: a second run (the monitor, another goal) asking for the same
        # device again would put two cards on the owner's page (16 Dec, two «فتح الستارة إلى 25%» a minute apart)
        same = self.db._all(
            "SELECT ap.id, a.value FROM approvals ap JOIN actions a ON a.id = ap.action_id "
            "WHERE ap.status = 'pending' AND ap.expires_at > ? AND a.device = ? AND COALESCE(a.section, '') = ? "
            "ORDER BY ap.id DESC LIMIT 1",
            (time.time(), action.get("device"), str(action.get("section") or "")))
        if same:
            return {"status": "waiting_approval", "approval_id": same[0]["id"], "already_pending": True,
                    "category": "C", "reasons": v.reasons, "reasons_ar": v.reasons_ar,
                    "note": f"request #{same[0]['id']} for this device and section is already waiting for the owner "
                            f"(value {same[0]['value']}); no new request was made. Tell the owner it is waiting."}
        aid = self.db.add_action(action, "C", "waiting_approval")
        apid = self.db.add_approval(aid, time.time() + self.timeout_s)
        text = self._approval_text(action, v, apid, self.timeout_s // 60)
        self.notifier.request_approval(apid, text)
        self.db.log("approval_requested", action.get("section"), action_id=aid, approval_id=apid)
        return {"status": "waiting_approval", "action_id": aid, "approval_id": apid,
                "timeout_min": self.timeout_s // 60, "reasons": v.reasons, "reasons_ar": v.reasons_ar, "category": "C"}

    # -- approvals ------------------------------------------------------------
    def decide(self, approval_id: int, approve: bool, by: str) -> dict:
        ap = self.db.get_approval(approval_id)
        if ap is None:
            return {"ok": False, "code": "unknown", "message": ar.decision("unknown")}
        if ap["status"] != "pending":
            return self._already_decided(approval_id)
        if time.time() > ap["expires_at"]:
            self._expire(ap)
            return {"ok": False, "code": "expired", "message": ar.decision("expired")}
        act = self.db.get_action(ap["action_id"])
        if not approve:
            if not self.db.claim_approval(approval_id, "rejected", by):
                return self._already_decided(approval_id)
            self.db.set_action_status(act["id"], "rejected_by_owner")
            self.db.log("approval_rejected", act["section"], approval_id=approval_id, by=by)
            return {"ok": True, "code": "rejected", "message": ar.decision("rejected")}
        # atomic: if the dashboard, Telegram or the expiry timer got here first, stop
        if not self.db.claim_approval(approval_id, "approved", by):
            return self._already_decided(approval_id)
        # the approval may come up to 30 min later: check the rules again with
        # the conditions of now, and do not run what is no longer safe
        now = classify(act["action"], self.ctx_provider(act["section"]))
        if now.category == "REJECT":
            self.db.set_action_status(act["id"], "rejected_by_rules")
            self.db.log("approval_blocked", act["section"], approval_id=approval_id, by=by, reasons=now.reasons,
                        reasons_ar=now.reasons_ar)
            self.notifier.send(f"⛔ **لم يُنفَّذ الطلب #{approval_id}**\n"
                               f"{ar.action(act['device'], act['action'].get('value'))} · القسم {act['section']}\n\n"
                               f"وافقتَ عليه، لكن الظروف تغيّرت منذ إرساله، فلم يعد آمناً حسب القواعد الثابتة، ولم يُنفَّذ شيء.\n"
                               f"**السبب:**\n{bullets(now.reasons_ar)}", to="owner")
            return {"ok": True, "code": "blocked", "message": ar.decision("blocked"),
                    "result": {"status": "rejected_by_rules", "reasons": now.reasons, "reasons_ar": now.reasons_ar}}
        res = self._execute(act["id"], act["action"])
        self.db.log("approval_granted", act["section"], approval_id=approval_id, by=by, result=res["status"])
        return {"ok": True, "code": "approved", "message": ar.decision("approved", result=ar.status(res["status"])),
                "result": res}

    def _already_decided(self, approval_id: int) -> dict:
        now = (self.db.get_approval(approval_id) or {}).get("status", "")
        return {"ok": False, "code": "already", "status": now,
                "message": ar.decision("already", now=ar.APPROVAL_STATUS.get(now, now))}

    def expire_due(self) -> int:
        n = 0
        for ap in self.db.approvals("pending"):
            if time.time() > ap["expires_at"]:
                self._expire(ap, reassess=True); n += 1
            elif ap["expires_at"] - time.time() <= self.remind_s and ap["id"] not in self._reminded:
                self._remind(ap)
        return n

    def _remind(self, ap: dict) -> None:
        """One reminder, with the approve / reject buttons again, before the request expires."""
        self._reminded.add(ap["id"])
        act = self.db.get_action(ap["action_id"]) or {}
        left = max(1, round((ap["expires_at"] - time.time()) / 60))
        self.notifier.request_approval(ap["id"], (
            f"⏳ **تذكير: بقي {left} دقائق على الطلب #{ap['id']}**\n"
            f"{ar.action(act.get('device'), (act.get('action') or {}).get('value'))} · القسم {act.get('section')}\n"
            f"{(act.get('reason') or '')[:300]}\n\n"
            f"إن لم يصل رد فلن يُنفَّذ، وسيعيد الوكيل تقييم القسم."))
        self.db.log("approval_reminded", act.get("section"), approval_id=ap["id"], minutes_left=left)

    def _expire(self, ap: dict, reassess: bool = False) -> None:
        if not self.db.claim_approval(ap["id"], "expired", "timeout"):
            return                      # decided a moment ago by the owner: nothing to expire
        self.db.set_action_status(ap["action_id"], "expired")
        act = self.db.get_action(ap["action_id"]) or {}
        sec = act.get("section")
        self.db.log("approval_expired", sec, approval_id=ap["id"])
        # The expired action itself never runs.  In a critical state the agent
        # may only take safe, reversible steps (proposal: "Agent limits").
        ctx = self.ctx_provider(sec) if sec else None
        level, problems = ref.classify_state(ctx.reading, ctx.age_days, ctx.target_temp, lang="ar") if ctx else ("", [])
        if level != "critical":
            again = reassess and self.on_expired is not None
            self.notifier.send(f"⌛ **انتهت مهلة الطلب #{ap['id']}**\n"
                               f"{ar.action(act.get('device'), (act.get('action') or {}).get('value'))} · القسم {sec}\n"
                               f"لم يصل رد، ولم يُنفَّذ شيء." + ("\nيعيد الوكيل تقييم القسم الآن." if again else ""),
                               to="owner")
            if again:
                try:
                    self.on_expired(ap, act)
                except Exception:                            # noqa: BLE001  the monitor must go on
                    log.exception("re-assessment after expiry failed")
            return
        steps = self._emergency_steps(ap["id"], sec, ctx, problems)
        done = [f"{s['device']}={s['value']} ({s['status']})" for s in steps]
        done_ar = [f"{ar.device(s['device'])}" + ("" if s["device"] == "worker_task" else f" {ar.value(s['device'], s['value'])}")
                   + f" ({ar.status(s['status'])})" for s in steps]
        self.db.log("emergency_fallback", sec, approval_id=ap["id"], problems=problems, steps=done, steps_ar=done_ar)
        self.notifier.send(f"🚨 **حالة حرجة · القسم {sec}**\n{bullets(problems)}\n\n"
                           f"انتهت مهلة الطلب #{ap['id']} ({ar.action(act.get('device'), (act.get('action') or {}).get('value'))}) "
                           f"بلا رد، فلم يُنفَّذ.\n\n**خطوات آمنة نُفّذت:**\n{bullets(done_ar)}", to="owner")

    def _emergency_steps(self, approval_id: int, sec: str, ctx: Context, problems: list[str]) -> list[dict]:
        return self.safe_steps(sec, ctx, problems, f"emergency rule: approval #{approval_id} expired in a critical state",
                               "لم يرد المالك على طلب الموافقة")

    def safe_steps(self, sec: str, ctx: Context, problems: list[str], why: str, cause_ar: str) -> list[dict]:
        """Safe, reversible steps only: alarm, a worker task, the heater off when the house is
        above its target, and more ventilation when it is not cold. Each still goes through the
        rules engine. Used when an approval expires in a critical state, and when the agent
        cannot run in a critical state (no model, the model's service down, or a run cap)."""
        plan = [{"device": "alarm", "value": 1},
                {"device": "worker_task", "value": f"حالة حرجة في القسم {sec}: {'؛ '.join(problems)}. "
                                                    f"افحص العنبر فوراً ({cause_ar})."}]
        temp, target = (ctx.reading or {}).get("temp"), ctx.target_temp
        if temp is not None and target is not None and temp > target and float(ctx.devices.get("heater", 0) or 0) > 0:
            plan.append({"device": "heater", "value": 0})
        heat = ctx.devices.get("heater")
        if temp is not None and target is not None and temp < target - ref.TEMP_BAND and heat is not None \
                and float(heat) < ctx.heater_levels and (not ctx.heater_sections or sec in ctx.heater_sections):
            plan.append({"device": "heater", "value": int(float(heat)) + 1})     # critical cold: one level up
        if temp is not None and target is not None and temp >= target - ref.TEMP_BAND:
            hot = temp - target >= 3
            if ctx.has_fans:
                fan = float(ctx.devices.get("fan", 0))
                plan.append({"device": "fan", "value": 100 if hot else min(100, fan + EMERGENCY_FAN_STEP)})
            else:                                          # no fans: the windows are the ventilation
                cur = float(ctx.devices.get("curtain", 0) or 0)
                plan.append({"device": "curtain", "value": min(100, max(cur + EMERGENCY_FAN_STEP, 60 if hot else 0))})
        out = []
        for step in plan:
            res = self.propose({"section": sec, **step, "reason": why})
            if res.get("status") == "rejected_by_rules" and step["device"] == "fan" and step["value"] == 100:
                # maximum ventilation failed its B pre-checks: one stage up instead
                step = {"device": "fan", "value": min(100, float(ctx.devices.get("fan", 0)) + EMERGENCY_FAN_STEP)}
                res = self.propose({"section": sec, **step, "reason": why})
            out.append({**step, "status": res.get("status")})
        return out

    # -- execution ------------------------------------------------------------
    def _execute(self, action_id: int, action: dict) -> dict:
        dev, sec = action["device"], action.get("section")
        if dev in DEVICE_COMMANDS:
            sent_at = time.time()
            ack = self.bus.send_command(sec, dev, action.get("value"))
            status = "done" if ack.get("status") == "done" else f"device_{ack.get('status')}"
            self.db.set_action_status(action_id, status)
            self.db.set_action_ack(action_id, ack, sent_at)
            if isinstance(ack.get("state"), dict):          # remembered across a gateway restart
                self.db.set_device_state(sec, ack["state"], source="ack")
            self.db.log("action_executed", sec, action_id=action_id, device=dev,
                        value=action.get("value"), ack=ack)
            return {"status": status, "action_id": action_id, "ack": ack}
        if dev == "set_target_temp":
            val = None if action.get("value") == "auto" else float(action.get("value"))
            self.db.set_setting("target_temp_c", val)
            shown = "حسب الدليل" if val is None else f"{val:g} °م"
            self.notifier.send(f"🌡️ **تغيّرت الحرارة المستهدفة للفوج:** {shown}", to="owner")
            self.db.set_action_status(action_id, "done")
            self.db.log("target_changed", sec, action_id=action_id, target_temp_c=val)
            return {"status": "done", "action_id": action_id, "target_temp_c": val}
        # message-type actions
        to = "worker" if dev in ("worker_task", "feed_schedule", "isolate_section") else "owner"
        where = f" · القسم {sec}" if sec else ""
        if dev == "isolate_section":
            on = str(action.get("value")) not in ("0", "0.0", "False", "false")
            text = (f"🚧 **عزل القسم {sec}**\nافصله عن باقي العنبر وراقب الطيور فيه." if on
                    else f"🚧 **إنهاء عزل القسم {sec}**")
        else:
            title = {"worker_task": "🧑‍🌾 مهمة للعامل", "feed_schedule": "🕒 تغيير موعد العلف",
                     "notify_vet": "🩺 إبلاغ الطبيب البيطري"}.get(dev, dev)
            text = f"**{title}{where}**\n{steps_list(str(action.get('value') or ''))}"
            if dev == "worker_task" and action.get("reason"):
                text += f"\n\n**السبب:** {action.get('reason')}"
        self.notifier.send(text, to=to)
        self.db.set_action_status(action_id, "done")
        self.db.log("message_sent", sec, action_id=action_id, device=dev, to=to)
        return {"status": "done", "action_id": action_id}

    @staticmethod
    def _approval_text(action: dict, v: Verdict, apid: int, timeout_min: int) -> str:
        return (f"🟠 **طلب موافقة #{apid}**\n"
                f"**{ar.action(action['device'], action.get('value'))}** · القسم {action.get('section')}\n\n"
                f"**السبب:** {action.get('reason') or '—'}\n\n"
                f"**الأثر المتوقع:** {action.get('expected_effect') or '—'}\n\n"
                f"**لماذا يحتاج موافقتك:**\n{bullets(v.reasons_ar)}\n\n"
                f"⏳ المهلة {timeout_min} دقيقة. إذا لم ترد لن يُنفَّذ.")
