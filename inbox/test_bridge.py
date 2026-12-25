"""Exercise the actual Kit schema and desktop wire format under a temporary HOME."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import sync


class Bridge(unittest.TestCase):
    def test_preferences_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory)/"inbox.json"
            self.assertFalse(sync.preferences(config)["feishu_enabled"])
            for invalid in ({"feishu_images":"false"}, {"first_days":31}, {"other":True}):
                config.write_text(json.dumps(invalid))
                with self.assertRaises(ValueError):
                    sync.preferences(config)

    def test_explicit_actions_and_daily_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = dict(os.environ, HOME=directory, USERPROFILE=directory, CLAWD_DAILY_DIR=str(root/"reports"))
            repo = Path(__file__).resolve().parents[1]

            def run(*args, request=None):
                return subprocess.run([sys.executable, "-IB", *args], cwd=repo,
                                      env=env, input=json.dumps(request),
                                      capture_output=True, encoding="utf-8", check=True).stdout

            def kit(code):
                return run("-c", "import sys; sys.path.insert(0,'scripts'); "
                           "import clawd_daily_db as db; " + code)

            def bridge(**request):
                return json.loads(run("inbox/desk.py", request=request))

            kit("db.get_conn().close()")
            data = root/".local/share/clawd-daily"
            item = dict(source="om_demo", version="a"*24, title="Prepare slides",
                        level="P1", due="", project="Example", note="", origin="Example",
                        link="https://applink.feishu.cn/client/chat/open?openChatId=oc_demo&position=1")
            (data/"candidates.json").write_text(json.dumps({"items":[item]}))
            before = bridge()
            self.assertFalse(before["tasks"])
            self.assertEqual(len(before["items"]), 1)
            self.assertIn("我的待办", Path(before["path"]).read_text(encoding="utf-8"))
            if os.name != "nt":
                self.assertEqual(Path(before["path"]).stat().st_mode & 0o777, 0o600)
            accept = dict(action="accept", source=item["source"], version=item["version"])
            self.assertEqual(bridge(**accept)["tasks"][0]["title"], item["title"])
            self.assertIn("error", bridge(**accept))
            kit("task, = db.list_today_tasks(); db.toggle_task(task['id'])")
            self.assertEqual(bridge()["done"][0]["title"], item["title"])
            kit("""db.add_task('Daily', is_daily=True)
with db.get_conn() as c:
    c.execute("UPDATE tasks SET task_date='2020-01-01',status='done',completed_at='2020-01-01 12:00:00' WHERE is_daily=1")
db.rollover_and_reset_daily()""")
            after = bridge()
            self.assertIn("Daily", [t["title"] for t in after["tasks"] if t["status"] == "todo"])
            self.assertEqual([t["title"] for t in after["done"]], [item["title"], "Daily"])
