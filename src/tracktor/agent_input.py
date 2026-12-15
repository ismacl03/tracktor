"""Relay questions for a live Codex turn to the paired Telegram chat."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import fcntl
import json
import os
from pathlib import Path
import secrets
import select
import shlex
import socket
import socketserver
import stat
import sys
import threading
import time

from . import __version__, agent, telegram as tg
from .config import CONF_DIR, S

SOCKET_PATH = Path(CONF_DIR) / "agent-input.sock"
MCP_NAME = "tracktor_telegram"
QUESTION_TIMEOUT = 24 * 3600
TEXT_QUESTION_FOOTER = "Reply to this message to answer in Codex."
CHOICE_QUESTION_FOOTER = "Choose an option to answer in Codex."
MAX_REQUEST = 64 * 1024


@dataclass
class AgentTurn:
    relay: "AgentInput"
    key: str
    sec: dict
    link: dict
    started: float = field(default_factory=time.monotonic)
    paused: float = 0.0
    waiting_since: float | None = None
    questions: int = 0

    def remaining(self, timeout):
        with self.relay.lock:
            now = self.waiting_since if self.waiting_since is not None else time.monotonic()
            return timeout - (now - self.started - self.paused)

    def waiting_for_input(self):
        with self.relay.lock:
            return self.waiting_since is not None

    def prompt(self, text):
        return (
            f"This prompt was sent through Tracktor. If you need the user's answer or confirmation to proceed, "
            f"call the {MCP_NAME} MCP tool ask with turn_key {self.key}. It delivers the question to the user's "
            "paired Telegram chat and returns the answer in this turn. Use explicit choices for confirmations. "
            "Keep any required Codex permission checks in place.\n\n"
            f"Message from the user:\n{text}"
        )

    def ask(self, question, choices=(), allow_text=True, *, timeout=None, peer_open=lambda: True):
        return self.relay.ask(self.key, question, choices, allow_text, timeout=timeout, peer_open=peer_open)


@dataclass
class Question:
    turn: AgentTurn
    choices: tuple
    allow_text: bool
    message_id: int | None = None
    result: str | None = None
    ready: threading.Event = field(default_factory=threading.Event)


class QuestionServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


class QuestionHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(10)
        try:
            line = self.rfile.readline(MAX_REQUEST + 1)
            if len(line) > MAX_REQUEST:
                return
            data = json.loads(line)
            if not isinstance(data, dict):
                raise ValueError
            answer = self.server.relay.ask(
                data.get("turn_key"), data.get("question"), data.get("choices", []),
                data.get("allow_text", True), peer_open=self.peer_open,
            )
            result = {"answer": answer}
        except agent.AgentError as exc:
            result = {"error": str(exc)}
        except (ValueError, OSError):
            return
        try:
            self.wfile.write(json.dumps(result).encode() + b"\n")
        except OSError:
            pass

    def peer_open(self):
        try:
            readable, _, _ = select.select([self.request], [], [], 0)
            return not readable or bool(self.request.recv(1, socket.MSG_PEEK))
        except OSError:
            return False


class AgentInput:
    """Keep live turns and Telegram questions tied to the link that started them."""

    def __init__(self):
        self.lock = threading.Lock()
        self.turns, self.pending, self.messages = {}, {}, {}
        self.server = self.listener_lock = None
        self.closed = False

    def start(self):
        SOCKET_PATH.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(SOCKET_PATH.with_suffix(".lock"), os.O_CREAT | os.O_RDWR, 0o600)
        lock = os.fdopen(fd)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if SOCKET_PATH.exists() or SOCKET_PATH.is_symlink():
                if not stat.S_ISSOCK(SOCKET_PATH.lstat().st_mode):
                    raise OSError("the Tracktor input socket path is already in use")
                SOCKET_PATH.unlink()
            self.server = QuestionServer(str(SOCKET_PATH), QuestionHandler)
            self.server.relay = self
            SOCKET_PATH.chmod(0o600)
            self.listener_lock = lock
            threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        except OSError:
            if self.server is not None:
                self.server.server_close()
                SOCKET_PATH.unlink(missing_ok=True)
                self.server = None
            lock.close()
            raise

    @contextmanager
    def turn(self, sec, link):
        turn = None
        with self.lock:
            if self.server is not None and not self.closed and link["provider"] == "codex":
                turn = AgentTurn(self, secrets.token_urlsafe(24), sec, link)
                self.turns[turn.key] = turn
        try:
            yield turn
        finally:
            if turn is not None:
                with self.lock:
                    self.turns.pop(turn.key, None)
                    for question in self.pending.values():
                        if question.turn is turn:
                            question.ready.set()

    def ask(self, key, question, choices, allow_text, *, timeout=None, peer_open=lambda: True):
        if (not isinstance(key, str) or not isinstance(question, str) or not 1 <= len(question.strip()) <= 1600
                or not isinstance(choices, (list, tuple)) or len(choices) > 8
                or any(not isinstance(choice, str) or not 1 <= len(choice.strip()) <= 100 for choice in choices)
                or type(allow_text) is not bool or not (allow_text or choices)):
            raise agent.AgentError("Tracktor needs one question and up to eight short choices.")
        with self.lock:
            turn = self.turns.get(key)
            if turn is None or self.closed or not S["tg_commands"] or not agent.is_linked(turn.link):
                raise agent.AgentError("This Telegram turn is no longer available.")
            if not turn.questions:
                turn.waiting_since = time.monotonic()
            turn.questions += 1
            entry = Question(turn, tuple(choices), allow_text)
            ref = secrets.token_urlsafe(12)
            self.pending[ref] = entry
        try:
            self.publish(ref, entry, question)
            wait = QUESTION_TIMEOUT if timeout is None else min(timeout, QUESTION_TIMEOUT)
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline:
                if entry.ready.wait(min(1, max(0, deadline - time.monotonic()))):
                    if entry.result is not None:
                        return entry.result
                    break
                if not peer_open() or not S["tg_commands"] or not agent.is_linked(turn.link):
                    break
            raise agent.AgentError("The Telegram question closed before an answer arrived.")
        finally:
            self.retire(ref, entry)

    def publish(self, ref, entry, question):
        footer = TEXT_QUESTION_FOOTER if entry.allow_text else CHOICE_QUESTION_FOOTER
        text = f"{entry.turn.link['name']}: {question.strip()}\n\n{footer}"
        params = {"chat_id": entry.turn.sec["chat"], "text": text, "disable_web_page_preview": True}
        if entry.choices:
            params["reply_markup"] = {"inline_keyboard": [
                [{"text": choice, "callback_data": f"agent-input:{ref}:{i}"}] for i, choice in enumerate(entry.choices)
            ]}
        try:
            response = tg.call(entry.turn.sec["token"], "sendMessage", params, timeout=10)
        except tg.TelegramError:
            raise agent.AgentError("Telegram could not deliver the question.") from None
        with self.lock:
            entry.message_id = response["message_id"]
            self.messages[entry.message_id] = ref

    def retire(self, ref, entry):
        with self.lock:
            self.pending.pop(ref, None)
            self.messages.pop(entry.message_id, None)
            turn = entry.turn
            turn.questions -= 1
            if not turn.questions:
                turn.paused += time.monotonic() - turn.waiting_since
                turn.waiting_since = None
        if entry.choices and entry.message_id is not None:
            try:
                tg.call(turn.sec["token"], "editMessageReplyMarkup",
                        {"chat_id": turn.sec["chat"], "message_id": entry.message_id,
                         "reply_markup": {"inline_keyboard": []}}, timeout=5)
            except tg.TelegramError:
                pass

    def answer(self, sec, ref, *, choice=None, text=None):
        with self.lock:
            entry = self.pending.get(ref)
            if (entry is None or entry.ready.is_set() or entry.turn.sec["chat"] != sec["chat"]
                    or entry.turn.sec["token"] != sec["token"] or not agent.is_linked(entry.turn.link)):
                return "This question has closed."
            if choice is not None:
                if not 0 <= choice < len(entry.choices):
                    return "Choose one of the buttons on the question."
                text = entry.choices[choice]
            elif not entry.allow_text or not text:
                return "Choose one of the buttons on the question."
            entry.result = text
            entry.ready.set()
            return "Answer sent to Codex."

    def text_reply(self, sec, message):
        source = message.get("reply_to_message") or {}
        with self.lock:
            ref = self.messages.get(source.get("message_id"))
        if ref is not None:
            return self.answer(sec, ref, text=(message.get("text") or "").strip())
        bot_id = sec["token"].partition(":")[0]
        if (str(source.get("from", {}).get("id")) == bot_id
                and (source.get("text") or "").endswith((TEXT_QUESTION_FOOTER, CHOICE_QUESTION_FOOTER))):
            return "This question has closed."
        return None

    def close(self):
        with self.lock:
            self.closed = True
            for entry in self.pending.values():
                entry.ready.set()
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            SOCKET_PATH.unlink(missing_ok=True)
            self.listener_lock.close()
            self.server = self.listener_lock = None


def _codex_questions(params, turn, waiting):
    questions = params.get("questions") or []
    if any(question.get("isSecret") for question in questions):
        raise agent.AgentError("Codex requested sensitive input. Enter it in a local Codex session.")
    auto_ms = params.get("autoResolutionMs")
    deadline = time.monotonic() + auto_ms / 1000 if isinstance(auto_ms, int) and auto_ms > 0 else None
    answers = {}
    for question in questions:
        options = question.get("options") or []
        choices = [option["label"] for option in options]
        descriptions = [f"{option['label']} — {option['description']}" for option in options
                        if option.get("description")]
        text = "\n".join([question["question"], *descriptions])
        timeout = max(0, deadline - time.monotonic()) if deadline is not None else None
        answer = turn.ask(text, choices, not choices or bool(question.get("isOther")),
                          timeout=timeout, peer_open=waiting)
        answers[question["id"]] = {"answers": [answer]}
    return {"answers": answers}


def _codex_approval(method, params, item, turn, waiting):
    reason = params.get("reason") or ""
    folder = params.get("cwd") or item.get("cwd") or params.get("grantRoot")
    permissions = params.get("permissions") or params.get("additionalPermissions")
    context = [reason, f"Folder: {folder}" if folder else "",
               f"Permissions: {json.dumps(permissions, ensure_ascii=False)}" if permissions else ""]
    if method == "item/commandExecution/requestApproval":
        command = params.get("command") or item.get("command")
        if isinstance(command, list):
            command = shlex.join(command)
        network = (params.get("networkApprovalContext") or {}).get("host")
        detail = f"Command: {command}" if command else ""
        if network:
            detail += f"\nNetwork destination: {network}"
        if not detail:
            raise agent.AgentError("Codex omitted the command or destination for this approval.")
        prompt = ["Codex requests approval to run a command.", detail, *context]
    elif method == "item/fileChange/requestApproval":
        paths = "\n".join(change["path"] for change in item.get("changes", []) if change.get("path"))
        if not paths and not folder:
            raise agent.AgentError("Codex omitted the files for this approval.")
        prompt = ["Codex requests approval to change files.", paths, *context]
    else:
        if not permissions:
            raise agent.AgentError("Codex omitted the permissions for this approval.")
        prompt = ["Codex requests permissions for this turn.", *context]

    offered = params.get("availableDecisions")
    decisions = ["accept", "decline"] if offered is None else [
        decision for decision in ("accept", "decline", "cancel") if decision in offered
    ]
    labels = {"accept": "Approve once", "decline": "Decline", "cancel": "Cancel"}
    labels = {labels[decision]: decision for decision in decisions}
    if not labels:
        raise agent.AgentError("Codex offered no one-time approval or decline for this request.")
    answer = turn.ask("\n".join(line for line in prompt if line), list(labels), False, peer_open=waiting)
    decision = labels[answer]
    if method == "item/permissions/requestApproval":
        return {"permissions": permissions if decision == "accept" else {}, "scope": "turn"}
    return {"decision": decision}


def answer_codex_request(server, request, item, turn, cancelled):
    """Translate a native reply back to the exact server request that asked for it."""
    method, params, ident = request["method"], request.get("params") or {}, request["id"]

    def waiting():
        return not cancelled.is_set()

    try:
        if not waiting():
            return
        if method == "item/tool/requestUserInput":
            result = _codex_questions(params, turn, waiting)
        elif method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval",
                        "item/permissions/requestApproval"):
            result = _codex_approval(method, params, item, turn, waiting)
        else:
            raise agent.AgentError("Tracktor cannot answer this type of Codex request.")
        response = {"id": ident, "result": result}
    except (agent.AgentError, KeyError, TypeError, ValueError) as exc:
        message = str(exc) if isinstance(exc, agent.AgentError) else "Codex sent an incomplete input request."
        response = {"id": ident, "error": {"code": -32000, "message": message}}
    if waiting():
        try:
            server.send(response)
        except agent.AgentError:
            pass


MCP_ASK_TOOL = {
    "name": "ask",
    "description": "Ask the paired user a question in Telegram and wait for the answer in this Codex turn.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "turn_key": {"type": "string", "description": "The turn key supplied with the Tracktor prompt."},
            "question": {"type": "string"},
            "choices": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
            "allow_text": {"type": "boolean", "default": True},
        },
        "required": ["turn_key", "question"],
        "additionalProperties": False,
    },
}


def _mcp_ask(arguments):
    try:
        payload = json.dumps(arguments).encode() + b"\n"
        if len(payload) > MAX_REQUEST:
            return {"error": "The question is too long."}
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(5)
            conn.connect(str(SOCKET_PATH))
            conn.sendall(payload)
            conn.settimeout(QUESTION_TIMEOUT + 60)
            with conn.makefile("rb") as stream:
                return json.loads(stream.readline(MAX_REQUEST))
    except (OSError, ValueError):
        return {"error": "The Tracktor question relay is unavailable."}


def serve_mcp():
    """Serve the local ask tool using MCP's newline-delimited stdio transport."""
    write_lock = threading.Lock()

    def respond(ident, **body):
        with write_lock:
            print(json.dumps({"jsonrpc": "2.0", "id": ident, **body}), flush=True)

    def ask(ident, arguments):
        reply = _mcp_ask(arguments)
        value = reply.get("answer") or reply.get("error")
        respond(ident, result={"content": [{"type": "text", "text": value}], "isError": "error" in reply})

    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict) or "id" not in msg:
            continue
        ident, method, params = msg["id"], msg.get("method"), msg.get("params") or {}
        if method == "initialize":
            respond(ident, result={"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                                   "serverInfo": {"name": MCP_NAME, "version": __version__}})
        elif method == "tools/list":
            respond(ident, result={"tools": [MCP_ASK_TOOL]})
        elif method == "tools/call" and params.get("name") == "ask":
            threading.Thread(target=ask, args=(ident, params.get("arguments") or {}), daemon=True).start()
        elif method == "ping":
            respond(ident, result={})
        else:
            respond(ident, error={"code": -32601, "message": "Method not found"})
