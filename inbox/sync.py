"""Read inbound P2P, direct mentions and opted-in project chats. No chat writes."""
from pathlib import Path
import datetime as dt
import argparse
import hashlib
import json
from contextlib import contextmanager
import os
import re
import shutil
import subprocess
import sys
import tempfile

DAILY = Path.home()/'.local/share/clawd-daily'
ROOT = DAILY/'inbox'
PREFS = Path.home()/'.config/clawd-studio/inbox.json'


@contextmanager
def inbox_lock():
    with (ROOT / 'lock').open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield


def configure_stdio():
    if os.name == 'nt':
        sys.stdin.reconfigure(encoding='utf-8-sig')
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')


def preferences(path):
    defaults = dict(lark_cli='lark-cli', first_days=3, feishu_enabled=False,
                    feishu_images=False, history_page='', project_chats={},
                    private_minutes=60, project_minutes=5, include_all_mentions=False, all_groups=False,
                    context_minutes=0, work_focus='', shared_projects={})
    values = json.loads(path.read_text(encoding='utf-8-sig')) if path and path.exists() else {}
    if not isinstance(values, dict) or any(k not in defaults or type(v) is not type(defaults[k])
                                           for k, v in values.items()):
        raise ValueError('请检查 inbox.json 字段名和类型')
    config = {**defaults, **values}
    if not 1 <= config['first_days'] <= 30:
        raise ValueError('首次回看天数范围为 1–30')
    if not all(1 <= config[key] <= 1440 for key in ('private_minutes','project_minutes')):
        raise ValueError('检查间隔需在 1–1440 分钟内')
    if not 0 <= config['context_minutes'] <= 180:
        raise ValueError('上下文时长需在 0–180 分钟内')
    if len(config['work_focus'])>500 or not all(c.isprintable() for c in config['work_focus']):
        raise ValueError('工作范围应为不超过 500 字的单行说明')
    if config['all_groups'] and not config['include_all_mentions']:
        raise ValueError('全群范围需要同时启用 include_all_mentions')
    for chat,group in config['shared_projects'].items():
        if chat not in config['project_chats'] or not isinstance(group,str) or not re.fullmatch(r'[\w-]{1,32}',group):
            raise ValueError('仅可为已选项目群配置合并范围')
    for chat_id, label in config['project_chats'].items():
        if not re.fullmatch(r'oc_[\w-]{1,128}',chat_id,re.ASCII) or not isinstance(label,str) or not (
                label.isprintable() and 1 <= len(label.strip()) <= 45):
            raise ValueError('请用有效的飞书群 ID 和项目简称配置 project_chats')
    for key in ('lark_cli', 'history_page'):
        config[key] = os.path.expanduser(config[key])
    return config


CONFIG = preferences(PREFS if __name__ == '__main__' else None)
CLI=CONFIG['lark_cli']
if os.name == 'nt':
    CLI = shutil.which(CLI) or CLI
LINK=re.compile(r'https://applink\.feishu\.cn/client/(?:chat/open\?openChatId=oc_[a-zA-Z0-9_-]+&position=\d+|'
             r'thread/open\?open_chat_id=(oc_[a-zA-Z0-9_-]+)&open_thread_id=(omt_[a-zA-Z0-9_-]+)'
             r'&openchatid=\1&openthreadid=\2&thread_position=\d+)')
TZ=dt.timezone(dt.timedelta(hours=8))

def dump(name,obj):
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=ROOT,delete=False) as f:
        json.dump(obj,f,ensure_ascii=False)
    os.replace(f.name,ROOT/name)

