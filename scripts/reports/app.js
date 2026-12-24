'use strict';
const $ = id => document.getElementById(id);
const paths = {
  search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M15 15l6 6',
  panel:'M2 4h20v16H2z M9 4v16', grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  arrow:'M5 19 19 5M7 5h12v12', reload:'M20 11a8 8 0 1 0-2 7M20 4v7h-7',
  print:'M6 8V3h12v5 M6 17H2V8h20v9h-4 M6 14h12v7H6z M18 11h.5',
  spark:'m10 4 2.3 6.7L19 13l-6.7 2.3L10 22l-2.3-6.7L1 13l6.7-2.3z M19 1v6m-3-3h6',
  down:'M6 9l6 6 6-6', prev:'m15 6-6 6 6 6', next:'m9 6 6 6-6 6',
  book:'M12 6Q8 3 2 5v15q6-2 10 1 4-3 10-1V5q-6-2-10 1v15',
  file:'M5 3h10l4 4v14H5z M9 12h6m-6 4h6M14 3v5h5',
  chart:'M4 20v-6m5 6V4m6 16V9m5 11V6', download:'M12 3v12m-5-5 5 5 5-5M3 16v5h18v-5',
  calendar:'M3 5h18v16H3zM3 10h18M8 3v4m8-4v4',
  layers:'M12 2 2 7l10 5 10-5zM2 12l10 5 10-5M2 17l10 5 10-5'
};
function icon(name, size=17) {
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
}
document.querySelectorAll('[data-icon]').forEach(el => el.outerHTML = icon(el.dataset.icon));
function esc(text='') {
  return String(text).replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'})[c]);
}
const pad = value => String(value).padStart(2,'0');
const dateOf = d => new Date(d+'T12:00:00');
const short = d => dateOf(d).toLocaleDateString('zh-CN',{month:'long',day:'numeric'});
const week = d => dateOf(d).toLocaleDateString('zh-CN',{weekday:'long'});
const url = (day, view) => `?day=${day}&view=${view}`;
let days=[], today, current, view, month, data, hour, project, searchTimer;
let revision=0, searchVersion=0, busy=false;
async function get(path, options) {
  const res = await fetch(path, options);
  if (!res.ok) throw new Error((await res.json().catch(()=>({}))).message || '读取失败，请刷新日报中心。');
  return res.json();
}
function notice(message='') {
  $('notice').hidden = !message;
  $('notice').innerHTML = esc(message)+'<button data-act="close" aria-label="关闭提示">✕</button>';
}
function calendar() {
  const first = dateOf(month+'-01');
  const offset = (first.getDay()+6)%7;
  const n = new Date(first.getFullYear(),first.getMonth()+1,0).getDate();
  const available = new Set(days.map(d=>d.day));
  let cells = Array.from('一二三四五六日',d=>`<span>${d}</span>`).join('') + '<i></i>'.repeat(offset);
  for (let i=1; i<=n; i++) {
    const d = month+'-'+pad(i);
    cells += `<button data-day="${d}" aria-label="${d}" class="${d===current?.day?'selected':available.has(d)?'has':''}"
       ${available.has(d)?'':'disabled'}>${i}</button>`;
  }
  $('calendar').innerHTML = `<div class="month"><b>${first.getFullYear()} 年 ${first.getMonth()+1} 月</b>
    <button data-act="prev" aria-label="上月">${icon('prev')}</button>
    <button data-act="today" class="now">今天</button>
    <button data-act="next" aria-label="下月">${icon('next')}</button></div><div class="grid">${cells}</div>`;
}
async function archive() {
  const token=++searchVersion;
  const q=$('q').value.trim();
  let rows=days;
  if(q) rows=(await get('/api/reports?q='+encodeURIComponent(q))).reports;
  if(token!==searchVersion) return;
  if (!q) document.querySelectorAll('mark').forEach(node=>node.replaceWith(node.textContent));
  $('calendar').hidden=!!q;
  $('count').innerHTML=`${q?'搜索结果':'日报归档'} <span>${rows.length} 份</span>`;
  $('history').innerHTML=rows.map(r=>`<a href="${url(r.day,'overview')}" data-link class="${r.day===current?.day?'active':''}">
    <small>${r.formats.includes('html')?'日报':'记录'}</small><b>${short(r.day)} · ${week(r.day)}</b>
    <p class="${q?'match':''}">${esc(r.snippet||r.title)}</p></a>`).join('') || '<p>没有匹配记录</p>';
}
function highlight(text) {
  const q=$('q').value.trim();
  if(!q) return esc(text);
  const pattern=new RegExp('('+q.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')+')','ig');
  return String(text||'').split(pattern).map((s,i)=>i%2?'<mark>'+esc(s)+'</mark>':esc(s)).join('');
}
function sessionChart(sessions) {
  const counts=Array.from({length:24},()=>[0,0]);
  let codex=0;
  for (const [tool,,start] of sessions) {
    const h=Number(start.slice(0,2));
    if (h<24) counts[h][tool==='Codex'?0:1]++;
    if(tool==='Codex') codex++;
  }
  const top=4*Math.ceil(Math.max(1,...counts.map(([c,a])=>c+a))/4);
  let bars=counts.map(([c,a],h)=>{
    const title=`${pad(h)}:00 · Codex ${c} · Antigravity ${a}`;
    const bar=v=>v?`<i style="height:${100*v/top}%"></i>`:'';
    return `<button data-hour="${h}" class="hour" title="${title}" aria-label="${title}" ${c+a?'':'disabled'}>
      ${bar(c)}${a?`<i style="height:${100*a/top}%;background:var(--teal)"></i>`:''}<time>${pad(h)}</time></button>`;
  }).join('');
  const ticks=[0,1,2,3,4].map(i=>`<div class="tick" style="bottom:${25*i}%"><span>${i*top/4}</span></div>`).join('');
  return `<section class="box"><div class="line"><h2>${icon('chart',20)}会话分布 <small>按开始时间</small></h2>
    <div class="legend"><span><i></i>Codex ${codex}</span><span><i class="agy"></i>Antigravity ${sessions.length-codex}</span></div></div>
    <div class="chart">${bars}${ticks}</div><div id="sessions"></div></section>`;
}
function sessionList() {
  document.querySelectorAll('[data-hour]').forEach(b=>b.classList.toggle('on',Number(b.dataset.hour)===hour));
  if(hour===null) { $('sessions').innerHTML=''; return; }
  const rows=data.sessions.filter(s=>Number(s[2].slice(0,2))===hour);
  $('sessions').innerHTML=`<div class="line"><b>${pad(hour)} 时开始的 ${rows.length} 个会话</b>
    <button data-hour="${hour}">收起</button></div><div class="sessionList">`+
    rows.map(([tool,ws,start,end,n])=>`<div><span>${esc(start)}–${esc(end)}</span><span>${esc(tool)}</span><b>${esc(ws)}</b><span>${esc(n)} 条记录</span></div>`).join('')+'</div>';
}
function outputs() {
  const list=data.outputs.filter(item=>!project||item['ws-chip']===project);
  $('entries').innerHTML=list.map(row=>`<article class="entry">
    <div class="meta"><span class="tag">${esc(row['ws-chip'])}</span>${esc(row['src-chip'])} · ${esc(row['time-chip'])}</div>
    <b>${highlight(row['out-title'])}</b><p>${highlight(row['out-summary'])}</p>
    <p class="hint">${esc(row['metric-row'])}</p></article>`).join('');
}
function overview() {
  const metrics=(data.highlights||[]).map(r=>`<div class="metric"><div class="project">${esc(r['kpi-proj'])}</div>
    <strong>${esc(r['kpi-val'])}</strong><p>${esc(r['kpi-lbl'])}</p></div>`).join('');
  const projects=[...new Set((data.outputs||[]).map(r=>r['ws-chip']).filter(Boolean))];
  const notes=(data.notes||[]).filter(r=>r['next-task']);
  const total=data.sessions?.length;
  return `<div class="eyebrow">${icon('calendar',16)}${short(current.day)} · ${week(current.day)}
    <span>${total?total+' 个 AI 会话':''}</span></div>
    <h1>${highlight(current.title)}</h1>
    ${metrics?`<div class="metrics">${metrics}</div>`:''}
    ${total?sessionChart(data.sessions):''}
    ${data.outputs?.length?`<section class="section"><div class="line"><h2>${icon('layers',20)}项目产出</h2>
       <select id="project" aria-label="按项目筛选产出"><option value="">全部项目</option>
       ${projects.map(p=>`<option value="${esc(p)}">${esc(p)}</option>`).join('')}</select></div><div id="entries"></div></section>`:''}
    ${notes.length?`<section class="section"><h2>${icon('spark',20)}洞察与下一步</h2>${notes.map(r=>`<article class="entry">
      <div class="meta"><span class="tag">${esc(r['ws-chip'])}</span>${esc(r['prio-tag'])}</div>
      <b>${highlight(r['next-task'])}</b><p>${highlight(r['next-act'])}</p></article>`).join('')}</section>`:''}`;
}
function record() {
  return '<div class="prose">'+data.markdown.split('\n').filter(s=>s.trim()&&!s.startsWith('<!--')).map(s=>{
    const tag=s.startsWith('# ')?'h1':s.startsWith('#')?'h2':'p';
    const line=s.replace(/^#+\s*/,'').replace(/^- \[x\]/i,'✓').replace(/^- \[ \]/,'○').replace(/^- /,'• ').replaceAll('**','');
    return `<${tag}>${highlight(line)}</${tag}>`;
  }).join('')+'</div>';
}
function render() {
  const day=current.day;
  const tabs=[];
  if(data.highlights?.length||data.outputs?.length||data.sessions?.length) tabs.push(['overview','概览','grid']);
  if(current.formats.includes('html')) tabs.push(['original','原版日报','book']);
  if(data.markdown) tabs.push(['record','工作记录','file']);
  if(!tabs.some(t=>t[0]===view)) view=tabs[0][0];
  document.querySelector('[data-act="print"]').hidden=view==='original';
  const tabsHtml=tabs.map(([key,label,glyph])=>`<a data-link href="${url(day,key)}" class="${view===key?'active':''}">${icon(glyph,16)}${label}</a>`).join('');
  const download=view==='original'?`<a class="export" href="/reports/${day}.html" target="_blank" rel="noopener">${icon('arrow',16)} 单独打开</a>`:data.markdown?`<a class="export" href="/reports/${day}.md" download>${icon('download',16)} Markdown</a>`:'';
  const body=view==='original'?`<iframe title="原版日报" sandbox src="/reports/${day}.html"></iframe>`:view==='record'?record():overview();
  $('report').innerHTML=`<nav class="tabs">${tabsHtml}${download}</nav>`+body;
  if($('entries')) outputs();
  document.title=day+' · 日报中心';
  $('breadcrumb').textContent=day;
}
async function load(refresh=false) {
  const token=++revision;
  const params=new URLSearchParams(location.search);
  if(refresh||!today) {
    const result=await get('/api/reports');
    if(token!==revision) return;
    days=result.reports;
    today=result.today;
  }
  current=days.find(r=>r.day===params.get('day'))||days[0];
  month=(current?.day||today).slice(0,7);
  view=params.get('view')||'overview';
  hour=null;
  project='';
  calendar();
  await archive();
  if(token!==revision) return;
  $('report').innerHTML='';
  if(!current) {
    $('breadcrumb').textContent='';
    document.title='日报中心 · Clawd Studio';
    $('report').innerHTML='<div class="blank">还没有日报。点击右上角「今日日报」，选择「Codex 总结今日」。</div>';
    return;
  }
  const detail=await get('/api/reports/'+current.day);
  if(token!==revision) return;
  data=detail;
  render();
  window.scrollTo(0,0);
}
function navigate(target) {
  history.pushState(null,'',target);
  if(matchMedia('(max-width:840px)').matches) document.body.classList.remove('toggle');
  load().catch(error);
}
function menu(open) {
  $('actions').hidden=!open;
  $('generate').setAttribute('aria-expanded',String(open));
}
function error(e) {
  notice(e.message||'本机服务连接失败，请稍后刷新。');
}
async function watch(job) {
  busy=true;
  $('generate').disabled=true;
  try {
    while(job.busy) {
      notice(job.message);
      await new Promise(resolve=>setTimeout(resolve,1800));
      job=await get('/api/report-status');
    }
    notice(job.message);
    if(job.ok) {
      history.pushState(null,'',url(today,'overview'));
      await load(true);
    }
  } finally {
    busy=false;
    $('generate').disabled=false;
  }
}
async function generate(action) {
  if(busy) return;
  const confirmText=action==='recap'?'将今天的会话片段和待办交给 Codex，生成或覆盖今天的日报？':'允许 AGY 读取今天的 HTML 日报、联网检索并更新原版日报？';
  if(!confirm(confirmText)) return;
  const result=await get('/api/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:'{"autoOpen":false}'});
  await watch({busy:true,message:result.message});
}
document.addEventListener('click',e=>{
  if(matchMedia('(max-width:840px)').matches&&document.body.classList.contains('toggle')&&!e.target.closest('aside')) {
    document.body.classList.remove('toggle');
    return;
  }
  const el=e.target.closest('button,a');
  const action=el?.dataset.act;
  menu(action==='actions'&&$('actions').hidden);
  if(!el) return;
  if(el.hasAttribute('data-link')&&!e.metaKey&&!e.ctrlKey&&!e.shiftKey) {
    e.preventDefault();
    navigate(el.href);
  }
  if(el.dataset.day) navigate(url(el.dataset.day,view));
  if(el.dataset.hour) {
    hour=hour===Number(el.dataset.hour)?null:Number(el.dataset.hour);
    sessionList();
  }
  if(action==='menu') document.body.classList.toggle('toggle');
  if(action==='close') notice();
  if(action==='reload') { notice(); load(true).catch(error); }
  if(action==='print') window.print();
  if(action==='recap'||action==='polish') generate(action).catch(error);
  if(action==='next'||action==='prev') {
    const first=dateOf(month+'-01');
    first.setMonth(first.getMonth()+(action==='next'?1:-1));
    month=first.getFullYear()+'-'+pad(first.getMonth()+1);
    calendar();
  }
  if(action==='today') {
    if(days.some(d=>d.day===today)) navigate(url(today,'overview'));
    else {
      month=today.slice(0,7);
      calendar();
      notice('今天还没有记录，可以从右上角生成今日日报。');
      if(matchMedia('(max-width:840px)').matches) document.body.classList.remove('toggle');
    }
  }
});
$('q').addEventListener('input',()=>{
  clearTimeout(searchTimer);
  searchTimer=setTimeout(()=>archive().catch(error),180);
});
document.addEventListener('change',e=>{
  if(e.target.id==='project') { project=e.target.value; outputs(); }
});
document.addEventListener('keydown',e=>{
  if(e.key==='Escape') {
    menu(false);
    if(matchMedia('(max-width:840px)').matches) document.body.classList.remove('toggle');
  }
  if(e.key==='/'&&e.target!==$('q')&&!e.metaKey&&!e.ctrlKey) {
    e.preventDefault();
    document.body.classList.toggle('toggle',matchMedia('(max-width:840px)').matches);
    $('q').focus();
  }
});
window.addEventListener('popstate',()=>load().catch(error));
load(true).catch(error);
get('/api/report-status').then(job=>{if(job.busy) return watch(job);}).catch(error);
