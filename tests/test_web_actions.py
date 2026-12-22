"""Isolated web HUD. Real renderer and SQLite, fake model CLIs and file opener."""
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
import json
import os
import runpy
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class WebActions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = self.root = Path(temp.name)
        bin_dir = root / ".local/bin"
        bin_dir.mkdir(parents=True)
        scripts = root / ".gemini/config/scripts"
        scripts.mkdir(parents=True)
        shutil.copy(SCRIPTS / "clawd_sessions.py", scripts)
        shutil.copy(SCRIPTS / "clawd_daily_db.py", scripts)
        self.recap = bin_dir / "clawd-daily-recap"
        shutil.copy(SCRIPTS / self.recap.name, self.recap)
        self.recap.chmod(0o700)
        env = patch.dict(os.environ, HOME=str(root), CLAWD_DAILY_DIR=str(root / "reports"),
                         ANTIGRAVITY_LS_ADDRESS="", ANTIGRAVITY_CSRF_TOKEN="",
                         PATH=os.pathsep.join([str(bin_dir), str(Path(sys.executable).parent), "/usr/bin", "/bin"]))
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(setattr, sys, "path", sys.path[:])
        modules = patch.dict(sys.modules)
        modules.start()
        self.addCleanup(modules.stop)
        sys.modules.pop("clawd_daily_db", None)
        self.hud = runpy.run_path(str(SCRIPTS / "agy-hud-web"))
        self.db = self.hud["db"]
        assert self.db.DB_PATH.is_relative_to(root)
        assert self.db.DAILY_DIR.is_relative_to(root)
        self.html = self.db.DAILY_DIR / (self.db.today_str() + ".html")
        self.state = self.hud["STATE_FILE"]
        self.state.parent.mkdir(exist_ok=True)
        self.state.write_text(json.dumps({"sessions": {
            k: dict(id=k, status=k, updatedAt=datetime.now().timestamp()) for k in
            ["DONE", "RUNNING", "BG_WAIT", "ERROR", "CANCELED", "IDLE", "WAITING_FOR_INPUT"]
        }}))
        for i in range(3):
            tid = self.db.add_task("sample " + str(i), "P1", "", is_daily=i == 1)
            if i < 2:
                self.db.toggle_task(tid)

        def command(name, source):
            path = bin_dir / name
            path.write_text("#!" + sys.executable + "\nfrom pathlib import Path\nimport sys, json\n" + source)
            path.chmod(0o700)

        for name in ["open", "xdg-open"]:
            command(name, 'assert Path(sys.argv[1]).is_file()\n(Path.home()/"opened").touch()')
        command("codex", """
assert 'fixture-session' in sys.stdin.read()
if (Path.home()/'fail').exists(): sys.exit(1)
schema = json.loads(Path(sys.argv[sys.argv.index('--output-schema')+1]).read_text())
result = dict.fromkeys(schema['required'], [])
result['headline'] = 'synthetic report'
Path(sys.argv[sys.argv.index('-o')+1]).write_text(json.dumps(result))
""")
        command("agy", """
assert '--sandbox' in sys.argv and '--print' in sys.argv
assert sys.argv[sys.argv.index('--print-timeout') + 1] == '1200s'
assert 'synthetic report' in Path('report.html').read_text()
if (Path.home()/'fail').exists(): print('invalid result')
else: print('<html><body>synthetic report <a href="https://example.org/reference">source</a></body></html>')
""")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.hud["Handler"])
        self.url = "http://127.0.0.1:" + str(self.server.server_port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def add_session(self):
        path = self.root / ".codex/sessions/fixture.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(timestamp=datetime.now().astimezone().isoformat(),
                                        type="event_msg", payload=dict(type="user_message", message="fixture-session"))) + "\n")

    def post(self, path, status=200):
        request = Request(self.url + "/api/" + path, data=b"{}", headers={"Origin":self.url})
        try:
            resp = urlopen(request, timeout=10)
        except HTTPError as exc:
            resp = exc
        with resp:
            payload = json.load(resp)
            if resp.code == 202:
                self.assertTrue(payload["ok"])
                for _ in range(200):
                    with urlopen(self.url + "/api/report-status", timeout=3) as poll:
                        payload = json.load(poll)
                    if not payload["busy"]:
                        self.assertEqual(payload["ok"], status == 200, payload)
                        return payload["message"]
                    time.sleep(0.05)
                self.fail("report did not finish")
            self.assertEqual(resp.code, status, payload)
            self.assertEqual(payload["ok"], status == 200)
            return payload["message"]

    def test_open_and_generate(self):
        self.post("open-html", 409)
        self.post("recap", 409)
        self.add_session()
        self.post("recap")
        self.assertIn("synthetic report", self.html.read_text())
        self.assertTrue(self.html.with_suffix(".md").exists())
        self.post("open-html")
        self.assertTrue((self.root / "opened").exists())

    def test_polish(self):
        self.post("polish", 409)
        self.add_session()
        self.post("recap")
        original = self.html.read_bytes()
        fail = self.root / "fail"
        fail.touch()
        self.post("polish", 502)
        self.assertEqual(self.html.read_bytes(), original)
        fail.unlink()
        self.assertIn("已更新", self.post("polish"))
        self.assertIn("example.org/reference", self.html.read_text())

    def test_clear_by_tab(self):
        prior = json.loads(self.state.read_text())["sessions"]
        self.assertIn("1 条", self.post("sessions/clear"))
        del prior["DONE"]
        self.assertEqual(json.loads(self.state.read_text())["sessions"], prior)
        self.assertIn("0 条", self.post("sessions/clear"))
        self.assertEqual(len(self.db.list_today_tasks()), 3)
        self.assertIn("1 项", self.post("todo/clear"))
        self.assertIn("0 项", self.post("todo/clear"))
        rows = self.db.list_today_tasks()
        self.assertEqual([(r["status"], r["is_daily"]) for r in rows], [("todo", 0), ("done", 1)])

    def native_ack(self, cid):
        request = Request(self.url + "/api/session/focus",
                          data=json.dumps({"id": cid, "workspace": ""}).encode(),
                          headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=3) as response:
            self.assertTrue(json.load(response)["ok"])

    def test_native_session_ack_does_not_switch_windows(self):
        # Same project and UUID, different clients. Only the exact card is read.
        cid = "00000000-0000-0000-0000-000000000001"
        sessions = {
            key: dict(id=key, source=source, status="DONE", workspace="/tmp/demo",
                      unread=True, updatedAt=datetime.now().timestamp())
            for key, source in [(cid, "antigravity"), ("codex:" + cid, "codex")]
        }
        self.state.write_text(json.dumps({"sessions": sessions}))
        with patch("subprocess.Popen") as launch:
            self.native_ack(cid)
            with urlopen(self.url + "/api/state", timeout=3) as response:
                state = json.load(response)
            launch.assert_not_called()
        sessions[cid]["unread"] = False
        self.assertEqual({row["id"]: row for row in state["sessions"]}, sessions)
        self.assertTrue(state["todos"])
        for todo in state["todos"]:
            self.assertTrue({"id", "title", "priority", "status", "due_time",
                             "is_daily", "pomo_count"}.issubset(todo))

    def test_antigravity_ack_after_last_card_moves(self):
        now = time.time()
        ids = [f"00000000-0000-0000-0000-{i:012d}" for i in range(1, 12)]
        sessions = {
            cid: dict(id=cid, source="antigravity", workspace="/tmp/demo",
                      status="DONE", unread=True, updatedAt=now - i)
            for i, cid in enumerate(ids)
        }
        self.state.write_text(json.dumps({"sessions": sessions}))
        with urlopen(self.url + "/api/state", timeout=3) as response:
            target = json.load(response)["sessions"][-1]["id"]
        self.assertEqual(target, ids[9])

        # Another conversation becomes active while the native app navigates.
        sessions[ids[10]]["status"] = "RUNNING"
        self.state.write_text(json.dumps({"sessions": sessions}))
        with urlopen(self.url + "/api/state", timeout=3) as response:
            visible = json.load(response)["sessions"]
        self.assertNotIn(target, [row["id"] for row in visible])
        with patch("subprocess.Popen") as launch:
            for cid in (target, visible[-1]["id"], target):
                self.native_ack(cid)
                sessions[cid]["unread"] = False
                self.assertEqual(json.loads(self.state.read_text())["sessions"], sessions)
            launch.assert_not_called()

    def test_report_errors(self):
        with patch.dict(self.hud["REPORT_STATE"], busy=True):
            self.post("recap", 409)
        self.add_session()
        (self.root / "fail").touch()
        self.post("recap", 502)
        self.recap.unlink()
        self.post("recap", 503)
        self.post("not-an-action", 404)


if __name__ == "__main__":
    unittest.main()
