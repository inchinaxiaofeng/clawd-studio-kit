"""Isolated web HUD. Real renderer and SQLite, fake model CLIs and file opener."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import json
import os
import runpy
import shutil
import sqlite3
import subprocess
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
        self.recap = (scripts if os.name == "nt" else bin_dir) / "clawd-daily-recap"
        if os.name == "nt":
            # The HUD starts the recap with Python -I, so stub ShellExecute in
            # this temporary entry point instead of relying on PYTHONPATH.
            shutil.copy(SCRIPTS / self.recap.name, scripts / "recap.py")
            self.recap.write_text(
                "import os, runpy\nfrom pathlib import Path\n"
                "os.startfile = lambda path: (Path.home()/'opened').touch()\n"
                "runpy.run_path(str(Path(__file__).with_name('recap.py')), run_name='__main__')\n"
            )
        else:
            shutil.copy(SCRIPTS / self.recap.name, self.recap)
        self.recap.chmod(0o700)
        env = patch.dict(os.environ, HOME=str(root), USERPROFILE=str(root), CODEX_HOME=str(root / ".codex"),
                         APPDATA=str(root / "AppData/Roaming"), LOCALAPPDATA=str(root / "AppData/Local"),
                         CLAWD_DAILY_DIR=str(root / "reports"), PYTHONUTF8="1",
                         ANTIGRAVITY_LS_ADDRESS="", ANTIGRAVITY_CSRF_TOKEN="",
                         PATH=os.pathsep.join([str(bin_dir), str(Path(sys.executable).parent), "/usr/bin", "/bin"]))
        env.start()
        self.addCleanup(env.stop)
        if os.name == "nt":
            os.environ["CLAWD_TEST_PYTHON"] = sys.executable
            os.environ["PATHEXT"] = ".COM;.EXE;.BAT;.CMD"
            startfile = patch.object(os, "startfile", side_effect=lambda path: (root / "opened").touch())
            startfile.start()
            self.addCleanup(startfile.stop)
        self.addCleanup(setattr, sys, "path", sys.path[:])
        modules = patch.dict(sys.modules)
        modules.start()
        self.addCleanup(modules.stop)
        sys.modules.pop("clawd_daily_db", None)
        sys.modules.pop("clawd_sessions", None)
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
            if os.name == "nt":
                path = path.with_suffix(".py")
                path.with_suffix(".cmd").write_text(f'@"%CLAWD_TEST_PYTHON%" "%~dp0{path.name}" %*\n')
            path.write_text("#!" + sys.executable + "\nfrom pathlib import Path\nimport sys, json\n" + source,
                            encoding="utf-8")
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
        self.server = self.hud["HUDServer"](("127.0.0.1", 0), self.hud["Handler"])
        self.url = "http://127.0.0.1:" + str(self.server.server_port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def add_session(self):
        path = self.root / ".codex/sessions/fixture.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(timestamp=datetime.now().astimezone().isoformat(),
                                        type="event_msg", payload=dict(type="user_message", message="fixture-session"))) + "\n")

    def post(self, path, status=200, body=b"{}"):
        request = Request(self.url + "/api/" + path, data=body, headers={"Origin":self.url})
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
        self.assertIn("synthetic report", self.html.read_text(encoding="utf-8"))
        self.assertTrue(self.html.with_suffix(".md").exists())
        if os.name == "nt":
            self.assertTrue((self.root / "opened").exists())
            with patch("os.startfile", side_effect=OSError):
                self.post("open-html", 502)
        (self.root / "opened").unlink(missing_ok=True)
        self.post("open-html")
        self.assertTrue((self.root / "opened").exists())

    def test_in_page_generation(self):
        self.add_session()
        for action in ("recap", "polish"):
            self.post(action, body=b'{"autoOpen": false}')
            self.assertFalse((self.root / "opened").exists())
            with urlopen(self.url + "/api/reports", timeout=3) as response:
                self.assertEqual(json.load(response)["reports"][0]["day"], self.db.today_str())

    def test_missing_agy_copies_prompt_without_claiming_success(self):
        recap = runpy.run_path(str(SCRIPTS / "clawd-daily-recap"))
        self.html.parent.mkdir(exist_ok=True, parents=True)
        self.html.write_text("private-report-body")
        with patch("shutil.which",return_value=None), patch("os.access",return_value=False), \
                patch("clawd_hud_core.copy_to_clipboard",return_value=True) as copied:
            self.assertEqual(recap["trigger_antigravity_polish"](self.html,"2026-12-30"),"copied")
        self.assertIn(str(self.html),copied.call_args.args[0])
        self.assertNotIn("private-report-body",copied.call_args.args[0])
        with patch("subprocess.run",return_value=subprocess.CompletedProcess([],3)):
            ok, message = self.hud["run_report"]([], "polish", self.html, self.html.stat().st_mtime_ns)
        self.assertFalse(ok)
        self.assertIn("已复制",message)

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
        self.assertIn("example.org/reference", self.html.read_text(encoding="utf-8"))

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

    def test_only_local_clients_can_change_state_or_focus(self):
        before = self.state.read_bytes()
        for action in ("session/focus", "sessions/clear", "todo/add"):
            for headers in [{"Origin": "https://example.org"}, {"Host": "example.org"},
                            {"Sec-Fetch-Site": "cross-site"}]:
                request = Request(self.url + "/api/" + action, data=b"{}", headers=headers)
                with self.assertRaises(HTTPError) as error:
                    urlopen(request, timeout=3)
                self.assertEqual(error.exception.code, 403)
                error.exception.close()
        self.assertEqual(self.state.read_bytes(), before)

    def test_second_server_cannot_listen_on_same_port(self):
        with self.assertRaises(OSError):
            with self.hud["HUDServer"](self.server.server_address, self.hud["Handler"]):
                self.fail("duplicate listener started")

    def native_ack(self, cid):
        request = Request(self.url + "/api/session/focus",
                          data=json.dumps({"id": cid, "workspace": ""}).encode(),
                          headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=3) as response:
            self.assertTrue(json.load(response)["ok"])

    def test_session_titles_use_client_and_id_not_project(self):
        codex = self.root / ".codex"
        codex.mkdir()
        agy = self.root / ".gemini/antigravity"
        agy.mkdir()
        with closing(sqlite3.connect(codex / "state_10.sqlite")) as db, db:
            db.execute("CREATE TABLE threads(id, name, title, source, originator)")
            db.execute("INSERT INTO threads VALUES ('one','主对话','首次输入','vscode','Codex Desktop')")
            db.execute("INSERT INTO threads VALUES ('two',NULL,'默认标题','cli','codex-tui')")
        (codex / "state_9.sqlite").touch()
        with closing(sqlite3.connect(agy / "conversation_summaries.db")) as db, db:
            db.execute("CREATE TABLE conversation_summaries(conversation_id, title, source)")
            db.executemany("INSERT INTO conversation_summaries VALUES (?,?,?)", [
                ("one", "架构图", ""), ("two", "飞书桥接", ""),
                ("three", "", "CORTEX_TRAJECTORY_SOURCE_CLI"),
                ("fork", "", "CORTEX_TRAJECTORY_SOURCE_CLI")])
        rows = {key: dict(id=key, workspace="same", status="RUNNING", task="继续")
                for key in ["codex:one", "codex:two", "one", "two", "three"]}
        rows["two"]["task"] = "飞书桥接"
        rows["three"].update(workspacePath="/demo/runs/实验A/workspaces/3",
                             task="Edit only task files in the current directory. Do not delegate or use the network.")
        rows["fork"] = dict(rows["three"], id="fork", workspacePath="/demo/实验B/run2/fork/workspaces/3")
        self.state.write_text(json.dumps({"sessions": rows}))
        with patch.dict(os.environ, CODEX_HOME=str(codex)):
            with urlopen(self.url + "/api/state", timeout=3) as response:
                result = {row["id"]: row for row in json.load(response)["sessions"]}
        self.assertEqual({k: r["conversationTitle"] for k, r in result.items()},
                         {"codex:one": "主对话", "codex:two": "默认标题", "one": "架构图",
                          "two": "飞书桥接", "three": "实验A · 3", "fork": "实验B/run2 · 3"})
        self.assertEqual({k for k, r in result.items() if r.get("isCLI")}, {"codex:two", "three", "fork"})
        self.assertEqual(result["one"]["requestPreview"], "继续")
        self.assertEqual(result["two"]["requestPreview"], "")
        self.assertEqual(result["three"]["requestPreview"], "")
        self.assertEqual(json.loads(self.state.read_text())["sessions"], rows)

    def test_missing_index_and_truncated_attachment_do_not_leak_filename(self):
        row = dict(id="codex:demo", status="RUNNING", task="# Files mentioned by the user: ## codex-clipboard-123…")
        self.state.write_text(json.dumps({"sessions": {row["id"]: row}}))
        with patch.dict(os.environ, CODEX_HOME=str(self.root)):
            (self.root / "state_5.sqlite").write_text("broken")
            self.assertEqual(self.hud["load_sessions"](), [dict(row, requestPreview="")])
            (self.root / "state_5.sqlite").unlink()
            self.assertEqual(self.hud["load_sessions"](), [dict(row, requestPreview="")])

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
        sessions[ids[10]].update(status="RUNNING", updatedAt=time.time(), unread=False)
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

    def test_fresh_finishes_stay_visible_even_with_ten_other_running_cards(self):
        now = time.time()
        rows = {str(i): dict(id=str(i), status="RUNNING", updatedAt=now - i) for i in range(14)}
        rows["old"] = dict(id="old", status="DONE", unread=True, updatedAt=now-500)
        for key in ("codex:example", "agy"):
            rows[key] = dict(id=key, status="RUNNING", updatedAt=now-310)
        self.state.write_text(json.dumps({"sessions": rows}))
        before = {row["id"] for row in self.hud["load_sessions"]()}
        self.assertEqual(before, set(rows) - {"old"})
        for key in ("codex:example", "agy"):
            rows[key].update(status="DONE", statusSince=now-15, updatedAt=now-15, unread=True)
        self.state.write_text(json.dumps({"sessions": rows}))
        with urlopen(self.url + "/api/state", timeout=3) as response:
            after = json.load(response)["sessions"]
        self.assertEqual({row["id"] for row in after}, before)
        self.assertEqual({row["id"] for row in after[:2]}, {"codex:example", "agy"})

    def test_agy_idle_recovery_requires_a_newer_fully_idle_record(self):
        now = time.time()
        path = self.root / ".gemini/antigravity"
        path.mkdir()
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
        self.native_ack("done")
        self.assertFalse(next(r for r in self.hud["load_sessions"]() if r["id"] == "done")["unread"])

    def test_index_repair_cannot_replace_a_concurrent_new_turn(self):
        old = dict(id="x", status="RUNNING", updatedAt=100)
        new = dict(old, updatedAt=300, task="new")
        self.state.write_text(json.dumps({"sessions": {"x": new}}))
        with patch.dict(self.hud["reconcile_sessions"].__globals__, {
                "confirmed_finishes": lambda *_: {"x": dict(old, status="DONE")}}):
            current = self.hud["reconcile_sessions"]({"x": old}, 301)
        self.assertEqual(current["x"], new)
        self.assertEqual(json.loads(self.state.read_text())["sessions"]["x"], new)

    def test_web_cards_do_not_expand_native_history(self):
        now = time.time()
        rows = {str(i): dict(id=str(i), status="DONE", updatedAt=now-300-i) for i in range(60)}
        rows["codex:abc"] = dict(id="codex:abc", status="WAITING_FOR_APPROVAL",
                                 updatedAt=now-999, workspace="team/project")
        self.state.write_text(json.dumps({"sessions": rows}))
        with urlopen(self.url + "/api/state?view=web", timeout=3) as response:
            web = json.load(response)
        self.assertEqual(len(web["sessions"]),51)
        self.assertEqual(web["sessions"][0]["id"],"codex:abc")
        self.assertEqual(web["sessionMeta"]["codex:abc"]["resumeCommand"],"codex resume abc")
        self.assertEqual(web["sessionMeta"]["codex:abc"]["projectName"],"project")
        self.assertEqual(len(self.hud["load_sessions"]()),11)
        self.assertEqual(self.hud["session_meta"]({"id":"codex:bad;command"})["resumeCommand"],"")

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
