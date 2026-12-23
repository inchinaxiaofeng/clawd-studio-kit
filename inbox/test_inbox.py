import datetime as dt
import json
import sqlite3
import unittest
from unittest.mock import patch

import desk
import sync


class Review(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        self.c.execute("""CREATE TABLE tasks(id INTEGER PRIMARY KEY AUTOINCREMENT,title TEXT,priority TEXT,
                       status TEXT,task_date TEXT,created_at TEXT,completed_at TEXT DEFAULT '',
                       due_time TEXT DEFAULT '',is_daily INTEGER DEFAULT 0)""")
        self.now=dt.datetime.now(sync.TZ)
        self.state=dict(index={},pending={},items={})
        self.msg=dict(message_id='om_abc',sender=dict(id='ou_other',name='A'),content='请整理数据',
                      chat_type='group',chat_name='小组',create_time='2026-12-22 14:00',
                      message_app_link='https://applink.feishu.cn/client/chat/open?openChatId=oc_test&position=20')

    def test_images(self):
        body='[Image: img_a] ![Image](img_a) ![](https://example.org) ![](file_x)'+'x'*3500+'![Image](img_b)'
        sync.ingest(self.state,dict(self.msg,content=body),'ou_me',self.now)
        self.assertEqual(sync.pending(self.state,1)[0]['image_count'],2)
        self.assertEqual(sync.image_keys(body),['img_a','img_b'])
        with self.assertRaises(ValueError):
            sync.images(self.state,'om_unknown',20)
        self.state['account']=sync.digest('ou_me')
        with patch.object(sync,'call',side_effect=[dict(identities=dict(user=dict(openId='ou_me'))),
                                                   dict(messages=[self.msg])]):
            with self.assertRaises(ValueError):
                sync.images(self.state,'',20)

    def test_images_reject_account_change(self):
        sync.ingest(self.state,dict(self.msg,content='[Image: img_demo]'),'ou_me',self.now)
        self.state['account']=sync.digest('ou_me')
        other=dict(identities=dict(user=dict(openId='ou_other')))
        with patch.object(sync,'call',return_value=other) as api:
            with self.assertRaisesRegex(ValueError,'帐号变化'):
                sync.images(self.state,'',20)
            api.assert_called_once_with('auth','status','--json')

    def update(self,title='整理数据',**changes):
        sync.ingest(self.state,dict(self.msg,**changes),'ou_me',self.now)
        task=sync.pending(self.state,1)[0]
        task['tasks']=[] if title is None else [dict(title=title,level='P1',project='Test',due='2026-12-25')]
        sync.submit(self.state,[task])
        self.req=dict(source=task['id'],version=task['version'])

    def read(self,action='read',**args):
        feed=dict(items=list(self.state['items'].values()))
        return desk.snapshot(self.c,feed,dict(self.req,action=action,**args))

    def test_thread_link(self):
        link=('https://applink.feishu.cn/client/thread/open?open_chat_id=oc_test&open_thread_id=omt_foo'
              '&openchatid=oc_test&openthreadid=omt_foo&thread_position=9')
        self.update(message_app_link=link)
        self.assertEqual(self.read()['items'][0]['url'],link)
        for bad in [link.replace('openchatid=oc_test','openchatid=oc_another'), link+'&url=invalid']:
            self.assertFalse(sync.LINK.fullmatch(bad))
            with self.assertRaises(ValueError):
                desk.source_url(dict(source='om_test',link=bad))

    @patch('desk.local_page',return_value='file:///example.html')
    def test_board_backfill(self, _page):
        self.update()
        base=dict(source='board_weekly',version=sync.digest('weekly'),origin='旧看板',
                  title='周报',level='P1',project='Orchard',due='',note='旧任务')
        self.state['history_board']={'weekly':base,'related':dict(base,source='board_related',match='om_abc')}
        def check(**request):
            return desk.snapshot(self.c,dict(items=sync.candidate_rows(self.state)),request)
        before=check()
        self.assertEqual(len(before['items']),2)
        self.assertFalse(before['tasks'])
        self.assertNotIn('boardKey',self.state['items']['om_abc'])
        self.assertIn('#task/related',before['items'][0]['boardURL'])
        self.assertIn('#task/weekly',before['items'][1]['url'])
        self.assertFalse(desk.board_url('../escape'))
        check(action='ignore',source=base['source'],version=base['version'])
        self.assertEqual(len(check()['items']),1)
        accepted=check(action='accept',**self.req)
        self.assertEqual(accepted['items'],[])
        self.assertIn('#task/related',accepted['tasks'][0]['boardURL'])
        sync.ingest(self.state,dict(self.msg,content='已修改'),'ou_me',self.now)
        self.assertEqual(check()['items'],[])
        self.update(title='新要求',content='已修改')
        self.assertEqual(check()['items'][0]['title'],'新要求')
        self.assertEqual(check()['tasks'][0]['title'],'整理数据')

    def test_review_gate_and_dedup(self):
        self.update()
        self.assertFalse(self.read()['tasks'])
        self.read('accept',title='调整标题')
        self.assertEqual(self.read()['tasks'][0]['title'],'调整标题')
        self.assertFalse(self.read()['items'])
        with self.assertRaises(StopIteration):
            self.read('accept')
        self.assertEqual(len(self.read()['tasks']),1)
        self.assertTrue(self.read('follow',id='1')['tasks'][0]['following'])
        self.read('follow',id='1')
        self.assertFalse(self.read()['tasks'][0]['following'])

    def test_edited_known_source_never_auto_changes(self):
        self.update()
        self.read('accept')
        self.update('新任务',content='改做其他事情')
        self.assertEqual(self.read()['items'][0]['previous'],'整理数据')
        self.assertEqual(self.read()['tasks'][0]['title'],'整理数据')
        self.read('accept')
        self.assertEqual([t['title'] for t in self.read()['tasks']],['新任务'])
        self.c.execute("UPDATE tasks SET status='done', completed_at='2026-12-22 20:30:00'")
        self.c.commit()
        self.update('明天再做',content='再改')
        self.assertTrue(self.read()['items'][0]['closed'])
        with self.assertRaises(ValueError):
            self.read('accept')
        self.read('ignore')
        self.assertEqual(self.read()['done'][0]['title'],'新任务')

    def test_ignore_stale_and_withdrawal(self):
        self.update()
        self.read('ignore')
        self.assertFalse(self.read()['items'])
        old=self.req
        self.update('补充',content='请补充')
        with self.assertRaises(StopIteration):
            self.read('accept',**old)
        self.read('accept')
        self.update(None,deleted=True)
        self.assertTrue(self.read()['items'][0]['closed'])
        self.assertEqual(self.read()['tasks'][0]['status'],'todo')

    def test_direct_links(self):
        self.update()
        html=desk.render(self.read())
        self.assertIn('feishu://applink.feishu.cn/client/chat/open?openChatId=oc_test&amp;position=20',html)
        self.assertIn('https://applink.feishu.cn/client/chat/open?',html)
        self.assertIn('feishu://applink.feishu.cn/client/chat/open?',desk.render(self.read('accept')))
        self.assertNotIn('feishu:',desk.links(dict(url='file:///board',source='board_demo')))

    def test_sender_filters(self):
        for m in [dict(sender={'id':'ou_me'}),dict(content='<at user_id="all"></at> 大家'),dict(content='通知 @_all')]:
            sync.ingest(self.state,dict(self.msg,**m),'ou_me',self.now)
        self.assertFalse(self.state['pending'])

    def test_history_and_escape(self):
        self.update('<script>unsafe()</script>')
        self.read('accept')
        page=desk.render(self.read())
        self.assertNotIn('<script>unsafe()',page)
        self.assertIn('openChatId=oc_test&amp;position=20',page)
        self.c.execute("UPDATE tasks SET is_daily=1,status='done',completed_at='2023-01-01 12:00:00'")
        self.c.execute("UPDATE tasks SET status='todo',completed_at=''")
        self.c.commit()
        self.assertEqual(len(self.read()['done']),1)

    def test_edit_when_no_longer_mentioned(self):
        self.update()
        self.state['last']=self.now.timestamp()-86410
        identity={'identities':{'user':{'openId':'ou_me'}}}
        with patch.object(sync,'search',return_value=iter([])), patch.object(sync,'call',side_effect=[identity,dict(messages=[dict(self.msg,content='更新内容')])]):
            sync.collect(self.state,self.now)
        self.assertTrue(sync.pending(self.state,1)[0]['edited'])
        self.assertEqual(sync.pending(self.state,1)[0]['previous'][0]['title'],'整理数据')

if __name__=='__main__':
    unittest.main()
