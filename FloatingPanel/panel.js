(() => {
  const send = value => window.webkit.messageHandlers.panel.postMessage(value);
  const $ = selector => document.querySelector(selector);
  const shell = $('.shell');
  const style = document.createElement('style');
  style.textContent = `
    html, body { overflow:hidden; background:transparent; padding:0; margin:0; }
    .shell {--pomo:0px;--editor:0px;--message:0px;--offline:0px;
      --extra:calc(var(--pomo) + var(--editor) + var(--message) + var(--offline));
      background:radial-gradient(ellipse 70% 155px at 95% 0%,#fcf2c8,transparent),
                 radial-gradient(ellipse 66% 145px at 3% 100%,#f4e7db,transparent),#faf8f4;
      box-shadow:none; border-color:#e5dacb;
    }
    .shell:has(#pomo-box:not([style*="none"])) {--pomo:48px}
    .shell:has(.add-form:not([hidden])) {--editor:82px}
    .shell:has(#notice:not([hidden])) {--message:26px}
    .shell:has(#connection:not([hidden])) {--offline:26px}
    .top-bar {height:2px}
    .inner {padding:11px 13px 9px; gap:8px}
    .head {gap:5px; height:28px; white-space:nowrap}
    .brand {gap:6px; font-size:12px; letter-spacing:.07em; margin-right:auto}
    .tabs {padding:2px; gap:1px}
    .tab {padding:3px 8px; min-width:55px; font-size:11.5px; line-height:18px}
    .tab:not(.active) {font-weight:500}
    #fold {display:grid;place-items:center;border:none;border-radius:7px;color:#8d816f;
      background:transparent;width:18px;height:24px;padding:0;cursor:pointer}
    #fold:hover {background:#e8dcc6}
    #fold::after {content:'';width:6px;height:6px;border:solid currentColor;
      border-width:1.7px 1.7px 0 0;transform:translateY(2px) rotate(-45deg)}
    .folded #fold::after {transform:translateY(-2px) rotate(135deg)}
    .folded .inner > :not(.head) {display:none !important}
    #view-sessions,#todo-list {overflow-y:auto;overscroll-behavior:contain;padding:1px 0}
    #view-sessions {max-height:calc(var(--limit) - 113px - var(--extra))}
    #todo-list {max-height:calc(var(--limit) - 153px - var(--extra))}
    .card {flex:none; padding:8px 10px;gap:8px}
    .card.done .title {text-decoration:none}
    #todo-list .done .title {text-decoration:line-through}
    .title {font-size:13px;overflow-wrap:anywhere}
    #view-sessions .title {display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
    .meta {margin-top:4px;gap:5px;font-size:11px;overflow-wrap:anywhere}
    .meta .btn {opacity:0;pointer-events:none}
    .card:hover .btn,.card:focus-within .btn {pointer-events:auto}
    .card:hover .btn,.card:focus-within .btn {opacity:1}
    .chk {width:17px;height:17px}
    #view-todos {gap:6px !important}
    #view-todos > div:first-child {margin:4px 2px 0}
    .add-form {margin:0}
    .add-form[hidden],#notice[hidden] {display:none}
    input {min-width:0;user-select:text;-webkit-user-select:text}
    .actions {display:flex;justify-content:space-between;align-items:center;padding-top:6px}
    .actions .btn {font-size:12px;padding:5px 15px;color:#ba502e;font-weight:500}
    .actions .btn-primary {background:#c96543;color:white;font-weight:650}
    .btn:hover {filter:brightness(.94)}
    #notice {font-size:12px;text-align:center;color:#a94e2f}
    .muted {line-height:1.5}
  `;
  document.head.append(style);
  const limit = () => document.documentElement.style.setProperty('--limit', Math.min(680, screen.availHeight - 12) + 'px');
  limit();
  window.addEventListener('resize', limit);
  const fold = document.createElement('button');
  fold.id = 'fold';
  fold.title = '收起';
  fold.onclick = () => {
    const closed = shell.classList.toggle('folded');
    fold.title = closed ? '展开' : '收起';
    fold.setAttribute('aria-expanded', String(!closed));
  };
  $('.head').append(fold);
  const notice = document.createElement('div');
  notice.id = 'notice';
  notice.hidden = true;
  $('.head').after(notice);
  let noticeTimer;
  function hint(message) {
    notice.textContent = message;
    notice.hidden = false;
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => { notice.hidden = true }, 2600);
  }
  window.noReport = () => hint('今天还没有生成日报');
  const form = $('.add-form');
  const input = $('#inp-title');
  const actions = $('.actions');
  actions.innerHTML = '<button class="btn btn-primary" id="add">+ 添加任务</button><button class="btn btn-ghost" id="report">打开日报</button>';
  $('#report').onclick = () => send('report');
  function edit(visible) {
    form.hidden = !visible;
    $('#add').textContent = visible ? '收起输入框' : '+ 添加任务';
    if (visible) {
      setTab('todos');
      input.focus();
    }
  }
  edit(false);
  $('#add').onclick = () => edit(form.hidden || tab !== 'todos');
  const originalTab = setTab;
  setTab = name => {
    originalTab(name);
    shell.classList.remove('folded');
    fold.title = '收起';
    fold.setAttribute('aria-expanded','true');
    if (name === 'sessions') edit(false);
  };
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      if (!form.hidden) edit(false);
      else if (!shell.classList.contains('folded')) fold.click();
      else send('hide');
    }
  });
  // Keep the draft if the service is unavailable.
  form.onsubmit = async e => {
    e.preventDefault();
    const title = input.value.trim();
    if (!title || input.readOnly) return;
    input.readOnly = true;
    try {
      const response = await api('/api/todo/add', {title, prio:$('#inp-prio').value, is_daily:$('#inp-daily').checked});
      if (!response.ok) throw Error();
      form.reset();
      edit(false);
    } catch {
      hint('任务未保存，请检查本机面板服务');
    } finally { input.readOnly = false }
  };
  // The original refresh timer swallows errors. Flag stale data without clearing the list.
  const request = window.fetch.bind(window);
  const status = document.createElement('div');
  status.id = 'connection';
  status.style.cssText = 'color:#ae4b2a;font-size:12px;text-align:center';
  status.hidden = true;
  status.textContent = '本机面板已断开，正在重连…';
  notice.after(status);
  window.fetch = async (url, params) => {
    try {
      const res = await request(url, params);
      if (url === '/api/state') status.hidden = res.ok;
      return res;
    } catch (error) {
      if (url === '/api/state') status.hidden = false;
      throw error;
    }
  };
  const observer = new ResizeObserver(() => send(Math.ceil(shell.getBoundingClientRect().height)));
  observer.observe(shell);
  send(Math.ceil(shell.getBoundingClientRect().height));
})();
