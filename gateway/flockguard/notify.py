"""Messaging (Telegram Bot API) - alerts, worker tasks and approval buttons.

ConsoleNotifier is used when no Telegram token is configured (development).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from .tg_format import chunks, to_html, to_plain

log = logging.getLogger("flockguard.notify")

DecisionHandler = Callable[[int, bool, str], dict]
GoalHandler = Callable[[str], dict]
FlockHandler = Callable[[str, str], "str | None"]   # (text, "owner"|"worker") -> reply, or None if not a log message


class ConsoleNotifier:
    def __init__(self):
        self.sent: list[dict] = []

    def send(self, text: str, to: str = "owner") -> None:
        text = to_plain(text)
        self.sent.append({"to": to, "text": text})
        log.info("[%s] %s", to, text)

    def request_approval(self, approval_id: int, text: str) -> None:
        text = to_plain(text)
        self.sent.append({"to": "owner", "text": text, "approval_id": approval_id})
        log.info("[approval #%s] %s  -> POST /approvals/%s", approval_id, text, approval_id)

    def start(self, on_decision: DecisionHandler, on_goal: GoalHandler | None = None,
              on_flock: FlockHandler | None = None) -> None:
        pass  # decisions, goals and flock-log entries come through the HTTP API


class TelegramNotifier:
    """Telegram Bot API.

    - The owner gets alerts, reports and Approve/Reject buttons.  Only the
      owner's account can approve (proposal: approvals from the owner only).
    - Worker tasks go to a separate worker chat (FG_WORKER_CHAT_ID); without
      one they go to the owner.
    - Flock-log messages («نفوق 3», «زيارة», «وقود 20 لتر مازوت», «كهرباء 150», «سجل»)
      from the owner, and «نفوق N» from the worker chat, go to the flock log.
    - Any other text the owner sends is a goal for the agent; the answer comes back
      to the same chat.
    - /start replies with the sender's chat id, to fill in .env during setup.
    """

    def __init__(self, token: str, owner_chat_id: str, worker_chat_id: str | None = None):
        import httpx

        self.api = f"https://api.telegram.org/bot{token}"
        self.owner = str(owner_chat_id)
        self.worker = str(worker_chat_id) if worker_chat_id else self.owner
        self.http = httpx.Client(timeout=40)
        self._offset = 0
        self._thread: threading.Thread | None = None
        self._approval_msgs: dict[int, int] = {}   # approval id -> message id
        self._approval_text: dict[int, str] = {}   # approval id -> the request as sent (to re-show it formatted)

    def _post(self, method: str, **payload) -> dict:
        r = self.http.post(f"{self.api}/{method}", json=payload)
        r.raise_for_status()
        return r.json()

    def _say(self, method: str, text: str, **payload) -> dict:
        """Send with Telegram's HTML formatting; if Telegram refuses it, the same text plain."""
        try:
            return self._post(method, text=to_html(text), parse_mode="HTML", **payload)
        except Exception as e:
            if "400" not in str(e):
                raise
            log.warning("telegram refused the formatting, sending plain text: %s", e)
            return self._post(method, text=to_plain(text), **payload)

    def send(self, text: str, to: str = "owner") -> None:
        chat = self.worker if to == "worker" else self.owner
        for part in chunks(text):                     # Telegram limit is 4096 characters
            self._say("sendMessage", part, chat_id=chat)

    def request_approval(self, approval_id: int, text: str) -> None:
        kb = {"inline_keyboard": [[
            {"text": "✅ موافقة", "callback_data": f"approve:{approval_id}"},
            {"text": "❌ رفض", "callback_data": f"reject:{approval_id}"},
        ]]}
        res = self._say("sendMessage", text, chat_id=self.owner, reply_markup=kb)
        self._approval_msgs[approval_id] = res.get("result", {}).get("message_id")
        self._approval_text[approval_id] = text

    # -- incoming updates -------------------------------------------------------
    def handle_update(self, upd: dict, on_decision: DecisionHandler, on_goal: GoalHandler | None,
                      on_flock: FlockHandler | None = None) -> None:
        cq = upd.get("callback_query")
        if cq:
            self._on_callback(cq, on_decision)
            return
        msg = upd.get("message") or {}
        text = (msg.get("text") or "").strip()
        if not text:
            return
        chat, who = str(msg["chat"]["id"]), str(msg.get("from", {}).get("id"))
        if text.startswith("/start"):
            self._post("sendMessage", chat_id=chat, text=f"معرّف هذه المحادثة: {chat}")
            return
        role = "owner" if (who == self.owner and chat == self.owner) else "worker" if chat == self.worker else None
        if role and on_flock:
            reply = on_flock(text, role)
            if reply:
                self._say("sendMessage", reply, chat_id=chat)
                return
        if role != "owner":
            return                                       # goals only from the owner's own chat
        if on_goal is None:
            return
        threading.Thread(target=self._run_goal, args=(text, on_goal), daemon=True, name="goal").start()

    def _run_goal(self, text: str, on_goal: GoalHandler) -> None:
        try:
            self._post("sendChatAction", chat_id=self.owner, action="typing")
            self.send("⏳ استلمت الهدف، وأعمل عليه الآن…")
            out = on_goal(text)
            self.send("🤖 **رد الوكيل**\n\n" + (out.get("answer") or "تم."))
        except Exception as e:
            log.exception("goal from telegram failed")
            self.send(f"⚠️ تعذّر إكمال الهدف: {e}")

    def _on_callback(self, cq: dict, on_decision: DecisionHandler) -> None:
        who = str(cq["from"]["id"])
        verb, _, aid = cq.get("data", "").partition(":")
        if who != self.owner:
            self._post("answerCallbackQuery", callback_query_id=cq["id"], text="الموافقة لصاحب المزرعة فقط.")
            return
        try:
            out = on_decision(int(aid), verb == "approve", f"telegram:{who}")
        except Exception as e:
            log.exception("approval decision failed")
            from .arabic import decision
            out = {"ok": False, "message": decision("error")}
        self._post("answerCallbackQuery", callback_query_id=cq["id"], text=out.get("message", "ok")[:190])
        m = cq.get("message") or {}
        if m.get("message_id"):                          # remove the buttons and show the result
            try:
                original = self._approval_text.get(int(aid)) or m.get("text", "")
            except ValueError:
                original = m.get("text", "")
            mark = {"approved": "✅", "rejected": "❌", "blocked": "⛔", "expired": "⌛"}.get(out.get("code"), "ℹ️")
            self._say("editMessageText", f"{original}\n\n{mark} **{out.get('message', '')}**",
                      chat_id=m["chat"]["id"], message_id=m["message_id"])

    def start(self, on_decision: DecisionHandler, on_goal: GoalHandler | None = None,
              on_flock: FlockHandler | None = None) -> None:
        def loop():
            while True:
                try:
                    res = self.http.get(f"{self.api}/getUpdates",
                                        params={"timeout": 30, "offset": self._offset}).json()
                    for upd in res.get("result", []):
                        self._offset = upd["update_id"] + 1
                        try:
                            self.handle_update(upd, on_decision, on_goal, on_flock)
                        except Exception:
                            log.exception("telegram update failed")
                except Exception as e:  # keep polling through network errors
                    log.warning("telegram polling error: %s", e)
                    time.sleep(5)

        self._thread = threading.Thread(target=loop, daemon=True, name="telegram-poll")
        self._thread.start()
