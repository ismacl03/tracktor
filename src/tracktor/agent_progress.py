"""Keep a single Telegram status message for a long agent turn."""

import threading
import time

from . import agent, telegram as tg
from .config import S
from .local import fmt_dt

SHOW_AFTER = 10
CHECK_EVERY = 2
REFRESH_EVERY = 30


class AgentProgress:
    def __init__(self, sec, link, reply_to, turn):
        self.sec, self.link, self.reply_to, self.turn = sec, link, reply_to, turn
        self.started = time.monotonic()
        self.stage = "Working"
        self.done = threading.Event()
        self.outcome = None

    def report(self, stage):
        self.stage = stage

    def finish(self, complete):
        self.outcome = ("Finished" if complete else "Turn ended with an error", time.monotonic())
        self.done.set()

    def _available(self):
        return S["tg_commands"] and agent.is_linked(self.link)

    def _stage(self):
        if self.turn is not None and self.turn.waiting_for_input():
            return "Waiting for your input"
        return self.stage

    def _text(self, stage, now):
        return f"{self.link['name']}: {stage} · {fmt_dt(now - self.started)} elapsed"

    def _edit(self, message_id, text):
        try:
            tg.call(self.sec["token"], "editMessageText",
                    {"chat_id": self.sec["chat"], "message_id": message_id, "text": text}, timeout=5)
        except tg.TelegramError:
            pass

    def run(self):
        if self.done.wait(SHOW_AFTER) or not self._available() or self.done.is_set():
            return
        stage, now = self._stage(), time.monotonic()
        text = self._text(stage, now)
        try:
            message = tg.call(self.sec["token"], "sendMessage", {
                "chat_id": self.sec["chat"], "text": text, "disable_notification": True,
                "reply_parameters": tg.reply_parameters(self.reply_to),
            }, timeout=5)
        except tg.TelegramError:
            return
        if not isinstance(message, dict) or type(message.get("message_id")) is not int:
            return
        message_id = message["message_id"]
        while not self.done.wait(CHECK_EVERY):
            if not self._available():
                return
            current, checked_at = self._stage(), time.monotonic()
            if current != stage or checked_at - now >= REFRESH_EVERY:
                updated = self._text(current, checked_at)
                if updated != text:
                    self._edit(message_id, updated)
                stage, now, text = current, checked_at, updated
        if self._available():
            self._edit(message_id, self._text(*self.outcome))
