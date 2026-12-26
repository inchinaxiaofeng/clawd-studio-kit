"""Windows shell integration with a temporary profile and no real UI."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


@unittest.skipUnless(sys.platform == "win32", "Windows desktop integration")
class WindowsHUD(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "测试 目录"
        self.root.mkdir()
        for changes in (
            patch.dict(os.environ, USERPROFILE=str(self.root), HOME=str(self.root),
                       CLAWD_DAILY_DIR=str(self.root / "reports")),
            patch.dict(sys.modules),
            patch.object(sys, "path", sys.path[:]),
        ):
            changes.start()
            self.addCleanup(changes.stop)
        sys.modules.pop("clawd_daily_db", None)
        self.hud = runpy.run_path(str(SCRIPTS / "agy-hud-web"))

    def test_only_managed_start_registers_a_bound_loopback_server(self):
        addresses = []
        sys.modules["clawd_windows"] = SimpleNamespace(
            monitor_hud=lambda srv: addresses.append(srv.socket.getsockname()))
        args = ["agy-hud", "--no-open", "--port", "0"]
        with patch.object(sys, "argv", args), patch.object(self.hud["HUDServer"], "serve_forever"):
            with patch("threading.Thread"), patch("builtins.print"):
                self.hud["main"]()
                self.assertEqual(addresses, [])
                args.append("--managed")
                self.hud["main"]()
        self.assertEqual(addresses[0][0], "127.0.0.1")
        self.assertGreater(addresses[0][1], 0)

    def test_managed_hud_stops_across_processes(self):
        manager = runpy.run_path(str(SCRIPTS / "clawd_windows.py"))
        db = self.hud["db"]
        self.assertTrue(db.DB_PATH.is_relative_to(self.root))
        for key in ("last_plan_reminded_date", "last_evening_reminded_date"):
            db.set_meta(key, db.today_str())
        self.assertFalse(manager["running"]())
        cmd = [sys.executable, "-IB", "-X", "utf8", str(SCRIPTS / "agy-hud-web"),
               "--managed", "--no-open", "--port", "0"]
        with subprocess.Popen(cmd, creationflags=subprocess.CREATE_NO_WINDOW,
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as proc:
            try:
                for _ in range(200):
                    if proc.poll() is not None:
                        self.fail(proc.stderr.read().decode("utf-8"))
                    if manager["running"]():
                        break
                    time.sleep(0.05)
                self.assertTrue(manager["running"](stop=True))
                self.assertEqual(proc.wait(timeout=5), 0)
                self.assertFalse(manager["running"]())
            finally:
                if proc.poll() is None:
                    proc.terminate()

    def test_app_window_and_default_browser_fallback(self):
        url = "http://127.0.0.1:9999/"
        folder = self.root / "Program Files (x86)"
        edge = folder / "Microsoft/Edge/Application/msedge.exe"
        edge.parent.mkdir(parents=True)
        edge.touch()
        with patch.dict(os.environ, {"ProgramFiles(x86)": str(folder), "ProgramFiles": "", "LOCALAPPDATA": ""}):
            with patch("subprocess.Popen") as spawn, patch("os.startfile") as fallback:
                self.hud["open_compact_window"](url)
                self.assertEqual(spawn.call_args.args[0], [str(edge), f"--app={url}", "--window-size=418,640"])
                fallback.assert_not_called()
                spawn.side_effect = OSError
                self.hud["open_compact_window"](url)
                fallback.assert_called_once_with(url)

    def test_focus_uses_project_name_and_restores_matching_window(self):
        def title(hwnd, buf, length):
            buf.value = {2: "O'Hare 测试-old", 3: "O'Hare 测试 - Visual Studio Code"}[hwnd.value]
            return len(buf.value)

        with patch("ctypes.WinDLL") as dll:
            user32 = dll.return_value
            user32.GetForegroundWindow.return_value = 1
            user32.GetWindowTextW.side_effect = title
            user32.EnumWindows.side_effect = lambda visit, arg: all(visit(h, arg) for h in (1, 2, 3))
            self.hud["focus_workspace"]("")
            user32.EnumWindows.assert_not_called()
            self.hud["focus_workspace"](r"C:\dev\O'Hare 测试")
            self.assertEqual(user32.ShowWindowAsync.call_args.args[0].value, 3)
            self.assertEqual(user32.SetForegroundWindow.call_args.args[0].value, 3)

    def test_focus_prefers_antigravity_window_by_conversation_title(self):
        state = self.hud["STATE_FILE"]
        state.parent.mkdir(parents=True, exist_ok=True)
        cid = "2687b1ed-be41-436c-af54-f7f1579397dd"
        state.write_text(json.dumps({"sessions": {
            cid: {"id": cid, "source": "antigravity", "workspace": "刘/clawd-studio-kit",
                  "title": "Agent Mail Dynamic Island", "status": "RUNNING"}
        }}), encoding="utf-8")

        def title(hwnd, buf, length):
            buf.value = {2: "clawd-studio-kit - Windows Terminal",
                         3: "Other Chat...",
                         4: "Agent Mail Dynamic Island..."}[hwnd.value]
            return len(buf.value)

        procs = {2: "windowsterminal.exe", 3: "antigravity.exe", 4: "antigravity.exe"}
        with patch("ctypes.WinDLL") as dll, patch.dict(
            self.hud["focus_windows_workspace"].__globals__,
            {"_window_process_name": lambda hwnd: procs.get(hwnd.value, "")},
        ):
            user32 = dll.return_value
            user32.GetForegroundWindow.return_value = 1
            user32.GetWindowTextW.side_effect = title
            user32.EnumWindows.side_effect = lambda visit, arg: all(visit(h, arg) for h in (2, 3, 4))
            self.hud["focus_workspace"]("刘/clawd-studio-kit", cid)
            self.assertEqual(user32.SetForegroundWindow.call_args.args[0].value, 4)
            # Mark-read-only requests with an empty workspace never switch windows.
            user32.EnumWindows.reset_mock()
            self.hud["focus_workspace"]("", cid)
            user32.EnumWindows.assert_not_called()

    def test_redirected_board_and_clear(self):
        state = self.hud["STATE_FILE"]
        state.parent.mkdir()
        rows = {"a": dict(status="RUNNING", task="项目 🎯"), "b": dict(status="DONE")}
        state.write_text(json.dumps({"sessions": rows}), encoding="utf-8")
        cmd = [sys.executable, "-B", str(SCRIPTS / "agy-board")]
        with patch.dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="ascii"):
            self.assertIn("项目 🎯", subprocess.check_output(cmd).decode("utf-8"))
            self.assertEqual(json.loads(subprocess.check_output(cmd + ["--json"])), rows)
            subprocess.check_output(cmd + ["--clear"])
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["sessions"], {"a": rows["a"]})