def call(*args, cli=None, timeout=100):
    p=subprocess.run([cli or CLI,*args],capture_output=True,timeout=timeout,encoding='utf8',
                     stdin=subprocess.DEVNULL,
                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if p.returncode:
        raise RuntimeError('飞书读取失败，请检查 CLI 授权、权限或网络')
    doc=json.loads(p.stdout)
    if doc.get('ok') is False or doc.get('code',0) != 0 or (args[0] == 'api' and doc.get('identity','user') != 'user'):
        raise RuntimeError('飞书返回错误')
    return doc.get('data',doc)

def search(kind,start,end,*,chat_id=None):
    if chat_id is not None:
        if kind!='group' or not re.fullmatch(r'oc_[\w-]{1,128}',chat_id,re.ASCII):
            raise ValueError('无效的群聊范围')
        filters=['--chat-id',chat_id]
    else:
        filters=['--is-at-me'] if kind=='group' else []
    page=[]
    tokens=set()
    while True:
        data=call('im','+messages-search','--as','user','--chat-type',kind,'--sender-type','user',
                  '--start',start.isoformat(timespec='seconds'),'--end',end.isoformat(timespec='seconds'),
                  '--page-size','50','--no-reactions','--format','json',*filters,*page)
        for m in data['messages']:
            if m['chat_type']==kind and (chat_id is None or m.get('chat_id')==chat_id):
                yield m
        if not data.get('has_more'):
            break
        token=data.get('page_token')
        if not token or token in tokens or len(tokens)>=100:
            raise RuntimeError('分页未完成')
        tokens.add(token)
        page=['--page-token',token]

def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()[:24]


def in_scope(item, config):
    chat = item.get('project_chat')
    if chat and chat not in config['project_chats']:
        return False
    return not item.get('broadcast') or (
        config['include_all_mentions'] and (bool(chat) or config['all_groups']))


def _original_binding(source, version, link):
    config = preferences(PREFS)
    if not config['feishu_enabled']:
        raise PermissionError('disabled')
    state = json.loads((ROOT / 'state.json').read_text(encoding='utf-8'))
    key = source.partition('.')[0]
    row = state['items'].get(source, {})
    index = state['index'].get(key, {})
    if (key in state['pending'] or row.get('withdrawn') or row.get('source') != source
            or row.get('version') != version or index.get('version') != version
            or row.get('link') != link or index.get('link') != link):
        raise ValueError('stale candidate')
    if not in_scope(index, config):
        raise PermissionError('source no longer selected')
    return config['lark_cli'], state['account'], index


def _original_text(message, version):
    """Render only text nodes. Never follow a link or load a media resource."""
    body = json.loads(message['body']['content'])
    mentions = {m['key']: '@' + m['name'] for m in message.get('mentions', [])
                if isinstance(m.get('key'), str) and isinstance(m.get('name'), str)}
    if message['msg_type'] == 'text':
        text = body['text']
        # Raw OpenAPI substitutes @_user_N, whereas the search shortcut
        # formats mentions. Only plain message hashes are directly comparable.
        if not mentions and digest(text) != version:
            raise ValueError('changed message')
    elif message['msg_type'] == 'post':
        lines = [body.get('title', '')]
        for paragraph in body['content']:
            parts = []
            for node in paragraph:
                if node.get('tag') in ('text', 'a', 'md', 'code_block'):
                    parts.append(node.get('text', ''))
                elif node.get('tag') == 'at':
                    parts.append(node.get('user_id', ''))
            lines.append(''.join(parts))
        text = '\n'.join(lines).strip()
    else:
        raise ValueError('not text')
    text = re.sub(r'@_user_\d+', lambda m: mentions.get(m[0], '@成员'), text)
    if not text.strip():
        raise ValueError('empty message')
    return text if len(text) <= 3400 else text[:3399] + '…'


def read_original(source, version, link):
    """An explicit local request for one approved source. Never persist its contents."""
    if not re.fullmatch(r'om_[a-zA-Z0-9_-]{1,120}(?:\.[1-9][0-9]?)?', source):
        raise ValueError('invalid message')
    key = source.partition('.')[0]
    binding = _original_binding(source, version, link)
    cli, account, index = binding
    cli = shutil.which(cli) or cli

    def checked_user():
        status = call('auth', 'status', '--json', cli=cli, timeout=3)
        user = status['identities']['user']['openId']
        if not user or digest(user) != account:
            raise PermissionError('account changed')
        return user

    me = checked_user()
    # +messages-mget expands thread replies automatically. The single-message
    # endpoint returns just this ID for the text/post sources we accept.
    response = call('api', 'GET', '/open-apis/im/v1/messages/' + key, '--as', 'user',
                    '--format', 'json', cli=cli, timeout=6)
    items = response.get('data', response)['items']
    if len(items) != 1:
        raise ValueError('unavailable')
    msg = items[0]
    if (msg.get('message_id') != key or msg.get('deleted') or msg['sender'].get('id') == me
            or msg['sender'].get('sender_type') != 'user'
            or (index.get('context') and digest(msg['chat_id']) != index['context'])
            or (index.get('project_chat') and msg['chat_id'] != index['project_chat'])):
        raise ValueError('message mismatch')
    text = _original_text(msg, version)
    if checked_user() != me or _original_binding(source, version, link) != binding:
        raise ValueError('source changed')
    return text, index['origin'][:200]


def ingest(state,m,me,now,*,project_chat=None,broadcast=False):
    key=m['message_id']
    if not re.fullmatch('om_[A-Za-z0-9_-]+',key):
        return
    old=state['index'].get(key,{})
    sender=m.get('sender') or {}
    if sender.get('id')==me or sender.get('sender_type') not in (None,'user'):
        return
    if not old and (not sender.get('id') or m.get('deleted')):
        return
    body='[原消息已撤回]' if m.get('deleted') else m.get('content','')
    if not isinstance(body,str) or not body.strip():
        return
    if m.get('chat_type')=='group' and not old and not broadcast and re.search(r'@_all\b|@所有人|@全员|<at\s+user_id=["\x27]all',body):
        return
    version=digest(body)
    if old.get('version')==version:
        pending=state['pending'].get(key)
        if broadcast:
            # Search results for one ID can differ in the mentions metadata.
            old['broadcast']=True
            if project_chat:
                old['project_chat']=project_chat
            if pending:
                pending.pop('mention',None)
                pending['broadcast']=True
                if project_chat:
                    pending['project_chat']=project_chat
        elif not project_chat and m.get('chat_type')=='group' and pending and not pending.get('broadcast'):
            # The direct-mention search may have indexed this message later.
            old.pop('project_chat',None)
            pending.pop('project_chat',None)
            pending['mention']=True
        return
    link=m.get('message_app_link','') or old.get('link','')
    if not LINK.fullmatch(link):
        if old.get('link'):
            link=old['link']
        else:
            raise ValueError('无法定位原文')
    label='私聊' if m.get('chat_type')=='p2p' else str(m.get('chat_name') or '群聊')[:50]
    origin=old.get('origin') or (label+' · '+sender.get('name','')[:35]+' · '+m['create_time'][:16])
    state['index'][key]=dict(version=version,origin=origin,link=link,seen=now.timestamp())
    state['pending'][key]=dict(text=body[:3400],edited=bool(old) or bool(m.get('updated')),
                               version=version,origin=origin,image_count=len(image_keys(body)))
    if CONFIG.get('context_minutes') and sender.get('id'):
        state['pending'][key]['author']=digest(sender['id'])
    if m.get('chat_id'):
        state['index'][key]['context']=digest(m['chat_id'])
        state['pending'][key]['context']=state['index'][key]['context']
    if project_chat:
        state['pending'][key]['project_chat']=project_chat
        state['index'][key]['project_chat']=project_chat
    if broadcast:
        state['pending'][key]['broadcast']=True
        state['index'][key]['broadcast']=True
    elif not project_chat and m.get('chat_type')=='group':
        state['pending'][key]['mention']=True


def _retire_changed(state, message):
    # Never submit the replacement text outside the allowed scope. Withdrawing
    # its stale suggestion leaves accepted tasks in the user's board untouched.
    key=message.get('message_id')
    old=state['index'].get(key)
    if not old:
        return
    text=message.get('content')
    if message.get('deleted') or (isinstance(text,str) and text and digest(text)!=old.get('version')):
        state['pending'].pop(key,None)
        state.get('review_retry',{}).pop(key,None)
        old.pop('version',None)
        for source,item in state['items'].items():
            if source.partition('.')[0]==key:
                item['withdrawn']=True


def ingest_text(state, message, me, now, *, project_chat=None):
    if project_chat is not None and (project_chat not in CONFIG['project_chats'] or
            message.get('chat_type')!='group' or message.get('chat_id')!=project_chat):
        return
    # A reply to a named colleague can also contain a separate team request.
    team_request=project_chat and collective_request(message)
    if not eligible_text(message, me) and not team_request:
        _retire_changed(state,message)
        return
    old=state['index'].get(message['message_id'],{})
    link=message.get('message_app_link')
    if not old.get('link') and (not isinstance(link,str) or not LINK.fullmatch(link)):
        # A missing deep link must not roll back unrelated mentions on this page.
        state['skipped_links']=state.get('skipped_links',0)+1
        return
    broadcast=is_broadcast(message)
    if broadcast:
        # --is-at-me can also yield @all. Apply the same project boundary
        # regardless of whether the mention or project scan got here first.
        chat=message['chat_id']
        project_chat=chat if chat in CONFIG['project_chats'] else None
    elif project_chat and me in mention_ids(message):
        project_chat=None
    ingest(state,message,me,now,project_chat=project_chat,broadcast=broadcast)


def mention_ids(message):
    ids=[m.get('id',m.get('user_id')) for m in message.get('mentions') or [] if isinstance(m,dict)]
    return [v.get('open_id') or v.get('user_id') if isinstance(v,dict) else v for v in ids]

_BROADCAST=re.compile(r'@(?:所有人|全员|_all(?![a-z0-9_-]))|(?<![a-z0-9_.+-])@(?:all|everyone)(?![a-z0-9_-]|\.\w)|'
                      r'<at\b[^>]*\b(?:user_id|id)\s*=\s*["\x27]?all["\x27]?(?=[\s/>])',re.I)

def is_broadcast(message):
    """Handle both structured mentions and CLI-rendered text or rich text."""
    if message.get('chat_type')!='group':
        return False
    return ('all' in mention_ids(message)
            or any(m.get('key')=='@_all' for m in message.get('mentions') or [] if isinstance(m,dict))
            or bool(_BROADCAST.search(str(message.get('content','')))))

def collective_request(message):
    return bool(CONFIG.get('context_minutes') and message.get('msg_type','text') in ('text','post')
            and not is_broadcast(message)
            and re.search(r'各位|大家|各模块|全体成员|所有设计',str(message.get('content',''))))

def eligible_text(message, me):
    """The wider opt-in only admits broadcasts from the mention search."""
    if message.get('msg_type', 'text') not in ('text','post'):
        return False
    if message.get('chat_type') == 'group':
        if is_broadcast(message):
            chat=message.get('chat_id')
            return bool(CONFIG.get('include_all_mentions') and isinstance(chat,str)
                        and re.fullmatch(r'oc_[\w-]{1,128}',chat,re.ASCII)
                        and (chat in CONFIG['project_chats'] or CONFIG.get('all_groups')))
        ids = mention_ids(message)
        if ids and me not in ids:
            return False
    return True


def scan_due(now, last, minutes):
    """The one-minute Windows trigger can start a fraction of a second early."""
    if not last or now < last:
        return True
    if minutes == 1:
        return now // 60 != last // 60
    return now - last >= 60 * minutes


def collect_projects(state,me,now,found,*,force=False):
    """Maintain a separate cursor per approved group. Never broaden a failed search."""
    allowed=CONFIG['project_chats']
    cursors=state.setdefault('project_cursors',{})
    for chat in set(cursors)-set(allowed):
        del cursors[chat]
    for key,item in list(state['pending'].items()):
        if not in_scope(item, CONFIG):
            del state['pending'][key]
            state.get('review_retry',{}).pop(key,None)
            state['index'].pop(key,None)
    state['projects_checked']=state['project_errors']=0
    for chat in allowed:
        pos=cursors.setdefault(chat,{'first':now.timestamp()-86400})
        last=pos.get('last',0)
        if not force and not scan_due(now.timestamp(),pos.get('attempt',0),CONFIG['project_minutes']):
            continue
        pos['attempt']=now.timestamp()
        cursor=dt.datetime.fromtimestamp(max(pos['first'],last-300),TZ)
        try:
            while cursor<now:
                end=min(cursor+dt.timedelta(days=1),now)
                # Resolve all pages before advancing the cursor. A partial
                # response can safely be replayed by ID and content version.
                for message in search('group',cursor,end,chat_id=chat):
                    if message.get('chat_id')!=chat:
                        continue
                    ingest_text(state,message,me,now,project_chat=chat)
                    found.add(message['message_id'])
                cursor=end
            pos['last']=now.timestamp()
            pos.pop('failed',None)
            state['projects_checked']+=1
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError):
            pos['failed']=True
            state['project_errors']+=1


