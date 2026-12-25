import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import assistant
import sync


class AssistantTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.prefs = self.home / "inbox.json"
        self.prefs.write_text(json.dumps({"feishu_enabled":True, "first_days":1, "lark_cli":"dummy.exe"}))
        self.marker = self.home / "watch"
        self.marker.touch()
        self.me = "ou_me"
        self.now = dt.datetime.now(sync.TZ)
        self.auth = dict(identities=dict(user=dict(openId=self.me)))
        self.msg = dict(message_id="om_test", msg_type="text", chat_type="group", chat_name="秘密团队",
                        mentions=[dict(id=self.me)], content="请明天核对验收计划 https://example.org/",
                        message_app_link="https://applink.feishu.cn/client/chat/open?openChatId=oc_demo&position=31",
                        create_time="2026-12-25 12:00", sender=dict(id="ou_a", name="甲"))
        self.task = dict(index=0, tasks=[dict(slot=0,title="核对验收计划",level="P1",project="",
                                              due="2026-12-26",note="")])
        for context in [
            patch.multiple(sync, ROOT=self.home / "inbox", DAILY=self.home, PREFS=self.prefs,
                           CONFIG=sync.CONFIG.copy(), CLI="fake"),
            patch.object(assistant.service,"INBOX_MARKER",self.marker),
            patch.dict(os.environ,{}),
        ]:
            context.start()
            self.addCleanup(context.stop)

    def test_mentions_then_hourly_scan_no_auto_add(self):
        with patch.object(sync,"call",return_value=self.auth), \
                patch.object(sync,"search",side_effect=[[self.msg], [], [self.msg]]) as search, \
                patch.object(assistant,"classify",return_value=[self.task]) as ai:
            assistant.run(True)
            self.assertEqual([r.args[0] for r in search.call_args_list],["group","p2p"])
            a, b = search.call_args_list[0].args[1:]
            self.assertEqual(b-a,dt.timedelta(hours=24))
            first = assistant.load()
            self.assertEqual(first["items"]["om_test"]["title"],"核对验收计划")
            self.assertFalse(first["pending"])
            self.assertNotIn("https://example.org",str(first))
            prompt=assistant.prompt_for(ai.call_args.args[0])
            for private in ("秘密团队","om_test","example.org","甲","oc_demo"):
                self.assertNotIn(private,prompt)
            assistant.run(True)
            self.assertTrue(assistant.status()["last_run"]["mentions_only"])
            self.assertEqual(len(search.call_args_list),3)
            self.assertEqual(search.call_args.args[0],"group")
            self.assertEqual(assistant.load()["last"],first["last"])
            ai.assert_called_once()
            self.assertFalse((self.home/"tasks.db").exists())

    def test_filter(self):
        blocked = [dict(self.msg,msg_type="image"), dict(self.msg,msg_type="file"),
                   dict(self.msg,mentions=[dict(id="all")]), dict(self.msg,content="@所有人 请处理"),
                   dict(self.msg,mentions=[dict(id="ou_else")]),dict(self.msg,sender={"id":self.me})]
        with patch.object(sync,"call",return_value=self.auth), \
                patch.object(sync,"search", side_effect=[blocked,[]]), patch.object(assistant,"classify") as ai:
            assistant.run()
            ai.assert_not_called()
            self.assertEqual(assistant.status()["pending"],0)

    def test_fail_closed_and_retry(self):
        with patch.object(sync,"call",return_value=self.auth), \
                patch.object(sync,"search",side_effect=[[self.msg],[],[],[],[]]), \
                patch.object(assistant,"classify",side_effect=[[dict(self.task,index=1)],[self.task]]):
            with self.assertRaises(RuntimeError):
                assistant.run(True)
            self.assertEqual(assistant.status()["pending"],1)
            self.assertEqual(assistant.load()["items"],{})
            self.assertFalse(assistant.status()["last_run"]["ok"])
            assistant.run(True)
            self.assertEqual(assistant.status()["pending"],1)
            assistant.run()
            self.assertEqual(assistant.status()["pending"],0)
            self.assertEqual(len(assistant.load()["items"]),1)

    def test_configuration_required(self):
        self.prefs.unlink()
        with patch.object(sync, "call") as api:
            with self.assertRaises(ValueError):
                assistant.run()
            api.assert_not_called()
        with patch.object(assistant.service, "schedule") as schedule, \
                patch.object(assistant, "executable",return_value="demo.exe"):
            assistant.configure(True,True)
            schedule.assert_called_once_with(True,inbox=True)
            self.assertEqual(sync.preferences(self.prefs)["first_days"],1)
            assistant.configure(False)
            schedule.assert_called_with(False,inbox=True)
            self.assertFalse(assistant.status()["enabled"])

    def test_later_mention_survives_bad_link_and_failed_private_review(self):
        private=dict(self.msg, chat_type="p2p",message_id="om_private")
        broken=dict(self.msg,message_id="om_unlinked",message_app_link="")
        with patch.object(sync,"call",return_value=self.auth), \
                patch.object(sync,"search",side_effect=[[],[private],[broken,self.msg]]), \
                patch.object(assistant,"classify",side_effect=[ValueError(),[self.task]]) as ai:
            with self.assertRaises(RuntimeError):
                assistant.run(True)
            assistant.run(True)
            self.assertEqual(ai.call_args.args[0][0]["id"],"om_test")
            self.assertEqual(assistant.status()["last_run"]["skipped_links"],1)
            self.assertEqual(list(assistant.load()["pending"]),["om_private"])
            self.assertEqual(list(assistant.load()["items"]),["om_test"])

    def test_removed_mention_does_not_resubmit_content(self):
        edited=dict(self.msg, mentions=[], content="removed")
        with patch.object(sync,"call",side_effect=[self.auth,self.auth,dict(messages=[edited])]), \
                patch.object(sync,"search",side_effect=[[self.msg],[],[],[]]), \
                patch.object(assistant,"classify",return_value=[self.task]) as ai:
            assistant.run()
            state=assistant.load()
            state["wide"]=0
            sync.dump("state.json",state)
            assistant.run()
            ai.assert_called_once()
            self.assertTrue(assistant.load()["items"]["om_test"]["withdrawn"])
            self.assertNotIn("removed",str(assistant.load()))

    def test_fast_scan_withdraws_previously_delivered_candidate(self):
        edited = dict(self.msg, mentions=[dict(id="ou_else")], content="请其他人核对")
        with patch.object(sync, "call", return_value=self.auth), \
                patch.object(sync, "search", side_effect=[[self.msg], [], [edited]]), \
                patch.object(assistant, "classify", return_value=[self.task]) as ai:
            assistant.run(True)
            self.assertFalse(json.loads((self.home / "candidates.json").read_bytes())["items"][0].get("withdrawn"))
            assistant.run(True)
            ai.assert_called_once()
            self.assertTrue(json.loads((self.home / "candidates.json").read_bytes())["items"][0]["withdrawn"])

    def test_reject_unsafe_task_and_duplicate_results(self):
        message=dict(id="x",version="1")
        with self.assertRaises(ValueError):
            assistant.review([message,message],[self.task,self.task])
        self.task["tasks"][0]["title"]="read https://example.org"
        with self.assertRaises(ValueError):
            assistant.review([message],[self.task])
