"""Exercise the real hook with isolated state and a recording notification sink."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


TRACKER = Path(__file__).resolve().parents[1] / "scripts" / "session-tracker.py"


class NotificationTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ, HOME=home.name, USERPROFILE=home.name,
                         ANTIGRAVITY_LS_ADDRESS="", ANTIGRAVITY_CSRF_TOKEN="")
        env.start()
        self.addCleanup(env.stop)
        self.db = Mock()
        with patch.dict(sys.modules, clawd_daily_db=self.db), patch.object(sys, "path", sys.path.copy()):
            sys.path.insert(0, str(TRACKER.parent))
            self.hook = runpy.run_path(str(TRACKER))
        self.assertEqual(self.hook["STATE_FILE"].parent, Path(home.name) / ".cache")
        self.notify = self.db.send_desktop_notify

    def turn(self, seconds, source="codex", platform="darwin", **stop):
        update = self.hook["update_state"]
        payload = {"session_id": "test", "cwd": "/tmp/demo", "prompt": "example"}
        start = "UserPromptSubmit" if source == "codex" else "PreInvocation"
        with patch.dict(update.__globals__, sys=Mock(platform=platform),
                        now_ts=Mock(side_effect=[100, 100 + seconds])):
            update(dict(payload, hookEventName=start), source)
            update(dict(payload, hookEventName="Stop", **stop), source)
        sessions = json.loads(self.hook["STATE_FILE"].read_text(encoding="utf-8"))["sessions"]
        return sessions["codex:test" if source == "codex" else "test"]

    @patch("subprocess.run")
    def test_running_island_keeps_completion_and_unread_without_banner(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, b'ASN:0x0-0x1-"Clawd_Float":\n')
        for source in ("codex", "antigravity"):
            state = self.turn(31, source)
            self.assertEqual(state["status"], "DONE")
            self.assertTrue(state["unread"])
        self.notify.assert_not_called()
        self.assertEqual(run.call_args.args[0][-1], "bundleID=local.clawdstudio.float")

    @patch("subprocess.run")
    def test_quitting_restores_next_completion_at_threshold(self, run):
        run.side_effect = [subprocess.CompletedProcess([], 0, b"ASN:0x0-0x1:"),
                           subprocess.CompletedProcess([], 0, b"\n")]
        self.turn(31)
        self.turn(20)
        self.notify.assert_called_once_with("✔ Codex 已完成 [tmp/demo] (20s)", "example", urgency="normal")

    @patch("subprocess.run")
    def test_errors_always_notify_even_for_short_turns(self, run):
        state = self.turn(1, error="test error")
        self.assertEqual(state["status"], "ERROR")
        self.assertTrue(state["unread"])
        self.notify.assert_called_once_with("✖ Codex 出错 [tmp/demo]", "test error", urgency="critical")
        run.assert_not_called()

    @patch("subprocess.run")
    def test_lookup_failure_falls_back_to_desktop(self, run):
        run.side_effect = [FileNotFoundError(), subprocess.TimeoutExpired("lsappinfo", 0.3),
                           subprocess.CompletedProcess([], 1, b"ASN:invalid")]
        for _ in range(3):
            self.turn(30, "antigravity")
        self.assertEqual(self.notify.call_count, 3)

    @patch("subprocess.run")
    def test_short_cancelled_and_background_turns_stay_quiet(self, run):
        self.turn(19)
        self.turn(30, terminationReason="USER_CANCELED")
        self.turn(30, fullyIdle=False)
        self.notify.assert_not_called()
        run.assert_not_called()

    @patch("subprocess.run")
    def test_linux_uses_existing_notifications(self, run):
        self.turn(20, platform="linux")
        self.notify.assert_called_once()
        run.assert_not_called()

    @patch("subprocess.run")
    def test_windows_uses_existing_notifications(self, run):
        self.turn(20, platform="win32")
        self.notify.assert_called_once()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
