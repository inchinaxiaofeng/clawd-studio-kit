"""Exercise collection, sync and both report readers in a private test HOME."""
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import runpy
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
AUTO = "This is an app-generated request for a suggested next user message. The user did not write this."
AMBIENT = (
    "# Overview\n\nGenerate 0 to 3 hyperpersonalized suggestions for what this user can do with Codex in this local project: /work",
    "You are an expert at upholding safety and compliance standards for Codex ambient suggestions.\n\n"
    "I will present you with two categories of content.",
)
MEMORY = "## Memory Writing Agent: Phase 2 (Consolidation)\n\nYou are a Memory Writing Agent. Your job: consolidate raw memories."
PARENT = "00000000-0000-0000-0000-000000000001"


class SessionFilter(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        scripts = self.home / ".gemini/config/scripts"
        scripts.mkdir(parents=True)
        for module in ("clawd_sessions.py", "clawd_daily_db.py"):
            shutil.copy(SCRIPTS / module, scripts)
        for ctx in (patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                               CODEX_HOME=str(self.home / ".codex"), CLAWD_DAILY_DIR=str(self.home / "daily"),
                               ANTIGRAVITY_LS_ADDRESS="", ANTIGRAVITY_CSRF_TOKEN=""),
                    patch.object(sys, "path", sys.path.copy()), patch.dict(sys.modules)):
            ctx.start()
            self.addCleanup(ctx.stop)
        for module in ("clawd_sessions", "clawd_daily_db"):
            sys.modules.pop(module, None)
        self.hook = runpy.run_path(str(SCRIPTS / "session-tracker.py"))
        self.recap = runpy.run_path(str(SCRIPTS / "clawd-daily-recap"))
        self.db = self.recap["db"]
        self.state = self.hook["STATE_FILE"]
        self.assertTrue(self.db.DB_PATH.is_relative_to(self.home))
        self.notify = patch.object(self.db, "send_desktop_notify")
        self.alert = self.notify.start()
        self.addCleanup(self.notify.stop)
        self.agy = self.home / ".gemini/antigravity"
        self.agy.mkdir()

    def children(self):
        conn = sqlite3.connect(self.agy / "conversation_summaries.db")
        self.addCleanup(conn.close)
        with conn:
            conn.execute("CREATE TABLE conversation_summaries(conversation_id, parent_conversation_id)")
            conn.executemany("INSERT INTO conversation_summaries VALUES (?,?)", [(PARENT, ""), ("child", PARENT)])

    def emit(self, cid, event, source="codex", **fields):
        self.hook["update_state"](dict(session_id=cid, hookEventName=event, **fields), source)

    def visible(self):
        return json.loads(self.state.read_text(encoding="utf-8"))["sessions"] if self.state.exists() else {}

    def test_running_tool_updates_resume_after_five_seconds(self):
        with patch.dict(self.hook["update_state"].__globals__, now_ts=Mock(side_effect=[100, 103, 105])):
            self.emit("x", "UserPromptSubmit", prompt="task")
            self.emit("x", "PostToolUse")
            self.assertEqual(self.visible()["codex:x"]["updatedAt"], 100)
            self.emit("x", "PostToolUse")
            self.assertEqual(self.visible()["codex:x"]["updatedAt"], 105)

    def test_lone_codex_end_creates_neither_card_nor_event(self):
        self.emit("x", "SessionEnd", cwd="/")
        if os.name == "nt":
            self.emit("windows-root", "SessionEnd", cwd="C:\\")
            self.emit("windows-root-2", "SessionEnd", cwd="C:/")
        self.emit("y", "SessionStart")
        self.emit("y", "SessionEnd")
        self.assertFalse(self.visible())
        self.assertFalse(self.hook["EVENTS_FILE"].exists())
        self.assertFalse(self.db.list_ai_sessions())
        self.alert.assert_not_called()
        self.emit("x", "UserPromptSubmit", prompt="real", cwd="/")
        self.emit("x", "SessionEnd", cwd="/")
        self.assertEqual(self.visible()["codex:x"]["status"], "DONE")
        self.assertTrue(self.visible()["codex:x"]["unread"])

    def test_preview_extracts_request_before_truncation_and_survives_stop(self):
        header = "# Files mentioned by the user:\n\n## codex-clipboard-" + "a" * 150 + ".png\n"
        image = '<image name="[Image #1]" path="/tmp/image.png"></image>'
        self.emit("card", "UserPromptSubmit", prompt=header + "## My request:\n请检查\n这个问题 " + image)
        self.emit("card", "Stop")
        row = self.visible()["codex:card"]
        self.assertTrue(row["task"].startswith("# Files mentioned"))
        self.assertEqual(row["requestPreview"], "请检查 这个问题")
        self.emit("card", "UserPromptSubmit", prompt=header + "## My request for Codex:\n" + image)
        self.assertEqual(self.visible()["codex:card"]["requestPreview"], "")
        self.emit("card", "UserPromptSubmit", prompt="解释一下 ## My request: 这行")
        self.assertEqual(self.visible()["codex:card"]["requestPreview"], "解释一下 ## My request: 这行")

    def test_shutdown_alone_cannot_recreate_a_cleared_project(self):
        self.emit("project", "SessionEnd", cwd="/work/demo")
        self.emit("task", "SessionEnd", cwd="/", prompt="real")
        self.emit("error", "SessionEnd", cwd="/", error="failed")
        self.emit("bg", "SessionEnd", cwd="/", fullyIdle=False)
        self.hook["sync_only"]()
        self.assertNotIn("codex:project", self.visible())
        self.assertEqual({k: v["status"] for k, v in self.visible().items()},
                         {"codex:task": "DONE",
                          "codex:error": "ERROR", "codex:bg": "BG_WAIT"})

    def test_late_callbacks_do_not_replay_a_finish_or_end_the_next_turn(self):
        for source, start in [("codex", "UserPromptSubmit"), ("antigravity", "PreInvocation")]:
            key = "codex:card" if source == "codex" else "card"
            self.emit("card", start, source, turn_id="first", prompt="one")
            self.emit("card", "Stop", source, turn_id="first")
            before = self.visible()
            before[key]["unread"] = False
            self.state.write_text(json.dumps({"sessions": before}))
            feed = self.hook["EVENTS_FILE"].read_bytes()
            for event in ("PostToolUse", "SessionEnd", "SessionStart", "Stop"):
                self.emit("card", event, source, cwd="/work/project")
            self.assertEqual(before, self.visible())
            self.assertEqual(self.hook["EVENTS_FILE"].read_bytes(), feed)
            self.emit("card", start, source, turn_id="next", prompt="two")
            self.emit("card", "Stop", source, turn_id="first")
            self.assertEqual(self.visible()[key]["status"], "RUNNING")
            self.emit("card", "Stop", source, turn_id="next")
            self.assertTrue(self.visible()[key]["unread"])

    def test_tool_throttle_compares_the_previous_hook_and_preserves_background(self):
        with patch("time.time", return_value=100):
            self.emit("card", "PreInvocation", "antigravity")
        for ts, expected in [(101, 100), (106, 106)]:
            with patch("time.time", return_value=ts):
                self.emit("card", "PostToolUse", "antigravity")
            self.assertEqual(self.visible()["card"]["updatedAt"], expected)
        self.emit("card", "Stop", "antigravity", fullyIdle=False)
        self.emit("card", "PostToolUse", "antigravity")
        self.assertEqual(self.visible()["card"]["status"], "BG_WAIT")
        self.emit("card", "Stop", "antigravity", fullyIdle=True)
        self.assertEqual(self.visible()["card"]["status"], "DONE")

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

    def test_sync_prunes_only_the_matching_empty_end_and_is_idempotent(self):
        self.state.parent.mkdir(exist_ok=True)
        row = dict(workspace="/", createdAt=101, updatedAt=101, lastEvent="SessionEnd", status="DONE")
        keep = {"codex:01old": dict(row, createdAt=100), "codex:01unread": dict(row, unread=True),
                "codex:01turn": dict(row, turnStartTs=99), "codex:01title": dict(row, title="real")}
        self.state.write_text(json.dumps({"sessions": dict(keep, **{"codex:01empty": row})}))
        feed = self.hook["EVENTS_FILE"]
        ghost = dict(cid="codex:01", ts=101, workspace="/", status="DONE", task="")
        legit = [dict(ghost, ts=100), dict(ghost, task="real"), dict(ghost, status="ERROR")]
        feed.write_text("".join(json.dumps(item) + "\n" for item in [ghost] + legit))
        for _ in range(2):
            self.hook["sync_only"]()
            self.assertEqual(self.visible(), keep)
            self.assertEqual([json.loads(line) for line in feed.read_text().splitlines()], legit)
            self.assertFalse(self.hook["HIDDEN_FILE"].exists())

    def test_suggestion_stays_out_through_terminal_events_and_real_input_recovers(self):
        self.emit("x", "SessionStart")
        self.assertFalse(self.visible())
        self.emit("x", "UserPromptSubmit", prompt=AUTO)
        for event in ("PostToolUse", "Interrupt", "Stop", "SessionEnd"):
            self.emit("x", event, error="ignored")
        self.assertFalse(self.visible())
        self.assertFalse(self.db.list_ai_sessions())
        self.assertFalse(self.hook["EVENTS_FILE"].exists())
        self.alert.assert_not_called()
        self.emit("x", "UserPromptSubmit", prompt="解释一下 " + AUTO)
        self.assertEqual(self.visible()["codex:x"]["status"], "RUNNING")
        self.assertEqual(len(self.db.list_ai_sessions()), 1)

    def test_ambient_suggestions_and_review_do_not_create_cards(self):
        for cid, prompt in enumerate(AMBIENT):
            self.emit(str(cid), "UserPromptSubmit", cwd="/work" if cid == 0 else "/", prompt=prompt)
            for event in ("PostToolUse", "Stop", "SessionEnd"):
                self.emit(str(cid), event)
        self.assertFalse(self.visible())
        self.assertFalse(self.db.list_ai_sessions())
        self.assertFalse(self.hook["EVENTS_FILE"].exists())
        self.alert.assert_not_called()
        self.emit("0", "UserPromptSubmit", prompt="解释一下 " + AMBIENT[0])
        self.emit("1", "UserPromptSubmit", prompt="You are an expert at upholding safety and compliance standards for a lab.")
        self.assertEqual(set(self.visible()), {"codex:0", "codex:1"})

    def test_sync_filters_cached_ambient_prompts_and_short_events(self):
        self.state.parent.mkdir(exist_ok=True)
        keep = {"codex:work": dict(task="项目建议", status="DONE", unread=True)}
        sessions = dict(keep)
        feed = self.hook["EVENTS_FILE"]
        events = [dict(cid="codex:01", task="项目建议")]
        for i, prompt in enumerate(AMBIENT):
            cid = f"codex:{i}"
            title = self.hook["clean_text"](prompt)
            sessions[cid] = dict(task=title, status="DONE", unread=True)
            events.append(dict(cid="codex:01", task=self.hook["clean_text"](prompt, 80)))
            self.db.record_ai_session(cid, title=title, source="codex")
        self.state.write_text(json.dumps({"sessions": sessions}))
        feed.write_text("".join(json.dumps(event) + "\n" for event in events))
        self.hook["sync_only"]()
        self.assertEqual(self.visible(), keep)
        self.assertEqual(json.loads(feed.read_text()), events[0])
        self.assertFalse(self.db.list_ai_sessions())

    def test_memory_consolidation_is_hidden_but_user_tasks_survive(self):
        cwd = str(self.home / ".codex/memories")
        self.emit("auto", "UserPromptSubmit", cwd=cwd, prompt=MEMORY)
        self.emit("auto", "PostToolUse")
        self.emit("auto", "Stop", error="background error")
        self.emit("auto", "SessionEnd")
        self.assertFalse(self.visible())
        self.assertFalse(self.db.list_ai_sessions())
        self.assertFalse(self.hook["EVENTS_FILE"].exists())
        self.alert.assert_not_called()
        self.emit("auto", "UserPromptSubmit", cwd=cwd, prompt="帮我整理项目记忆")
        self.emit("sample", "UserPromptSubmit", cwd="/project/memories", prompt=MEMORY)
        self.assertEqual(set(self.visible()), {"codex:auto", "codex:sample"})
        self.assertEqual(len(self.db.list_ai_sessions()), 2)

    def test_memory_migration_filters_feed_and_index_without_erasing_original_rows(self):
        self.state.parent.mkdir(exist_ok=True)
        task = " ".join(MEMORY.split())
        info = dict(workspace=".codex/memories", task=task, status="RUNNING")
        keep = {"codex:01keep": dict(info, task="Memory Writing Agent 是什么？", unread=True)}
        self.state.write_text(json.dumps({"sessions": {**keep, "codex:01internal": info}}))
        feed = self.hook["EVENTS_FILE"]
        legit = dict(cid="codex:01", workspace=".codex/memories", task="real")
        auto = dict(legit, task=self.hook["clean_text"](task, 80))
        feed.write_text(json.dumps(auto) + "\n" + json.dumps(legit) + "\n")
        self.db.record_ai_session("codex:01internal", workspace=".codex/memories", title=task, source="codex")
        self.hook["sync_only"]()
        self.assertEqual(self.visible(), keep)
        self.assertEqual(json.loads(feed.read_text()), legit)
        self.assertFalse(self.db.list_ai_sessions())
        with self.db.transaction() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM ai_sessions").fetchone()[0], 1)

    def test_recap_skips_memory_request_and_reply_only(self):
        now = datetime.now().astimezone().isoformat()
        folder = self.home / ".codex/sessions"
        folder.mkdir(parents=True)
        rows = [dict(type="session_meta", payload=dict(cwd=str(self.home / ".codex/memories")))]
        for kind, message in [("user_message", MEMORY), ("agent_message", "internal"),
                              ("user_message", "real"), ("agent_message", "answer")]:
            rows.append(dict(timestamp=now, type="event_msg", payload=dict(type=kind, message=message)))
        (folder / "one.jsonl").write_text("\n".join(map(json.dumps, rows)))
        result = self.recap["extract_codex_sessions"](now[:10])
        self.assertEqual([item[2] for item in result[0]["events"]], ["real", "answer"])

    def test_real_unread_and_index_survive_suggestion_in_same_thread(self):
        self.emit("x", "UserPromptSubmit", prompt="我的工作")
        self.emit("x", "Stop")
        prior = self.visible()
        self.assertTrue(prior["codex:x"]["unread"])
        self.emit("x", "UserPromptSubmit", prompt=AUTO)
        self.emit("x", "SessionEnd")
        self.assertEqual(self.visible(), prior)
        self.assertEqual(self.db.list_ai_sessions()[0]["title"], "我的工作")

    def test_child_in_same_project_and_late_metadata(self):
        for cid in (PARENT, "child"):
            self.emit(cid, "PreInvocation", "antigravity", cwd="/project", prompt="task")
        self.children()
        self.emit("child", "Stop", "antigravity", error="ignored")
        self.assertEqual(list(self.visible()), [PARENT])
        self.assertEqual([row["session_id"] for row in self.db.list_ai_sessions()], [PARENT])
        self.alert.assert_not_called()

    def test_cli_directory_identifies_child_and_parent_title(self):
        cli = self.agy.with_name("antigravity-cli")
        cli.mkdir()
        conn = sqlite3.connect(cli / "conversation_summaries.db")
        self.addCleanup(conn.close)
        with conn:
            conn.execute("CREATE TABLE conversation_summaries(conversation_id, parent_conversation_id, title)")
            conn.executemany("INSERT INTO conversation_summaries VALUES (?,?,?)",
                             [(PARENT, "", "主任务"), ("child", PARENT, "子任务")])
        for cid in (PARENT, "child"):
            self.emit(cid, "PreInvocation", "antigravity", cwd="/project", prompt="task")
        path = cli / "worktrees" / PARENT / "subagent-Demo-self-b134f80a"
        self.emit("generated", "PreInvocation", "antigravity", workspacePaths=[str(path)])
        self.assertEqual(list(self.visible()), [PARENT])
        cards = list(self.visible().values())
        sys.modules["clawd_sessions"].add_card_labels(cards)
        self.assertEqual(cards[0]["conversationTitle"], "主任务")

    def test_worktree_fallback_and_regular_subagent_project(self):
        path = self.agy / "worktrees" / PARENT / "subagent-Demo-self-b134f80a"
        self.emit("generated", "PreInvocation", "antigravity", workspacePaths=[str(path)])
        self.emit("generated", "Stop", "antigravity")
        self.emit("normal", "PreInvocation", "antigravity", cwd="/work/subagent-Demo-self-b134f80a")
        self.assertEqual(list(self.visible()), ["normal"])

    def test_sync_cleans_old_rows_and_cannot_restore_children(self):
        self.children()
        self.state.parent.mkdir(exist_ok=True)
        self.state.write_text(json.dumps({"sessions": {"codex:auto": {"task": AUTO}, "child": {},
                                                      "codex:keep": {"unread": True}}}))
        feed = self.hook["EVENTS_FILE"]
        keep = {"cid": "codex:01", "task": "real"}
        feed.write_text("".join(json.dumps(item) + "\n" for item in
                                [keep, {"cid": "codex:01", "task": AUTO}, {"cid": "child"}]))
        ls = {"conversations": [{"id": "child"}, {"id": PARENT}, {"id": "new", "parentConversationId": PARENT}]}
        with patch.dict(os.environ, ANTIGRAVITY_LS_ADDRESS="localhost", ANTIGRAVITY_CSRF_TOKEN="fixture"), \
             patch("urllib.request.urlopen") as request:
            request.return_value.__enter__.return_value.read.return_value = json.dumps(ls).encode()
            self.hook["sync_only"]()
        self.assertEqual(json.loads(feed.read_text()), keep)
        self.emit("new", "Stop", "antigravity")
        self.emit("auto", "SessionEnd")
        self.assertEqual(set(self.visible()), {"codex:keep", PARENT})
        self.assertTrue(self.visible()["codex:keep"]["unread"])

    def test_recap_globs_do_not_restore_internal_work(self):
        self.children()
        now = datetime.now().astimezone().isoformat()
        day = now[:10]
        for cid in ("child", PARENT):
            path = self.agy / "brain" / cid / ".system_generated/logs/transcript.jsonl"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(dict(created_at=now, type="USER_INPUT", content="work")))
        self.assertEqual([s["id"] for s in self.recap["extract_antigravity_sessions"](day)], [PARENT[:8]])
        self.db.record_ai_session("codex:auto", title=AUTO, source="codex")
        self.assertFalse(self.db.list_ai_sessions())
        folder = self.home / ".codex/sessions"
        folder.mkdir(parents=True)
        for kind in ("event_msg", "response_item"):
            rows = []
            for role, msg in [("user", AUTO), ("assistant", "hidden reply"), ("user", "real"), ("assistant", "answer")]:
                data = (dict(type=role + "_message" if role == "user" else "agent_message", message=msg)
                        if kind == "event_msg" else dict(type="message", role=role, content=msg))
                rows.append(json.dumps(dict(timestamp=now, type=kind, payload=data)))
            (folder / (kind + ".jsonl")).write_text("\n".join(rows))
            (folder / (kind + "-auto.jsonl")).write_text("\n".join(rows[:2]))
        result = self.recap["extract_codex_sessions"](day)
        self.assertEqual(len(result), 2)
        for session in result:
            self.assertEqual([v[2] for v in session["events"]], ["real", "answer"])