def collect(state,now, *, text_only=False, mentions_only=False, force_projects=False):
    me=call('auth','status','--json')['identities']['user']['openId']
    if not me or state.setdefault('account',digest(me))!=digest(me):
        raise ValueError('帐号变化，停止混用收件箱')
    last=state.get('last',0)
    if text_only:
        state['skipped_links']=0
    if mentions_only and last:
        # A short overlap covers indexing lag. Do not advance the private-chat
        # watermark or repeat the full history sweep on every minute tick.
        start=max(state.get('first',0), min(state.get('mentions_at',last)-60, now.timestamp()-300))
        for m in search('group',dt.datetime.fromtimestamp(start,TZ),now):
            ingest_text(state,m,me,now)
        state['mentions_at']=now.timestamp()
        collect_projects(state,me,now,set(),force=force_projects)
        return
    weekly=bool(last and now.timestamp()-state.get('weekly',0)>=604800)
    wide=weekly or now.timestamp()-state.get('wide',0)>=14400
    daily=not last or now.timestamp()-state.get('daily',0)>=86400
    overlap=min(45,CONFIG['private_minutes']) if text_only else 45
    start=now-dt.timedelta(days=14 if weekly else 3) if wide else now-dt.timedelta(minutes=overlap)
    if not last:
        start=now-dt.timedelta(days=CONFIG['first_days'])
    if last:
        start=min(start,dt.datetime.fromtimestamp(last-300,TZ))
    found=set()
    first=state.setdefault('first',start.timestamp() if not last else last-3*86400)
    start=max(start,dt.datetime.fromtimestamp(first,TZ))
    cursor=start
    while cursor<now:
        stop=min(cursor+dt.timedelta(days=3),now)
        for kind in (['group','p2p'] if text_only else ['p2p','group']):
            for m in search(kind,cursor,stop):
                if text_only:
                    ingest_text(state,m,me,now)
                else:
                    ingest(state,m,me,now)
                found.add(m['message_id'])
        cursor=stop
    if text_only:
        collect_projects(state,me,now,found,force=force_projects)
    # An edit can remove the @mention. Re-read known IDs even if search no longer returns them.
    targets={k for k,v in state['index'].items() if wide and v['seen']>=start.timestamp()}
    if daily:
        targets.update(k.partition('.')[0] for k in state['items'])
    targets=sorted(k for k in targets-found if k in state['index'] and in_scope(state['index'][k], CONFIG))
    missing=0
    for i in range(0,len(targets),50):
        part=targets[i:i+50]
        result=call('im','+messages-mget','--as','user','--message-ids',','.join(part),'--no-reactions','--format','json')
        got=set()
        for m in result['messages']:
            if m['message_id'] in part:
                if text_only:
                    # A lookup by ID doesn't establish who was mentioned.
                    _retire_changed(state,m)
                    got.add(m['message_id'])
                    continue
                ingest(state,m,me,now)
                got.add(m['message_id'])
        missing+=len(set(part)-got)
    active={r.partition('.')[0] for r in state['items']}
    for k in list(state['index']):
        if k not in state['pending'] and k not in active:
            state['index'][k].pop('origin',None)
            state['index'][k].pop('link',None)
    state['missing']=missing
    state['last']=now.timestamp()
    if text_only:
        state['mentions_at']=state['last']
    if wide: state['wide']=state['last']
    if daily: state['daily']=state['last']
    if weekly or not last: state['weekly']=state['last']
    state.pop('failed',None)
    # Retain no reviewed chat bodies. Limit non-task metadata to the lookback.
    linked={k.partition('.')[0] for k in state['items']}
    state['index']={k:v for k,v in state['index'].items() if v['seen']>=state['last']-15*86400 or k in linked or k in state['pending']}

