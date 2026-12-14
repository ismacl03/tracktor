import unittest

from tracktor.agent import AgentError, _queued_reply


class QueuedCodexReplyTests(unittest.TestCase):
    def setUp(self):
        self.turn = {
            "status": "interrupted",
            "completedAt": None,
            "items": [
                {"type": "userMessage", "clientId": "telegram-message"},
                {"type": "agentMessage", "phase": "commentary", "text": "Still working"},
            ],
        }

    def test_wait_for_the_desktop_completion_record(self):
        self.assertIsNone(_queued_reply([self.turn], "telegram-message"))
        self.turn["status"] = "completed"
        self.turn["completedAt"] = 1797263400
        self.turn["items"].append({"type": "agentMessage", "phase": "final_answer", "text": "Hello!"})
        self.assertEqual(_queued_reply([self.turn], "telegram-message"), "Hello!")

    def test_report_a_confirmed_interruption(self):
        self.turn["completedAt"] = 1797263400
        with self.assertRaisesRegex(AgentError, "interrupted"):
            _queued_reply([self.turn], "telegram-message")
