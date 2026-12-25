"""Exercise Windows installation and removal without touching real profiles or HKCU."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "Windows installation")
class WindowsInstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "本机 用户"
        self.codex = self.home / "自定义 Codex/hooks.json"
        self.claude = self.home / "自定义 Claude/settings.json"
        self.agy = self.home / ".gemini/config/hooks.json"
        self.bin = self.home / ".local/share/clawd-studio/bin"
        self.env = dict(os.environ, USERPROFILE=str(self.home), HOME=str(self.home),
                        CLAUDE_CONFIG_DIR=str(self.claude.parent),
                        CODEX_HOME=str(self.codex.parent), CLAWD_DAILY_DIR=str(self.home / "日报 归档"),
                        ANTIGRAVITY_LS_ADDRESS="", ANTIGRAVITY_CSRF_TOKEN="")
        self.existing = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "custom"}]}]}}
        self.codex.parent.mkdir(parents=True)
        self.codex.write_text(json.dumps(self.existing), encoding="utf-8-sig")
        self.agy.parent.mkdir(parents=True)
        self.agy.write_text('{"original":{}}', encoding="utf-8")

    def execute(self, args, stdin="", ok=True):
        proc = subprocess.run(args, cwd=ROOT, env=self.env, encoding="utf-8", input=stdin,
                              capture_output=True, timeout=15)
        self.assertEqual(proc.returncode == 0, ok, proc.stderr + proc.stdout)
        return proc.stdout

    def install(self, *options, ok=True):
        return self.execute([sys.executable, "-IB", "-X", "utf8", "windows.py", "install", "--no-path",
                             *options], ok=ok)

    def uninstall(self):
        self.execute([sys.executable, "-IB", "-X", "utf8", "windows.py", "uninstall"])

    def fire(self, command, payload):
        shell = os.environ["COMSPEC"]
        # Codex wraps the command in quotes. Test AGY's cmd /c form separately.
        line = f'"{shell}" /d /s /c "{command}"' if "session_id" in payload else f'"{shell}" /d /c {command}'
        out = self.execute(line, json.dumps(payload, ensure_ascii=False))
        self.assertEqual(json.loads(out), {})

    def test_install_hooks_commands_reinstall_and_remove(self):
        self.install()
        saved = self.codex.read_bytes()
        self.install()
        self.assertEqual(self.codex.read_bytes(), saved)
        data = json.loads(saved)["hooks"]
        self.assertEqual(len(data["Stop"]), 2)
        self.assertEqual(len(data["PostToolUse"]), 1)
        self.fire(data["UserPromptSubmit"][0]["hooks"][0]["command"],
                  dict(session_id="demo", hook_event_name="UserPromptSubmit",
                       cwd=str(self.home / "项目"), prompt="中文测试"))
        agy = json.loads(self.agy.read_bytes())["clawd-studio"]
        self.fire(agy["PreInvocation"][0]["command"],
                  dict(conversationId="test", hookEventName="PreInvocation",
                       workspacePaths=[str(self.home / "测试")], lastUserInput="检查"))
        sessions = json.loads((self.home / ".cache/agy-sessions.json").read_bytes())["sessions"]
        self.assertEqual(len(sessions), 2)
        self.assertIn("中文测试", json.dumps(sessions, ensure_ascii=False))
        self.assertIn("中文测试", self.execute([self.bin / "agy-board.cmd"]))
        self.execute([self.bin / "todo.cmd", "add", "中文 待办 P1"])
        self.assertIn("中文 待办", self.execute([self.bin / "todo.cmd", "ls"]))
        report = self.home / "日报 归档/2026-12-25.html"
        report.write_text("saved", encoding="utf-8")
        self.execute([self.bin / "clawd-daily-recap.cmd", "--date", "2026-12-25", "--skip-if-exists"])
        self.assertEqual(report.read_bytes(), b"saved")
        board = self.bin / "agy-board.cmd"
        board.write_bytes(b"rem user edit")
        self.uninstall()
        self.assertEqual(json.loads(self.agy.read_bytes()), {"original": {}})
        self.assertEqual(json.loads(self.codex.read_bytes()), self.existing)
        self.assertEqual(board.read_bytes(), b"rem user edit")
        self.assertTrue(report.exists())
        self.assertTrue((self.home / ".local/share/clawd-daily/tasks.db").exists())
        self.assertFalse((self.bin / "todo.cmd").exists())
        self.assertFalse((self.agy.parent / "scripts/session-tracker.py").exists())
        self.uninstall()

    def test_upgrade_old_codex_hooks_without_duplicates_or_removing_custom_hooks(self):
        self.install()
        data = json.loads(self.codex.read_bytes())
        for groups in data["hooks"].values():
            old = groups[-1]["hooks"][0]
            old.pop("statusMessage")
            old["timeout"] = 5
        self.codex.write_text(json.dumps(data), encoding="utf-8")
        self.install()
        hooks = json.loads(self.codex.read_bytes())["hooks"]
        self.assertEqual(len(hooks), 6)
        for event, groups in hooks.items():
            self.assertEqual(groups[:-1], self.existing["hooks"].get(event, []))
            action = groups[-1]["hooks"][0]
            self.assertEqual(action["statusMessage"], "Clawd Studio · session-tracker.py")
            self.assertEqual(action["timeout"], 3 if event in ("SessionEnd", "Interrupt") else 5)
        self.uninstall()
        self.assertEqual(json.loads(self.codex.read_bytes()), self.existing)

    def test_claude_exec_hooks_preserve_settings_and_custom_stop(self):
        settings = dict(self.existing, model="opus", permissions={"allow": ["Read"]})
        settings["hooks"]["PostToolUse"] = []
        self.claude.parent.mkdir()
        self.claude.write_text(json.dumps(settings), encoding="utf-8-sig")
        self.install()
        saved = self.claude.read_bytes()
        self.install()
        self.assertEqual(saved, self.claude.read_bytes())
        hooks = json.loads(saved)["hooks"]
        self.assertEqual(len(hooks), 10)
        self.assertEqual(hooks["Stop"][:-1], settings["hooks"]["Stop"])
        self.assertEqual(hooks["SessionEnd"][-1]["hooks"][0]["timeout"], 1)
        self.assertEqual(hooks["PreToolUse"][-1]["matcher"], "^AskUserQuestion$")
        payload = dict(session_id="abcdef", cwd=str(self.home), prompt="中文任务")
        for event in ("UserPromptSubmit", "PermissionRequest", "PostToolUse", "Stop", "SessionEnd"):
            handler = hooks[event][-1]["hooks"][0]
            self.assertEqual(handler["command"], sys.executable)
            self.assertEqual(handler["args"][-2:], ["--source", "claude"])
            output = self.execute([handler["command"], *handler["args"]],
                                  json.dumps(dict(payload, hook_event_name=event), ensure_ascii=False))
            self.assertEqual(json.loads(output), {})
        row = json.loads((self.home / ".cache/agy-sessions.json").read_bytes())["sessions"]["claude:abcdef"]
        self.assertEqual((row["task"], row["status"], row["unread"]), ("中文任务", "DONE", True))
        self.env.pop("CLAUDE_CONFIG_DIR")
        self.uninstall()
        self.assertEqual(json.loads(self.claude.read_bytes()), settings)

    def test_claude_override_and_opt_out(self):
        self.install()
        self.assertFalse(self.claude.exists())
        self.install("--claude")
        self.assertIn("hooks", json.loads(self.claude.read_bytes()))
        self.install("--no-claude")
        self.install()
        self.assertEqual(json.loads(self.claude.read_bytes()), {})
        self.claude.write_text('{"disableAllHooks": true}', encoding="utf-8")
        self.install("--claude")
        self.assertTrue(json.loads(self.claude.read_bytes())["disableAllHooks"])
        self.uninstall()
        self.assertEqual(json.loads(self.claude.read_bytes()), {"disableAllHooks": True})

    def test_claude_invalid_hook_list_aborts_install(self):
        self.claude.parent.mkdir()
        before = b'{"hooks":{"Stop":false}}'
        self.claude.write_bytes(before)
        self.install(ok=False)
        self.assertEqual(self.claude.read_bytes(), before)
        self.assertFalse(self.bin.exists())

    def test_preflight_preserves_invalid_json_and_user_commands(self):
        self.codex.write_bytes(b"{")
        self.install(ok=False)
        self.assertEqual(self.codex.read_bytes(), b"{")
        self.assertFalse(self.bin.exists())
        self.codex.write_bytes(b"{}")
        self.bin.mkdir(parents=True)
        todo = self.bin / "todo.cmd"
        todo.write_bytes(b"rem custom")
        self.install(ok=False)
        self.assertEqual(todo.read_bytes(), b"rem custom")
        self.assertEqual(self.codex.read_bytes(), b"{}")
