"""Local sessions and the optional desktop bridge share one SQLite task list."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing


ROOT = Path(__file__).resolve().parents[1]


class SessionCapture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), CODEX_THREAD_ID="thread-01",
                        CLAWD_DAILY_DIR=str(home/"reports"))
        self.db = home/".local/share/clawd-daily/tasks.db"
        self.bin = home/".gemini/config/scripts"
        self.bin.mkdir(parents=True)
        for name in ("todo", "clawd_daily_db.py", "clawd_sessions.py"):
            shutil.copy(ROOT/"scripts"/name, self.bin)

    def todo(self, *args, check=True):
        return subprocess.run([sys.executable, "-IB", "-X", "utf8", self.bin/"todo", *args],
                              env=self.env, check=check, encoding="utf-8", capture_output=True, timeout=15)

    def add(self, title="复核交付包", source="codex", project="Demo", extra=()):
        return json.loads(self.todo("capture", "--source", source, "--project", project,
                                    *extra, "--", title).stdout)

    def snapshot(self):
        return json.loads(subprocess.check_output(
            [sys.executable, "-IB", ROOT/"inbox/desk.py"], input=b"{}\n", env=self.env, timeout=10))

    def test_direct_to_tasks_no_feed_or_external_access(self):
        result = self.add()
        self.assertTrue(result["created"])
        self.assertIn("复核交付包", self.todo("ls").stdout)
        data = self.snapshot()
        task, = data["tasks"]
        self.assertEqual(task["id"], result["id"])
        self.assertEqual(task["project"], "Codex · Demo")
        self.assertEqual(task["origin"], "Codex · thread-01")
        self.assertEqual(task["url"], "")
        self.assertEqual(data["items"], [])
        self.assertEqual(data["sync"], "本地待办")
        self.assertFalse((self.db.parent/"candidates.json").exists())
        self.todo("done", str(result["id"]))
        self.assertEqual(self.snapshot()["done"][0]["title"], "复核交付包")
        self.assertEqual(self.add(), dict(created=False, id=result["id"], status="done"))
        self.todo("rm", str(result["id"]))
        self.assertEqual(self.add()["status"], "deleted")
        self.assertEqual(self.snapshot()["tasks"], [])

    def test_same_project_across_clients_different_projects_and_manual(self):
        first = self.add("Check   PR")
        self.assertEqual(self.add(" Ｃheck pr ", "agy", "demo")["id"], first["id"])
        second = self.add("check PR", "agy", "Design")
        self.assertTrue(second["created"])
        self.todo("add", "人工事项")
        self.assertFalse(self.add("人工事项", "custom")["created"])
        tasks = {t["id"]: t for t in self.snapshot()["tasks"]}
        self.assertEqual(len(tasks), 3)
        self.assertEqual(tasks[second["id"]]["project"], "AGY · Design")
        self.assertEqual(tasks[second["id"]]["origin"], "AGY")

    def test_stable_key_and_concurrent_capture(self):
        args = ("--key", "review.42", "--prio", "P2")
        self.todo("ls")
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(lambda _: self.add(extra=args), range(8)))
        self.assertEqual(sum(r["created"] for r in results), 1)
        self.assertEqual(len({r["id"] for r in results}), 1)
        self.assertFalse(self.add("改过名字", extra=args)["created"])
        row, = self.snapshot()["tasks"]
        self.assertEqual(row["title"], "复核交付包")
        self.assertEqual(row["priority"], "P2")

    def test_invalid_and_failed_capture_leave_no_partial_task(self):
        for title in (" ", "a"*201):
            with self.assertRaises(subprocess.CalledProcessError):
                self.add(title)
        self.add("已有任务")
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("""CREATE TRIGGER reject BEFORE INSERT ON task_captures
                          BEGIN SELECT RAISE(ABORT,'blocked'); END""")
        with self.assertRaises(subprocess.CalledProcessError):
            self.add("不能只写入一半")
        self.assertEqual([t["title"] for t in self.snapshot()["tasks"]], ["已有任务"])
