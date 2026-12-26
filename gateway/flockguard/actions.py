"""Action runner + approval engine.

Every action the agent proposes goes through propose():
    rules engine classifies it -> A/B executes now, C waits for the owner,
    REJECT is logged and returned so the agent can pick an alternative.
"""
from __future__ import annotations

import dataclasses
import json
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
WORKER_DEVICES = {"worker_task", "feed_schedule", "isolate_section"}   # messages that ask the worker to do something


def manual_task_ar(device: str, value, section) -> str:
    """The plain Arabic instruction for a device this house works by hand."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = None
    where = f" في القسم {section}" if section else ""
    if device == "heater":
        if v is None:
            return f"اضبط الدفاية{where}."
        if v <= 0:
            return f"أطفئ الدفاية{where}."
        return f"اضبط الدفاية{where} على الدرجة {v:g} (1 = خفيفة، الأعلى = قوية)."
    if device == "curtain":
        if v is None:
            return f"اضبط الستائر{where}."
        if v <= 5:
            return f"أغلق الستائر والشبابيك{where} (اترك فتحة صغيرة للهواء)."
        return f"افتح الستائر والشبابيك{where} نحو {v:.0f}% (ربعها = 25%، نصفها = 50%)."
    if device == "fan":
        if v is not None and v <= 0:
            return f"أطفئ المراوح{where}."
        return f"شغّل المراوح{where}" + (f" بنحو {v:.0f}% (عدد المراوح الشغالة بقدر ذلك)." if v is not None else ".")
    if device == "mist":
        if v is not None and v <= 0:
            return f"أوقف الرذاذ{where}."
        return f"شغّل الرذاذ{where}" + (f" مدة {v / 60:.0f} دقيقة ثم أوقفه." if v else ".")
    if device == "alarm":
        return f"انتبه: إنذار{where}. تفقّد العنبر الآن."
    return f"{device}{where}: {value}"

ContextProvider = Callable[[str | None], Context]


log = logging.getLogger("flockguard.actions")

def urgent_task_ar(sec: str, ctx: "Context", temp, target) -> str:
    """The worker's task in a critical state: one plain instruction (what to do, where) with the
    temperature now, not the alarm text. The owner's message carries the problems and the cause."""
    r = ctx.reading or {}
    now = f" الحرارة الآن {temp:.1f} °م." if isinstance(temp, (int, float)) else ""
    vent_all = "شغّل المراوح" if ctx.has_fans else "افتح الشبابيك"
    if not r or not r.get("ok", True):
        return f"افحص الحساس في القسم {sec} وتأكد أنه موصول، وانظر إلى الطيور: هل تلهث أو تتجمّع؟ ثم اضغط «تم»."
    if temp is not None and target is not None and temp - target >= 3:
        return (f"{vent_all} في القسم {sec} كلها، "
                f"وابعد الطيور عن الزوايا.{now} ثم اضغط «تم».")
    if temp is not None and target is not None and temp < target - ref.TEMP_BAND:
        return (f"تأكد أن الدفاية في القسم {sec} تعمل، وأغلق الشبابيك "
                f"وسدّ تيارات الهواء، وقرّب الصيصان من الدفاية.{now} ثم اضغط «تم».")
    return (f"{vent_all} في القسم {sec} قليلاً لتجديد الهواء، وقلّب الفرشة المبلولة أو بدّلها.{now} "
            f"ثم اضغط «تم».")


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
        # (device, section) -> "auto" | "manual" | "none", from the owner's house profile (set by the gateway).
        # "manual": the command is a task for the worker instead of a bus command.
        self.device_mode: Callable[[str, str | None], str] = lambda device, section: "auto"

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
        temp, target = (ctx.reading or {}).get("temp"), ctx.target_temp
        plan = [{"device": "alarm", "value": 1},
                {"device": "worker_task", "value": urgent_task_ar(sec, ctx, temp, target)}]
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
        if dev in DEVICE_COMMANDS and self.device_mode(dev, sec) == "manual":
            return self._assign_manual(action_id, action)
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
        sent = self.notifier.send(text, to=to) is not False
        self.db.set_action_status(action_id, "done")
        self.db.log("message_sent", sec, action_id=action_id, device=dev, to=to, **({} if sent else {"telegram_failed": True}))
        return {"status": "done", "action_id": action_id,
                **({} if sent else {"note": "Telegram could not be reached: this is only in the dashboard, say so"})}

    def _assign_manual(self, action_id: int, action: dict) -> dict:
        """This house works the device by hand: tell the worker what to do and wait for "done"."""
        dev, sec = action["device"], action.get("section")
        open_same = self.db._all(
            "SELECT id, value FROM actions WHERE device=? AND COALESCE(section,'')=? AND status='assigned' "
            "AND id<>? ORDER BY id DESC LIMIT 1", (dev, str(sec or ""), action_id))
        if open_same:
            # the earlier task is replaced by this one: the worker only sees the latest value
            self.db.set_action_status(open_same[0]["id"], "replaced")
        task = manual_task_ar(dev, action.get("value"), sec)
        self.db._exec("UPDATE actions SET detail=json_set(detail,'$.task_ar',?) WHERE id=?", (task, action_id))
        text = f"**🧑‍🌾 مهمة للعامل · القسم {sec}**\n{task}"
        if action.get("reason"):
            text += f"\n\n**السبب:** {action.get('reason')}"
        text += "\n\nبعد التنفيذ اضغط «تمّ» في لوحة المزرعة."
        self.notifier.send(text, to="worker")
        self.db.set_action_status(action_id, "assigned")
        self.db.log("manual_assigned", sec, action_id=action_id, device=dev, value=action.get("value"), task_ar=task)
        return {"status": "assigned", "action_id": action_id, "task_ar": task,
                "note": "this device is worked by hand in this house: the worker was told and the action counts "
                        "as done only when the worker confirms it. Don't repeat it while it is open."}

    def confirm(self, action_id: int, by: str = "worker", note: str | None = None) -> dict:
        """The worker (or owner) says an open worker item is done."""
        act = self.db.get_action(action_id)
        if not act:
            return {"ok": False, "code": 404, "message": "المهمة غير موجودة"}
        dev = act["device"]
        if act["status"] == "assigned":
            if not self.db.confirm_action(action_id, "done"):
                return {"ok": False, "code": 409, "message": "أُكّدت هذه المهمة من قبل"}
            try:
                val = float(json.loads(act["value"]))
                self.db.set_device_state(act["section"], {dev: val}, source="worker")
                if hasattr(self.bus, "note_state"):
                    self.bus.note_state(act["section"], {dev: val})
            except (TypeError, ValueError):
                pass
        elif dev in WORKER_DEVICES and act["status"] == "done":
            if not self.db.confirm_action(action_id):
                return {"ok": False, "code": 409, "message": "أُكّدت هذه المهمة من قبل"}
        else:
            return {"ok": False, "code": 409, "message": "هذه ليست مهمة مفتوحة للعامل"}
        self.db.log("task_confirmed", act["section"], action_id=action_id, device=dev, by=by,
                    note=(note or "").strip()[:200] or None)
        return {"ok": True, "id": action_id, "status": "done"}

    @staticmethod
    def _approval_text(action: dict, v: Verdict, apid: int, timeout_min: int) -> str:
        return (f"🟠 **طلب موافقة #{apid}**\n"
                f"**{ar.action(action['device'], action.get('value'))}** · القسم {action.get('section')}\n\n"
                f"**السبب:** {action.get('reason') or '—'}\n\n"
                f"**الأثر المتوقع:** {action.get('expected_effect') or '—'}\n\n"
                f"**لماذا يحتاج موافقتك:**\n{bullets(v.reasons_ar)}\n\n"
                f"⏳ المهلة {timeout_min} دقيقة. إذا لم ترد لن يُنفَّذ.")
