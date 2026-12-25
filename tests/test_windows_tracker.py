"""Run real hooks with private state and a non-UTF-8 console encoding."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class HookProcessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "本地 用户"
        self.home.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                        CODEX_HOME=str(self.home / ".codex"), PYTHONIOENCODING="ascii",
                        ANTIGRAVITY_LS_ADDRESS="", ANTIGRAVITY_CSRF_TOKEN="")
        self.cache = self.home / ".cache" / "agy-sessions.json"

    def hook(self, source, payload):
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "session-tracker.py"), "--source", source],
            input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            capture_output=True, env=self.env, check=True, timeout=15,
        )
        return json.loads(result.stdout)

    def test_concurrent_codex_hooks_preserve_unicode_and_every_session(self):
        def submit(index):
            return self.hook("codex", {
                "thread_id": str(index), "hook_event_name": "SessionEnd",
                "cwd": str(self.home / "项目" / "测试 1"), "prompt": "进度 ✔",
            })

        with ThreadPoolExecutor(max_workers=6) as workers:
            self.assertEqual(list(workers.map(submit, range(6))), [{}] * 6)
        sessions = json.loads(self.cache.read_text(encoding="utf-8"))["sessions"]
        self.assertEqual(set(sessions), {f"codex:{i}" for i in range(6)})
        for row in sessions.values():
            self.assertEqual(row["workspace"], "项目/测试 1")
            self.assertEqual(row["task"], "进度 ✔")

    def test_antigravity_windows_worktree_is_hidden(self):
        path = (r"C:\Users\user\.gemini\antigravity\worktrees"
                r"\00000000-0000-0000-0000-000000000001\subagent-Demo-self-b134f80a")
        self.hook("antigravity", {"conversationId": "child", "hookEventName": "PreInvocation",
                                  "workspacePaths": [path]})
        hidden = self.cache.with_name("agy-internal-sessions.json")
        self.assertIn("child", json.loads(hidden.read_text(encoding="utf-8")))
        reply = self.hook("antigravity", {"conversationId": "child", "hookEventName": "Stop"})
        self.assertEqual(reply, {"decision": "allow"})
        self.assertFalse(self.cache.exists())

    @unittest.skipUnless(os.name == "nt", "Windows file sharing rules")
    def test_atomic_replace_waits_for_reader_to_close(self):
        replace = runpy.run_path(str(SCRIPTS / "clawd_sessions.py"))["replace_cache"]
        target, tmp = self.home / "state.json", self.home / "state.tmp"
        target.write_bytes(b"old")
        tmp.write_bytes(b"new")
        with target.open("rb") as reader, patch("time.sleep", side_effect=lambda _: reader.close()):
            replace(tmp, target)
        self.assertEqual(target.read_bytes(), b"new")
