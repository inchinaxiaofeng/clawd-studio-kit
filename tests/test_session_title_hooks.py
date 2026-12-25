"""Use synthetic prompts and an isolated cache. No CLI, real sessions or network."""
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class SessionTitleHooks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.pref = self.home / ".config/clawd-studio/session-titles.json"
        self.pref.parent.mkdir(parents=True)
        self.pref.write_text('{"enabled":true}', encoding="utf-8")
        for ctx in (
            patch.dict(os.environ, HOME=tmp.name, USERPROFILE=tmp.name, CODEX_HOME=str(self.home / ".codex"),
                       ANTIGRAVITY_CSRF_TOKEN="", ANTIGRAVITY_LS_ADDRESS="", CLAWD_TITLE_WORKER=""),
            patch.dict(sys.modules, clawd_daily_db=Mock()),
            patch.object(sys, "path", sys.path[:]),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        hook = runpy.run_path(str(SCRIPTS / "session-tracker.py"))
        self.update = hook["update_state"]
        self.state = hook["STATE_FILE"]
        self.assertTrue(self.state.is_relative_to(self.home))

    def fire(self, source="claude", sid="shared", event="UserPromptSubmit", **fields):
        self.update(dict(session_id=sid, hook_event_name=event, cwd=str(self.home / "demo"), **fields), source)
        if self.state.exists():
            sessions = json.loads(self.state.read_text(encoding="utf-8"))["sessions"]
            return sessions.get(sid if source == "antigravity" else source + ":" + sid)

    def test_automation_cannot_replace_approval_or_user_goal(self):
        notification = "<task-notification>\n<task-id>bg-private</task-id>\n</task-notification>"
        self.assertIsNone(self.fire(prompt=notification))
        self.fire(event="SessionStart", session_title="手工标题")
        self.fire(prompt="整理性能测试方案")
        waiting = self.fire(event="PermissionRequest", tool_name="Bash")
        self.assertEqual(waiting["status"], "WAITING_FOR_APPROVAL")
        for text in (notification, "<local-command-stdout>private</local-command-stdout>",
                     "<system-reminder>private</system-reminder>"):
            self.assertEqual(self.fire(prompt=text), waiting)
        running = self.fire(event="PostToolUse", prompt="private", message="private", tool_input={"input": "private"})
        self.assertEqual(running["status"], "RUNNING")
        updated = self.fire(prompt="补充并发测试场景")
        self.assertEqual(updated["title"], "手工标题")
        self.assertEqual(updated["requestPreview"], "补充并发测试场景")
        self.assertEqual(updated["titleHints"], ["整理性能测试方案", "补充并发测试场景"])
        done = self.fire(event="Stop", last_assistant_message="private")
        self.assertEqual(done["status"], "DONE")
        self.assertNotIn("private", self.state.read_text(encoding="utf-8"))

    def test_one_goal_and_three_recent_distinct_requests_per_client_and_id(self):
        goal = "设计界面布局"
        self.fire(prompt=goal)
        for hint in ["检查色彩对比", "优化字体排版", "增加夜间主题", "补充键盘导航", "优化字体排版",
                     "优化字体排版", "继续", "可以"]:
            current = self.fire(prompt=hint)
        self.assertEqual(current["titleHints"], [goal, "增加夜间主题", "补充键盘导航", "优化字体排版"])
        self.assertEqual(self.fire(sid="other", prompt="整理部署说明")["titleHints"], ["整理部署说明"])
        self.assertEqual(self.fire("codex", prompt="核对交付清单")["titleHints"], ["核对交付清单"])
        for invocation in range(3):
            agy = self.fire("antigravity", event="PreInvocation", lastUserInput="排查构建错误",
                            invocationNum=invocation)
            self.assertEqual(agy["titleHints"], ["排查构建错误"])
        self.assertEqual(self.fire(prompt=goal)["titleHints"], current["titleHints"])

    def test_codex_attachment_and_automated_followups(self):
        header = "# Files mentioned by the user:\n\n## clipboard-file.png: /private/path.png\n"
        image = '<image name="[Image #1]" path="/private/path.png"></image>'
        row = self.fire("codex", prompt=header + "## My request:\n验证图片布局\n" + image)
        self.assertEqual(row["titleHints"], ["验证图片布局"])
        self.assertEqual(row["requestPreview"], "验证图片布局")
        self.assertTrue(row["task"].startswith("# Files mentioned"))
        self.assertEqual(self.fire("codex", prompt="<send_user_message_question_reply>[]</send_user_message_question_reply>"),
                         row)
        final = self.fire("codex", event="Stop", message="agent-output", prompt="synthetic", tool_input="example")
        self.assertEqual(final["titleHints"], row["titleHints"])
        self.assertEqual(final["requestPreview"], row["requestPreview"])
        self.assertNotIn("agent-output", str(final))
        self.assertNotIn("synthetic", str(final))
        repeated = self.fire("codex", prompt="检查交付标准" * 80)
        self.assertLessEqual(len(repeated["titleHints"][-1]), 120)

    def test_image_only_request_starts_turn_without_exposing_attachment_path(self):
        for i, prompt in enumerate(('<image name="[Image #1]" path="/private/file.png"></image>', "[Image #1]")):
            row = self.fire("codex", sid=str(i), prompt=prompt)
            self.assertEqual(row["status"], "RUNNING")
            self.assertNotIn("titleHints", row)
            self.assertNotIn("/private/file.png", json.dumps(row))
            self.assertTrue(self.fire("codex", sid=str(i), event="Stop")["unread"])

    def test_disabled_has_no_hints_and_worker_is_never_a_session(self):
        with patch.dict(os.environ, CLAWD_TITLE_WORKER="1"):
            self.assertIsNone(self.fire("codex", prompt="生成模拟标题"))
            self.assertIsNone(self.fire("codex", event="SessionEnd"))
        self.assertFalse(self.state.exists())
        self.assertIn("titleHints", self.fire(prompt="构建测试工具"))
        self.pref.write_text('{"enabled":false}', encoding="utf-8")
        next_turn = self.fire(prompt="增加单元测试")
        self.assertNotIn("titleHints", next_turn)
        self.assertEqual(next_turn["requestPreview"], "增加单元测试")
        self.pref.unlink()
        self.assertNotIn("titleHints", self.fire("codex", prompt="整理文档"))

    def test_only_explicit_and_redacted_requests_can_be_hints(self):
        row = self.fire("antigravity", event="PreInvocation", message="generic-message")
        self.assertNotIn("titleHints", row)
        self.fire(prompt="更新运行手册")
        self.fire(prompt="password=unsafe-value")
        row = self.fire(prompt=r"检查源码 C:\private\report.py")
        self.assertNotIn("private", str(row["titleHints"]))
        self.assertNotIn("unsafe-value", str(row["titleHints"]))
        self.assertEqual(row["titleHints"][0], "更新运行手册")

    def test_legacy_session_upgrade_preserves_existing_unread_card(self):
        self.state.parent.mkdir(parents=True, exist_ok=True)
        cache = dict(id="claude:shared", task="原始目标", requestPreview="原始目标", status="DONE",
                     unread=True, isCLI=True, source="claude")
        self.state.write_text(json.dumps({"sessions": {cache["id"]: cache}}), encoding="utf-8")
        self.assertEqual(self.fire(prompt="<task-notification><task-id>private</task-id></task-notification>"), cache)
        current = self.fire(prompt="补充完整示例")
        self.assertEqual(current["titleHints"], ["补充完整示例"])
        self.assertEqual(current["status"], "RUNNING")
