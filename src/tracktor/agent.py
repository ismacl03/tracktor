"""Resume one locally selected Codex or Claude Code conversation from Telegram."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from . import __version__, telegram as tg
from .config import CONF_DIR

LINK_FILE = Path(CONF_DIR) / "agent.json"
PROVIDERS = {"codex": "Codex", "claude": "Claude Code"}
TURN_TIMEOUT = 3600
MAX_REPLY_BYTES = 1_000_000
CODEX_RPC_TIMEOUT = 15
CODEX_RPC_LIMIT = 20 * 1024 * 1024
MAC_CODEX = Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex")


class AgentError(Exception):
    """A message about the linked agent that can be shown to the user."""


def _lock_file(suffix):
    LINK_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(LINK_FILE.with_suffix(suffix), os.O_CREAT | os.O_RDWR, 0o600)
    return os.fdopen(fd, "r+")


def _write_link(link):
    with tempfile.NamedTemporaryFile(mode="w", dir=LINK_FILE.parent, encoding="utf-8", delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(link, f)
            f.close()
            temp.replace(LINK_FILE)
        finally:
            temp.unlink(missing_ok=True)


def _bot_key(sec):
    return hashlib.sha256(sec["token"].encode()).hexdigest() if tg.ready(sec) else None


def linked_agent(sec):
    """The selection belongs to the same bot and private chat that authorized it."""
    try:
        link = json.loads(LINK_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (isinstance(link, dict) and tg.ready(sec) and link.get("bot_key") == _bot_key(sec)
            and link.get("chat") == sec["chat"]):
        return link
    return None


def is_linked(link):
    current = linked_agent(tg.load_secret())
    return current is not None and current["created_ns"] == link["created_ns"]


def private_message(sec, message):
    chat = message.get("chat", {})
    return chat.get("type") == "private" and chat.get("id") == sec["chat"] == message.get("from", {}).get("id")


def claim_message(sec, message):
    """Record the message before execution so a restart or replay cannot send it again."""
    if not LINK_FILE.exists():
        return None, False
    with _lock_file(".lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        link = linked_agent(sec)
        if not link:
            return None, False
        message_id, sent = message.get("message_id"), message.get("date")
        if (type(message_id) is not int or type(sent) is not int or sent < link["created_ns"] // 10**9
                or message_id <= link.get("last_message", 0)):
            return link, False
        link["last_message"] = message_id
        _write_link(link)
        return link, True


def agent_main(argv):
    parser = argparse.ArgumentParser(prog="tracktor agent", description="Link an agent conversation to Telegram.")
    actions = parser.add_subparsers(dest="action", required=True)
    link_parser = actions.add_parser("link", help="Link an existing conversation from its project folder")
    link_parser.add_argument("provider", choices=PROVIDERS)
    link_parser.add_argument("session_id", help="The conversation's UUID")
    actions.add_parser("status", help="Show the linked conversation")
    actions.add_parser("unlink", help="Disconnect the agent from Telegram")
    args = parser.parse_args(argv)
    try:
        if args.action == "link":
            link = link_agent(args.provider, args.session_id)
            print(f"Linked {PROVIDERS[link['provider']]} in {link['cwd']} to {link['chat_name']}.")
            print("Send a message to your bot in Telegram while Tracktor is running.")
        elif args.action == "unlink":
            with _lock_file(".lock") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                LINK_FILE.unlink(missing_ok=True)
            print("Agent unlinked.")
        else:
            link = linked_agent(tg.load_secret())
            print(f"{PROVIDERS[link['provider']]} {link['session']} in {link['cwd']} → {link['chat_name']}"
                  if link else "No agent conversation linked.")
    except (AgentError, OSError) as exc:
        print(f"tracktor agent: {exc}", file=sys.stderr)
        return 1
    return 0


def link_agent(provider, session_id):
    try:
        session_id = str(uuid.UUID(session_id))
    except ValueError:
        raise AgentError("Enter the conversation's session UUID.") from None
    sec = tg.load_secret()
    if not tg.ready(sec) or type(sec["chat"]) is not int or sec["chat"] <= 0:
        raise AgentError("Pair Tracktor with your private bot chat in Settings → Notifications first.")
    executable = shutil.which(provider)
    if not executable and provider == "codex" and sys.platform == "darwin" and os.access(MAC_CODEX, os.X_OK):
        executable = MAC_CODEX
    if not executable:
        raise AgentError(f"{PROVIDERS[provider]} was not found. Run this from a terminal with {provider} installed.")
    with _lock_file(".lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        link = dict(provider=provider, session=session_id, cwd=os.getcwd(), executable=str(Path(executable).resolve()),
                    path=os.environ.get("PATH", os.defpath), chat=sec["chat"], bot_key=_bot_key(sec),
                    chat_name=sec.get("chat_name") or str(sec["chat"]), created_ns=time.time_ns())
        _write_link(link)
    return link


def _command(link, reply_file):
    if link["provider"] == "codex":
        return [link["executable"], "exec", "--output-last-message", str(reply_file), "resume", link["session"], "-"]
    return [link["executable"], "--print", "--resume", link["session"], "--output-format", "json"]


def _reply(link, reply_file, stdout):
    try:
        if link["provider"] == "codex":
            with reply_file.open("rb") as f:
                raw = f.read(MAX_REPLY_BYTES + 1)
        else:
            stdout.seek(0)
            raw = stdout.read(MAX_REPLY_BYTES + 1)
        if len(raw) > MAX_REPLY_BYTES:
            raise AgentError("The reply exceeded Tracktor's relay limit. It is in the agent conversation.")
        if link["provider"] == "codex":
            reply = raw.decode("utf-8")
        else:
            result = json.loads(raw)
            if not isinstance(result, dict) or result.get("is_error") or result.get("session_id") != link["session"]:
                raise ValueError
            reply = result.get("result")
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError
    except (OSError, ValueError):
        raise AgentError("The agent returned no readable reply. Check the conversation in your terminal.") from None
    return reply.strip()


class CodexAppServer:
    """Access the action queue and stored history over Codex's local stdio interface."""

    def __init__(self, process, readable):
        self.process, self.readable = process, readable
        self.request_id = 0
        self.buffer = bytearray()

    def send(self, message):
        try:
            self.process.stdin.write(json.dumps(message).encode() + b"\n")
            self.process.stdin.flush()
        except OSError:
            raise AgentError("The Codex app-server connection closed.") from None

    def request(self, method, params):
        self.request_id += 1
        self.send(dict(id=self.request_id, method=method, params=params))
        deadline = time.monotonic() + CODEX_RPC_TIMEOUT
        while time.monotonic() < deadline:
            end = self.buffer.find(b"\n")
            if end < 0:
                if not self.readable.select(max(0, deadline - time.monotonic())):
                    break
                chunk = os.read(self.process.stdout.fileno(), 65536)
                if not chunk:
                    raise AgentError("The Codex app-server connection closed.")
                self.buffer.extend(chunk)
                if len(self.buffer) > CODEX_RPC_LIMIT:
                    raise AgentError("Codex returned more history than Tracktor could read.")
                continue
            line = self.buffer[:end]
            del self.buffer[:end + 1]
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if message.get("id") != self.request_id or "method" in message:
                continue
            if "result" not in message:
                raise AgentError("Codex refused the queue or history request. Check the conversation in Codex.")
            return message["result"]
        raise AgentError("Codex stopped responding to Tracktor. Check the conversation before resending.")


