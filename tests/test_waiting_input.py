"""Tests for Antigravity ask_question and Codex request_user_input waiting states."""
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

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
ROOT = Path(__file__).resolve().parents[1]
AGY_ID = "2687b1ed-be41-436c-af54-f7f1579397dd"
CODEX_ID = "01a29d62-9c5e-7b41-9a3f-f48fe6ebcf50"
HIST_ID = "01a28c8e-74ea-7092-9b58-0fa6eed49e60"


def _create_codex_dbs(codex_home: Path, threads: list, turns: list) -> None:
    codex_home.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(codex_home / "state_5.sqlite"))) as con, con:
        con.execute(
            """
            CREATE TABLE threads (
                id TEXT PRIMARY KEY, rollout_path TEXT, cwd TEXT, title TEXT,
                name TEXT, archived INTEGER DEFAULT 0, source TEXT, originator TEXT
            )
            """
        )
        con.executemany(
            "INSERT INTO threads(id, rollout_path, cwd, title, name, archived, source, originator) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            threads,
        )
    with closing(sqlite3.connect(str(codex_home / "thread_history_1.sqlite"))) as con, con:
        con.execute(
            """
            CREATE TABLE thread_turns (
                thread_id TEXT, turn_id TEXT, rollout_ordinal INTEGER,
                status TEXT, started_at INTEGER, rollout_byte_offset INTEGER
            )
            """
        )
        con.executemany(
            "INSERT INTO thread_turns(thread_id, turn_id, rollout_ordinal, status, started_at, rollout_byte_offset) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            turns,
        )


def _jsonl(records: list) -> bytes:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records).encode("utf-8")


class WaitingInputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.codex = self.home / ".codex"
        self.db = Mock()
        for ctx in (
            patch.dict(os.environ, USERPROFILE=temp.name, HOME=temp.name, CODEX_HOME=str(self.codex),
                       ANTIGRAVITY_CSRF_TOKEN="", ANTIGRAVITY_LS_ADDRESS=""),
            patch.dict(sys.modules, clawd_daily_db=self.db),
            patch.object(sys, "path", sys.path[:]),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_antigravity_ask_question_hook_and_ls_protection(self):
        tracker = runpy.run_path(str(SCRIPTS / "session-tracker.py"))
        ws = str(self.home / "clawd-studio-kit")
        tracker["update_state"](dict(
            conversationId=AGY_ID, hookEventName="PreInvocation",
            invocationNum=0, workspacePaths=[ws], lastUserInput="确认架构方案",
        ), "antigravity")
        sessions = json.loads(tracker["STATE_FILE"].read_bytes())["sessions"]
        self.assertEqual(sessions[AGY_ID]["status"], "RUNNING")
        turn_start = sessions[AGY_ID]["turnStartTs"]

        # Unrelated PreToolUse must not mark waiting.
        tracker["update_state"](dict(
            conversationId=AGY_ID, hookEventName="PreToolUse",
            toolCall={"id": "t1", "name": "run_command"}, workspacePaths=[ws],
        ), "antigravity")
        sessions = json.loads(tracker["STATE_FILE"].read_bytes())["sessions"]
        self.assertEqual(sessions[AGY_ID]["status"], "RUNNING")

        # ask_question transitions into WAITING_FOR_INPUT and preserves task.
        tracker["update_state"](dict(
            conversationId=AGY_ID, hookEventName="PreToolUse",
            toolCall={"id": "t2", "name": "ask_question"}, workspacePaths=[ws],
        ), "antigravity")
        sessions = json.loads(tracker["STATE_FILE"].read_bytes())["sessions"]
        self.assertEqual(sessions[AGY_ID]["status"], "WAITING_FOR_INPUT")
        self.assertEqual(sessions[AGY_ID]["task"], "确认架构方案")

        # LS polling RUN_STATE_RUNNING must not clobber WAITING_FOR_INPUT.
        def stamp(delta):
            return datetime.fromtimestamp(sessions[AGY_ID]["updatedAt"] + delta, timezone.utc).isoformat()

        fake_resp = json.dumps({"conversations": [{
            "id": AGY_ID,
            "state": {"runState": "RUN_STATE_RUNNING", "updateTime": stamp(1)},
            "annotations": {"title": "架构讨论"},
        }]}).encode("utf-8")

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return fake_resp

        with patch.dict(os.environ, ANTIGRAVITY_LS_ADDRESS="127.0.0.1:9", ANTIGRAVITY_CSRF_TOKEN="tok"), \
                patch("urllib.request.urlopen", return_value=_Resp()):
            tracker["sync_from_ls"](sessions, time.time())
        self.assertEqual(sessions[AGY_ID]["status"], "WAITING_FOR_INPUT")

        # PostToolUse immediately resumes RUNNING (not throttled) and restores turnStartTs.
        tracker["update_state"](dict(
            conversationId=AGY_ID, hookEventName="PostToolUse",
            toolCall={"id": "t2", "name": "ask_question"}, workspacePaths=[ws],
        ), "antigravity")
        sessions = json.loads(tracker["STATE_FILE"].read_bytes())["sessions"]
        self.assertEqual(sessions[AGY_ID]["status"], "RUNNING")
        self.assertEqual(sessions[AGY_ID]["statusSince"], turn_start)

        # LS reporting RUN_STATE_IDLE cleans up a stale WAITING_FOR_INPUT session.
        sessions[AGY_ID]["status"] = "WAITING_FOR_INPUT"
        idle_resp = json.dumps({"conversations": [{
            "id": AGY_ID,
            "state": {"runState": "RUN_STATE_IDLE", "notFullyIdle": False, "updateTime": stamp(1)},
        }]}).encode("utf-8")
        fake_resp = idle_resp
        with patch.dict(os.environ, ANTIGRAVITY_LS_ADDRESS="127.0.0.1:9", ANTIGRAVITY_CSRF_TOKEN="tok"), \
                patch("urllib.request.urlopen", return_value=_Resp()):
            tracker["sync_from_ls"](sessions, time.time())
        self.assertEqual(sessions[AGY_ID]["status"], "DONE")

    def test_antigravity_pre_tool_use_stdout_allows_tool(self):
        env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                   CODEX_HOME=str(self.codex), ANTIGRAVITY_LS_ADDRESS="", ANTIGRAVITY_CSRF_TOKEN="")
        payload = {
            "conversationId": AGY_ID,
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "t1", "name": "ask_question"},
            "workspacePaths": [str(self.home / "demo")],
        }
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "session-tracker.py")],
            input=json.dumps(payload).encode("utf-8"),
            capture_output=True, env=env, check=True, timeout=15,
        )
        self.assertEqual(json.loads(proc.stdout), {"decision": "allow"})
        sessions = json.loads((self.home / ".cache/agy-sessions.json").read_bytes())["sessions"]
        self.assertEqual(sessions[AGY_ID]["status"], "WAITING_FOR_INPUT")

    def test_windows_installer_upgrades_legacy_agy_hooks(self):
        win = runpy.run_path(str(ROOT / "windows.py"))
        cmd = 'python.exe -I -X utf8 "session-tracker.py"'
        agy_file = self.home / ".gemini/config/hooks.json"
        agy_file.parent.mkdir(parents=True)
        # Seed legacy 4-event hook shape (without PreToolUse).
        agy_file.write_text(json.dumps({"clawd-studio": win["agy_hooks"](cmd, legacy=True)}), encoding="utf-8")
        changes = win["hook_updates"](cmd, cmd)
        updated = changes[agy_file]["clawd-studio"]
        self.assertIn("PreToolUse", updated)
        self.assertEqual(updated["PreToolUse"][0]["matcher"], "^ask_question$")
        # Hand-edited hook must still abort.
        agy_file.write_text(json.dumps({"clawd-studio": {"Stop": []}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            win["hook_updates"](cmd, cmd)

    def test_codex_sync_and_async_request_user_input_with_rotated_rollout(self):
        rollout_dir = self.codex / "sessions"
        rollout_dir.mkdir(parents=True)
        # Dual-UUID rotated rollout filename.
        rollout = rollout_dir / f"rollout-2026-12-26T10-00-00-{CODEX_ID}_{HIST_ID}.jsonl"
        header = _jsonl([{"type": "session_meta", "payload": {"id": CODEX_ID}}])
        turn_start = _jsonl([
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "turn-1"}},
            {"type": "response_item", "payload": {
                "type": "function_call", "call_id": "call_sync", "name": "request_user_input",
            }},
        ])
        rollout.write_bytes(header + turn_start)
        raw_path = ("\\\\?\\" + str(rollout)) if os.name == "nt" else str(rollout)
        now = int(time.time())
        sub_id = "01a29d62-9c5e-7b41-9a3f-f48fe6ebcf51"
        sub_rollout = rollout_dir / f"rollout-2026-12-26T10-00-00-{sub_id}.jsonl"
        sub_rollout.write_bytes(_jsonl([
            {"type": "session_meta", "payload": {"id": sub_id}},
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "sub-1"}},
            {"type": "response_item", "payload": {
                "type": "function_call", "call_id": "c_sub", "name": "request_user_input",
            }},
        ]))
        _create_codex_dbs(
            self.codex,
            threads=[
                (CODEX_ID, raw_path, str(self.home / "project"), "原任务标题", "核对发布方案",
                 0, "vscode", "Codex Desktop"),
                (sub_id, str(sub_rollout), str(self.home / "project"), "子代理", "",
                 0, '{"subagent":{"other":"guardian"}}', "Codex Desktop"),
            ],
            turns=[
                (HIST_ID, "turn-1", 1, "inProgress", now - 30, len(header)),
                (sub_id, "sub-1", 1, "inProgress", now - 30, 0),
            ],
        )

        mod = runpy.run_path(str(SCRIPTS / "clawd_sessions.py"))
        monitor = mod["CodexWaitMonitor"]()
        waiting = monitor.waiting_threads(now=now)
        self.assertEqual(set(waiting), {CODEX_ID})
        self.assertEqual(waiting[CODEX_ID]["status"], "WAITING_FOR_INPUT")
        self.assertEqual(waiting[CODEX_ID]["title"], "核对发布方案")

        # Partial trailing line without newline must not clear waiting state.
        with rollout.open("ab") as fh:
            fh.write(b'{"type":"response_item","payload":{"type":"function_call_output","call_id":"call_sync"}}')
        self.assertIn(CODEX_ID, monitor.waiting_threads(now=now))
        # Finishing the newline clears sync request_user_input.
        with rollout.open("ab") as fh:
            fh.write(b"\n")
        self.assertEqual(monitor.waiting_threads(now=now), {})

        # Async request stays waiting after function_call_output until user reply arrives.
        with rollout.open("ab") as fh:
            fh.write(_jsonl([
                {"type": "response_item", "payload": {
                    "type": "function_call", "call_id": "call_async", "name": "request_user_input_async",
                }},
                {"type": "response_item", "payload": {
                    "type": "function_call_output", "call_id": "call_async", "output": "queued",
                }},
            ]))
        self.assertIn(CODEX_ID, monitor.waiting_threads(now=now))

        with rollout.open("ab") as fh:
            fh.write(_jsonl([
                {"type": "response_item", "payload": {
                    "type": "message", "role": "user",
                    "content": [{"type": "input_text",
                                 "text": "<send_user_message_question_reply> call_async: 选方案 B"}],
                }},
            ]))
        self.assertEqual(monitor.waiting_threads(now=now), {})

    def test_hud_and_board_surface_waiting_codex_even_without_hook_cache(self):
        rollout_dir = self.codex / "sessions"
        rollout_dir.mkdir(parents=True)
        rollout = rollout_dir / f"rollout-2026-12-26T10-00-00-{CODEX_ID}.jsonl"
        header = _jsonl([{"type": "session_meta", "payload": {"id": CODEX_ID}}])
        turn_body = _jsonl([
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "t-live"}},
            {"type": "response_item", "payload": {
                "type": "function_call", "call_id": "c1", "name": "request_user_input",
            }},
        ])
        rollout.write_bytes(header + turn_body)
        now = int(time.time())
        _create_codex_dbs(
            self.codex,
            threads=[(CODEX_ID, str(rollout), str(self.home / "demo"), "部署前核对", "",
                      0, "vscode", "Codex Desktop")],
            turns=[(CODEX_ID, "t-live", 1, "inProgress", now - 20, len(header))],
        )
        # Populate 12 newer DONE sessions to verify waiting Codex is still pinned at index 0.
        cache = self.home / ".cache/agy-sessions.json"
        cache.parent.mkdir(parents=True, exist_ok=True)
        rows = {f"done:{i}": {"id": f"done:{i}", "status": "DONE", "updatedAt": now + i} for i in range(12)}
        cache.write_text(json.dumps({"sessions": rows}), encoding="utf-8")

        hud = runpy.run_path(str(SCRIPTS / "agy-hud-web"))
        visible = hud["load_sessions"]()
        self.assertEqual(visible[0]["id"], "codex:" + CODEX_ID)
        self.assertEqual(visible[0]["status"], "WAITING_FOR_INPUT")
        self.assertEqual(visible[0]["conversationTitle"], "部署前核对")

        board = runpy.run_path(str(SCRIPTS / "agy-board"))
        self.assertIn("REPLY", board["render"]())
