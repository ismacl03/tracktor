from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from tracktor import agent, agent_input, telegram as tg


class AgentInputTests(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        self.folder = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix="tracktor-", dir="/tmp")))
        self.owner = {"token": "1234:test", "chat": 75}
        resources.enter_context(patch.object(agent, "LINK_FILE", self.folder / "agent.json"))
        resources.enter_context(patch.object(agent_input, "SOCKET_PATH", self.folder / "input.sock"))
        resources.enter_context(patch.object(tg, "load_secret", return_value=self.owner))
        resources.enter_context(patch.object(tg, "call", side_effect=self.telegram))
        resources.enter_context(patch.object(agent.shutil, "which", return_value=sys.executable))
        self.session = "02000000-0000-4000-8000-000000000033"
        self.link = agent.link_agent("codex", self.session, "simulations", skip_git_repo_check=True)
        self.relay = agent_input.AgentInput()
        self.relay.start()
        self.addCleanup(self.relay.close)
        self.sent = []
        self.published = threading.Event()

    def telegram(self, token, method, params, **kwargs):
        if method == "sendMessage":
            self.sent.append(params)
            self.published.set()
            return {"message_id": len(self.sent)}
        return {}

    def test_mcp_question_keeps_its_conversation_and_pauses_the_timer(self):
        other = "02000000-0000-4000-8000-000000000034"
        agent.link_agent("codex", other, "tracktor")
        result = []
        with self.relay.turn(self.owner, self.link) as turn:
            worker = threading.Thread(target=lambda: result.append(agent_input._mcp_ask({
                "turn_key": turn.key, "question": "Download the results?", "choices": ["Yes", "No"],
                "allow_text": False,
            })), daemon=True)
            worker.start()
            self.assertTrue(self.published.wait(3))
            query = self.sent[0]
            self.assertTrue(query["text"].startswith("simulations: Download the results?"))
            self.assertEqual(turn.remaining(3600), turn.remaining(3600))
            self.assertTrue(turn.waiting_for_input())
            agent.select_agent(self.owner, "tracktor")
            ref = query["reply_markup"]["inline_keyboard"][0][0]["callback_data"].split(":")[1]
            self.assertEqual(self.relay.answer(dict(self.owner, chat=76), ref, choice=0), "This question has closed.")
            self.assertEqual(self.relay.answer(self.owner, ref, choice=0), "Answer sent to Codex.")
            worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(result, [{"answer": "Yes"}])
            self.assertFalse(turn.waiting_for_input())
            self.assertEqual(self.relay.answer(self.owner, ref, choice=1), "This question has closed.")

    def test_typed_reply_uses_the_bot_messages_id(self):
        result = []
        with self.relay.turn(self.owner, self.link) as turn:
            worker = threading.Thread(target=lambda: result.append(agent_input._mcp_ask({
                "turn_key": turn.key, "question": "Which dataset?",
            })), daemon=True)
            worker.start()
            self.assertTrue(self.published.wait(3))
            deadline = time.monotonic() + 3
            while not self.relay.messages and time.monotonic() < deadline:
                time.sleep(0.01)
            message = {"text": "B4", "reply_to_message": {"message_id": 1, "from": {"id": 1234},
                                                        "text": self.sent[0]["text"]}}
            self.assertEqual(self.relay.text_reply(self.owner, message), "Answer sent to Codex.")
            worker.join(3)
            self.assertEqual(result, [{"answer": "B4"}])
            self.assertEqual(self.relay.text_reply(self.owner, message), "This question has closed.")

    def test_native_approval_and_reply_share_the_same_turn(self):
        fake = self.folder / "codex"
        fake.write_text(f"#!{sys.executable}\n" + NATIVE_APPROVAL_SERVER, encoding="utf-8")
        fake.chmod(0o700)
        self.link["executable"] = str(fake)
        runner = agent.AgentRunner()
        self.addCleanup(runner.close)
        result = []
        with self.relay.turn(self.owner, self.link) as turn:
            worker = threading.Thread(target=lambda: result.append(runner.run(self.link, "Download", turn)),
                                      daemon=True)
            worker.start()
            self.assertTrue(self.published.wait(4))
            self.assertIn("Command: printf probe", self.sent[0]["text"])
            ref = self.sent[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"].split(":")[1]
            self.assertEqual(self.relay.answer(self.owner, ref, choice=0), "Answer sent to Codex.")
            worker.join(4)
            self.assertFalse(worker.is_alive())
            self.assertEqual(result, ["Finished on the original turn."])


NATIVE_APPROVAL_SERVER = r"""
import json
import sys

thread, turn, approval = None, "original-turn", "original-approval"
def emit(**event):
    print(json.dumps(event), flush=True)

for line in sys.stdin:
    event = json.loads(line)
    if "method" not in event:
        assert event["id"] == approval and event["result"] == {"decision": "accept"}
        emit(method="serverRequest/resolved", params={"threadId": thread, "requestId": approval})
        emit(method="item/completed", params={"threadId": thread, "turnId": turn,
             "item": {"type": "agentMessage", "phase": "final_answer", "text": "Finished on the original turn."}})
        emit(method="turn/completed", params={"threadId": thread, "turn": {"id": turn, "status": "completed"}})
    elif event["method"] == "initialize":
        emit(id=event["id"], result={})
    elif event["method"] == "thread/resume":
        thread = event["params"]["threadId"]
        emit(id=event["id"], result={"thread": {"id": thread}})
    elif event["method"] == "turn/start":
        emit(id=approval, method="item/commandExecution/requestApproval", params={
             "threadId": thread, "turnId": turn, "command": "printf probe", "availableDecisions": ["accept", "decline"]})
        emit(id=event["id"], result={"turn": {"id": turn}})
"""
