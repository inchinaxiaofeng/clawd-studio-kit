"""Cross-batch discussion updates with synthetic chat messages and an in-memory desk."""
import copy
import datetime as dt
import json
import sqlite3
import unittest
from unittest.mock import patch

import assistant
import desk
import sync


class TopicReview(unittest.TestCase):
    now = dt.datetime(2030, 1, 2, 12, 0, tzinfo=sync.TZ)

    def setUp(self):
        config = patch.dict(sync.CONFIG, context_minutes=90,
                            project_chats={"oc_one": "Example", "oc_two": "Example"})
        config.start()
        self.addCleanup(config.stop)

    def ingest(self, state, key, body, minutes, chat="oc_one"):
        # Same group label, sender and collection time. Only the actual chat
        # ID and the message's original timestamp distinguish the cases.
        stamp = self.now - dt.timedelta(minutes=minutes)
        message = dict(message_id=key, chat_id=chat, chat_type="group", chat_name="Example",
                       sender=dict(id="ou_sender", name="甲", sender_type="user"), msg_type="text",
                       content=body, create_time=stamp.strftime("%Y-%m-%d %H:%M"),
                       message_app_link=f"https://applink.feishu.cn/client/chat/open?openChatId={chat}"
                                        f"&position={int(stamp.timestamp())}")
        sync.ingest_text(state, message, "ou_me", self.now, project_chat=chat)

    def discussion(self, age=30, chat="oc_one", withdrawn=False, edit=False):
        state = dict(index={}, pending={}, items={})
        self.ingest(state, "om_request", "请复核测试结果", age)
        task = dict(slot=0, title="复核测试结果", level="P1", due="", project="", note="使用测试环境")
        sync.submit(state, [dict(id="om_request", version=state["index"]["om_request"]["version"],
                                 tasks=[task])])
        if withdrawn:
            state["items"]["om_request"]["withdrawn"] = True
        self.ingest(state, "om_request" if edit else "om_reply", "还需要比较两个版本", 0, chat)
        return state

    def apply(self, state, target=0, note="使用测试环境，对比两个版本"):
        batch = assistant.next_batch(state, False, self.now.timestamp())
        self.assertEqual(len(batch), 1)
        return assistant.apply_review(state, batch, [
            dict(index=0, tasks=[], updates=[dict(target=target, note=note)])])

    def test_followup_preserves_original_binding_and_prior_decisions(self):
        state = self.discussion()
        before = copy.deepcopy(state)
        result = self.apply(state)
        self.assertEqual(state, before)
        self.assertFalse(result["pending"])
        self.assertEqual(set(result["items"]), {"om_request"})
        original = before["items"]["om_request"]
        updated, = sync.candidate_rows(result)
        self.assertEqual(updated["note"], "使用测试环境，对比两个版本")
        for field in ("source", "version", "title", "origin", "link", "due", "level"):
            self.assertEqual(updated[field], original[field])
        self.assertEqual(updated["version"], result["index"]["om_request"]["version"])
        self.assertEqual(desk.source_url(updated), result["index"]["om_request"]["link"])

        for action in ("accept", "ignore"):
            with self.subTest(action=action):
                db = sqlite3.connect(":memory:")
                self.addCleanup(db.close)
                db.row_factory = sqlite3.Row
                db.execute("""CREATE TABLE tasks(id INTEGER PRIMARY KEY, title, priority, status,
                              task_date, created_at, is_daily, completed_at)""")
                db.executescript(desk.SCHEMA)
                rows = desk.queue(db, dict(items=[original]))
                desk.change(db, dict(action=action, source=original["source"], version=original["version"]), rows)
                self.assertEqual(desk.queue(db, dict(items=[updated])), [])
                self.assertEqual(db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], int(action == "accept"))

    def test_no_updates_across_chats_outside_window_or_to_ineligible_targets(self):
        for options in (dict(chat="oc_two"), dict(age=91), dict(withdrawn=True), dict(edit=True)):
            with self.subTest(**options):
                state = self.discussion(**options)
                before = copy.deepcopy(state)
                with self.assertRaises(ValueError):
                    self.apply(state)
                self.assertEqual(state, before)

    def test_invalid_update_rejects_batch_without_consuming_reply(self):
        for options in (dict(target=-1), dict(target=1), dict(note="请访问 https://example.org")):
            with self.subTest(**options):
                state = self.discussion()
                before = copy.deepcopy(state)
                with self.assertRaises(ValueError):
                    self.apply(state, **options)
                self.assertEqual(state, before)

    def test_shared_project_is_opt_in_and_does_not_expose_aliases(self):
        state = self.discussion(chat="oc_two")
        with patch.dict(sync.CONFIG, shared_projects={"oc_one":"private_group", "oc_two":"private_group"}):
            batch = assistant.next_batch(state, False, self.now.timestamp())
            prompt = assistant.prompt_for(batch)
            self.assertNotIn("private_group", prompt)
            self.assertNotIn("om_request", prompt)
            self.assertIn("复核测试结果", prompt)
            self.assertEqual(len(self.apply(state)["items"]), 1)

    def test_exact_repeat_in_same_and_next_batch_keeps_first_link(self):
        state = dict(index={},pending={},items={})
        self.ingest(state,"om_first","请检查发布内容",10)
        self.ingest(state,"om_second","再检查一下发布内容",8)
        task = dict(slot=0,title="检查发布内容",level="P1",due="",project="",note="")
        batch = assistant.next_batch(state,False,self.now.timestamp())
        state = assistant.apply_review(state,batch,[dict(index=i,tasks=[task]) for i in range(2)])
        self.ingest(state,"om_third","也要验证版本号",1)
        batch = assistant.next_batch(state,False,self.now.timestamp())
        state = assistant.apply_review(state,batch,[dict(index=0,tasks=[dict(task,note="验证版本号")])])
        self.assertEqual(list(state["items"]),["om_first"])
        self.assertEqual(state["items"]["om_first"]["note"],"验证版本号")
        self.assertFalse(state["pending"])

    def test_context_includes_my_question_but_only_in_the_transient_prompt(self):
        state = self.discussion()
        state["account"] = sync.digest("ou_me")
        saved = copy.deepcopy(state)
        batch = assistant.next_batch(state, True, self.now.timestamp())
        own = dict(chat_type="group", chat_id="oc_one", msg_type="text", message_id="om_own",
                   sender=dict(id="ou_me",sender_type="user"), content="在哪个环境比较？ https://example.com",
                   create_time="2030-01-02 11:57")
        history = [own, dict(own,content="其他群",chat_id="oc_two"),
                   dict(own,content="太早",create_time="2030-01-02 10:29"),
                   dict(own,content="机器人",sender=dict(id="ou_bot",sender_type="app")),
                   dict(own,content="已撤回",deleted=True), dict(own,content="附件",msg_type="file"),
                   dict(own,content="单独交给别人",mentions=[dict(id="ou_x")],sender=dict(id="ou_z"))]
        auth = dict(identities=dict(user=dict(openId="ou_me")))
        with patch.object(sync,"call",return_value=auth), patch.object(sync,"search",return_value=history) as api:
            self.assertEqual(assistant.attach_history(batch,state,self.now),0)
            self.assertEqual(api.call_args.kwargs["chat_id"],"oc_one")
        prompt = assistant.prompt_for(batch)
        row = json.loads(prompt[len(assistant.INSTRUCTION):])[0]
        self.assertEqual(len(row["history"]),1)
        self.assertTrue(row["history"][0]["me"])
        self.assertIn("在哪个环境比较",prompt)
        for value in ("example.com","ou_me","om_own","oc_one","Example","其他群","太早","已撤回","附件"):
            self.assertNotIn(value,prompt)
        self.assertEqual(state,saved)

    def test_broadcast_and_collective_request_remain_separate_from_direct_mentions(self):
        with patch.dict(sync.CONFIG,include_all_mentions=True,work_focus="只负责开发与测试"):
            state = dict(index={},pending={},items={})
            self.ingest(state,"om_notice","@_all 新版本已经上线",1)
            self.ingest(state,"om_team","@同事 请大家确认各自模块的测试报告",0)
            batch = assistant.next_batch(state, True, self.now.timestamp())
            rows = json.loads(assistant.prompt_for(batch)[len(assistant.INSTRUCTION):])
            self.assertEqual([row["kind"] for row in rows],["broadcast","project"])
            self.assertEqual(rows[0]["focus"],"只负责开发与测试")
            self.assertNotIn("同事",rows[1]["text"])
            self.assertIn("测试报告",rows[1]["text"])

    def test_no_unapproved_history_and_no_cross_account_lookups(self):
        state = self.discussion()
        batch = assistant.next_batch(state, True, self.now.timestamp())
        state["account"] = sync.digest("ou_me")
        auth = dict(identities=dict(user=dict(openId="ou_switched")))
        with patch.object(sync,"call",return_value=auth), patch.object(sync,"search") as search:
            with patch.dict(sync.CONFIG,project_chats={}):
                self.assertEqual(assistant.attach_history(batch,state,self.now),0)
            with self.assertRaises(ValueError):
                assistant.attach_history(batch,state,self.now)
            search.assert_not_called()
