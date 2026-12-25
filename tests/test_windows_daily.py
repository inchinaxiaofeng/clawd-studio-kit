"""Run Windows daily integrations offline with a disposable user profile."""
from datetime import datetime
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


@unittest.skipUnless(os.name == "nt", "Windows daily integrations")
class WindowsDaily(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = self.home = Path(temp.name) / "测试 目录"
        home.mkdir()
        for ctx in (
            patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home), PATH="",
                       CODEX_HOME=str(home / "custom"), LOCALAPPDATA=str(home / "local"),
                       APPDATA=str(home / "roaming"), CLAWD_DAILY_DIR=str(home / "reports")),
            patch.dict(sys.modules), patch.object(sys, "path", sys.path.copy()),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        for name in ("clawd_sessions", "clawd_daily_db"):
            sys.modules.pop(name, None)
        self.recap = runpy.run_path(str(SCRIPTS / "clawd-daily-recap"))
        self.db = self.recap["db"]
        self.assertTrue(self.db.DB_PATH.is_relative_to(home))

    def test_scheduled_cli_discovery_and_interactive_path_priority(self):
        find = self.recap["windows_cli"]
        self.assertFalse(find("codex"))
        bundled = self.home / "local/OpenAI/Codex/bin/version/codex.exe"
        path_cli = self.home / "bin/codex.cmd"
        agy = self.home / "local/agy/bin/agy.exe"
        for cli in (bundled, path_cli, agy):
            cli.parent.mkdir(parents=True)
            cli.touch()
        self.assertEqual(find("codex"), str(bundled))
        self.assertEqual(find("agy"), str(agy))
        os.environ["PATH"] = str(path_cli.parent)
        self.assertEqual(find("codex"), str(path_cli))

    def test_cli_transcript_and_custom_codex_home(self):
        stamp = datetime.now().astimezone().isoformat()
        agy = self.home / ".gemini/antigravity-cli/brain/session/.system_generated/logs/transcript.jsonl"
        agy.parent.mkdir(parents=True)
        agy.write_text(json.dumps(dict(created_at=stamp, type="USER_INPUT", content="检查周报")), encoding="utf-8")
        self.db.record_ai_session("session", workspace="示例")
        codex = self.home / "custom/sessions/test.jsonl"
        codex.parent.mkdir(parents=True)
        codex.write_text(json.dumps(dict(timestamp=stamp, type="event_msg",
                                         payload=dict(type="user_message", message="梳理待办"))), encoding="utf-8")
        row, = self.recap["extract_antigravity_sessions"](stamp[:10])
        self.assertEqual(row["workspace"], "示例")
        self.assertEqual(row["events"][0][2], "检查周报")
        row, = self.recap["extract_codex_sessions"](stamp[:10])
        self.assertEqual(row["events"][0][2], "梳理待办")

    def test_scheduled_pythonw_without_console(self):
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if not pythonw.is_file():
            self.skipTest("No windowless interpreter installed")
        now = datetime.now().astimezone()
        fixture = self.home / "custom/sessions/fixture.jsonl"
        fixture.parent.mkdir(parents=True)
        fixture.write_text(json.dumps(dict(timestamp=now.isoformat(), type="event_msg",
                                           payload=dict(type="user_message", message="模拟日报"))), encoding="utf-8")
        cli = self.home / "test bin"
        cli.mkdir()
        (cli / "codex.cmd").write_bytes(b'@"%TEST_PYTHON%" -I -X utf8 "%~dp0fixture.py" %*\r\n')
        (cli / "fixture.py").write_text(
            "import json, sys\nfrom pathlib import Path\n"
            "assert '模拟日报' in sys.stdin.read()\n"
            "schema = json.loads(Path(sys.argv[sys.argv.index('--output-schema')+1]).read_bytes())\n"
            "data = dict.fromkeys(schema['required'], [])\ndata['headline'] = '今日回顾'\n"
            "Path(sys.argv[sys.argv.index('-o')+1]).write_text(json.dumps(data), encoding='utf-8')\n",
            encoding="utf-8")
        env = dict(os.environ, TEST_PYTHON=sys.executable, PATH=str(cli))
        result = subprocess.run([pythonw, "-I", "-X", "utf8", SCRIPTS / "clawd-daily-recap",
                                 "--skip-if-exists", "--no-notify"], env=env, cwd=SCRIPTS, timeout=20)
        self.assertEqual(result.returncode, 0)
        report = self.home / "reports" / (now.date().isoformat() + ".html")
        self.assertIn("今日回顾", report.read_text(encoding="utf-8"))
        self.assertTrue(report.with_suffix(".md").is_file())

    def test_editor_or_default_application_and_notification(self):
        report = self.home / "今日 & 回顾.md"
        exe = self.home / "Microsoft VS Code/Code.exe"
        exe.parent.mkdir()
        exe.touch()
        with patch("os.startfile") as default, patch("subprocess.Popen") as launch:
            self.assertTrue(self.db.open_path(report))
            default.assert_called_once_with(str(report))
            with patch("shutil.which", return_value=str(exe.parent / "bin/code.cmd")):
                self.assertTrue(self.db.open_path(report, prefer_editor=True))
                self.assertEqual(launch.call_args.args[0], [str(exe), str(report)])
            default.side_effect = OSError
            self.assertFalse(self.db.open_path(report))
            title, body = "测试通知", "完成 👋 <&> $(Get-Date)"
            self.db.send_desktop_notify(title, body)
            self.assertNotIn(body, launch.call_args.args[0][-1])
            self.assertEqual(launch.call_args.kwargs["env"]["CLAWD_BODY"], body)
            self.assertEqual(launch.call_args.kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)

    def test_todo_utf8_output_and_recap_without_shebang(self):
        folder = self.home / ".gemini/config/scripts"
        folder.mkdir(parents=True)
        for name in ("todo", "clawd_daily_db.py", "clawd_sessions.py"):
            shutil.copy(SCRIPTS / name, folder)
        (folder / "clawd-daily-recap").write_text("print('日报 🎯')\n", encoding="utf-8")
        cmd = [sys.executable, "-B", folder / "todo"]
        with patch.dict(os.environ, PYTHONIOENCODING="ascii", PYTHONUTF8="0"):
            self.assertIn("测试 🎯", subprocess.check_output(cmd + ["add", "测试 🎯"]).decode())
            self.assertIn("日报 🎯", subprocess.check_output(cmd + ["recap"]).decode())
