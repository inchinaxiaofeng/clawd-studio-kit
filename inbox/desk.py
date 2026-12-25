"""Local widget bridge. Only explicit button actions may change tasks."""
import datetime as dt
from contextlib import closing
import html
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile

BASE = Path.home()/'.local/share/clawd-daily'


def local_page(key):
    raw = os.environ.get(key)
    if not raw:
        return ''
    page = Path(raw)
    if not page.is_absolute() or page.suffix.lower() not in ('.html','.htm') or not page.is_file():
        return ''
    return page.as_uri()


def navigation():
    return '　'.join(f'<a href="{url}">{label} ↗</a>'
                    for label,key in [('历史任务看板','CLAWD_HISTORY_PAGE')]
                    if (url := local_page(key)))


INCOMING = BASE / 'candidates.json'
SCHEMA = """
CREATE TABLE IF NOT EXISTS desk_link(
 source TEXT PRIMARY KEY, version TEXT NOT NULL, task INTEGER, project TEXT,
 due TEXT, origin TEXT, note TEXT, UNIQUE(task));
CREATE TABLE IF NOT EXISTS desk_seen(source TEXT, version TEXT, PRIMARY KEY(source,version));
CREATE TABLE IF NOT EXISTS desk_urls(source TEXT PRIMARY KEY,url TEXT);
CREATE TABLE IF NOT EXISTS desk_follow(task INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS desk_history(task INTEGER, finished TEXT, title TEXT, PRIMARY KEY(task,finished));
CREATE TRIGGER IF NOT EXISTS desk_daily BEFORE UPDATE OF completed_at ON tasks
WHEN OLD.is_daily=1 AND OLD.status='done' AND NEW.status='todo'
 AND OLD.completed_at<>'' AND substr(OLD.completed_at,1,10)<date('now','localtime')
BEGIN
 INSERT OR IGNORE INTO desk_history VALUES(OLD.id,OLD.completed_at,OLD.title);
END;
"""

def today():
    return dt.date.today().isoformat()

def valid(row):
    if not isinstance(row,dict) or not all(isinstance(row.get(k),str) and len(row[k])<=600
            for k in ('source','version','title','project','due','level','note','origin')):
        return False
    if not (re.fullmatch(r'om_[\w-]{1,120}(?:\.\d{1,2})?|board_[a-z0-9][a-z0-9_-]{1,62}',row['source'],re.ASCII)
            and re.fullmatch('[a-f0-9]{16,64}',row['version']) and row['title'].strip()
            and row['level'] in ('P0','P1','P2')):
        return False
    if row['due']:
        try:
            dt.datetime.strptime(row['due'],'%Y-%m-%d' if len(row['due'])==10 else '%Y-%m-%d %H:%M')
        except ValueError:
            return False
    return True

def board_url(key):
    if not isinstance(key,str) or not re.fullmatch('[a-z0-9][a-z0-9_-]{1,62}',key):
        return ''
    page=local_page('CLAWD_HISTORY_PAGE')
    return page+'#task/'+key if page else ''

def source_url(item):
    if item['source'].startswith('board_'):
        return board_url(item['source'][6:])
    link=item.get('link','')
    if not isinstance(link,str) or not re.fullmatch(r'https://applink\.feishu\.cn/client/(?:chat/open\?openChatId=oc_[a-zA-Z0-9_-]+&position=\d+|'
                        r'thread/open\?open_chat_id=(oc_[a-zA-Z0-9_-]+)&open_thread_id=(omt_[a-zA-Z0-9_-]+)'
                        r'&openchatid=\1&openthreadid=\2&thread_position=\d+)',link):
        raise ValueError('飞书原文地址有误')
    return link

def queue(db,feed):
    rows=[]
    seen=set()
    for item in feed.get('items',[]):
        if not valid(item):
            continue
        key,version=item['source'],item['version']
        if key in seen:
            continue
        seen.add(key)
        if db.execute('SELECT 1 FROM desk_seen WHERE source=? AND version=?',(key,version)).fetchone():
            continue
        old=db.execute('SELECT t.id,t.title,t.status,l.version FROM desk_link l LEFT JOIN tasks t ON t.id=l.task WHERE source=?',(key,)).fetchone()
        if old and (old['id'] is None or old['version']==version):
            continue
        if item.get('withdrawn') and not old:
            continue
        try:
            url=source_url(item)
        except ValueError:
            continue
        rows.append(dict(item,previous=old['title'] if old else '',closed=bool(item.get('withdrawn') or old and old['status']!='todo'),
                         url=url,boardURL=board_url(item.get('boardKey'))))
    return rows

