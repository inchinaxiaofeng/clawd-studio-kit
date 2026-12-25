"""Loopback-only inbox integration with synthetic candidates and a temporary Kit."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import runpy
import shutil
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
                                              project="示例", due=self.item["due"], note="确认数字", previous="")])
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
        report = self.db.DAILY_DIR / (self.db.today_str() + ".md")
        markdown = report.read_text(encoding="utf-8")
        self.assertIn(self.item["due"], markdown)
        self.assertNotIn(self.item["origin"], markdown)
        self.assertNotIn(self.item["text"], markdown)
        with self.db.transaction() as cn:
            self.assertEqual(cn.execute("SELECT source FROM desk_link WHERE task=?", (task["id"],)).fetchone()[0],
                             self.item["source"])
        self.assertEqual(self.db.due_state(task, datetime(2030, 8, 20, 16, 31)), "normal")
        self.assertEqual(self.db.due_state(task, datetime(2030, 8, 21, 16, 20)), "soon")
        self.assertEqual(self.db.due_state(task, datetime(2030, 8, 21, 16, 31)), "overdue")
        revised = dict(self.item, version="b"*24, title="更新月报", due="2030-08-23")
        self.publish(revised)
        self.assertEqual(self.request()["inbox"][0]["previous"], task["title"])
        self.request("accept", status=409)
        self.request("accept", dict(self.ref, version=revised["version"]))
        updated, = self.request()["todos"]
        self.assertEqual((updated["id"], updated["title"], updated["inbox_due"]),
                         (task["id"], revised["title"], revised["due"]))
        self.db.update_task(task["id"], "手工更新", "P2", "09:00", False)
        self.assertNotIn("inbox_due", self.request()["todos"][0])
        self.db.update_task(task["id"], "手工更新", "P2", "", False)
        self.assertNotIn("inbox_due", self.request()["todos"][0])
        self.publish(dict(revised, version="c"*24, withdrawn=True))
        self.assertEqual(self.request()["inbox"], [])
        self.assertEqual(self.request()["todos"][0]["title"], "手工更新")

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
            installed = runpy.run_path(str(dest / "agy-hud-web"))["DESK"]
        self.assertTrue(callable(installed.hud_candidates))
