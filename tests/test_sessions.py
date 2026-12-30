"""Session hooks and HUD recovery with an isolated HOME and synthetic client indexes."""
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
from threading import Thread
from urllib.request import urlopen
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
CID = "00000000-0000-4000-8000-000000000001"


class SessionTests(unittest.TestCase):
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
        self.state = self.hook["STATE_FILE"]
        self.state.parent.mkdir(exist_ok=True)
        self.hud = runpy.run_path(str(SCRIPTS / "agy-hud-web"))
        self.assertIn(self.home, self.state.parents)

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

        # An unrelated tool must not change status or receive an approval decision.
        self.assertEqual(
            self.run_hook({
                "conversationId": CID,
                "hookEventName": "PreToolUse",
                "workspacePaths": [ws],
                "toolCall": {"id": "toolu_cmd", "name": "run_command", "args": {"CommandLine": "ls"}},
            }),
            {},
        )
        self.assertEqual(self.sessions()[CID]["status"], "RUNNING")

        # Wait for input without storing tool arguments.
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

        self.run_hook({
            "conversationId": CID, "hookEventName": "PostToolUse",
            "toolCall": {"name": "run_command"},
        })
        self.assertEqual(self.sessions()[CID], waiting)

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
        self.assertEqual(mod["confirmed_finishes"](sessions, end_ts + 4), {})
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
        for i in range(52):
            key = f"codex:{i}"
            rows[key] = {"id": key, "status": "DONE", "updatedAt": time.time()}
        self.hook["write_state"](rows, time.time())
        self.hud["clear_finished_sessions"]()
        self.assertEqual(set(self.sessions()), {CID})
        self.hook["write_state"](rows, time.time())

        hud = runpy.run_path(str(SCRIPTS / "agy-hud-web"))
        visible = hud["load_sessions"]()
        self.assertEqual(visible[0]["id"], CID)
        self.assertEqual(visible[0]["status"], "WAITING_FOR_INPUT")

        board = runpy.run_path(str(SCRIPTS / "agy-board"))
        self.assertIn("REPLY", board["render"]())
        self.assertEqual(board["clear_finished"](), 52)
        self.assertIn(CID, self.sessions())

    def emit(self, cid, event, source="codex", **fields):
        self.hook["update_state"](dict(session_id=cid, hookEventName=event, **fields), source)

    def test_shutdown_alone_cannot_recreate_a_cleared_project(self):
        self.emit("project", "SessionEnd", cwd="/work/demo")
        self.emit("task", "SessionEnd", cwd="/", prompt="real")
        self.emit("error", "SessionEnd", cwd="/", error="failed")
        self.emit("bg", "SessionEnd", cwd="/", fullyIdle=False)
        self.hook["sync_only"]()
        self.assertNotIn("codex:project", self.sessions())
        self.assertEqual({k: v["status"] for k, v in self.sessions().items()},
                         {"codex:task": "DONE",
                          "codex:error": "ERROR", "codex:bg": "BG_WAIT"})

    def test_late_callbacks_do_not_replay_a_finish_or_end_the_next_turn(self):
        for source, start in [("codex", "UserPromptSubmit"), ("antigravity", "PreInvocation")]:
            key = "codex:card" if source == "codex" else "card"
            self.emit("card", start, source, turn_id="first", prompt="one")
            self.emit("card", "Stop", source, turn_id="first")
            before = self.sessions()
            before[key]["unread"] = False
            self.state.write_text(json.dumps({"sessions": before}))
            feed = self.hook["EVENTS_FILE"].read_bytes()
            for event in ("PostToolUse", "SessionEnd", "SessionStart", "Stop"):
                self.emit("card", event, source, cwd="/work/project")
            self.assertEqual(before, self.sessions())
            self.assertEqual(self.hook["EVENTS_FILE"].read_bytes(), feed)
            self.emit("card", start, source, turn_id="next", prompt="two")
            self.emit("card", "Stop", source, turn_id="first")
            self.assertEqual(self.sessions()[key]["status"], "RUNNING")
            self.emit("card", "Stop", source, turn_id="next")
            self.assertTrue(self.sessions()[key]["unread"])

    def test_tool_throttle_compares_the_previous_hook_and_preserves_background(self):
        with patch("time.time", return_value=100):
            self.emit("card", "PreInvocation", "antigravity")
        for ts, expected in [(101, 100), (106, 106)]:
            with patch("time.time", return_value=ts):
                self.emit("card", "PostToolUse", "antigravity")
            self.assertEqual(self.sessions()["card"]["updatedAt"], expected)
        self.emit("card", "Stop", "antigravity", fullyIdle=False)
        self.emit("card", "PostToolUse", "antigravity")
        self.assertEqual(self.sessions()["card"]["status"], "BG_WAIT")
        self.emit("card", "Stop", "antigravity", fullyIdle=True)
        self.assertEqual(self.sessions()["card"]["status"], "DONE")

    def test_history_repairs_shutdown_time_and_only_finishes_the_current_turn(self):
        segment = "00000000-0000-0000-0000-000000000002"
        with closing(sqlite3.connect(self.home / "state_5.sqlite")) as db, db:
            db.execute("CREATE TABLE threads(id, rollout_path)")
            db.executemany("INSERT INTO threads VALUES (?,?)", [
                ("old", "/rollout-old.jsonl"), ("busy", "/rollout-busy.jsonl"),
                ("rotated", f"/rollout-rotated_{segment}.jsonl")])
        with closing(sqlite3.connect(self.home / "thread_history_1.sqlite")) as db, db:
            db.execute("CREATE TABLE thread_turns(thread_id, turn_id, rollout_ordinal, status, completed_at)")
            db.executemany("INSERT INTO thread_turns VALUES (?,?,?,?,?)", [
                ("old", "one", 1, "completed", 200), ("busy", "one", 1, "completed", 200),
                ("busy", "two", 2, "inProgress", None), (segment, "latest", 1, "completed", 990)])
        old = dict(status="DONE", lastEvent="SessionEnd", turnStartTs=100, updatedAt=900, unread=False)
        rows = {"codex:old": old, "codex:busy": dict(status="RUNNING", updatedAt=150),
                "codex:rotated": dict(status="RUNNING", updatedAt=950, turnId="other")}
        with patch.dict(os.environ, CODEX_HOME=str(self.home)):
            repair = self.hook["confirmed_finishes"]
            self.assertEqual(repair(rows, 1000), {})
            rows["codex:rotated"]["turnId"] = "latest"
            fixed = repair(rows, 1000, repair_shutdowns=True)
        self.assertEqual(set(fixed), {"codex:old", "codex:rotated"})
        self.assertFalse(fixed["codex:old"]["unread"])
        self.assertEqual(fixed["codex:old"]["updatedAt"], 200)
        self.assertTrue(fixed["codex:rotated"]["unread"])
        self.assertEqual(fixed["codex:rotated"]["statusSince"], 990)

    def test_older_agy_snapshot_cannot_finish_a_newer_turn(self):
        rows = {"one": dict(status="RUNNING", updatedAt=100)}
        state = {"runState": "RUN_STATE_IDLE", "updateTime": "1970-01-01T00:01:30Z"}
        with patch.dict(os.environ, ANTIGRAVITY_LS_ADDRESS="localhost", ANTIGRAVITY_CSRF_TOKEN="fixture"), \
             patch("urllib.request.urlopen") as request:
            def sync():
                request.return_value.__enter__.return_value.read.return_value = json.dumps(
                    {"conversations": [{"id": "one", "state": state}]}).encode()
                self.hook["sync_from_ls"](rows, 180)
            sync()
            self.assertEqual(rows["one"], dict(status="RUNNING", updatedAt=100))
            state.update(updateTime="1970-01-01T00:02:00Z", notFullyIdle=True)
            sync()
            self.assertEqual(rows["one"]["status"], "BG_WAIT")
            state.update(updateTime="1970-01-01T00:02:30Z", notFullyIdle=False)
            sync()
            self.assertEqual(rows["one"]["statusSince"], 150)
            self.assertTrue(rows["one"]["unread"])

    def test_fresh_finishes_stay_visible_even_with_fifty_other_running_cards(self):
        now = time.time()
        rows = {str(i): dict(id=str(i), status="RUNNING", updatedAt=now - i) for i in range(54)}
        rows["old"] = dict(id="old", status="DONE", unread=True, updatedAt=now-500)
        for key in ("codex:example", "agy"):
            rows[key] = dict(id=key, status="RUNNING", updatedAt=now-310)
        self.state.write_text(json.dumps({"sessions": rows}))
        before = {row["id"] for row in self.hud["load_sessions"]()}
        self.assertEqual(before, set(rows) - {"old"})
        for key in ("codex:example", "agy"):
            rows[key].update(status="DONE", statusSince=now-15, updatedAt=now-15, unread=True)
        self.state.write_text(json.dumps({"sessions": rows}))
        self.db.list_today_tasks.return_value = []
        with self.hud["ThreadingHTTPServer"](("127.0.0.1", 0), self.hud["Handler"]) as server:
            thread = Thread(target=server.handle_request, daemon=True)
            thread.start()
            with urlopen(f"http://127.0.0.1:{server.server_port}/api/state", timeout=3) as response:
                after = json.load(response)["sessions"]
            thread.join(3)
        self.assertEqual({row["id"] for row in after}, before)
        self.assertEqual({row["id"] for row in after[:2]}, {"codex:example", "agy"})

    def test_agy_idle_recovery_requires_a_newer_fully_idle_record(self):
        now = time.time()
        path = self.home / ".gemini/antigravity"
        path.mkdir(parents=True)
        states = [("done", 10, 0), ("old", 360, 0), ("prior", 400, 0), ("busy", 10, 1)]
        with closing(sqlite3.connect(path / "conversation_summaries.db")) as db, db:
            db.execute("CREATE TABLE conversation_summaries(conversation_id,status,last_modified_time,not_fully_idle,killed)")
            db.executemany("INSERT INTO conversation_summaries VALUES (?,'CASCADE_RUN_STATUS_IDLE',?,?,0)", [
                (key, datetime.fromtimestamp(now-age).astimezone().isoformat(), busy)
                for key, age, busy in states])
        rows = {k: dict(id=k, status="RUNNING", updatedAt=now-370, unread=False) for k, _, _ in states}
        rows["busy"]["status"] = "BG_WAIT"
        self.state.write_text(json.dumps({"sessions": rows}))
        recovered = {r["id"]: r for r in self.hud["load_sessions"]()}
        self.assertEqual(recovered["done"]["status"], "DONE")
        self.assertTrue(recovered["done"]["unread"])
        self.assertAlmostEqual(recovered["old"]["statusSince"], now-360, places=4)
        self.assertFalse(recovered["old"]["unread"])
        self.assertEqual(recovered["prior"]["status"], "RUNNING")
        self.assertEqual(recovered["busy"]["status"], "BG_WAIT")
        self.hud["mark_session_read"]("done")
        self.assertFalse(next(r for r in self.hud["load_sessions"]() if r["id"] == "done")["unread"])

    def test_missing_or_incompatible_indexes_leave_active_cards_alone(self):
        rows = {"codex:x": dict(status="RUNNING", updatedAt=1),
                "y": dict(status="WAITING_FOR_INPUT", updatedAt=2)}
        repair = self.hook["confirmed_finishes"]
        self.assertEqual(repair(rows, 1000), {})
        agy = self.home / ".gemini/antigravity"
        agy.mkdir(parents=True)
        with closing(sqlite3.connect(agy / "conversation_summaries.db")) as db, db:
            db.execute("CREATE TABLE conversation_summaries(conversation_id, status, last_modified_time)")
            db.execute("INSERT INTO conversation_summaries VALUES ('y', 'CASCADE_RUN_STATUS_IDLE', '1970-01-01T00:01:00Z')")
        self.assertEqual(repair(rows, 1000), {})

    def test_index_repair_cannot_replace_a_concurrent_new_turn(self):
        old = dict(id="x", status="RUNNING", updatedAt=100)
        new = dict(old, updatedAt=300, task="new")
        self.state.write_text(json.dumps({"sessions": {"x": new}}))
        with patch.dict(self.hud["reconcile_sessions"].__globals__, {
                "confirmed_finishes": lambda *_: {"x": dict(old, status="DONE")}}):
            current = self.hud["reconcile_sessions"]({"x": old}, 301)
        self.assertEqual(current["x"], new)
        self.assertEqual(json.loads(self.state.read_text())["sessions"]["x"], new)