def change(db,request,items):
    action=request.get('action','read')
    if action=='read':
        return
    if action=='follow':
        key=int(request['id'])
        if not db.execute("SELECT 1 FROM tasks WHERE id=? AND status='todo'",(key,)).fetchone():
            raise ValueError('任务已变化')
        if not db.execute("DELETE FROM desk_follow WHERE task=?",(key,)).rowcount:
            db.execute('INSERT INTO desk_follow VALUES(?)',(key,))
        return
    if action not in ('ignore','accept'):
        raise ValueError('unknown action')
    key,v=request['source'],request['version']
    row=next(r for r in items if (r['source'],r['version'])==(key,v))
    db.execute("INSERT INTO desk_seen VALUES(?,?)",(key,v))
    if action=='ignore':
        return
    title=request.get('title',row['title']).strip()
    if not 0<len(title)<=200 or row['closed']:
        raise ValueError('无法加入')
    level=request.get('level',row['level'])
    due=request.get('due',row['due']).strip()
    if not valid(dict(row,level=level,due=due)):
        raise ValueError('格式有误')
    existing=db.execute('SELECT task FROM desk_link WHERE source=?',(key,)).fetchone()
    if db.execute("SELECT 1 FROM tasks WHERE status='todo' AND lower(trim(title))=lower(?) AND id<>?",
                  (title,existing[0] if existing else -1)).fetchone():
        raise ValueError('已有同名待办')
    if existing:
        task=existing[0]
        if not db.execute("UPDATE tasks SET title=?,priority=? WHERE id=? AND status='todo'",(title,level,task)).rowcount:
            raise ValueError('任务已变化')
    else:
        task=db.execute("""INSERT INTO tasks(title,priority,status,task_date,created_at)
                            VALUES(?,?,'todo',?,?)""",(title,level,today(),dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))).lastrowid
    db.execute("INSERT OR REPLACE INTO desk_urls VALUES(?,?)",(key,row["url"]))
    db.execute("INSERT OR REPLACE INTO desk_link VALUES(?,?,?,?,?,?,?)",
               (key,v,task,row['project'],due,row['origin'],row['note']))


def hud_candidates(db, action='read', source='', version=''):
    """Only the delivered Feishu summaries, never raw messages or history imports."""
    if action not in ('read', 'accept', 'ignore'):
        raise ValueError('unknown action')
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    with db:
        # Serialize changes with the other widgets. Always reread the delivered
        # file after acquiring the write lock, even for a just-rendered card.
        db.execute('BEGIN' if action == 'read' else 'BEGIN IMMEDIATE')
        before = INCOMING.stat()
        feed = json.loads(INCOMING.read_text(encoding='utf-8'))
        if not isinstance(feed, dict) or not isinstance(feed.get('items'), list):
            raise ValueError('invalid feed')
        rows = [r for r in queue(db, feed) if r['source'].startswith('om_') and not r['closed']]
        if action != 'read':
            change(db, dict(action=action, source=source, version=version), rows)
            # Delivery replaces the entire file atomically. Roll back if a
            # replacement invalidated the version while processing this click.
            after = INCOMING.stat()
            if not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns:
                raise ValueError('stale feed')
            return []
    fields = ('source', 'version', 'title', 'level', 'project', 'due', 'note', 'previous', 'url')
    return [{key: row[key] for key in fields} for row in rows]


