"""No Feishu, Codex or user profile. Exercise project selection and resume windows."""
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import assistant
import sync


class ProjectChats(unittest.TestCase):
    def setUp(self):
        self.start = dt.datetime(2026, 12, 25, 12, 0, tzinfo=sync.TZ)
        self.config = dict(sync.CONFIG, first_days=1, private_minutes=5, project_minutes=5,
                           project_chats={"oc_test": "Example"}, feishu_enabled=True, lark_cli="unused.exe")
        self.state = {"index": {}, "pending": {}, "items": {}}
        self.messages = {}
        self.calls = []
        self.failing = set()
        self.search_impl = sync.search
        for context in (patch.object(sync, "CONFIG", self.config),
                        patch.object(sync, "call", side_effect=self.call),
                        patch.object(sync, "search", side_effect=self.search)):
            context.start()
            self.addCleanup(context.stop)

    def call(self, *args):
        if args == ("auth", "status", "--json"):
            return {"identities": {"user": {"openId": "ou_me"}}}
        self.assertEqual(args[:2], ("im", "+messages-mget"))
        return {"messages": []}

    @staticmethod
    def row(key, chat="oc_test", **overrides):
        return dict({"message_id": "om_" + key, "chat_id": chat, "chat_type": "group", "msg_type": "text",
                     "chat_name": "Example", "sender": {"id": "ou_a", "sender_type": "user", "name": "甲"},
                     "create_time": "2026-12-25 11:55", "content": "请核对交付记录", "mentions": [],
                     "message_app_link": f"https://applink.feishu.cn/client/chat/open?openChatId={chat}&position=9"},
                    **overrides)

    def search(self, kind, start, end, *, chat_id=None):
        scope = chat_id or kind
        self.calls.append((scope, start, end))
        if scope in self.failing:
            raise RuntimeError("unavailable")
        return iter(self.messages.get(scope, []))

    def collect(self, minutes=0, fast=False):
        sync.collect(self.state, self.start + dt.timedelta(minutes=minutes),
                     text_only=True, mentions_only=fast)

    def test_project_ids_are_explicit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "inbox.json"
            path.write_text(json.dumps(self.config), encoding="utf-8")
            self.assertEqual(sync.preferences(path)["project_chats"], self.config["project_chats"])
            for chat in ("", "Example", "ou_user", "oc_", "oc_test,oc_other", "oc_abc --all", "*"):
                with self.subTest(chat=chat):
                    path.write_text(json.dumps({"project_chats": {chat: "Example"}}), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        sync.preferences(path)

    def test_pagination_keeps_scope_on_every_page(self):
        valid = self.row("one")
        invalid = [self.row("other", "oc_unselected"), self.row("direct", chat_type="p2p"),
                   self.row("missing", chat_id=None)]
        pages = [{"messages": [valid, *invalid], "has_more": True, "page_token": "next"},
                 {"messages": [*invalid, self.row("two")], "has_more": False}]
        period = (self.start, self.start + dt.timedelta(minutes=5))
        with patch.object(sync, "call", side_effect=pages) as api:
            rows = list(self.search_impl("group", *period, chat_id="oc_test"))
            self.assertEqual([r["message_id"] for r in rows], ["om_one", "om_two"])
            self.assertEqual(api.call_count, 2)
            for request in api.call_args_list:
                args = request.args
                self.assertEqual(args[args.index("--chat-id") + 1], "oc_test")
                self.assertNotIn("--is-at-me", args)
            args = api.call_args.args
            self.assertEqual(args[args.index("--page-token") + 1], "next")
        with patch.object(sync, "call", return_value={"messages": []}) as api:
            list(self.search_impl("group", *period))
            self.assertIn("--is-at-me", api.call_args.args)
            self.assertNotIn("--chat-id", api.call_args.args)

    def test_project_filters_and_overlap_with_mentions(self):
        direct = self.row("direct", mentions=[{"id": "ou_me"}])
        private = self.row("private", "oc_private", chat_type="p2p")
        self.messages = {
            "group": [direct],
            "p2p": [private, self.row("self", "oc_private", chat_type="p2p", sender={"id": "ou_me"})],
            "oc_test": [
                direct, self.row("work"), self.row("mine", sender={"id": "ou_me"}),
                self.row("bot", sender={"id": "ou_bot", "sender_type": "app"}),
                self.row("someone", mentions=[{"id": "ou_other"}]),
                self.row("all", mentions=[{"id": "all"}]), self.row("everyone", content="@所有人 请回复"),
                self.row("file", msg_type="file"), self.row("photo", msg_type="image"),
            ],
        }
        self.collect()
        waiting = self.state["pending"]
        self.assertEqual(set(waiting), {"om_work", "om_direct", "om_private"})
        self.assertTrue(waiting["om_direct"].get("mention"))
        self.assertFalse(waiting["om_private"].get("project_chat"))
        self.assertFalse(waiting["om_work"].get("mention"))
        self.assertEqual(waiting["om_work"]["project_chat"], "oc_test")
        # A second pass across the same records must not requeue reviewed versions.
        sync.submit(self.state, [dict(id=k, version=r["version"], tasks=[]) for k, r in waiting.items()])
        self.collect(6, fast=True)
        self.collect(12)
        self.assertFalse(self.state["pending"])

    def test_broadcasts_require_opt_in_and_selected_chat_even_in_fast_search(self):
        notices = [
            self.row("all", mentions=[{"id": "all"}]),
            self.row("nested", mentions=[{"id": {"open_id": "all"}}]),
            self.row("key", mentions=[{"key": "@_all"}]),
            self.row("everyone", content="@所有人 请回复"),
            self.row("team", content="@全员 请确认"),
            self.row("token", content="通知 @_all请回复"),
            self.row("en", content="@all please review"),
            self.row("markup", msg_type="post", content='<at user_id="all"></at> 请反馈'),
        ]
        self.messages["group"] = notices
        self.collect()
        self.assertFalse(self.state["pending"])
        self.config["include_all_mentions"] = True
        self.messages["group"] = notices + [
            self.row("outside", "oc_other", mentions=[{"id": "all"}]),
            self.row("missing", None, content="@全员 复核"),
            self.row("someone", mentions=[{"id": "ou_other"}]),
            self.row("file", msg_type="file", content="@所有人"),
            self.row("bot", sender={"id": "ou_app", "sender_type": "app"}, content="@全员"),
            self.row("self", sender={"id": "ou_me"}, content="@全员"),
        ]
        self.collect(1, fast=True)
        waiting = self.state["pending"]
        self.assertEqual(set(waiting), {m["message_id"] for m in notices})
        for item in waiting.values():
            self.assertEqual(item["project_chat"], "oc_test")
            self.assertTrue(item["broadcast"])
            self.assertNotIn("mention", item)
        self.messages["oc_test"] = notices
        self.collect(6)
        sync.submit(self.state, [dict(id=k, version=r["version"], tasks=[]) for k, r in waiting.items()])
        self.collect(12)
        self.assertFalse(self.state["pending"])

    def test_all_groups_only_expands_mention_search_not_context_or_regular_scans(self):
        self.config.update(include_all_mentions=True, all_groups=True, context_minutes=90,
                           work_focus="我需要核对自己的交付")
        alert = self.row("world", "oc_other", content="@_all 请大家核对交付")
        self.messages["group"] = [alert, self.row("not_for_me", "oc_other", mentions=[dict(id="ou_x")])]
        self.messages["oc_other"] = [self.row("ordinary", "oc_other")]
        self.collect()
        batch = assistant.next_batch(self.state, True, self.start.timestamp())
        self.assertEqual([row["id"] for row in batch], ["om_world"])
        self.assertTrue(batch[0]["broadcast"])
        self.assertFalse(batch[0].get("project_chat"))
        self.assertFalse(batch[0].get("mention"))
        assistant.attach_history(batch, self.state, self.start)
        self.assertNotIn("oc_other", [call[0] for call in self.calls])
        prompt = assistant.prompt_for(batch)
        self.assertIn("我需要核对自己的交付", prompt)
        self.assertNotIn("oc_other", prompt)
        self.config["all_groups"] = False
        self.collect(1, fast=True)
        self.assertFalse(self.state["pending"])

    def test_reviewed_broadcasts_respect_current_scope(self):
        self.config.update(include_all_mentions=True, all_groups=True)
        self.messages["group"] = [self.row("outside", "oc_other", mentions=[{"id": "all"}]),
                                  self.row("inside", mentions=[{"id": "all"}])]
        self.collect()
        sync.submit(self.state, [dict(id=k, version=row["version"], tasks=[dict(title="核对交付")])
                                 for k, row in self.state["pending"].items()])
        self.messages.clear()
        with tempfile.TemporaryDirectory() as folder, patch.multiple(sync, ROOT=Path(folder),
                                                                       PREFS=Path(folder) / "inbox.json"):
            for minute, permission, key, allowed in [(1, "all_groups", "om_outside", ["om_inside"]),
                                                     (2, "include_all_mentions", "om_inside", [])]:
                self.config[permission] = False
                sync.PREFS.write_text(json.dumps(self.config), encoding="utf-8")
                self.state["wide"] = 0
                sync.call.reset_mock()
                self.collect(minute)
                lookups = [c.args[5] for c in sync.call.call_args_list if c.args[1] == "+messages-mget"]
                self.assertEqual(lookups, allowed)
                sync.dump("state.json", self.state)
                row = self.state["items"][key]
                with self.assertRaises(PermissionError):
                    sync._original_binding(key, row["version"], row["link"])

    def test_project_broadcast_is_not_promoted_by_direct_scan(self):
        self.config["include_all_mentions"] = True
        notice = self.row("work", mentions=[{"id": "all"}])
        self.messages["oc_test"] = [notice]
        self.collect()
        self.messages["group"] = [dict(notice, mentions=[])]
        self.collect(1, fast=True)
        waiting = self.state["pending"]["om_work"]
        self.assertTrue(waiting["broadcast"])
        self.assertNotIn("mention", waiting)
        self.assertEqual(waiting["project_chat"], "oc_test")
        sync.submit(self.state, [dict(id="om_work", version=waiting["version"], tasks=[dict(title="核对交付")])])
        self.assertEqual(self.state["items"]["om_work"]["project"], "Example")
        self.messages["group"] = []
        self.messages["oc_test"] = [dict(notice, mentions=[{"id": "ou_other"}], content="交给其他人")]
        self.collect(6)
        self.assertFalse(self.state["pending"])
        self.assertTrue(self.state["items"]["om_work"]["withdrawn"])
        self.assertNotIn("交给其他人", str(self.state))

    def test_fast_pass_does_not_advance_private_or_project_early(self):
        self.collect()
        previous = self.state["last"]
        self.calls.clear()
        self.collect(1, fast=True)
        self.assertEqual([c[0] for c in self.calls], ["group"])
        self.messages["oc_test"] = [self.row("new")]
        self.calls.clear()
        self.collect(5, fast=True)
        self.assertCountEqual([c[0] for c in self.calls], ["group", "oc_test"])
        self.assertEqual(self.state["last"], previous)
        self.assertIn("om_new", self.state["pending"])
        self.calls.clear()
        self.collect(6)
        self.assertCountEqual([c[0] for c in self.calls], ["group", "p2p"])
        self.assertGreater(self.state["last"], previous)

    def test_anonymous_context_and_local_alias(self):
        self.messages["group"]=[self.row("direct",mentions=[dict(id="ou_me")])]
        self.messages["oc_test"]=[self.row("team")]
        self.messages["p2p"]=[self.row("dm","oc_private",chat_type="p2p")]
        self.collect()
        batch=assistant.next_batch(self.state,True,self.start.timestamp())
        prompt=assistant.prompt_for(batch)
        self.assertNotIn("oc_test",prompt)
        self.assertNotIn("Example",prompt)
        rows=json.loads(prompt[len(assistant.INSTRUCTION):])
        self.assertEqual([r["kind"] for r in rows],["mention","private","project"])
        self.assertEqual(rows[0]["context"],rows[2]["context"])
        self.assertNotEqual(rows[0]["context"],rows[1]["context"])
        sync.submit(self.state,[dict(id="om_team",version=batch[-1]["version"],tasks=[dict(title="跟进验收")])])
        self.assertEqual(self.state["items"]["om_team"]["project"],"Example")

    def test_mention_found_after_project_takes_priority(self):
        self.messages["oc_test"]=[self.row("new")]
        self.collect()
        self.messages["group"]=[self.row("new",mentions=[dict(id="ou_me")])]
        self.collect(1,fast=True)
        self.assertEqual(list(self.state["pending"]),["om_new"])
        self.assertTrue(self.state["pending"]["om_new"]["mention"])
        self.assertNotIn("project_chat",self.state["pending"]["om_new"])

    def run_scheduled_ticks(self, ticks):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            prefs = home / "inbox.json"
            prefs.write_text(json.dumps(self.config), encoding="utf-8")
            marker = home / "watch"
            marker.touch()
            with patch.multiple(sync, PREFS=prefs, DAILY=home, ROOT=home / "inbox", CLI="unused.exe"), \
                    patch.object(assistant.service, "INBOX_MARKER", marker), patch.dict(os.environ, {}), \
                    patch.object(assistant, "dt") as clock, patch.object(assistant, "classify") as classify:
                for tick in ticks:
                    clock.datetime.now.return_value = tick
                    assistant.run(scheduled=True)
                classify.assert_not_called()

    def test_private_schedule_uses_configured_minutes(self):
        self.run_scheduled_ticks(self.start + dt.timedelta(minutes=m) for m in (0, 1, 4, 5))
        self.assertEqual([end for scope, _, end in self.calls if scope == "p2p"],
                         [self.start, self.start + dt.timedelta(minutes=5)])

    def test_one_minute_schedule_tolerates_jitter_but_skips_same_minute_repeats(self):
        self.config.update(private_minutes=1, project_minutes=1)
        ticks = [self.start + dt.timedelta(seconds=s) for s in (12.8, 72.3, 75)]
        self.run_scheduled_ticks(ticks)
        for scope in ("p2p", "oc_test", "group"):
            with self.subTest(scope=scope):
                self.assertEqual([end for kind, _, end in self.calls if kind == scope],
                                 ticks if scope == "group" else ticks[:2])

    def test_failure_keeps_only_failed_chat_cursor(self):
        self.config["project_chats"]["oc_two"] = "Other"
        self.collect()
        self.failing.add("oc_test")
        self.messages["oc_two"] = [self.row("second", "oc_two")]
        self.messages["group"] = [self.row("mention", mentions=[{"id": "ou_me"}])]
        self.collect(10, fast=True)
        self.assertEqual(set(self.state["pending"]), {"om_second", "om_mention"})
        self.calls.clear()
        self.failing.clear()
        self.messages["oc_test"] = [self.row("recovered")]
        self.collect(16, fast=True)
        self.assertIn("om_recovered", self.state["pending"])
        retry = [start for scope, start, _ in self.calls if scope == "oc_test"]
        self.assertTrue(retry)
        self.assertLessEqual(min(retry), self.start)

    def test_removed_chat_cannot_leave_pending_project_text(self):
        self.messages["oc_test"] = [self.row("work")]
        self.messages["group"] = [self.row("direct", mentions=[{"id": "ou_me"}])]
        self.collect()
        self.assertEqual(set(self.state["pending"]), {"om_work", "om_direct"})
        self.config["project_chats"] = {}
        self.calls.clear()
        self.collect(1, fast=True)
        self.assertNotIn("oc_test", [scope for scope, _, _ in self.calls])
        self.assertEqual(set(self.state["pending"]), {"om_direct"})