def image_keys(body):
    keys=re.findall(r'\[Image:\s*(img_[\w-]{1,200})\]|!\[[^\]\n]*\]\((img_[\w-]{1,200})\)',body,re.ASCII)
    return list(dict.fromkeys(a or b for a,b in keys))

def clear_images():
    for path in ROOT.glob('preview-*.png'):
        if re.fullmatch(r'preview-[0-9a-f]{24}-[0-9]+[.]png',path.name) and (path.is_file() or path.is_symlink()):
            path.unlink()

def preview_png(src, out):
    if os.name != 'nt':
        subprocess.run(['/usr/bin/sips','-s','format','png','-Z','2400',str(src),'--out',str(out)],
                       check=True,capture_output=True,timeout=30)
        return
    # Windows PowerShell ships with .NET Framework. Keep paths out of the command.
    command = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$img = [Drawing.Image]::FromFile($env:CLAWD_SOURCE)
try {
    $scale = [Math]::Min(1.0, 2400.0 / [Math]::Max($img.Width,$img.Height))
    $w = [Math]::Max(1, [int]($img.Width * $scale))
    $h = [Math]::Max(1, [int]($img.Height * $scale))
    $bmp = [Drawing.Bitmap]::new($img, $w, $h)
    try { $bmp.Save($env:CLAWD_OUTPUT, [Drawing.Imaging.ImageFormat]::Png) }
    finally { $bmp.Dispose() }
} finally { $img.Dispose() }
"""
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    subprocess.run([shell, '-NoProfile', '-NonInteractive', '-Command', command],
                   env=dict(os.environ, CLAWD_SOURCE=str(src), CLAWD_OUTPUT=str(out)),
                   check=True, capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)


def images(state,ids,n):
    if ids:
        # Explicit manual recheck of previously indexed, unchanged messages only.
        keys=ids.split(',')
        if len(keys)>20 or any(k not in state['index'] or not re.fullmatch(r'om_[\w-]+',k,re.ASCII) for k in keys):
            raise ValueError('消息不在收件箱范围内')
    else:
        keys=[k for k,p in list(state['pending'].items())[:n] if p.get('image_count') or image_keys(p['text'])]
    if not keys:
        return []
    me=call('auth','status','--json')['identities']['user']['openId']
    if not me or digest(me)!=state['account']:
        raise ValueError('帐号变化')
    data=call('im','+messages-mget','--as','user','--message-ids',','.join(keys),'--no-reactions','--format','json')
    current={m['message_id']:m for m in data['messages']}
    result=[]
    for k in keys:
        m=current.get(k,{})
        body=m.get('content','')
        if m.get('deleted') or not isinstance(body,str) or not body or digest(body)!=state['index'][k]['version']:
            raise ValueError('原文已变化或不可读，请重新同步')
        resources=image_keys(body)
        expected=state['pending'].get(k,{}).get('image_count')
        if expected is not None and len(resources)!=expected:
            raise ValueError('图片数量发生变化，请重新同步')
        for i,key in enumerate(resources):
            with tempfile.TemporaryDirectory(dir=ROOT) as folder:
                src=Path(folder)/'image.bin'
                subprocess.run([CLI,'im','+messages-resources-download','--as','user',
                                '--message-id',k,'--file-key',key,'--type','image','--output',src.name],
                               cwd=folder,check=True,capture_output=True,timeout=60)
                if src.is_symlink() or not src.is_file() or not 0<src.stat().st_size<=32*1024*1024:
                    raise ValueError('图片缺失或超过 32 MiB')
                out=Path(folder)/'view.png'
                preview_png(src, out)
                path=ROOT/f'preview-{digest(k)}-{i}.png'
                if out.is_symlink() or not out.is_file() or not out.stat().st_size:
                    raise ValueError('图片预览生成失败')
                out.chmod(0o600)
                os.replace(out,path)
                result.append(dict(id=k,path=str(path)))
    return result

def pending(state,n):
    messages=[]
    for k,p in list(state['pending'].items())[:n]:
        previous=[dict(slot=key.partition('.')[2] or '0',title=r['title'],due=r['due'],project=r['project'])
                  for key,r in state['items'].items() if key.partition('.')[0]==k]
        def same_chat(source,row):
            context=state['index'].get(source.partition('.')[0],{}).get('context')
            if context and p.get('context'):
                return context==p['context']
            return row['origin'].split(' · ')[:2]==p['origin'].split(' · ')[:2]
        related=[r['title'] for source,r in state['items'].items() if same_chat(source,r) and not r.get('withdrawn')]
        row=dict(id=k,previous=previous,related=related[-8:],**p)
        row.setdefault('image_count',len(image_keys(p['text'])))
        row['images_enabled']=CONFIG['feishu_images']
        messages.append(row)
    return messages

def submit(state,rows):
    for answer in rows:
        key=answer['id']
        m=state['pending'][key]
        if answer['version']!=m['version'] or not isinstance(answer['tasks'],list):
            raise ValueError('stale review')
        if m.get('broadcast'):
            state['index'][key]['broadcast']=True  # Pending rows from earlier versions.
        old={k:r for k,r in state['items'].items() if k.partition('.')[0]==key}
        revised={}
        for i,t in enumerate(answer['tasks']):
            index=int(t.get('slot',i))
            if not 0<=index<100:
                raise ValueError('超出范围')
            source=key if index==0 else key+'.'+str(index)
            if source in revised: raise ValueError('重复条目')
            title=t['title'].strip()
            level=t.get('level','P1')
            due=t.get('due','')
            if not title or len(title)>200 or level not in ('P0','P1','P2'):
                raise ValueError('标题或优先级有误')
            if due:
                dt.datetime.strptime(due,'%Y-%m-%d' if len(due)==10 else '%Y-%m-%d %H:%M')
            revised[source]=dict(source=source,version=m['version'],origin=m['origin'],link=state['index'][key]['link'],
                                 title=title,level=level,due=due,project=t.get('project','')[:45],note=t.get('note','')[:450])
            if m.get('project_chat') in CONFIG['project_chats']:
                revised[source]['project']=CONFIG['project_chats'][m['project_chat']].strip()
        # A withdrawn request never silently closes an accepted task.
        for source in old.keys()-revised.keys():
            revised[source]=dict(old[source],version=m['version'],withdrawn=True,
                                 note='来源内容已经改变，原要求可能已取消。请查看原文，已有待办不变。')
        state['items'].update(revised)
        del state['pending'][key]

def candidate_rows(state):
    # Historical board IDs must never enter the Feishu edit lookup.
    items=[dict(r) for k,r in reversed(list(state['items'].items()))
           if k.partition('.')[0] not in state['pending']]
    by_source={row['source']:row for row in items}
    for board in state.get('history_board',{}).values():
        match=board.get('match')
        if not match:
            items.append(dict(board))
            continue
        # Keep a single disposition key across reviews, including withdrawals.
        if match in by_source:
            row=by_source[match]
            row['boardKey']=board['source'][6:]
            row['origin']=board['origin']+' · '+row['origin']
    return items

def publish(state):
    stamp=dt.datetime.fromtimestamp(state['last'],TZ).strftime('%m-%d %H:%M') if state.get('last') else ''
    label=('飞书读取失败 · 上次 ' if state.get('failed') else '飞书同步 ')+stamp
    if not stamp and not state.get('failed'): label='本地候选'
    if state.get('missing'): label+=' · 部分原文不可读'
    if state['pending']: label+=' · 整理中'
    items=candidate_rows(state)
    dump('state.json',state)
    dump('candidates.json',dict(sync=label,items=items))

def deliver():
    dest=DAILY
    dest.mkdir(parents=True,exist_ok=True,mode=0o700)
    data=(ROOT/'candidates.json').read_bytes()
    with tempfile.NamedTemporaryFile(dir=dest,delete=False) as f:
        f.write(data)
    os.replace(f.name,dest/'candidates.json')

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument('command',choices=['read','batch','review','status','deliver','images','clear-images'])
    p.add_argument('--ids',default='')
    p.add_argument('--count',type=int,default=20)
    args=p.parse_args()
    if args.ids and args.command!='images':
        p.error('--ids 仅用于手动复核图片')
    if args.command=='images' and os.name != 'nt' and not Path('/usr/bin/sips').is_file():
        p.error('图片预览需要 macOS sips 或 Windows PowerShell')
    if args.command=='images' and not CONFIG['feishu_images']:
        p.error('图片读取未启用。请先在本机设置 feishu_images。')
    if args.command not in ('status','clear-images') and not CONFIG['feishu_enabled']:
        p.error('飞书整理未启用。请先在本机设置 feishu_enabled。')
    ROOT.mkdir(parents=True,exist_ok=True,mode=0o700)
    with inbox_lock():
        if args.command in ('clear-images','images','read','review'):
            clear_images()
        if args.command=='clear-images':
            return
        path=ROOT/'state.json'
        state=json.loads(path.read_text(encoding='utf-8')) if path.exists() else dict(index={},pending={},items={})
        if args.command=='images':
            try:
                print(json.dumps(images(state,args.ids,min(50,max(1,args.count)))))
            except Exception as exc:
                clear_images()
                print('图片读取失败',type(exc).__name__,str(exc)[:80] if isinstance(exc,(ValueError,RuntimeError)) else '')
                return 1
            return
        if args.command=='read':
            try:
                collect(state,dt.datetime.now(TZ))
            except Exception as exc:
                old=json.loads(path.read_text(encoding='utf-8')) if path.exists() else dict(index={},pending={},items={})
                old['failed']=True
                publish(old)
                print('飞书读取未完成，上次数据保留',type(exc).__name__,str(exc)[:80] if isinstance(exc,(ValueError,RuntimeError)) else '')
                return 1
            publish(state)
        if args.command=='deliver':
            deliver()
        if args.command=='batch':
            print(json.dumps(pending(state,min(50,max(1,args.count))),ensure_ascii=False))
            return
        if args.command=='review':
            submit(state,json.load(sys.stdin))
            publish(state)
        print(json.dumps({k:len(state[k]) for k in ['index','pending','items']} |
                         {'feed_rows':len(candidate_rows(state))} |
                         {k:state.get(k) for k in ['failed','last','missing']}))

if __name__=='__main__':
    configure_stdio()
    sys.exit(main())
