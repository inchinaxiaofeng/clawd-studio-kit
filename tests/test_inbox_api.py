"""Loopback-only inbox integration with synthetic candidates and a temporary Kit."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

ROOT = Path(__file__).resolve().parents[1]


class InboxAPI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.addCleanup(setattr, sys, "path", sys.path[:])
        with patch.dict(os.environ, HOME=tmp.name, USERPROFILE=tmp.name,
                        CLAWD_DAILY_DIR=str(self.home / "reports")), patch.dict(sys.modules):
            sys.modules.pop("clawd_daily_db", None)
            self.hud = runpy.run_path(str(ROOT / "scripts/agy-hud-web"))
        self.db = self.hud["db"]
        self.feed = self.hud["DESK"].INCOMING
        self.assertEqual(self.feed, self.home / ".local/share/clawd-daily/candidates.json")
        self.assertEqual(self.db.DB_PATH.parent, self.feed.parent)
        self.feed.parent.mkdir(parents=True)
        self.item = dict(source="om_case.1", version="a"*24, title="提交月报", level="P0",
                         project="示例", due="2030-08-21 16:30", note="确认数字", origin="原始来源",
                         link="https://applink.feishu.cn/client/chat/open?openChatId=oc_demo&position=1",
                         text="private", image="preview.png")
        self.ref = dict(source=self.item["source"], version=self.item["version"])
        server = self.hud["HUDServer"](("127.0.0.1", 0), self.hud["Handler"])
        self.url = f"http://127.0.0.1:{server.server_port}/api/"
        self.server = server
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .04}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def publish(self, *items):
        self.feed.write_text(json.dumps({"items": items}), encoding="utf-8")

    def request(self, action="", body=None, status=200, **headers):
        path = "inbox/" + action if action else "state"
        data = json.dumps(body or self.ref).encode() if action else None
        request = Request(self.url + path, data=data, headers={"Content-Type": "application/json", **headers})
        try:
            response = build_opener(ProxyHandler({})).open(request, timeout=4)
        except HTTPError as exc:
            response = exc
        with response:
            payload = json.load(response)
            if status is None:
                return response.status
            self.assertEqual(response.status, status, payload)
            if action:
                self.assertEqual(payload["ok"], status == 200)
            return payload

    def test_isolated_delivery_and_local_origin(self):
        self.assertEqual(self.request()["inbox"], [])
        self.feed.write_text("{broken")
        self.assertEqual(self.request()["inbox"], [])
        self.publish(self.item, dict(self.item, source="board_example"),
                     dict(self.item, source="om_bad", link="file:///x"),
                     dict(self.item, source="om_withdrawn", withdrawn=True))
        result = self.request()
        self.assertFalse(result["todos"])
        self.assertEqual(result["inbox"], [dict(self.ref, title="提交月报", level="P0",
                                              project="示例", due=self.item["due"], note="确认数字", previous="",
                                              url=self.item["link"])])
        for headers in ({"Host": "example.org"}, {"Origin": "https://elsewhere.invalid"},
                        {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
            self.assertNotIn("inbox", self.request(**headers))
            self.request("accept", status=403, **headers)
            self.request("ignore", status=403, **headers)
        self.request("accept", status=415, **{"Content-Type": "text/plain"})
        self.request("accept", dict(self.ref, title="overwrite"), 400)
        self.request("accept", dict(self.ref, source="board_example"), 409)
        self.request("accept", dict(self.ref, version="b"*24), 409)
        self.assertFalse(self.request()["todos"])
        self.request("ignore")
        self.assertEqual(self.request()["inbox"], [])
        self.request("accept", status=409)
        self.assertFalse(self.db.list_today_tasks())

    def test_accept_update_and_manual_deadline(self):
        self.publish(self.item)
        self.request("accept")
        state = self.request()
        self.assertEqual(state["inbox"], [])
        task, = state["todos"]
        self.assertEqual((task["title"], task["priority"], task["inbox_due"]),
                         (self.item["title"], "P0", self.item["due"]))
        self.assertEqual(task["inbox_url"], self.item["link"])
        listing = subprocess.check_output([sys.executable, "-B", "-X", "utf8", str(ROOT / "scripts/todo"), "ls"],
                                          env=dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                                                   CLAWD_DAILY_DIR=str(self.db.DAILY_DIR)), encoding="utf-8")
        self.assertIn(self.item["due"], listing)
        self.assertNotIn("inbox_url", self.db.list_today_tasks()[0])
        for key in ("source", "version", "origin", "note", "text"):
            self.assertNotIn(key, task)
        report = self.db.DAILY_DIR / (self.db.today_str() + ".md")
        markdown = report.read_text(encoding="utf-8")
        self.assertNotIn(self.item["link"], markdown)
        self.assertIn(self.item["due"], markdown)
        self.assertNotIn(self.item["origin"], markdown)
        self.assertNotIn(self.item["text"], markdown)
        with self.db.transaction() as cn:
            self.assertEqual(cn.execute("SELECT source FROM desk_link WHERE task=?", (task["id"],)).fetchone()[0],
                             self.item["source"])
        self.assertEqual(self.db.due_state(task, datetime(2030, 8, 20, 16, 31)), "normal")
        self.assertEqual(self.db.due_state(task, datetime(2030, 8, 21, 16, 20)), "soon")
        self.assertEqual(self.db.due_state(task, datetime(2030, 8, 21, 16, 31)), "overdue")
        thread = ("https://applink.feishu.cn/client/thread/open?open_chat_id=oc_demo&open_thread_id=omt_thread"
                  "&openchatid=oc_demo&openthreadid=omt_thread&thread_position=73")
        revised = dict(self.item, version="b"*24, title="更新月报", due="2030-08-23", link=thread)
        self.publish(revised)
        self.assertEqual(self.request()["inbox"][0]["previous"], task["title"])
        self.assertEqual(self.request()["todos"][0]["inbox_url"], self.item["link"])
        self.request("accept", status=409)
        self.request("accept", dict(self.ref, version=revised["version"]))
        updated, = self.request()["todos"]
        self.assertEqual((updated["id"], updated["title"], updated["inbox_due"]),
                         (task["id"], revised["title"], revised["due"]))
        self.assertEqual(updated["inbox_url"], thread)
        self.db.update_task(task["id"], "手工更新", "P2", "09:00", False)
        self.assertNotIn("inbox_due", self.request()["todos"][0])
        self.assertEqual(self.request()["todos"][0]["inbox_url"], thread)
        self.db.update_task(task["id"], "手工更新", "P2", "", False)
        self.assertNotIn("inbox_due", self.request()["todos"][0])
        self.publish(dict(revised, version="c"*24, withdrawn=True))
        self.assertEqual(self.request()["inbox"], [])
        self.assertEqual(self.request()["todos"][0]["title"], "手工更新")

    def test_accepted_link_survives_rollover_completion_and_feed_removal_only_on_local_hud(self):
        self.publish(dict(self.item, due=""))
        self.request("accept")
        self.feed.unlink()
        task, = self.request()["todos"]
        self.assertNotIn("inbox_due", task)
        with self.db.transaction() as cn:
            cn.execute("UPDATE tasks SET task_date='2001-01-01' WHERE id=?", (task["id"],))
        task, = self.request()["todos"]
        self.assertEqual(task["task_date"], self.db.today_str())
        self.assertEqual(task["inbox_url"], self.item["link"])
        self.db.toggle_task(task["id"])
        task, = self.request()["todos"]
        self.assertEqual(task["status"], "done")
        self.assertEqual(task["inbox_url"], self.item["link"])
        for headers in ({"Host": "example.org"}, {"Origin": "https://elsewhere.invalid"},
                        {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
            self.assertNotIn("inbox_url", self.request(**headers)["todos"][0])
        self.db.delete_task(task["id"])
        self.db.add_task(task["title"])
        self.assertNotIn("inbox_url", self.request()["todos"][0])

    def test_missing_or_untrusted_saved_sources_leave_ordinary_todos(self):
        self.db.add_task("手工待办")
        self.assertNotIn("inbox_url", self.request()["todos"][0])
        self.publish(self.item)
        self.request("accept")
        self.feed.unlink()
        def check_unlinked():
            todos = self.request()["todos"]
            self.assertEqual(len(todos), 2)
            self.assertTrue(all("inbox_url" not in row for row in todos))
        for url in (None, "file:///folder", self.item["link"] + "&redirect=x",
                    self.item["link"] + "\n", self.item["link"] + "１", self.item["link"] + "2"*2048,
                    "https://applink.feishu.cn/client/thread/open?open_chat_id=oc_a&open_thread_id=omt_x"
                    "&openchatid=oc_b&openthreadid=omt_x&thread_position=1"):
            with self.db.transaction() as cn:
                cn.execute("UPDATE desk_urls SET url=?", (url,))
            check_unlinked()
        for source in ("board_legacy", "om_bad source"):
            with self.db.transaction() as cn:
                cn.execute("UPDATE desk_link SET source=?", (source,))
                cn.execute("UPDATE desk_urls SET source=?, url=?", (source, self.item["link"]))
            check_unlinked()
        with self.db.transaction() as cn:
            cn.execute("DROP TABLE desk_urls")
        check_unlinked()

    def test_no_duplicate_or_stale_writes(self):
        self.publish(self.item)
        tid = self.db.add_task(self.item["title"])
        self.request("accept", status=409)
        self.assertEqual(len(self.request()["inbox"]), 1)
        self.db.delete_task(tid)
        desk = self.hud["DESK"]
        change = desk.change

        def replace_feed(*args):
            change(*args)
            tmp = self.feed.with_suffix(".tmp")
            tmp.write_text(json.dumps({"items": [dict(self.item, version="c"*24)]}))
            os.replace(tmp, self.feed)

        with patch.object(desk, "change", replace_feed):
            self.request("accept", status=409)
        self.assertFalse(self.db.list_today_tasks())
        self.publish(self.item)
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(lambda _: self.request("accept", status=None), range(2)))
        self.assertEqual(sorted(codes), [200, 409])
        self.assertEqual(len(self.db.list_today_tasks()), 1)

    def test_windows_install_layout_and_missing_addon(self):
        dest = self.home / "安装 目录/scripts"
        (dest / "inbox").mkdir(parents=True)
        shutil.copy(ROOT / "scripts/agy-hud-web", dest)
        with patch.dict(sys.modules, clawd_daily_db=self.db):
            self.assertIsNone(runpy.run_path(str(dest / "agy-hud-web"))["DESK"])
            shutil.copy(ROOT / "inbox/desk.py", dest / "inbox")
            shutil.copy(ROOT / "inbox/sync.py", dest / "inbox")
            installed = runpy.run_path(str(dest / "agy-hud-web"))
        self.assertTrue(callable(installed["DESK"].hud_candidates))
        self.assertTrue(callable(installed["INBOX_SYNC"].read_original))

    def prepare_original(self):
        helper = self.hud["INBOX_SYNC"]
        self.assertTrue(helper.PREFS.is_relative_to(self.home))
        self.assertTrue(helper.ROOT.is_relative_to(self.home))
        self.assertTrue(self.hud["READ_KEY_FILE"].is_relative_to(self.home))
        key = self.server.inbox_key = self.hud["new_read_key"]()
        self.assertRegex(key, "^[a-f0-9]{64}$")
        self.assertEqual(self.hud["READ_KEY_FILE"].read_text(encoding="ascii"), key)
        self.headers = {"X-Clawd-Inbox-Key": key}
        self.raw = "原文示例，仅供本次查看"
        self.item["version"] = self.ref["version"] = helper.digest(self.raw)
        self.publish(self.item)
        helper.ROOT.mkdir()
        self.config = helper.PREFS
        self.config.write_text(json.dumps(dict(feishu_enabled=True, lark_cli="fake-cli.exe")))
        self.state_path = helper.ROOT / "state.json"
        self.local_state = dict(account=helper.digest("ou_me"), items={self.item["source"]: self.item},
                                pending={}, index={"om_case": dict(version=self.ref["version"],
                                origin=self.item["origin"], link=self.item["link"], context=helper.digest("oc_demo"))})
        self.state_path.write_text(json.dumps(self.local_state))
        self.auth = dict(identities=dict(user=dict(openId="ou_me")))
        self.message = dict(message_id="om_case", chat_id="oc_demo", msg_type="text",
                            sender=dict(id="ou_sender", sender_type="user"),
                            body={"content": json.dumps({"text": self.raw})})
        self.calls = []
        fake = patch.object(helper.subprocess, "run", side_effect=self.fake_cli)
        fake.start()
        self.addCleanup(fake.stop)
        result = self.request()
        self.assertNotIn(key, str(result))
        self.assertNotIn(self.raw, str(result))
        self.assertNotIn(self.item["origin"], str(result))
        self.assertEqual(len(result["inbox"]), 1)

    def fake_cli(self, cmd, **kw):
        self.calls.append(cmd[1:])
        self.assertEqual(cmd[0], "fake-cli.exe")
        self.assertLessEqual(kw["timeout"], 6)
        if cmd[1:] == ["auth", "status", "--json"]:
            reply = self.auth
        else:
            self.assertEqual(cmd[1:], ["api", "GET", "/open-apis/im/v1/messages/om_case",
                                       "--as", "user", "--format", "json"])
            reply = dict(code=0, data=dict(items=[self.message]))
        return subprocess.CompletedProcess(cmd, 0, json.dumps(reply))

    def test_original_reads_only_selected_id_without_persisting_content(self):
        self.prepare_original()
        before = self.state_path.read_bytes(), self.feed.read_bytes()
        self.assertEqual(self.request("original", **self.headers),
                         {"ok": True, "text": self.raw, "origin": self.item["origin"]})
        self.assertEqual([c[0] for c in self.calls], ["auth", "api", "auth"])
        self.assertEqual(before, (self.state_path.read_bytes(), self.feed.read_bytes()))
        self.assertFalse(self.request()["todos"])
        self.assertEqual(len(self.request()["inbox"]), 1)
        self.message.update(msg_type="post", mentions=[{"key": "@_user_1", "name": "同事"}], body={
            "content": json.dumps(dict(title="主题", content=[[dict(tag="at", user_id="@_user_1"),
                         dict(tag="text", text=" 复核"), dict(tag="img", image_key="img_secret")]]))})
        self.assertEqual(self.request("original", **self.headers)["text"], "主题\n@同事 复核")
        self.assertEqual(len(self.calls), 6)
        self.request("ignore")
        self.request("original", status=409, **self.headers)
        self.assertEqual(len(self.calls), 6)

    def test_original_rejects_cross_site_keyless_and_unapproved_requests(self):
        self.prepare_original()
        for method in ("GET", "HEAD"):
            req = Request(self.url + "inbox/original", method=method, headers=self.headers)
            with self.assertRaises(HTTPError) as caught:
                build_opener(ProxyHandler({})).open(req, timeout=3)
            with caught.exception as response:
                self.assertIn(response.code, (404, 405, 501))
                self.assertNotIn(self.raw.encode(), response.read())
        self.request("original", status=403)
        self.request("original", status=403, **{"X-Clawd-Inbox-Key": "0"*64})
        for headers in ({"Host": "example.org"}, {"Origin": "https://elsewhere.invalid"},
                        {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
            self.request("original", status=403, **self.headers, **headers)
        self.request("original", status=415, **self.headers, **{"Content-Type": "text/plain"})
        self.request("original", dict(self.ref, id="om_other"), 400, **self.headers)
        self.request("original", dict(self.ref, version="f"*24), 409, **self.headers)
        self.request("original", dict(self.ref, source="om_case,om_other"), 409, **self.headers)
        self.local_state["index"]["om_case"]["project_chat"] = "oc_removed"
        self.state_path.write_text(json.dumps(self.local_state))
        self.request("original", status=403, **self.headers)
        self.config.write_text("{}")
        self.request("original", status=403, **self.headers)
        self.assertEqual(self.calls, [])

    def test_original_checks_identity_revision_and_last_moment_decision(self):
        self.prepare_original()
        with patch.object(self, "auth", dict(identities=dict(user=dict(openId="ou_else")))):
            self.request("original", status=403, **self.headers)
        self.assertEqual(self.calls, [["auth", "status", "--json"]])
        for fields in (dict(deleted=True), dict(message_id="om_other"), dict(chat_id="oc_else"),
                       dict(msg_type="file"), dict(body={"content": json.dumps({"text": "changed"})})):
            with patch.dict(self.message, fields):
                response = self.request("original", status=409, **self.headers)
                self.assertNotIn(self.raw, str(response))
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("test", 3)):
            self.request("original", status=504, **self.headers)

        def accept_during_read(cmd, **kwargs):
            answer = self.fake_cli(cmd, **kwargs)
            if cmd[1] == "api":
                self.request("accept")
            return answer

        with patch("subprocess.run", side_effect=accept_during_read):
            self.request("original", status=409, **self.headers)
