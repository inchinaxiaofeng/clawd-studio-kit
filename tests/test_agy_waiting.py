"""Tests for Antigravity ask_question WAITING_FOR_INPUT tracking and recovery."""
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
CID = "47bcd52d-6919-415e-8b20-d9896b252446"


class AntigravityWaitingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.db = Mock()
        self.env = dict(
            os.environ,
            HOME=str(self.home),
            USERPROFILE=str(self.home),
            CODEX_HOME=str(self.home / ".codex"),
            ANTIGRAVITY_LS_ADDRESS="",
            ANTIGRAVITY_CSRF_TOKEN="",
        )
        for ctx in (
            patch.dict(os.environ, self.env, clear=True),
            patch.dict(sys.modules, clawd_daily_db=self.db),
            patch.object(sys, "path", sys.path[:]),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.hook = runpy.run_path(str(SCRIPTS / "session-tracker.py"))
        self.assertTrue(self.hook["STATE_FILE"].is_relative_to(self.home))

    def run_hook(self, payload):
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "session-tracker.py")],
            input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            capture_output=True,
            env=self.env,
            check=True,
            timeout=15,
        )
        return json.loads(proc.stdout)

    def sessions(self):
        state = self.hook["STATE_FILE"]
        return json.loads(state.read_text(encoding="utf-8"))["sessions"] if state.exists() else {}

    def test_ask_question_lifecycle_and_privacy_via_subprocess(self):
        ws = str(self.home / "proj")
        self.assertEqual(
            self.run_hook({
                "conversationId": CID,
                "hookEventName": "PreInvocation",
                "invocationNum": 0,
                "workspacePaths": [ws],
                "lastUserInput": "检查等待态",
            }),
            {},
        )
        first = self.sessions()[CID]
        self.assertEqual(first["status"], "RUNNING")

        # Unrelated PreToolUse must allow and leave status unchanged.
        self.assertEqual(
            self.run_hook({
                "conversationId": CID,
                "hookEventName": "PreToolUse",
                "workspacePaths": [ws],
                "toolCall": {"id": "toolu_cmd", "name": "run_command", "args": {"CommandLine": "ls"}},
            }),
            {"decision": "allow"},
        )
        self.assertEqual(self.sessions()[CID]["status"], "RUNNING")

        # ask_question PreToolUse must allow and transition to WAITING_FOR_INPUT without storing args.
        self.assertEqual(
            self.run_hook({
                "conversationId": CID,
                "hookEventName": "PreToolUse",
                "workspacePaths": [ws],
                "stepIdx": 22,
                "toolCall": {
                    "id": "toolu_ask",
                    "name": "ask_question",
                    "args": {"questions": [{"question": "SECRET_QUESTION_TEXT", "options": ["SECRET_OPT"]}]},
                },
            }),
            {"decision": "allow"},
        )
        waiting = self.sessions()[CID]
        self.assertEqual(waiting["status"], "WAITING_FOR_INPUT")
        self.assertEqual(waiting["lastEvent"], "PreToolUse")
        self.assertNotIn("SECRET_QUESTION_TEXT", self.hook["STATE_FILE"].read_text(encoding="utf-8"))
        self.assertNotIn("SECRET_OPT", self.hook["STATE_FILE"].read_text(encoding="utf-8"))

        # PostToolUse immediately restores RUNNING (even within 5s) and resets statusSince to turnStartTs.
        self.assertEqual(
            self.run_hook({
                "conversationId": CID,
                "hookEventName": "PostToolUse",
                "workspacePaths": [ws],
                "stepIdx": 22,
                "toolCall": {"id": "toolu_ask", "name": "ask_question", "args": {}},
            }),
            {},
        )
        resumed = self.sessions()[CID]
        self.assertEqual(resumed["status"], "RUNNING")
        self.assertEqual(resumed["statusSince"], first["turnStartTs"])

        # Canceling while waiting transitions to CANCELED.
        self.assertEqual(
            self.run_hook({
                "conversationId": CID,
                "hookEventName": "PreToolUse",
                "workspacePaths": [ws],
                "toolCall": {"id": "toolu_ask2", "name": "ask_question", "args": {}},
            }),
            {"decision": "allow"},
        )
        self.assertEqual(self.sessions()[CID]["status"], "WAITING_FOR_INPUT")
        self.assertEqual(
            self.run_hook({
                "conversationId": CID,
                "hookEventName": "Stop",
                "workspacePaths": [ws],
                "terminationReason": "USER_CANCELED",
                "fullyIdle": True,
            }),
            {"decision": "allow"},
        )
        self.assertEqual(self.sessions()[CID]["status"], "CANCELED")

    def test_sync_from_ls_preserves_waiting_on_running_and_clears_on_terminal(self):
        ts = time.time()
        older = ts - 10
        newer_iso = datetime.fromtimestamp(ts + 5, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        def mock_ls(run_state, not_fully_idle=False):
            body = json.dumps({
                "conversations": [{
                    "id": CID,
                    "state": {
                        "runState": run_state,
                        "updateTime": newer_iso,
                        "notFullyIdle": not_fully_idle,
                    },
                    "annotations": {"title": "测试会话"},
                }]
            }).encode("utf-8")
            resp = Mock()
            resp.read.return_value = body
            resp.__enter__ = lambda s: s
            resp.__exit__ = lambda s, *a: False
            return resp

        with patch.dict(os.environ, {"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9999", "ANTIGRAVITY_CSRF_TOKEN": "tok"}):
            # RUN_STATE_RUNNING must not overwrite WAITING_FOR_INPUT or bump updatedAt.
            sessions = {CID: {"id": CID, "status": "WAITING_FOR_INPUT", "statusSince": older, "updatedAt": older}}
            with patch("urllib.request.urlopen", return_value=mock_ls("RUN_STATE_RUNNING")):
                self.hook["sync_from_ls"](sessions, ts)
            self.assertEqual(sessions[CID]["status"], "WAITING_FOR_INPUT")
            self.assertEqual(sessions[CID]["statusSince"], older)
            self.assertEqual(sessions[CID]["updatedAt"], older)

            # RUN_STATE_CANCELLING must clear WAITING_FOR_INPUT -> CANCELED.
            sessions = {CID: {"id": CID, "status": "WAITING_FOR_INPUT", "statusSince": older, "updatedAt": older}}
            with patch("urllib.request.urlopen", return_value=mock_ls("RUN_STATE_CANCELLING")):
                self.hook["sync_from_ls"](sessions, ts)
            self.assertEqual(sessions[CID]["status"], "CANCELED")

            # RUN_STATE_IDLE must clear WAITING_FOR_INPUT -> DONE and mark unread when recent.
            sessions = {CID: {"id": CID, "status": "WAITING_FOR_INPUT", "statusSince": older, "updatedAt": older}}
            with patch("urllib.request.urlopen", return_value=mock_ls("RUN_STATE_IDLE", not_fully_idle=False)):
                self.hook["sync_from_ls"](sessions, ts)
            self.assertEqual(sessions[CID]["status"], "DONE")
            self.assertTrue(sessions[CID]["unread"])

    def test_confirmed_finishes_recovers_stale_agy_waiting(self):
        now = time.time()
        db_path = self.home / ".gemini" / "antigravity" / "conversation_summaries.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        end_ts = now - 10
        end_iso = datetime.fromtimestamp(end_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with closing(sqlite3.connect(db_path)) as conn:
            conn.execute(
                "CREATE TABLE conversation_summaries "
                "(conversation_id TEXT, title TEXT, source TEXT, status TEXT, not_fully_idle INT, killed INT, last_modified_time TEXT)"
            )
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                (CID, "测试", "desktop", "CASCADE_RUN_STATUS_IDLE", 0, 0, end_iso),
            )
            conn.commit()
        sessions = {
            CID: {
                "id": CID,
                "source": "antigravity",
                "status": "WAITING_FOR_INPUT",
                "updatedAt": now - 30,
                "statusSince": now - 30,
            }
        }
        mod = runpy.run_path(str(SCRIPTS / "clawd_sessions.py"))
        recovered = mod["confirmed_finishes"](sessions, now)
        self.assertIn(CID, recovered)
        self.assertEqual(recovered[CID]["status"], "DONE")
        self.assertEqual(recovered[CID]["lastEvent"], "IndexConfirmed")
        self.assertTrue(recovered[CID]["unread"])

    def test_hud_and_board_promote_agy_waiting(self):
        self.hook["update_state"]({
            "conversationId": CID,
            "hookEventName": "PreInvocation",
            "invocationNum": 0,
            "workspacePaths": [str(self.home / "proj")],
            "lastUserInput": "确认方案",
        }, "antigravity")
        self.hook["update_state"]({
            "conversationId": CID,
            "hookEventName": "PreToolUse",
            "workspacePaths": [str(self.home / "proj")],
            "toolCall": {"id": "t1", "name": "ask_question", "args": {}},
        }, "antigravity")
        rows = self.sessions()
        rows[CID]["updatedAt"] = time.time() - 2 * 86400
        for i in range(12):
            key = f"codex:{i}"
            rows[key] = {"id": key, "status": "DONE", "updatedAt": time.time()}
        self.hook["write_state"](rows, time.time())

        hud = runpy.run_path(str(SCRIPTS / "agy-hud-web"))
        visible = hud["load_sessions"]()
        self.assertEqual(visible[0]["id"], CID)
        self.assertEqual(visible[0]["status"], "WAITING_FOR_INPUT")

        board = runpy.run_path(str(SCRIPTS / "agy-board"))
        self.assertIn("REPLY", board["render"]())
        self.assertEqual(board["clear_finished"](), 12)
        self.assertIn(CID, self.sessions())

    def test_forward_to_clawd_pretooluse_ask_question(self):
        rt = self.home / ".clawd" / "runtime.json"
        rt.parent.mkdir(parents=True, exist_ok=True)
        rt.write_text(json.dumps({"port": 23456}), encoding="utf-8")
        sent = []

        def fake_open(req, timeout=0.3):
            sent.append(json.loads(req.data.decode("utf-8")))
            resp = Mock()
            resp.__enter__ = lambda s: s
            resp.__exit__ = lambda s, *a: False
            return resp

        with patch("urllib.request.urlopen", side_effect=fake_open):
            self.hook["forward_to_clawd"]({
                "conversationId": CID,
                "hookEventName": "PreToolUse",
                "toolCall": {"name": "run_command"},
            })
            self.assertEqual(sent, [])
            self.hook["forward_to_clawd"]({
                "conversationId": CID,
                "hookEventName": "PreToolUse",
                "toolCall": {"name": "ask_question"},
            })
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]["state"], "attention")
            self.assertEqual(sent[0]["event"], "PreToolUse")

    def test_windows_agy_hooks_include_pretooluse_and_upgrade_legacy(self):
        win = runpy.run_path(str(ROOT / "windows.py"))
        cmd = 'python -I -X utf8 "session-tracker.py"'
        hooks = win["agy_hooks"](cmd)
        self.assertEqual(hooks["PreToolUse"][0]["matcher"], "^ask_question$")
        legacy = win["agy_hooks"](cmd, legacy=True)
        self.assertNotIn("PreToolUse", legacy)

        agy_path = win["AGY"]
        agy_path.parent.mkdir(parents=True, exist_ok=True)
        agy_path.write_text(json.dumps({"clawd-studio": legacy}), encoding="utf-8")
        changes = win["hook_updates"](cmd, cmd)
        self.assertIn(agy_path, changes)
        hooks["PreToolUse"][0]["matcher"] = "ask_question"
        agy_path.write_text(json.dumps({"clawd-studio": hooks}), encoding="utf-8")
        changes = win["hook_updates"](cmd, cmd)
        self.assertEqual(changes[agy_path]["clawd-studio"]["PreToolUse"][0]["matcher"], "^ask_question$")


if __name__ == "__main__":
    unittest.main()
