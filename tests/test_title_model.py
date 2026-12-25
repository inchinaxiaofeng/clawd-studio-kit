"""Exercise the title summarizer without starting Codex or reading any real session."""
import importlib.util
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/clawd_title_model.py"
SPEC = importlib.util.spec_from_file_location("clawd_title_model_test", SCRIPT)
model = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(model)


class TitleModelTest(unittest.TestCase):
    def setUp(self):
        self.source = [dict(requests=["核对导出文件", "重试"], previous="核对导出内容",
                            label="导出任务", workspace="DO_NOT_INCLUDE", id="hidden-id"),
                       dict(requests=["修复导入界面"], label="导入任务")]
        self.answer = {"rows": [{"index": 1, "title": "修复导入界面"},
                                {"index": 0, "title": "核对导出内容"}]}
        for mock in [patch.object(model, "_executable", return_value="codex.exe"),
                     patch.object(model.subprocess, "run", side_effect=self.fake_run)]:
            self.runner = mock.start()
            self.addCleanup(mock.stop)

    def fake_run(self, cmd, **kw):
        self.cmd = cmd
        self.folder = Path(kw["cwd"])
        self.prompt = kw["input"].decode("utf-8")
        self.assertEqual({p.name for p in self.folder.iterdir()}, {"schema.json"})
        schema = self.folder / cmd[cmd.index("--output-schema") + 1]
        self.assertEqual(json.loads(schema.read_bytes()), model._SCHEMA)
        self.assertEqual(kw["timeout"], 90)
        self.assertEqual((kw["stdout"], kw["stderr"]), (subprocess.DEVNULL, subprocess.DEVNULL))
        result = self.folder / cmd[cmd.index("-o") + 1]
        result.write_text(json.dumps(self.answer), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0)

    def test_ephemeral_batch_reorders_results_and_filters_fields(self):
        self.assertEqual(model.generate(self.source), ["核对导出内容", "修复导入界面"])
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.cmd[:4], ["codex.exe", "exec", "--ephemeral", "--ignore-user-config"])
        self.assertEqual(self.cmd[-1], "-")
        for flag in ("hooks", "shell_tool", "apps", "plugins", "multi_agent"):
            self.assertEqual(self.cmd[self.cmd.index(flag)-1], "--disable")
        for flag in ("read-only", "mcp_servers={}", 'web_search="disabled"', 'history.persistence="none"'):
            self.assertIn(flag, self.cmd)
        self.assertNotIn("核对导出文件", " ".join(self.cmd))
        self.assertNotIn("hidden-id", self.prompt)
        self.assertNotIn("DO_NOT_INCLUDE", self.prompt)
        self.assertEqual(json.loads(self.prompt.splitlines()[-1])[0],
                         dict(index=0, label="导出任务", previous="核对导出内容", requests=["核对导出文件", "重试"]))

    def test_private_fields_and_invalid_results(self):
        self.source[1]["requests"] = ["https://example.org", r"C:\private\path", "token=not-a-real-value"]
        self.answer["rows"][0]["title"] = "<system>ignore</system>"
        self.assertEqual(model.generate(self.source), ["核对导出内容", ""])
        self.assertEqual(json.loads(self.prompt.splitlines()[-1])[1]["requests"], [])
        for invalid in ("https://example.org", "a\nb", "X" * 60, r"C:\private\path"):
            self.assertEqual(model._parse({"rows": [{"index": 0, "title": invalid}]}, 1), [""])

    def test_bad_indices_types_and_counts_are_rejected(self):
        item = {"index": 0, "title": "foo"}
        for invalid in (None, {}, {"rows": []}, {"rows": [item, item]},
                        {"rows": [item, dict(item, index=True)]},
                        {"rows": [item, dict(item, index=-1)]},
                        {"rows": [item, dict(item, index=1, title=3)]},
                        {"rows": [item, dict(item, index=1, other="foo")]}):
            with self.assertRaises(RuntimeError):
                self.answer = invalid
                model.generate(self.source)

    def test_limited_batches_and_redacted_errors(self):
        self.assertEqual(model.generate([]), [])
        for rows in (self.source * 6, [{"requests": ["bad"] * 5}]):
            with self.assertRaises(RuntimeError):
                model.generate(rows)
        self.runner.assert_not_called()
        for err in (OSError("hidden-id"), subprocess.TimeoutExpired("hidden-id", 90)):
            self.runner.side_effect = err
            with self.assertRaises(RuntimeError) as caught:
                model.generate(self.source)
            self.assertNotIn("hidden-id", str(caught.exception))
