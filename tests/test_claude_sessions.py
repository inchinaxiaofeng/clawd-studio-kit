"""Claude Code hooks use only mock payloads, a private profile and no real toasts."""
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
SID = "01234567-89ab-4cde-8000-0123456789ab"


class ClaudeSessions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.db = Mock()
        for ctx in (
            patch.dict(os.environ, USERPROFILE=temp.name, HOME=temp.name, CODEX_HOME=str(self.home / ".codex"),
                       ANTIGRAVITY_CSRF_TOKEN="", ANTIGRAVITY_LS_ADDRESS=""),
            patch.dict(sys.modules, clawd_daily_db=self.db),
            patch.object(sys, "path", sys.path[:]),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.hook = runpy.run_path(str(SCRIPTS / "session-tracker.py"))
        self.assertTrue(self.hook["STATE_FILE"].is_relative_to(self.home))

    def fire(self, event, **extra):
        payload = dict(session_id=SID, hook_event_name=event, cwd=str(self.home / "demo"), **extra)
        self.hook["update_state"](payload, "claude")
        return self.sessions().get("claude:" + SID)

    def sessions(self):
        state = self.hook["STATE_FILE"]
        return json.loads(state.read_bytes())["sessions"] if state.exists() else {}

    def test_lifecycle_and_approval_preserve_request(self):
        self.assertIsNone(self.fire("SessionStart", source="startup"))
        first = self.fire("UserPromptSubmit", prompt="核对进度", transcript_path="not-read.jsonl")
        self.assertEqual((first["status"], first["source"], first["isCLI"]), ("RUNNING", "claude", True))
        wait = self.fire("PermissionRequest", tool_name="Bash", tool_input={"command": "not-copied"})
        self.assertEqual(wait["status"], "WAITING_FOR_APPROVAL")
        self.assertEqual(self.fire("Notification", notification_type="permission_prompt",
                                   message="not-copied")["status"], "WAITING_FOR_APPROVAL")
        run = self.fire("PostToolUseFailure", error="not-copied")
        self.assertEqual(run["status"], "RUNNING")
        self.assertEqual(run["statusSince"], first["turnStartTs"])
        self.assertEqual(self.fire("PreToolUse", tool_name="AskUserQuestion")["status"], "WAITING_FOR_INPUT")
        prompt = self.fire("PermissionRequest", tool_name="AskUserQuestion")
        self.assertEqual(prompt["status"], "WAITING_FOR_INPUT")
        self.assertEqual(self.fire("Notification", notification_type="permission_prompt")["status"],
                         "WAITING_FOR_INPUT")
        self.assertEqual(self.fire("PostToolUse")["status"], "RUNNING")
        done = self.fire("Stop", last_assistant_message="not-copied")
        self.assertEqual((done["status"], done["task"], done["unread"]), ("DONE", "核对进度", True))
        self.assertNotIn("not-copied", json.dumps(done))
        self.assertNotIn("not-read", json.dumps(done))
        self.assertEqual(self.fire("Notification", notification_type="idle_prompt"), done)
        self.assertEqual(self.fire("SessionEnd", reason="prompt_input_exit"), done)
        self.db.record_ai_session.assert_not_called()
        resumed = self.fire("SessionStart", source="resume", session_title="我的工作")
        self.assertEqual((resumed["title"], resumed["unread"], resumed["status"]), ("我的工作", False, "IDLE"))
        self.assertEqual(self.fire("UserPromptSubmit", prompt="继续")["status"], "RUNNING")

    def test_error_is_not_overwritten_on_exit(self):
        self.fire("UserPromptSubmit", prompt="测试")
        failed = self.fire("StopFailure", error="rate_limit", error_details="not-copied")
        self.assertEqual((failed["status"], failed["unread"]), ("ERROR", True))
        self.assertEqual(self.fire("SessionEnd", reason="other"), failed)
        self.db.send_desktop_notify.assert_called_once()
        self.assertIn("Claude Code", self.db.send_desktop_notify.call_args.args[0])
        self.assertFalse(self.fire("UserPromptSubmit", prompt="重试")["unread"])
        self.assertEqual(self.fire("Interrupt")["status"], "CANCELED")
        self.fire("UserPromptSubmit", prompt="再次重试")
        self.assertEqual(self.fire("SessionEnd", reason="clear")["status"], "CANCELED")

    def test_separate_agents_and_sources(self):
        self.assertIsNone(self.fire("SessionEnd"))
        initial = self.fire("UserPromptSubmit", prompt="主任务")
        self.assertEqual(self.fire("PermissionRequest", agent_id="child"), initial)
        self.assertEqual(self.fire("SessionStart", source="compact"), initial)
        self.hook["update_state"](dict(session_id=SID, hook_event_name="UserPromptSubmit", prompt="other"), "codex")
        self.hook["sync_only"]()
        self.assertEqual(set(self.sessions()), {"claude:" + SID, "codex:" + SID})

    def test_hud_promotes_waiting_session_and_terminal_clear_keeps_it(self):
        self.fire("SessionStart", source="resume", session_title="计划")
        self.fire("UserPromptSubmit", prompt="确认需求")
        self.fire("Notification", notification_type="elicitation_dialog")
        rows = self.sessions()
        rows["claude:" + SID]["updatedAt"] = time.time() - 2 * 86400
        for i in range(12):
            key = "codex:" + str(i)
            rows[key] = dict(id=key, status="DONE", updatedAt=time.time())
        self.hook["write_state"](rows, time.time())
        hud = runpy.run_path(str(SCRIPTS / "agy-hud-web"))
        row = hud["load_sessions"]()[0]
        self.assertEqual((row["conversationTitle"], row["requestPreview"]), ("计划", "确认需求"))
        self.assertEqual(row["status"], "WAITING_FOR_INPUT")
        board = runpy.run_path(str(SCRIPTS / "agy-board"))
        self.assertIn("REPLY", board["render"]())
        self.assertEqual(board["clear_finished"](), 12)
        self.assertIn("claude:" + SID, self.sessions())
