"""Link named Codex and Claude Code conversations to a private Telegram chat."""
import argparse
from collections import deque
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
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
DEFAULT_CONVERSATION = "default"
CONVERSATION_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
TURN_TIMEOUT = 3600
MAX_REPLY_BYTES = 1_000_000
CODEX_RPC_TIMEOUT = 15
CODEX_RPC_LIMIT = 20 * 1024 * 1024
CODEX_ACTIVITY = {
    "commandExecution": "Running a command",
    "fileChange": "Editing files",
    "mcpToolCall": "Using a tool",
    "webSearch": "Searching the web",
}
MAC_CODEX = Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex")


class AgentError(Exception):
    """A message about the linked agent that can be shown to the user."""


class CodexRequestError(AgentError):
    def __init__(self, detail):
        self.detail = detail
        super().__init__("Codex rejected an app-server request. Check the conversation in Codex.")


def _lock_file(suffix):
    LINK_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(LINK_FILE.with_suffix(suffix), os.O_CREAT | os.O_RDWR, 0o600)
    return os.fdopen(fd, "r+")


def _write_conversations(state):
    with tempfile.NamedTemporaryFile(mode="w", dir=LINK_FILE.parent, encoding="utf-8", delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(state, f)
            f.close()
            temp.replace(LINK_FILE)
        finally:
            temp.unlink(missing_ok=True)


def _bot_key(sec):
    return hashlib.sha256(sec["token"].encode()).hexdigest() if tg.ready(sec) else None


def conversations(sec):
    """Return the conversations owned by this pairing, including a legacy single link."""
    state = dict(chat=sec.get("chat"), bot_key=_bot_key(sec), active=None, conversations={}, last_message=0)
    try:
        stored = json.loads(LINK_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    if (not isinstance(stored, dict) or state["bot_key"] is None or stored.get("bot_key") != state["bot_key"]
            or stored.get("chat") != state["chat"]):
        return state
    last_message = stored.get("last_message", 0)
    if type(last_message) is int:
        state["last_message"] = last_message
    if isinstance(stored.get("conversations"), dict):
        state["conversations"] = stored["conversations"]
        active = stored.get("active")
        if isinstance(active, str) and active in state["conversations"]:
            state["active"] = active
    elif stored.get("provider") in PROVIDERS and "created_ns" in stored:
        state["conversations"][DEFAULT_CONVERSATION] = {
            key: stored[key] for key in ("provider", "session", "cwd", "executable", "path", "created_ns")
        }
        state["active"] = DEFAULT_CONVERSATION
    return state


def _conversation(state, name):
    link = state["conversations"].get(name)
    return dict(link, name=name) if link is not None else None


def linked_agent(sec):
    state = conversations(sec)
    return _conversation(state, state["active"])


def is_linked(link):
    current = _conversation(conversations(tg.load_secret()), link["name"])
    return current is not None and current["created_ns"] == link["created_ns"]


def _conversation_name(name):
    name = name.lower()
    if not CONVERSATION_NAME.fullmatch(name):
        raise AgentError("Use up to 48 characters from a–z, 0–9, hyphens, and underscores. Start with a letter or digit.")
    return name


def select_agent(sec, name):
    name = _conversation_name(name)
    with _lock_file(".lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        paired = tg.load_secret()
        if _bot_key(sec) != _bot_key(paired) or sec.get("chat") != paired.get("chat"):
            raise AgentError("The Telegram pairing changed. Open the paired chat to select a conversation.")
        state = conversations(sec)
        link = _conversation(state, name)
        if link is None:
            raise AgentError(f"No linked conversation named {name}. Send /conversation to see your choices.")
        if state["active"] != name:
            state["active"] = name
            _write_conversations(state)
        return link


def private_message(sec, message):
    chat = message.get("chat", {})
    return chat.get("type") == "private" and chat.get("id") == sec["chat"] == message.get("from", {}).get("id")


def claim_message(sec, message):
    """Record the message before execution so a restart or replay cannot send it again."""
    if not LINK_FILE.exists():
        return None, False
    with _lock_file(".lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = conversations(sec)
        link = _conversation(state, state["active"])
        if not state["conversations"]:
            return None, False
        message_id, sent = message.get("message_id"), message.get("date")
        if type(message_id) is not int or type(sent) is not int or message_id <= state["last_message"]:
            return link, False
        state["last_message"] = message_id
        _write_conversations(state)
        return link, link is not None and sent >= link["created_ns"] // 10**9


def unlink_agent(name=None):
    with _lock_file(".lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = conversations(tg.load_secret())
        name = _conversation_name(name) if name is not None else state["active"]
        if name is None and state["conversations"]:
            raise AgentError("Choose a conversation to unlink by name.")
        if name is not None:
            if name not in state["conversations"]:
                raise AgentError(f"No linked conversation named {name}.")
            del state["conversations"][name]
            if state["active"] == name:
                state["active"] = None
            _write_conversations(state)
        return name


def agent_main(argv):
    if argv == ["mcp"]:
        from .agent_input import serve_mcp
        serve_mcp()
        return 0
    parser = argparse.ArgumentParser(prog="tracktor agent", description="Manage agent conversations linked to Telegram.")
    actions = parser.add_subparsers(dest="action", required=True)
    link_parser = actions.add_parser("link", help="Link an existing conversation from its project folder")
    link_parser.add_argument("provider", choices=PROVIDERS)
    link_parser.add_argument("session_id", help="The conversation's UUID")
    link_parser.add_argument("--name", help=f"Name used in Telegram (defaults to {DEFAULT_CONVERSATION})")
    link_parser.add_argument("--skip-git-repo-check", action="store_true",
                             help="Allow this Codex conversation to run from a folder without a Git repository")
    link_parser.add_argument("--executable", metavar="PATH",
                             help="Program to run instead of the codex / claude found in PATH, e.g. a script that "
                                  "starts it inside a sandbox; it receives the same arguments")
    actions.add_parser("status", help="List conversations and show the active one")
    unlink_parser = actions.add_parser("unlink", help="Disconnect one conversation from Telegram")
    unlink_parser.add_argument("name", nargs="?", help="Conversation name (defaults to the active one)")
    args = parser.parse_args(argv)
    try:
        if args.action == "link":
            if args.executable is None and (kind := shell_wrapper(args.provider)):
                print(f"tracktor agent: warning: in your shell, {args.provider} is {kind}. Telegram turns will run "
                      f"{shutil.which(args.provider) or args.provider} directly, without what that {kind} adds "
                      f"(a sandbox, options…). To keep it, put it in a script and link again with --executable "
                      f"SCRIPT.", file=sys.stderr)
            link = link_agent(args.provider, args.session_id, args.name, skip_git_repo_check=args.skip_git_repo_check,
                              executable=args.executable)
            print(f"Linked {link['name']} ({PROVIDERS[link['provider']]}) in {link['cwd']}, run with "
                  f"{link['executable']}.")
            print(f"Select it in Telegram with /conversation {link['name']}.")
        elif args.action == "unlink":
            name = unlink_agent(args.name)
            print(f"Unlinked {name}." if name else "No agent conversation linked.")
        else:
            state = conversations(tg.load_secret())
            if not state["conversations"]:
                print("No agent conversation linked.")
            else:
                for name, link in sorted(state["conversations"].items()):
                    active = " (active)" if name == state["active"] else ""
                    print(f"{name}{active}  {PROVIDERS[link['provider']]} {link['session']} in {link['cwd']}"
                          f"  (runs {link['executable']})")
                if state["active"] is None:
                    print("Select a conversation with /conversation in Telegram.")
    except (AgentError, OSError) as exc:
        print(f"tracktor agent: {exc}", file=sys.stderr)
        return 1
    return 0


def shell_wrapper(provider):
    """'an alias' or 'a function' if the user's interactive shell (bash or zsh) runs provider through one, else None.
    Tracktor starts the program itself, so it would skip that wrapper."""
    shell = os.environ.get("SHELL", "")
    query = {"bash": f"type -t {provider}", "zsh": f"whence -w {provider}"}.get(os.path.basename(shell))
    if query is None:
        return None
    try:
        out = subprocess.run([shell, "-ic", query], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                             timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    words = out.split()
    kind = words[-1] if words else ""
    return {"alias": "an alias", "function": "a function"}.get(kind)


def find_executable(provider, executable=None):
    """Absolute path of the program to run: the one given (kept as written, so a wrapper script stays a wrapper),
    or the provider's own executable from PATH (resolved, so later PATH changes do not swap it)."""
    if executable is not None:
        path = Path(executable).expanduser().absolute()
        if not path.is_file() or not os.access(path, os.X_OK):
            raise AgentError(f"{path} is not an executable file.")
        return str(path)
    found = shutil.which(provider)
    if not found and provider == "codex" and sys.platform == "darwin" and os.access(MAC_CODEX, os.X_OK):
        found = MAC_CODEX
    if not found:
        raise AgentError(f"{PROVIDERS[provider]} was not found. Run this from a terminal with {provider} installed.")
    return str(Path(found).resolve())


def link_agent(provider, session_id, name=None, *, skip_git_repo_check=False, executable=None):
    if skip_git_repo_check and provider != "codex":
        raise AgentError("--skip-git-repo-check applies to Codex conversations.")
    try:
        session_id = str(uuid.UUID(session_id))
    except ValueError:
        raise AgentError("Enter the conversation's session UUID.") from None
    sec = tg.load_secret()
    if not tg.ready(sec) or type(sec["chat"]) is not int or sec["chat"] <= 0:
        raise AgentError("Pair Tracktor with your private bot chat in Settings → Notifications first.")
    executable = find_executable(provider, executable)
    selected_name = _conversation_name(name) if name is not None else DEFAULT_CONVERSATION
    with _lock_file(".lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = conversations(sec)
        link = dict(provider=provider, session=session_id, cwd=os.getcwd(), executable=executable,
                    path=os.environ.get("PATH", os.defpath), created_ns=time.time_ns())
        if skip_git_repo_check:
            link["skip_git_repo_check"] = True
        state["conversations"][selected_name] = link
        if not state["active"] or name is None:
            state["active"] = selected_name
        _write_conversations(state)
    return dict(link, name=selected_name)


def session_key(link):
    return link["provider"], link["session"]


def _command(link, reply_file):
    if link["provider"] == "codex":
        command = [link["executable"], "exec", "--output-last-message", str(reply_file)]
        if link.get("skip_git_repo_check"):
            command.append("--skip-git-repo-check")
        return command + ["resume", link["session"], "-"]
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
        self.events = deque()
        self.write_lock = threading.Lock()

    def send(self, message):
        try:
            with self.write_lock:
                self.process.stdin.write(json.dumps(message).encode() + b"\n")
                self.process.stdin.flush()
        except (OSError, ValueError):
            raise AgentError("The Codex app-server connection closed.") from None

    def initialize(self):
        self.request("initialize", {"clientInfo": {"name": "tracktor", "version": __version__},
                                    "capabilities": {"experimentalApi": True}})
        self.send(dict(method="initialized", params={}))

    def _read(self, deadline):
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
            if isinstance(message, dict):
                return message
        return None

    def request(self, method, params, *, keep_events=False):
        self.request_id += 1
        self.send(dict(id=self.request_id, method=method, params=params))
        deadline = time.monotonic() + CODEX_RPC_TIMEOUT
        while (message := self._read(deadline)) is not None:
            if message.get("id") != self.request_id or "method" in message:
                if keep_events:
                    self.events.append(message)
                continue
            if "result" not in message:
                raise CodexRequestError((message.get("error") or {}).get("message", ""))
            return message["result"]
        raise AgentError("Codex stopped responding to Tracktor. Check the conversation before resending.")

    def next_event(self, timeout):
        return self.events.popleft() if self.events else self._read(time.monotonic() + timeout)


def _desktop_question_answer(item):
    """Recognize the Desktop event used to answer an existing input request."""
    content = item.get("content") or []
    if len(content) != 1 or content[0].get("type") != "text":
        return False
    tag = "send_user_message_question_reply"
    text = content[0].get("text") or ""
    if not text.startswith(f"<{tag}>") or not text.endswith(f"</{tag}>"):
        return False
    try:
        replies = json.loads(text[len(tag) + 2:-len(tag) - 3])
    except ValueError:
        return False
    return bool(isinstance(replies, list) and replies and all(
        isinstance(entry, dict) and isinstance(entry.get("questionItemId"), str) and "answer" in entry
        for entry in replies
    ))


def _queued_reply(turns, client_id, *, report=lambda stage: None):
    """Return only the final reply to our queued user item."""
    for turn in turns:
        items = turn.get("items", [])
        users = [(i, item.get("clientId")) for i, item in enumerate(items) if item.get("type") == "userMessage"]
        position = next((i for i, ident in users if ident == client_id), None)
        if position is None:
            continue
        report("Working in Codex Desktop")
        status = turn.get("status")
        # A separate app-server can only see stored history. It marks an unfinished turn as
        # interrupted until the owning app writes its completion record.
        if status == "interrupted" and turn.get("completedAt") is None:
            return None
        if status in ("interrupted", "failed"):
            raise AgentError(f"Codex {status} the Telegram turn. Check the conversation in Codex.")
        if status != "completed":
            return None
        if any(i > position and not _desktop_question_answer(items[i]) for i, _ in users):
            raise AgentError("Another message joined the same turn. You can read the reply in Codex.")
        for item in reversed(items[position + 1:]):
            if item.get("type") == "agentMessage" and item.get("phase") in (None, "final_answer"):
                reply = (item.get("text") or "").strip()
                if reply:
                    return reply
        raise AgentError("Codex finished the Telegram turn without a text reply.")
    return None


def _git_project(link):
    if link.get("skip_git_repo_check"):
        return True
    try:
        return subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=link["cwd"],
                              env=dict(os.environ, PATH=link["path"]), stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class AgentRunner:
    def __init__(self):
        self.lock = threading.Lock()
        self.processes = {}
        self.closed = False

    def run(self, link, prompt, turn=None, *, report=lambda stage: None):
        """Allow independent sessions to run in parallel while serializing each session."""
        provider, session = session_key(link)
        with _lock_file(f".{provider}-{session}.turn.lock") as turn_lock:
            try:
                fcntl.flock(turn_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise AgentError("The agent is still working. Send your message again after it replies.") from None
            if not is_linked(link):
                raise AgentError("This conversation was unlinked or replaced.")
            if turn is not None and _git_project(link):
                return self._interactive_codex(link, turn.prompt(prompt), turn, report)
            with tempfile.TemporaryDirectory(prefix="tracktor-agent-") as directory:
                return self._run(link, prompt, Path(directory) / "reply.txt", report)

    @contextmanager
    def _process(self, link, command, stdout, stderr):
        key = session_key(link)
        try:
            with self.lock:
                if self.closed:
                    raise AgentError("Tracktor is closing.")
                process = subprocess.Popen(command, cwd=link["cwd"],
                                           env=dict(os.environ, PATH=link["path"]), stdin=subprocess.PIPE,
                                           stdout=stdout, stderr=stderr, start_new_session=True)
                self.processes[key] = process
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
                self.processes.pop(key, None)

    def _run(self, link, prompt, reply_file, report):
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
        if link["provider"] == "codex":
            if f"thread {link['session']} already has an active writer".encode() in diagnostic:
                with self._app_server(link) as server:
                    return self._queue_codex(server, link, prompt, None, report)
            if b"--skip-git-repo-check was not specified" in diagnostic:
                raise AgentError("Codex requires a Git project. To use this folder, link the conversation again "
                                 "from Terminal with --skip-git-repo-check.")
        raise AgentError("The agent could not complete this turn. Check its login and session in your terminal.")

    @contextmanager
    def _app_server(self, link):
        command = [link["executable"], "app-server", "--listen", "stdio://"]
        with (self._process(link, command, subprocess.PIPE, subprocess.DEVNULL) as process,
              selectors.DefaultSelector() as readable):
            readable.register(process.stdout, selectors.EVENT_READ)
            server = CodexAppServer(process, readable)
            server.initialize()
            yield server

    def _queue_codex(self, server, link, prompt, turn, report):
        """The Codex window still owns this thread. Submit through its queue without resuming it."""
        client_id = str(uuid.uuid4())
        if not is_linked(link):
            raise AgentError("This conversation was unlinked or replaced.")
        server.request("thread/queue/add", {"threadId": link["session"], "clientUserMessageId": client_id,
                                           "input": [{"type": "text", "text": prompt, "text_elements": []}]})
        report("In the Codex queue")
        query = {"threadId": link["session"], "limit": 5, "sortDirection": "desc", "itemsView": "full"}
        deadline = time.monotonic() + TURN_TIMEOUT
        while (turn.remaining(TURN_TIMEOUT) > 0 if turn else time.monotonic() < deadline) and is_linked(link):
            reply = _queued_reply(server.request("thread/turns/list", query)["data"], client_id, report=report)
            if reply is not None:
                return reply
            time.sleep(2)
        raise AgentError("Tracktor stopped waiting for the queued prompt. Check the conversation before resending.")

    def _interactive_codex(self, link, prompt, turn, report):
        from .agent_input import answer_codex_request

        thread = link["session"]
        with self._app_server(link) as server:
            try:
                resumed = server.request("thread/resume", {"threadId": thread, "excludeTurns": True})
            except CodexRequestError as exc:
                if f"thread {thread} already has an active writer" in exc.detail:
                    return self._queue_codex(server, link, prompt, turn, report)
                raise
            if (resumed.get("thread") or {}).get("id") != thread:
                raise AgentError("Codex returned a different conversation.")
            if not is_linked(link):
                raise AgentError("This conversation was unlinked or replaced.")
            started = server.request("turn/start", {"threadId": thread, "input": [
                {"type": "text", "text": prompt, "text_elements": []}
            ]}, keep_events=True)
            turn_id = started["turn"]["id"]
            pending, items, messages = {}, {}, []
            active_activity = None
            try:
                while (remaining := turn.remaining(TURN_TIMEOUT)) > 0 and is_linked(link):
                    event = server.next_event(min(remaining, 3))
                    if event is None:
                        continue
                    method, params = event.get("method"), event.get("params") or {}
                    if method == "serverRequest/resolved" and params.get("threadId") == thread:
                        closed = pending.pop(params.get("requestId"), None)
                        if closed is not None:
                            closed.set()
                    elif "id" in event and method:
                        if params.get("threadId") == thread and params.get("turnId") == turn_id:
                            cancel = pending[event["id"]] = threading.Event()
                            item = items.get(params.get("itemId"), {})
                            threading.Thread(target=answer_codex_request, args=(server, event, item, turn, cancel),
                                             daemon=True).start()
                        else:
                            server.send({"id": event["id"], "error": {"code": -32601, "message": "Unsupported request"}})
                    elif params.get("threadId") == thread:
                        if method == "item/started" and params.get("turnId") == turn_id:
                            item = params.get("item") or {}
                            items[item.get("id")] = item
                            if stage := CODEX_ACTIVITY.get(item.get("type")):
                                active_activity = item.get("id")
                                report(stage)
                        if method == "item/completed" and params.get("turnId") == turn_id:
                            item = params.get("item") or {}
                            if active_activity is not None and item.get("id") == active_activity:
                                active_activity = None
                                report("Working")
                            if item.get("type") == "agentMessage":
                                messages.append(item)
                        if method == "turn/completed" and (params.get("turn") or {}).get("id") == turn_id:
                            completed = params["turn"]
                            if completed.get("status") != "completed":
                                raise AgentError("Codex did not complete the Telegram turn.")
                            for item in reversed(messages + (completed.get("items") or [])):
                                if item.get("type") == "agentMessage" and item.get("phase") in (None, "final_answer"):
                                    if reply := (item.get("text") or "").strip():
                                        return reply
                            raise AgentError("Codex finished the Telegram turn without a text reply.")
            finally:
                for cancel in pending.values():
                    cancel.set()
        raise AgentError("The Codex turn timed out or the conversation was unlinked.")

    @staticmethod
    def _signal(process, sig):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            pass

    def close(self):
        with self.lock:
            self.closed = True
            for process in self.processes.values():
                self._signal(process, signal.SIGTERM)
