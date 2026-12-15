from contextlib import ExitStack
from queue import Queue
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tracktor import agent_progress


class AgentProgressTests(unittest.TestCase):
    def setUp(self):
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        self.resources.enter_context(patch.dict(agent_progress.S, {"tg_commands": True}))
        self.resources.enter_context(patch.object(agent_progress.agent, "is_linked", return_value=True))
        self.calls = Queue()
        self.elapsed = 0
        self.resources.enter_context(patch.object(agent_progress, "time", SimpleNamespace(monotonic=lambda: self.elapsed)))
        self.telegram = self.resources.enter_context(patch.object(agent_progress.tg, "call", side_effect=self.record_call))
        self.waiting = threading.Event()
        self.progress = agent_progress.AgentProgress(
            {"token": "1234:test", "chat": 75}, {"name": "simulations"}, 12,
            SimpleNamespace(waiting_for_input=self.waiting.is_set),
        )

    def record_call(self, token, method, params, **kwargs):
        self.calls.put((method, params))
        return {"message_id": 45}

    def test_short_turn_sends_no_status_message(self):
        self.progress.finish(True)
        self.progress.run()
        self.telegram.assert_not_called()

    def test_long_turn_edits_the_same_message_when_it_waits_resumes_and_finishes(self):
        self.resources.enter_context(patch.object(agent_progress, "SHOW_AFTER", 0))
        self.resources.enter_context(patch.object(agent_progress, "CHECK_EVERY", 0.01))
        self.progress.report("In the Codex queue")
        self.elapsed = 10
        worker = threading.Thread(target=self.progress.run, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(self.progress.finish, False)

        method, params = self.calls.get(timeout=2)
        self.assertEqual(method, "sendMessage")
        self.assertEqual(params["text"], "simulations: In the Codex queue · 0m10s elapsed")
        self.assertTrue(params["disable_notification"])
        self.assertEqual(params["reply_parameters"]["message_id"], 12)

        self.progress.report("Working in Codex Desktop")
        self.assert_edit("Working in Codex Desktop")
        self.waiting.set()
        self.assert_edit("Waiting for your input")
        self.waiting.clear()
        self.assert_edit("Working in Codex Desktop")
        self.elapsed += agent_progress.REFRESH_EVERY
        self.assert_edit("0m40s elapsed")
        self.progress.finish(True)
        self.assert_edit("Finished")
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertTrue(self.calls.empty())

    def assert_edit(self, status):
        method, params = self.calls.get(timeout=2)
        self.assertEqual(method, "editMessageText")
        self.assertEqual(params["message_id"], 45)
        self.assertIn(status, params["text"])
