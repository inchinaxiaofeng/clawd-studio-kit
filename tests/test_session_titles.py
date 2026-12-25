"""Real cache + mocked inference. Never start a service or use the local profile."""
from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import clawd_titles as titles
from clawd_sessions import add_card_labels, title_request
sys.path.pop(0)

ONE = "00000001-0000-4321-abcd-000000000001"
TWO = "00000002-0000-4321-abcd-000000000002"


class TitleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.claude = self.root / ".claude"
        self.codex = self.root / ".codex"
        self.codex.mkdir()
        (self.claude / "sessions").mkdir(parents=True)
        env = patch.dict(os.environ, HOME=temp.name, USERPROFILE=temp.name,
                         CLAUDE_CONFIG_DIR=str(self.claude), CODEX_HOME=str(self.codex))
        env.start()
        self.addCleanup(env.stop)
        self.model = Mock(return_value=["检查同步状态"])
        self.file = self.root / "cache.json"
        self.engine = titles.TitleService(self.file, self.model, lambda: True)
        self.row = dict(id="claude:"+ONE, source="claude", workspace="PRIVATE_DIR", status="RUNNING",
                        titleHints=["检查同步记录"], requestPreview="检查同步记录")

    def refresh(self, rows=None, wait=True, **opts):
        items = deepcopy(rows or [self.row])
        manual = {}
        add_card_labels(items, manual)
        self.engine.apply(items, manual, **opts)
        if wait:
            worker = self.engine.worker
            if worker:
                worker.join(3)
            self.assertIsNone(self.engine.worker)
        self.assertTrue(all("titleHints" not in r for r in items))
        return items

    def test_bootstrap_only_visible_users_grouping_and_fallback(self):
        notes = [dict(sessionId=ONE, display=text) for text in
                 ("排查同步", "继续", "密码: shouldNotAppear", "<task-notification>hidden", "核对日志")]
        notes.append(dict(sessionId=TWO, display="UNRELATED"))
        (self.claude/"history.jsonl").write_text("\n".join(map(json.dumps, notes)))
        (self.claude/"sessions/12.json").write_text(json.dumps(
            dict(sessionId=ONE, name="同步任务", nameSource="auto", cwd="UNRELATED")))
        with closing(sqlite3.connect(self.codex/"state_5.sqlite")) as conn, conn:
            conn.execute("CREATE TABLE threads(id,name,title,first_user_message,rollout_path)")
            link = "https://example.com/"+"p"*60
            first = "["+link+"]("+link+") 帮我适配桌面面板"
            src = self.codex/"sessions"/("rollout-demo-"+ONE+".jsonl")
            src.parent.mkdir()
            src.write_text("\n".join(json.dumps(dict(type="event_msg",payload=dict(type=k,message=v))) for
                k,v in (("agent_message","UNRELATED"),("user_message","改进邮件切换"))))
            conn.execute("INSERT INTO threads VALUES(?,?,?,?,?)",(ONE,link,first,first,str(src)))
        rows = [dict(id="claude:"+ONE,source="claude",task="<task-notification><task-id>x"),
                dict(id="codex:"+ONE,source="codex",task="继续")]
        self.model.return_value = ["排查同步", "适配桌面面板"]
        self.refresh(rows)
        result = self.refresh(rows)
        self.assertEqual(self.model.call_count, 1)
        data = self.model.call_args.args[0]
        self.assertEqual(data[0],dict(label="同步任务",previous="",requests=["排查同步","核对日志"]))
        self.assertEqual(data[1]["requests"], ["帮我适配桌面面板", "改进邮件切换"])
        self.assertNotIn(ONE,str(data))
        self.assertNotIn("UNRELATED",str(data))
        self.assertEqual([r["conversationTitle"] for r in result],self.model.return_value)
        self.assertEqual(result[0]["requestPreview"], "核对日志")
        self.assertTrue(all(r["summarizedTitle"] for r in result))
        self.engine = titles.TitleService(self.file, self.model, lambda: True)
        self.refresh(rows)
        restarted = self.refresh(rows)
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual(restarted[1]["requestPreview"], "改进邮件切换")

    def test_independent_ids_duplicate_names_and_manual(self):
        self.model.return_value=["检查接口","检查接口"]
        rows=[self.row,dict(self.row,id="claude:"+TWO),dict(self.row,id="claude:custom",title="手动指定的标题")]
        self.refresh(rows)
        labels=[r["conversationTitle"] for r in self.refresh(rows)]
        self.assertEqual(len(set(labels)),3)
        self.assertEqual(labels[2],"手动指定的标题")
        self.assertEqual(len(self.model.call_args.args[0]),2)

    def test_desktop_response_items_only_use_user_text(self):
        src = self.codex/"sessions"/("rollout-demo-"+ONE+".jsonl")
        src.parent.mkdir()
        def event(role, text):
            return json.dumps(dict(type="response_item", payload=dict(type="message", role=role,
                content=[dict(type="input_text", text=text), dict(type="input_image", text="not text")])))
        src.write_text("\n".join([event("assistant","隐私回复"),event("user","# AGENTS.md instructions"),
             event("user","更新邮箱标题"),event("user","<send_user_message_question_reply>abc</send_user_message_question_reply>")]))
        self.assertEqual(titles._recent_requests(self.codex,ONE,str(src)),["更新邮箱标题"])
        self.assertEqual(titles._recent_requests(self.codex,TWO,str(src)),[])
        self.assertEqual(titles._recent_requests(self.root,ONE,str(src)),[])

    def test_cache_survives_restart_without_storing_prompts(self):
        self.refresh()
        self.assertNotIn(ONE,self.file.read_text(encoding="utf8"))
        self.assertNotIn("检查同步记录",self.file.read_text(encoding="utf8"))
        self.engine=titles.TitleService(self.file,self.model,lambda:True)
        for text in ("继续","推上去","<task-notification>private","检查同步记录"):
            row=self.refresh([dict(self.row, requestPreview=text)])[0]
            self.assertEqual(row["conversationTitle"],"检查同步状态")
        self.assertEqual(self.model.call_count,1)
        self.assertNotIn("PRIVATE_DIR",str(self.model.call_args))
        self.row.update(titleHints=["检查同步记录","改为整理发行说明"],requestPreview="改为整理发行说明")
        self.refresh()
        self.assertEqual(self.model.call_count,1)
        for entry in self.engine.cache.values():
            entry["at"]-=titles.REVIEW_DELAY+1
        self.model.return_value=["整理发行说明"]
        self.refresh()
        self.assertEqual(self.model.call_args.args[0][0]["previous"],"检查同步状态")
        self.assertEqual(self.refresh()[0]["conversationTitle"],"整理发行说明")

    def test_disabled_untrusted_and_failure_backoff(self):
        self.engine.enabled=lambda:False
        self.engine.apply([self.row],{})
        self.engine.enabled=lambda:True
        self.refresh(schedule=False)
        self.model.assert_not_called()
        self.model.side_effect=RuntimeError("unavailable")
        self.refresh()
        self.assertEqual(self.refresh()[0]["conversationTitle"],"检查同步记录")
        self.assertEqual(self.model.call_count,1)

    def test_changed_during_generation_does_not_leak_old_result(self):
        ready=threading.Event()
        release=threading.Event()
        def slow(rows):
            ready.set()
            release.wait(4)
            return ["旧标题"]
        self.model.side_effect=slow
        self.refresh(wait=False)
        self.assertTrue(ready.wait(2))
        self.row.update(requestPreview="新的交付内容")
        self.refresh(wait=False)
        release.set()
        worker=self.engine.worker
        if worker:
            worker.join(3)
        self.assertFalse(self.engine.cache)
        self.model.side_effect=None
        self.refresh()
        self.assertEqual(self.refresh()[0]["conversationTitle"],"检查同步状态")

    def test_redaction_and_hud_never_exposes_hints(self):
        for text in ("<system-reminder>test", "私钥：ABC", "token=demo","bearer abcdefgh",
                     "https://example.com", "继续吧", "# AGENTS.md instructions"):
            self.assertEqual(title_request(text),"")
        for text in ("排查 test@host.net", r"更新 C:\private\example.py", "改进 https://host.net/page", "联系 13812345678"):
            self.assertNotRegex(title_request(text),r"@|private|host|138123")
        with patch.dict(sys.modules,clawd_daily_db=Mock()),patch.object(sys,"path",sys.path[:]):
            hud=runpy.run_path(str(SCRIPTS/"agy-hud-web"))
        state=hud["STATE_FILE"]
        self.assertTrue(state.is_relative_to(self.root))
        state.parent.mkdir(exist_ok=True)
        state.write_text(json.dumps(dict(sessions={self.row["id"]:self.row})))
        self.assertNotIn("titleHints",hud["load_sessions"]()[0])
        self.assertIn("titleHints",state.read_text())