def _queued_reply(turns, client_id):
    """Return only the final reply to our queued user item."""
    for turn in turns:
        items = turn.get("items", [])
        users = [(i, item.get("clientId")) for i, item in enumerate(items) if item.get("type") == "userMessage"]
        position = next((i for i, ident in users if ident == client_id), None)
        if position is None:
            continue
        status = turn.get("status")
        # A separate app-server can only see stored history. It marks an unfinished turn as
        # interrupted until the owning app writes its completion record.
        if status == "interrupted" and turn.get("completedAt") is None:
            return None
        if status in ("interrupted", "failed"):
            raise AgentError(f"Codex {status} the Telegram turn. Check the conversation in Codex.")
        if status != "completed":
            return None
        if any(i > position for i, _ in users):
            raise AgentError("Another message joined the same turn. You can read the reply in Codex.")
        for item in reversed(items[position + 1:]):
            if item.get("type") == "agentMessage" and item.get("phase") in (None, "final_answer"):
                reply = (item.get("text") or "").strip()
                if reply:
                    return reply
        raise AgentError("Codex finished the Telegram turn without a text reply.")
    return None


class AgentRunner:
    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
        self.closed = False

    def run(self, link, prompt):
        """Run one turn without holding up Telegram's job commands or allowing overlapping turns."""
        with _lock_file(".turn.lock") as turn:
            try:
                fcntl.flock(turn, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise AgentError("The agent is still working. Send your message again after it replies.") from None
            if not is_linked(link):
                raise AgentError("The selected conversation changed. Send your message again.")
            with tempfile.TemporaryDirectory(prefix="tracktor-agent-") as directory:
                return self._run(link, prompt, Path(directory) / "reply.txt")

    @contextmanager
    def _process(self, link, command, stdout, stderr):
        try:
            with self.lock:
                if self.closed:
                    raise AgentError("Tracktor is closing.")
                process = subprocess.Popen(command, cwd=link["cwd"],
                                           env=dict(os.environ, PATH=link["path"]), stdin=subprocess.PIPE,
                                           stdout=stdout, stderr=stderr, start_new_session=True)
                self.process = process
        except OSError:
            raise AgentError("The agent could not start. Check its executable and project folder.") from None
        try:
            yield process
        finally:
            if process.poll() is None:
                self._signal(process, signal.SIGKILL)
            process.wait()
            for stream in (process.stdin, process.stdout):
                if stream is not None:
                    stream.close()
            with self.lock:
                self.process = None

    def _run(self, link, prompt, reply_file):
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            capture = stdout if link["provider"] == "claude" else subprocess.DEVNULL
            with self._process(link, _command(link, reply_file), capture, stderr) as process:
                try:
                    process.communicate(prompt.encode("utf-8"), timeout=TURN_TIMEOUT)
                except subprocess.TimeoutExpired:
                    raise AgentError("The agent timed out. Check the conversation in your terminal.") from None
                if not process.returncode:
                    return _reply(link, reply_file, stdout)
            stderr.seek(max(0, stderr.tell() - 32000))
            diagnostic = stderr.read()
        if link["provider"] == "codex" and f"thread {link['session']} already has an active writer".encode() in diagnostic:
            return self._queue_codex(link, prompt)
        raise AgentError("The agent could not complete this turn. Check its login and session in your terminal.")

    def _queue_codex(self, link, prompt):
        """The Codex window still owns this thread. Submit through its queue without resuming it."""
        command = [link["executable"], "app-server", "--listen", "stdio://"]
        with (self._process(link, command, subprocess.PIPE, subprocess.DEVNULL) as process,
              selectors.DefaultSelector() as readable):
            readable.register(process.stdout, selectors.EVENT_READ)
            server = CodexAppServer(process, readable)
            server.request("initialize", {"clientInfo": {"name": "tracktor", "version": __version__},
                                          "capabilities": {"experimentalApi": True}})
            server.send(dict(method="initialized", params={}))
            client_id = str(uuid.uuid4())
            if not is_linked(link):
                raise AgentError("The selected conversation changed. Send your message again.")
            server.request("thread/queue/add", {"threadId": link["session"], "clientUserMessageId": client_id,
                                               "input": [{"type": "text", "text": prompt, "text_elements": []}]})
            query = {"threadId": link["session"], "limit": 5, "sortDirection": "desc", "itemsView": "full"}
            deadline = time.monotonic() + TURN_TIMEOUT
            while time.monotonic() < deadline and is_linked(link):
                reply = _queued_reply(server.request("thread/turns/list", query)["data"], client_id)
                if reply is not None:
                    return reply
                time.sleep(2)
        raise AgentError("Tracktor stopped waiting for the queued prompt. Check the conversation before resending.")

    @staticmethod
    def _signal(process, sig):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            pass

    def close(self):
        with self.lock:
            self.closed = True
            if self.process is not None:
                self._signal(self.process, signal.SIGTERM)