def pending_source(source, version):
    """Recheck a delivered card without initializing the DB or recording a decision."""
    feed = json.loads(INCOMING.read_text(encoding='utf-8'))
    items = [item for item in feed['items'] if isinstance(item, dict) and item.get('source') == source]
    with closing(sqlite3.connect((BASE / 'tasks.db').as_uri() + '?mode=ro', uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        rows = queue(db, {'items': items})
    if not rows or rows[0]['closed'] or rows[0]['version'] != version or not source.startswith('om_'):
        raise ValueError('stale candidate')
    return rows[0]['url']


def snapshot(db,feed,request):
    db.row_factory=sqlite3.Row
    db.executescript(SCHEMA)
    with db:
        db.execute('BEGIN' if request.get('action', 'read') == 'read' else 'BEGIN IMMEDIATE')
        pending=queue(db,feed)
        change(db,request,pending)
        if request.get('action','read')!='read':
            pending=queue(db,feed)
        tasks=[dict(r) for r in db.execute("""
            SELECT t.id,t.title,t.status,t.priority,t.completed_at finished,t.created_at created,t.due_time,
             coalesce(u.url,'') url,coalesce(l.source,'') source,coalesce(l.project,'') project,coalesce(l.due,'') due,
             coalesce(l.origin,'') origin,coalesce(l.note,'') note,(f.task IS NOT NULL) following
            FROM tasks t LEFT JOIN desk_link l ON l.task=t.id LEFT JOIN desk_follow f ON f.task=t.id LEFT JOIN desk_urls u ON u.source=l.source
            ORDER BY t.priority,coalesce(nullif(l.due,''),'9999'),t.id DESC""")]
        # Older and standalone Kit databases may not have received a session task yet.
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_captures'").fetchone():
            captures = {r['task']: r for r in db.execute(
                "SELECT c.task,c.source,c.project,c.session FROM task_captures c JOIN tasks t ON t.id=c.task")}
            for t in tasks:
                capture = captures.get(t['id'])
                if capture:
                    label = {'codex':'Codex', 'agy':'AGY'}.get(capture['source'],capture['source'])
                    t['project'] = label + ' · ' + capture['project']
                    t['origin'] = label + (' · ' + capture['session'] if capture['session'] else '')
        done=[dict(r) for r in db.execute("""SELECT title,finished FROM desk_history
            UNION ALL SELECT title,completed_at FROM tasks WHERE completed_at<>'' AND status IN ('done','archived')
            ORDER BY finished DESC""")]
    related={i['source']:board_url(i.get('boardKey')) for i in feed.get('items',[]) if valid(i)}
    for t in tasks:
        if t['source'].startswith('board_'):
            t['url']=board_url(t['source'][6:])
        t['boardURL']=related.get(t['source'],'')
        t['following']=bool(t['following'])

        if not t['due'] and t['due_time']:
            t['due']=(t['finished'][:10] or today())+' '+t['due_time']
    return dict(items=pending,tasks=tasks,done=done,sync=feed.get('sync','本地待办'),date=today())

def links(t):
    if not t['url']:
        return ''
    label='看板原项' if t['source'].startswith('board_') else '飞书原文'
    raw=t['url']
    fallback=''
    if not t['source'].startswith('board_'):
        try:
            source_url(dict(source=t['source'],link=raw))
        except ValueError:
            return ''
        fallback=f'　<a href="{html.escape(raw)}">网页</a>'
        raw='feishu:'+raw[len('https:'):]
    result=f'<a href="{html.escape(raw)}">{label} ↗</a>'+fallback
    if t.get('boardURL'):
        result+=f'　<a href="{html.escape(t["boardURL"])}">看板原项 ↗</a>'
    return result

def render(data):
    esc=html.escape
    cards=[]
    for t in data['items']:
        message='原文有变动，请确认' if t['previous'] else '尚未加入待办'
        cards.append(f'<article data-state="AI 收件箱"><aside>待确认</aside><div><small>{esc(t["project"])}　{message}　{esc(t["due"])}</small>'
                     f'<h3>{esc(t["title"])}</h3><p>{esc(t["note"])}</p><small>{esc(t["origin"])}　{links(t)}</small></div></article>')
    for t in sorted(data['tasks'],key=lambda t:t['status']!='todo'):
        state=('跟进中' if t['following'] else '待办') if t['status']=='todo' else '已完成'
        link=links(t)
        stamp=('完成于 '+t['finished'][:16] if state=='已完成' else ('期限 '+t['due'] if t['due'] else ''))
        cards.append(f'<article data-state="{state}"><aside>{state}</aside><div><small>{esc(t["priority"])}　{esc(t["project"] or "个人")}　{esc(stamp)}</small>'
                     f'<h3>{esc(t["title"])}</h3><p>{esc(t["note"])}</p><small>{esc(t["origin"])}　{link}</small></div></article>')
    cards.sort(key=lambda x: 'data-state="AI 收件箱"' in x)
    return """<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>我的待办 · 全部记录</title><style>
:root{color-scheme:light dark;--surface:light-dark(white,#1d2026);--ink:light-dark(#223447,#edf3fa);--muted:light-dark(#50677c,#a7b8cc);--key:light-dark(#105eab,#8fcaff)}
body{max-width:900px;margin:5vh auto;padding:0 20px;background:light-dark(#f2f5f9,#10151c);color:var(--ink);font:15px/1.5 system-ui}
nav,section,article{display:flex;gap:16px;align-items:center;flex-wrap:wrap}nav{justify-content:space-between}h1{letter-spacing:1px}a{color:var(--key);text-decoration:none}p,small,footer{color:var(--muted)}p:empty,small:empty{display:none}
section{margin:18px 0}input,select,article{border:1px solid #8498af30;background:var(--surface);border-radius:14px;padding:14px 20px;font:inherit}
input{flex:1;min-width:130px}article{margin:10px 0;align-items:start}article[hidden]{display:none}article>div{flex:1;min-width:120px;overflow-wrap:anywhere}h3,p{margin:4px 0}aside{color:var(--key);width:58px;font-weight:600}article[data-state=已完成] aside{color:#229f80}
</style><nav><h1>我的待办</h1><div>%s</div></nav>
<footer>在小组件「待办」中确认收件箱、勾选完成或修改任务。此页按同一份记录生成，刷新可查看最新进展。</footer>
<section><input id="q" placeholder="搜索任务、项目、来源" aria-label="搜索"><select id="s" aria-label="筛选"><option>全部</option><option>待办</option><option>跟进中</option><option>已完成</option><option>AI 收件箱</option></select><b id="count"></b></section>
<main>%s</main><script>
const q=document.querySelector('#q'),s=document.querySelector('#s');
function filter(){let n=0;for(const a of document.querySelectorAll('article')){
a.hidden=!(s.value==='全部'||s.value===a.dataset.state)||!a.textContent.toLowerCase().includes(q.value.toLowerCase().trim());if(!a.hidden)n++}
document.querySelector('#count').textContent=n?n+' 项':'暂无匹配的任务'}
q.oninput=s.onchange=filter;filter()
</script></html>""" % (navigation(),''.join(cards))

def main():
    os.umask(0o077)
    prefs = Path.home()/'.config/clawd-studio/inbox.json'
    if prefs.exists():
        page = json.loads(prefs.read_text(encoding='utf-8-sig')).get('history_page')
        if isinstance(page, str) and page:
            os.environ['CLAWD_HISTORY_PAGE'] = os.path.expanduser(page)
    req=json.loads(sys.stdin.readline())
    feed=json.loads(INCOMING.read_text(encoding='utf-8')) if INCOMING.exists() else {}
    try:
        with sqlite3.connect((BASE/'tasks.db').as_uri()+'?mode=rw',uri=True) as db:
            data=snapshot(db,feed,req)
    except (StopIteration,ValueError,sqlite3.IntegrityError):
        print('{"error":"记录有变化、标题重复或日期有误，请刷新检查"}')
        return
    path=BASE/'我的待办.html'
    content=render(data)
    if not path.exists() or path.read_text(encoding='utf-8')!=content:
        with tempfile.NamedTemporaryFile(dir=BASE,delete=False,mode='w',encoding='utf-8') as out:
            out.write(content)
        os.replace(out.name,path)
    data['path']=str(path)
    print(json.dumps(data,ensure_ascii=False))

if __name__=='__main__':
    if os.name == 'nt':
        sys.stdin.reconfigure(encoding='utf-8-sig')
        sys.stdout.reconfigure(encoding='utf-8')
    main()
