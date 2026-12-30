#!/usr/bin/env python3
"""Cross-platform unit tests for scripts/clawd_hud_core.py."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import clawd_hud_core as core  # noqa: E402


class TestHudCore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_two_line_title_and_cleaning(self):
        ttl, prev = core.session_title_and_preview({
            "id": "abc12345",
            "conversationTitle": "优化 KV Cache 性能",
            "task": "@[Quote] 再跑一次 benchmark",
        })
        self.assertEqual(ttl, "优化 KV Cache 性能")
        self.assertEqual(prev, "再跑一次 benchmark")

        # Duplicate normalized title/preview collapses to 1 line
        ttl2, prev2 = core.session_title_and_preview({
            "id": "abc12345",
            "conversationTitle": "检查导出",
            "requestPreview": "  检查导出\n",
        })
        self.assertEqual(ttl2, "检查导出")
        self.assertEqual(prev2, "")

        # Attachment preamble & XML tags stripped
        ttl3, prev3 = core.session_title_and_preview({
            "id": "abc12345",
            "task": "<USER_REQUEST># Files mentioned by the user:\n- a.py\n## My request:\n修复样式 <image name=x.png></USER_REQUEST><ADDITIONAL_METADATA>ignored",
        })
        self.assertEqual(ttl3, "修复样式")
        self.assertEqual(prev3, "")

    def test_client_project_color_and_resume(self):
        self.assertEqual(core.client_info({"source": "codex", "id": "codex:111"})["key"], "codex")
        self.assertEqual(core.client_info({"source": "claude-code", "id": "claude:222"})["key"], "claude")
        self.assertEqual(core.client_info({"source": "antigravity", "id": "333"})["key"], "antigravity")

        c1 = core.project_color_rgb("Clawd Studio", dark=False)
        c2 = core.project_color_rgb("clawd studio", dark=False)
        self.assertEqual(c1, c2)
        self.assertTrue(core.project_color_hex("Clawd Studio").startswith("#"))
        # Windows & POSIX paths both extract project leaf name
        self.assertEqual(core.project_short_name({"workspace": r"C:\Users\dev\my-app"}), "my-app")
        self.assertEqual(core.project_short_name({"workspace": "projects/demo-app"}), "demo-app")

        self.assertEqual(core.resume_command_for_session({"source": "codex", "id": "codex:u1"}), "codex resume u1")
        self.assertEqual(core.resume_command_for_session({"source": "claude", "id": "claude:u2"}), "claude --resume u2")
        self.assertEqual(core.resume_command_for_session({"source": "antigravity", "id": "u3"}), "agy --conversation u3")

    def test_session_sort_key_prioritizes_waiting_and_finished(self):
        items = [
            {"id": "run", "status": "RUNNING", "updatedAt": 500},
            {"id": "bg", "status": "BG_WAIT", "updatedAt": 600},
            {"id": "done_read", "status": "DONE", "unread": False, "updatedAt": 400},
            {"id": "done_unread", "status": "DONE", "unread": True, "updatedAt": 300},
            {"id": "err", "status": "ERROR", "updatedAt": 200},
            {"id": "wait", "status": "WAITING_FOR_INPUT", "updatedAt": 100},
        ]
        items.sort(key=core.session_sort_key)
        self.assertEqual([x["id"] for x in items], ["wait", "done_unread", "err", "done_read", "run", "bg"])

    def test_transition_tracker_no_false_flash(self):
        tr = core.TransitionTracker(flash_seconds=2.0)
        # Initial load must never flash
        f0 = tr.update([{"id": "s1", "status": "RUNNING", "unread": False}, {"id": "s2", "status": "DONE", "unread": True}], now=100.0)
        self.assertFalse(any(f0.values()))

        # Transition to WAITING_FOR_INPUT triggers waiting flash
        f1 = tr.update([{"id": "s1", "status": "WAITING_FOR_INPUT", "unread": False}, {"id": "s2", "status": "DONE", "unread": True}], now=101.0)
        self.assertTrue(f1["waiting"])
        self.assertFalse(f1["unread"])

        # Transition to DONE with unread triggers unread flash
        f2 = tr.update([{"id": "s1", "status": "DONE", "unread": True}, {"id": "s2", "status": "DONE", "unread": True}], now=102.0)
        self.assertTrue(f2["unread"])

        # Expired after flash_seconds
        f3 = tr.active_flashes(now=110.0)
        self.assertFalse(any(f3.values()))

    def test_theme_size_and_monitor_position_prefs(self):
        pref_file = self.tmp_path / "hud-ui.json"
        prefs = core.load_ui_prefs(pref_file)
        self.assertEqual(prefs["theme"], "warm")
        self.assertEqual(prefs["size_mode"], "compact")

        prefs["theme"] = core.next_theme(prefs["theme"])
        self.assertEqual(prefs["theme"], "dark")
        prefs["theme"] = core.next_theme(prefs["theme"])
        self.assertEqual(prefs["theme"], "glass")
        prefs["theme"] = core.next_theme(prefs["theme"])
        self.assertEqual(prefs["theme"], "warm")

        prefs = core.set_monitor_position(prefs, "0_0_1920x1080", 760, 12)
        prefs["size_mode"] = "wide"
        core.save_ui_prefs(prefs, pref_file)

        reloaded = core.load_ui_prefs(pref_file)
        self.assertEqual(reloaded["size_mode"], "wide")
        self.assertEqual(core.get_monitor_position(reloaded, "0_0_1920x1080"), (760, 12))

        # Top-center snapping
        sx, sy = core.snap_window_position(770, 14, 368, 400, 0, 0, 1920, 1080, threshold=22)
        self.assertEqual((sx, sy), ((1920 - 368) // 2, 6))

    def test_codex_index_and_desk_bridge(self):
        idx = self.tmp_path / "session_index.jsonl"
        idx.write_text(json.dumps({"id": "c-99", "thread_name": "重构并发调度"}, ensure_ascii=False) + "\n", encoding="utf-8")
        enricher = core.SessionTitleEnricher(codex_index_path=idx)
        sessions = [{"id": "codex:c-99", "source": "codex", "workspace": "demo", "task": "继续跑测试"}]
        enricher.enrich(sessions)
        self.assertEqual(sessions[0]["displayTitle"], "重构并发调度")
        self.assertEqual(sessions[0]["displayPreview"], "继续跑测试")
        self.assertEqual(sessions[0]["resumeCommand"], "codex resume c-99")

        # Desk filter modes
        todos = [
            {"id": 1, "title": "今日", "status": "todo", "is_daily": 0},
            {"id": 2, "title": "跟进", "status": "todo", "is_daily": 0},
            {"id": 3, "title": "每日", "status": "todo", "is_daily": 1},
            {"id": 4, "title": "已完", "status": "done", "is_daily": 0},
        ]
        meta = {
            1: {"id": 1, "due": "2026-12-29", "created": "2026-12-28", "following": False},
            2: {"id": 2, "due": "2026-12-31", "created": "2026-12-27", "following": True},
            3: {"id": 3, "due": "", "created": "2026-12-20", "following": False},
            4: {"id": 4, "due": "", "created": "2026-12-29", "following": False},
        }
        self.assertEqual([t["id"] for t in core.filter_todos_by_desk(todos, meta, "all", "2026-12-29")], [1, 2, 3])
        self.assertEqual([t["id"] for t in core.filter_todos_by_desk(todos, meta, "today", "2026-12-29")], [1, 3])
        self.assertEqual([t["id"] for t in core.filter_todos_by_desk(todos, meta, "follow", "2026-12-29")], [2])
        self.assertEqual([t["id"] for t in core.filter_todos_by_desk(todos, meta, "done", "2026-12-29")], [4])

        # DeskBridge missing script -> graceful fallback
        missing = core.DeskBridge(script_path=self.tmp_path / "missing_desk.py")
        self.assertFalse(missing.available)
        self.assertEqual(missing.refresh(force=True)["items"], [])

        # DeskBridge mock script -> accept/follow/ignore round-trip
        mock_desk = self.tmp_path / "mock_desk.py"
        mock_desk.write_text(
            "import json, sys\n"
            "req = json.loads(sys.stdin.readline() or '{}')\n"
            "f = req.get('action') == 'follow'\n"
            "print(json.dumps({'items':[{'source':'om_1','version':'v1','title':'候选','level':'P1','project':'P','origin':'飞书','note':'','due':'','url':'','previous':'','closed':False}],"
            "'tasks':[{'id':1,'following':f,'project':'P','origin':'AGY','url':'','due':'','created':'2026-12-29'}],"
            "'done':[],'sync':'ok','date':'2026-12-29','path':''}))\n",
            encoding="utf-8",
        )
        desk = core.DeskBridge(script_path=mock_desk)
        self.assertTrue(desk.available)
        self.assertEqual(len(desk.refresh(force=True)["items"]), 1)
        self.assertFalse(desk.meta_by_id[1]["following"])
        desk.toggle_follow(1)
        self.assertTrue(desk.meta_by_id[1]["following"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
