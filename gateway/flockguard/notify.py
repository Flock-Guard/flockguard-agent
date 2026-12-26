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
SEND_TIMEOUT_S = 10        # a message; the polling call waits up to 40 s
RETRY_S = 1.0
POLL_WAIT_S = 5.0

DecisionHandler = Callable[[int, bool, str], dict]
GoalHandler = Callable[[str], dict]
FlockHandler = Callable[[str, str], "str | None"]   # (text, "owner"|"worker") -> reply, or None if not a log message
CommandHandler = Callable[[str, str], "str | None"]  # ("/status", "owner"|"worker") -> reply, or None if not a command


class TelegramError(RuntimeError):
    """A Telegram call that failed. Its text never holds the bot token (httpx puts the whole address,
    token included, in its own errors: found in the server's gateway.log on 23 Dec)."""


class ConsoleNotifier:
    def __init__(self):
        self.sent: list[dict] = []

    def send(self, text: str, to: str = "owner") -> bool:
        text = to_plain(text)
        self.sent.append({"to": to, "text": text})
        log.info("[%s] %s", to, text)
        return True

    def request_approval(self, approval_id: int, text: str) -> bool:
        text = to_plain(text)
        self.sent.append({"to": "owner", "text": text, "approval_id": approval_id})
        log.info("[approval #%s] %s  -> POST /approvals/%s", approval_id, text, approval_id)
        return True

    def start(self, on_decision: DecisionHandler, on_goal: GoalHandler | None = None,
              on_flock: FlockHandler | None = None, on_command: CommandHandler | None = None) -> None:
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
    - /status and /report (tg_commands.py) answer from the gateway's data without calling the agent;
      the worker's chat gets /status only. Any other /command gets the list of commands, never the agent.
    - send() and request_approval() never raise: they return False when Telegram can't be reached, so
      the monitor's check goes on (two checks stopped halfway on a network error and a 502, 23 Dec).
    """

    def __init__(self, token: str, owner_chat_id: str, worker_chat_id: str | None = None):
        import httpx

        self._token = token
        self.api = f"https://api.telegram.org/bot{token}"
        self.owner = str(owner_chat_id)
        self.worker = str(worker_chat_id) if worker_chat_id else self.owner
        self.http = httpx.Client(timeout=40)
        self._offset = 0
        self._thread: threading.Thread | None = None
        self._approval_msgs: dict[int, int] = {}   # approval id -> message id
        self._approval_text: dict[int, str] = {}   # approval id -> the request as sent (to re-show it formatted)

    def _clean(self, e) -> str:
        """An error's text without the bot token."""
        text = str(e) or type(e).__name__
        return text.replace(self._token, "***") if self._token else text

    def _post(self, method: str, **payload) -> dict:
        """One call; tried once more when the connection or Telegram itself failed (not on a timeout: the
        message may have arrived). Raises TelegramError, without the original error (it holds the token)."""
        import httpx

        error = ""
        for attempt in range(2):
            if attempt:
                time.sleep(RETRY_S)
            try:
                r = self.http.post(f"{self.api}/{method}", json=payload, timeout=SEND_TIMEOUT_S)
            except httpx.TimeoutException as e:
                raise TelegramError(f"{method}: {self._clean(e)}") from None
            except Exception as e:                    # noqa: BLE001  no connection, reset, DNS
                error = f"{method}: {self._clean(e)}"
                continue
            if r.status_code < 400:
                return r.json()
            error = f"{method}: HTTP {r.status_code} {self._clean(r.text[:200])}"
            if r.status_code < 500:                   # refused (bad token, bad text): the same again won't help
                break
        raise TelegramError(error)

    def _say(self, method: str, text: str, **payload) -> dict:
        """Send with Telegram's HTML formatting; if Telegram refuses it, the same text plain."""
        try:
            return self._post(method, text=to_html(text), parse_mode="HTML", **payload)
        except Exception as e:
            if "400" not in str(e):
                raise
            log.warning("telegram refused the formatting, sending plain text: %s", e)
            return self._post(method, text=to_plain(text), **payload)

    def send(self, text: str, to: str = "owner") -> bool:
        """False when it could not be sent; never raises (a message must not stop the caller)."""
        chat = self.worker if to == "worker" else self.owner
        try:
            for part in chunks(text):                 # Telegram limit is 4096 characters
                self._say("sendMessage", part, chat_id=chat)
        except Exception as e:                        # noqa: BLE001
            log.warning("telegram message to the %s not sent: %s", to, self._clean(e))
            return False
        return True

    def request_approval(self, approval_id: int, text: str) -> bool:
        """False when it could not be sent; the request still waits in the dashboard."""
        kb = {"inline_keyboard": [[
            {"text": "✅ موافقة", "callback_data": f"approve:{approval_id}"},
            {"text": "❌ رفض", "callback_data": f"reject:{approval_id}"},
        ]]}
        try:
            res = self._say("sendMessage", text, chat_id=self.owner, reply_markup=kb)
        except Exception as e:                        # noqa: BLE001
            log.warning("telegram approval request #%s not sent: %s", approval_id, self._clean(e))
            return False
        self._approval_msgs[approval_id] = res.get("result", {}).get("message_id")
        self._approval_text[approval_id] = text
        return True

    # -- incoming updates -------------------------------------------------------
    def handle_update(self, upd: dict, on_decision: DecisionHandler, on_goal: GoalHandler | None,
                      on_flock: FlockHandler | None = None, on_command: CommandHandler | None = None) -> None:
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
        if text.startswith("/"):                          # commands never reach the agent (they cost nothing)
            if role and on_command:
                try:
                    reply = on_command(text, role)
                except Exception:
                    log.exception("telegram command failed")
                    reply = "⚠️ تعذّر تنفيذ الأمر الآن. جرّب بعد قليل."
                if reply:
                    self._say("sendMessage", reply, chat_id=chat)
            return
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
              on_flock: FlockHandler | None = None, on_command: CommandHandler | None = None) -> None:
        try:                                              # the menu Telegram shows next to the text box
            from .tg_commands import COMMANDS
            self._post("setMyCommands", commands=[{"command": c, "description": d} for c, d in COMMANDS])
        except Exception as e:
            log.warning("telegram setMyCommands failed: %s", self._clean(e))

        def loop():
            while True:
                try:
                    res = self.http.get(f"{self.api}/getUpdates",
                                        params={"timeout": 30, "offset": self._offset}).json()
                    if not res.get("ok", True):       # e.g. 401 after the token was changed: it answers at once,
                        raise TelegramError(f"getUpdates: {res.get('error_code')} {res.get('description')}")   # so wait
                    for upd in res.get("result", []):
                        self._offset = upd["update_id"] + 1
                        try:
                            self.handle_update(upd, on_decision, on_goal, on_flock, on_command)
                        except Exception:
                            log.exception("telegram update failed")
                except Exception as e:  # keep polling through network errors
                    log.warning("telegram polling error: %s", self._clean(e))
                    time.sleep(POLL_WAIT_S)

        self._thread = threading.Thread(target=loop, daemon=True, name="telegram-poll")
        self._thread.start()
