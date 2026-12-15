from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from tracktor import agent, telegram as tg
from tracktor.agent import AgentError, _queued_reply


class ConversationTests(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        directory = resources.enter_context(tempfile.TemporaryDirectory())
        self.store = Path(directory) / "agent.json"
        self.owner = {"token": "test-token", "chat": 100}
        resources.enter_context(patch.object(agent, "LINK_FILE", self.store))
        resources.enter_context(patch.object(tg, "load_secret", return_value=self.owner))
        resources.enter_context(patch.object(agent.shutil, "which", return_value="/usr/bin/python3"))
        self.codex = "02000000-0000-4000-8000-000000000001"
        self.claude = "02000000-0000-4000-8000-000000000002"

    @staticmethod
    def message(number):
        return {"message_id": number, "date": int(time.time())}

    def test_existing_link_migrates_with_its_replay_cursor(self):
        legacy = {
            "chat": self.owner["chat"], "bot_key": agent._bot_key(self.owner), "last_message": 17,
            "provider": "codex", "session": self.codex, "cwd": "/tmp", "executable": "/usr/bin/python3",
            "path": "/usr/bin", "created_ns": time.time_ns(),
        }
        self.store.write_text(json.dumps(legacy))
        self.assertEqual(agent.linked_agent(self.owner)["name"], "default")
        agent.link_agent("claude", self.claude, "simulations")
        reloaded = agent.conversations(self.owner)
        self.assertEqual(reloaded["active"], "default")
        self.assertEqual(set(reloaded["conversations"]), {"default", "simulations"})
        self.assertFalse(agent.claim_message(self.owner, self.message(17))[1])

    def test_switch_changes_future_prompts_without_revoking_the_first_reply(self):
        agent.link_agent("codex", self.codex, "tracktor")
        agent.link_agent("claude", self.claude, "simulations")
        old_link, claimed = agent.claim_message(self.owner, self.message(1))
        self.assertTrue(claimed)
        self.assertEqual(old_link["name"], "tracktor")

        agent.select_agent(self.owner, "Simulations")
        self.assertTrue(agent.is_linked(old_link))
        self.assertEqual(agent.linked_agent(self.owner)["name"], "simulations")
        self.assertFalse(agent.claim_message(self.owner, self.message(1))[1])
        next_link, claimed = agent.claim_message(self.owner, self.message(2))
        self.assertTrue(claimed)
        self.assertEqual(next_link["name"], "simulations")
        self.assertEqual(next_link["session"], self.claude)

    def test_unlink_preserves_other_links_and_requires_a_new_selection(self):
        old_link = agent.link_agent("codex", self.codex, "tracktor")
        agent.link_agent("claude", self.claude, "simulations")
        self.assertEqual(agent.unlink_agent(), "tracktor")
        self.assertFalse(agent.is_linked(old_link))
        self.assertIsNone(agent.linked_agent(self.owner))
        self.assertEqual(agent.claim_message(self.owner, self.message(1)), (None, False))
        agent.select_agent(self.owner, "simulations")
        self.assertFalse(agent.claim_message(self.owner, self.message(1))[1])
        self.assertEqual(agent.unlink_agent("simulations"), "simulations")
        self.assertFalse(agent.conversations(self.owner)["conversations"])

    def test_a_different_bot_or_chat_cannot_select_conversations(self):
        agent.link_agent("codex", self.codex, "tracktor")
        for outsider in (dict(self.owner, chat=200), dict(self.owner, token="other-test-token")):
            self.assertFalse(agent.conversations(outsider)["conversations"])
            with self.assertRaises(AgentError):
                agent.select_agent(outsider, "tracktor")

    def test_non_git_option_applies_only_to_the_selected_codex_link(self):
        project = agent.link_agent("codex", self.codex, "simulations", skip_git_repo_check=True)
        standard = agent.link_agent("codex", self.claude, "tracktor")
        self.assertIn("--skip-git-repo-check", agent._command(project, "/tmp/reply.txt"))
        self.assertNotIn("--skip-git-repo-check", agent._command(standard, "/tmp/reply.txt"))
        self.assertTrue(agent.linked_agent(self.owner)["skip_git_repo_check"])
        with self.assertRaises(AgentError):
            agent.link_agent("claude", self.claude, "claude", skip_git_repo_check=True)


    def test_executable_option_keeps_the_wrapper_and_its_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            wrapper = Path(directory) / "sandboxed-claude"
            wrapper.write_text("#!/bin/sh\nexec claude \"$@\"\n")
            wrapper.chmod(0o755)
            link = agent.link_agent("claude", self.claude, "sandboxed", executable=str(wrapper))
            self.assertEqual(link["executable"], str(wrapper))
            self.assertEqual(agent._command(link, "/tmp/reply.txt")[0], str(wrapper))
            self.assertEqual(agent.linked_agent(self.owner)["executable"], str(wrapper))
            wrapper.chmod(0o644)
            with self.assertRaises(AgentError):
                agent.link_agent("claude", self.claude, "other", executable=str(wrapper))
        with self.assertRaises(AgentError):
            agent.link_agent("claude", self.claude, "other", executable="/nonexistent/claude")

    def test_default_executable_comes_from_path(self):
        link = agent.link_agent("claude", self.claude, "plain")
        self.assertEqual(link["executable"], str(Path("/usr/bin/python3").resolve()))


class ShellWrapperTests(unittest.TestCase):
    def test_reports_aliases_and_functions_only(self):
        for shell, out, expected in (("/bin/bash", "function\n", "a function"), ("/bin/bash", "alias\n", "an alias"),
                                     ("/bin/bash", "file\n", None), ("/usr/bin/zsh", "claude: function\n", "a function"),
                                     ("/bin/fish", "function\n", None)):
            with (patch.dict(agent.os.environ, {"SHELL": shell}),
                  patch.object(agent.subprocess, "run") as run):
                run.return_value.stdout = out
                self.assertEqual(agent.shell_wrapper("claude"), expected, (shell, out))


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
        stages = []
        self.assertIsNone(_queued_reply([self.turn], "other-message", report=stages.append))
        self.assertEqual(stages, [])
        self.assertIsNone(_queued_reply([self.turn], "telegram-message", report=stages.append))
        self.assertEqual(stages, ["Working in Codex Desktop"])
        self.turn["status"] = "completed"
        self.turn["completedAt"] = 1797263400
        self.turn["items"].append({"type": "agentMessage", "phase": "final_answer", "text": "Hello!"})
        self.assertEqual(_queued_reply([self.turn], "telegram-message"), "Hello!")

    def test_report_a_confirmed_interruption(self):
        self.turn["completedAt"] = 1797263400
        with self.assertRaisesRegex(AgentError, "interrupted"):
            _queued_reply([self.turn], "telegram-message")

    def test_desktop_answer_does_not_replace_the_queued_request(self):
        approval = json.dumps([{"questionItemId": "request", "answer": "Yes"}])
        self.turn.update(status="completed", completedAt=1797263400)
        self.turn["items"].extend([
            {"type": "userMessage", "content": [{"type": "text", "text":
                f"<send_user_message_question_reply>\n{approval}\n</send_user_message_question_reply>"}]},
            {"type": "agentMessage", "phase": "final_answer", "text": "The results are ready."},
        ])
        self.assertEqual(_queued_reply([self.turn], "telegram-message"), "The results are ready.")
        self.turn["items"][2]["content"][0]["text"] = "A different task"
        with self.assertRaisesRegex(AgentError, "Another message"):
            _queued_reply([self.turn], "telegram-message")
