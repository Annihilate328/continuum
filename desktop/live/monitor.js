'use strict';

const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[<>&"']/g, c => ({
  '<': '&lt;', '>': '&gt;', '&': '&amp;', '"': '&quot;', "'": '&#39;'
})[c]);
const {icon} = Visual;
const models = {'gpt-6.2-sol': 'GPT-6.2 Sol', 'gpt-6.3-astra': 'GPT-6.3 Astra'};
const label = id => esc(models[id] || id || '未指定');
const modelReport = (id, effort) => label(id) + (effort ? ' ' + esc(effort === 'high' ? 'High' : effort) : '');
const statusText = {
  running:'进行中', executing:'执行中', queued:'排队中', starting:'启动中', open:'待开始', pending:'待验收',
  reviewed:'待交付', checking:'待检查', blocked:'受阻', approval:'待确认', failed:'失败', unknown:'待核对',
  saved:'已保存', pass:'检查通过', revise:'需要修改', handoff:'交接中',
  cancelled:'已取消', stopped:'已停止', completed:'已完成', reported:'已回传', accepted:'已验收',
  active:'进行中', issued:'已分工', returned:'已交回', rejected:'已退回', planned:'已规划', paused:'已暂停'
};
const bucket = status => ['cancelled','stopped','accepted','completed','pass'].includes(status) ? 'done'
  : ['blocked','approval','unknown','failed','pending','rejected','reviewed','revise','saved'].includes(status) ? 'issue' : 'live';
const pill = status => `<span class="pill ${status === 'cancelled' ? '' : bucket(status)}">${esc(statusText[status] || status)}</span>`;
const date = iso => new Date(iso).toLocaleString('zh-CN', {month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
const empty = text => `<p class="empty">${esc(text)}</p>`;
const page = crypto.randomUUID();
const modes = {off:'关闭', notice:'仅提醒', ask:'交接前确认', auto:'授权内自动交接'};
const threadLink = (id, title) => /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(id)
  ? `<a href="codex://threads/${id}" title="${id}">${title} ↗</a>` : '';
const elapsed = job => {
  const ms = job.duration ?? ((['starting','running'].includes(job.status) ? Date.now() : Date.parse(job.updated)) - Date.parse(job.started));
  if (!Number.isFinite(ms) || ms < 0) return '';
  const s = Math.round(ms/1000);
  return (s >= 60 ? Math.floor(s/60)+' 分 ' : '') + s%60+' 秒';
};
let state, revision = 0, timer, gitRead, shown = '', busy = false, stopped = false;

async function request(path, body, options = {}) {
  const headers = {'X-Continuum-Page': page, 'X-Continuum-Hidden': document.hidden ? '1' : '0'};
  if (state) headers['X-Continuum'] = state.nonce;
  if (body) headers['Content-Type'] = 'application/json';
  const reply = await fetch('/api/' + path, {method:body ? 'POST' : 'GET', headers,
    body:body && JSON.stringify(body), cache:'no-store', ...options});
  const data = await reply.json();
  if (!reply.ok) throw Error(data.error || '无法核对本机记录，请刷新。');
  return data;
}

function gitLine(git) {
  if (git.state !== 'repository') return `<small title="${esc(git.message)}">${git.state === 'directory' ? '没有独立 Git 仓库' : 'Git 状态待核对'}</small>`;
  const changes = git.changed == null ? '工作区待核对' : git.changed ? git.changed+' 个文件有改动' : '工作区干净';
  const head = git.head || '暂无提交', branch = git.branch || '分离头指针';
  const tracking = git.tracking;
  const status = {same:'与本地跟踪记录一致', untracked:'未设置上游', unavailable:'缺少跟踪记录',
    unknown:'差异待核对', unborn:'暂无提交'}[tracking.state] || `领先 ${tracking.ahead} · 落后 ${tracking.behind}`;
  $('git').onclick = () => modal('本地 Git 版本', `<dl><dt>分支</dt><dd>${esc(branch)}</dd>
    <dt>提交</dt><dd>${esc(head)}<br>${esc(git.subject)}</dd>
    <dt>上游</dt><dd>${esc(git.upstream)} ${esc(status)}</dd>
    <dt>工作区</dt><dd>${esc(changes)}</dd></dl><p class="muted">仅比较本地记录，不访问远端。</p>`);
  return `<button title="查看本地 Git 版本与上游差异">${icon('code',16)}<strong>${esc(branch)}</strong>
    <code>${esc(head.slice(0,8))}</code><span>${esc(changes)}</span>${icon('chevron',14)}</button>`;
}

// Selecting another task must not discard a pending read for the same project.
async function refreshGit(project, force) {
  const box = $('git');
  if (!gitRead || gitRead.project !== project) {
    box.onclick = null;
    box.replaceChildren();
  } else if (!force && Date.now() - gitRead.at < 60000) return;
  const current = {project, at:Date.now()};
  gitRead = current;
  if (!project) return;
  const git = await request('git?project=' + encodeURIComponent(project)).catch(() => ({message:'Git 状态待核对'}));
  if (current !== gitRead || stopped) return;
  box.onclick = null;
  box.innerHTML = gitLine(git);
}

function list() {
  if (!state) return;
  const key = $('find').value.trim().toLowerCase();
  const group = $('status').value;
  const current = state.tasks.filter(t => !t.history_of);
  const tasks = state.tasks.filter(t => (!t.history_of || key || state.detail?.id === t.id)
    && (!group || bucket(t.status) === group)
    && (t.title + ' ' + t.id + ' ' + (t.headline || '')).toLowerCase().includes(key));
  $('count').textContent = tasks.length;
  update('totals', [['live','进行中'],['issue','待处理'],['done','已结束']].map(([k,v]) =>
    `<button data-filter="${k}" aria-pressed="${k === group}">${v}<b>${current.filter(t => bucket(t.status) === k).length}</b></button>`).join(''));
  const html = tasks.map(t => {
    const activity = t.history_of ? '历史尝试' : t.edition ? `版本 ${esc(t.edition)} · ${t.returned ? '已交付' : '已保存'}` :
      t.working ? esc(t.working) : t.active ? t.active+' 个回合执行中' : t.jobs ? t.jobs+' 个回合' :
      t.assignments ? t.assignments+' 项分工' : '';
    return `<button class="task" data-task="${esc(t.id)}" aria-current="${state.detail?.id === t.id}">
      <span class="bar">${pill(t.status)}<time>${date(t.updated)}</time></span>
      <strong title="${esc(t.title)}">${esc(t.headline || t.title)}</strong>
      <span class="bar"><code>${esc(t.id)}</code><span>${activity}</span></span></button>`;
  }).join('');
  update('list', html || empty(state.linkError ? '关联记录暂不可用。' : state.tasks.length ? '没有符合条件的任务。' : '项目还没有任务。'));
  showDetail(tasks);
}

function update(id, html) {
  const box = $(id);
  if (box.rendered === html) return;
  const {task,filter} = box.contains(document.activeElement) ? document.activeElement.dataset : {};
  box.innerHTML = html;
  box.rendered = html;
  if (task || filter) [...box.children].find(el => task ? el.dataset.task === task : el.dataset.filter === filter)?.focus({preventScroll:true});
}

function jobLine(job, open=false) {
  const actual = job.actual ? modelReport(job.actual, job.effort) : '暂无宿主回执';
  const tokens = n => n == null ? '待核对' : n.toLocaleString('zh-CN');
  return `<div class="line">实报 ${actual} <span>·</span> 请求 ${label(job.requested)}
    <details ${open ? 'open' : ''}><summary>用量</summary><small>非缓存 ${tokens(job.used)} · 缓存 ${tokens(job.cached)} tokens</small></details></div>`;
}

function testReport(check, prefix='') {
  const summary = check.runner
    ? `项目测试${check.passed ? '通过' : '未通过'} · 实跑 ${esc(check.tests)} 项`
    : check.passed ? '实际检查通过' : '实际检查未通过';
  return `<details class="report ${check.passed ? 'passed' : 'failed'}" ${check.passed || prefix ? '' : 'open'}>
    <summary>${icon(check.passed ? 'checked' : 'warning',17)} ${prefix}${summary}
    ${check.runner ? `<small>${esc(check.runner)} · ${(check.duration_ms/1000).toFixed(1)} 秒 · 退出码 ${esc(check.exit_code)}</small>` : ''}</summary>
    ${check.scope ? `<p>${esc(check.scope)}</p>` : ''}<pre>${esc(check.evidence)}</pre></details>`;
}

function detailMarkup(view) {
  const d = view.detail, folders = view.ledger && !view.readonly;
  if (view.linkError) return `<h2>暂时无法读取关联项目</h2>${empty(view.linkError)}`;
  if (!view.project) return `<h2>添加一个项目</h2>${empty('选择本机文件夹或关联已有记录，任务仍在原对话提出。')}
      ${folders ? '<button class="primary" data-add>添加项目</button>' : ''}`;
  if (!d) return empty('从原对话开始协作，进度和检查结果会回到这里。');
  const row = view.tasks.find(t => t.id === d.id);
  const source = d.draft_task ? `<button data-task="${esc(d.draft_task)}">查看未交付的原稿</button>`
    : d.parent?.task_id ? `<button data-task="${esc(d.parent.task_id)}">查看来源版本 ${esc(d.parent.edition)}</button>`
    : d.parent ? '<small>来源为项目中选定的文件</small>' : '';
  const body = [`<div class="bar detail-meta"><div class="row">${pill(row.status)}<code>${esc(d.id)}</code><time>更新于 ${date(row.updated)}</time></div>
    ${threadLink(d.owner || d.native, '回到原对话')}</div><h2>${esc(row.headline || row.title)}</h2>`];
  if (d.stop || d.manual) body.push(`<section class="hold">${icon('warning',18)}
    <div><strong>${d.manual ? '等待人工审核' : '任务已停止'}</strong>
    <p>${esc(d.stop)}</p>${d.manual ? '<p>请回到原对话说明调整意见。更改策略不会重启任务。</p>' : ''}</div></section>`);
  if (d.files) body.push(`<div class="delivery"><div class="bar"><strong>${icon('checked',17)} ${d.returned ? '原对话已交付' : '文件已保存'} · ${d.edition ? '版本 '+esc(d.edition) : '#'+esc(d.receipt)}</strong>
    ${folders ? `<button data-open>${icon('folder',16)}打开成果目录</button>` : ''}</div>
    <div class="actions">${d.files.map((v,i) => !folders ? esc(v) :
      `<button data-file="${i}" title="查看已核验的成果">${icon('file',16)}${esc(v)}</button>`).join(' ')}
    ${source}</div>
    ${d.owner && !d.returned ? '<p>尚未核实原对话最终答复。</p>' : ''}</div>`);
  else if (source) body.push(source);
  if (d.changes?.length) {
    const labels = {added:'新增', modified:'修改', omitted:'未带入新版'};
    const changes = d.changes.filter(item => item.change !== 'same');
    body.push(`<details class="fold"><summary>版本变化 · ${changes.length} 项</summary>
      ${changes.map(item => `<p>${labels[item.change]} · ${esc(item.name)}</p>`).join('')}</details>`);
  }
  if (d.verification) body.push(testReport(d.verification));
  if (d.graph || d.owner && d.jobs.length) body.push(MonitorGraph.markup());
  if (d.owner) body.push(`<div class="line">${d.lead.model ? '主控 ' + modelReport(d.lead.model, d.lead.effort) : '当前对话主持'}
    ${d.pinned ? ' · 已指定模型' : ''} · 已用 ${d.jobs.length} / ${d.limit} 个子回合</div>`);
  if (d.repair?.pause) {
    const r = d.repair;
    body.push(`<dl class="metrics">
      <div><dt>已返工</dt><dd>${esc(r.revisions)} <small>次</small></dd></div>
      <div><dt>返工失败</dt><dd>${esc(r.failures)} <small>/ ${esc(r.pause)} 次暂停</small></dd></div>
      <div><dt>独立评审</dt><dd>${r.max_audits ? esc(r.audits)+' <small>/ '+esc(r.max_audits)+' 次</small>' : '关闭'}</dd></div>
      <div><dt>未用子回合</dt><dd>${Math.max(0,d.limit-d.jobs.length)}</dd></div></dl>`);
    if (d.audit) body.push(`<p>独立评审 · ${esc(d.audit)}</p>`);
    if (d.history?.length) body.push(`<details class="fold"><summary>历次修改与未解决问题</summary>${d.history.map((h,i) =>
      `<p><strong>第 ${i+1} 稿</strong> · ${esc(h.summary)}</p><p>${esc(h.issue)}</p>${h.audit ? '<p>评审 · '+esc(h.audit)+'</p>' : ''}`).join('')}</details>`);
  }
  if (d.handoffs?.length) body.push(`<details class="fold"><summary>主控交接 · ${d.handoffs.some(h => h.stage === 'accepted') ? '已接管' : '待接管'}</summary>
    ${d.handoffs.map(h => `<p>${date(h.at)} · ${h.stage === 'frozen' ? `原主控停写 · 占用 ${(100*h.used/h.window).toFixed(1)}% · 阈值 ${esc(h.threshold)}%` :
    h.stage === 'accepted' ? threadLink(h.owner,'新主控已接管') : '接管结果已核对'}${h.remaining != null ? ' · 余 '+esc(h.remaining)+' 个子回合' : ''}</p>`).join('')}
    ${d.returned && d.handoffs.at(-1).target ? threadLink(d.handoffs.at(-1).target,'在接管对话继续修改') : ''}</details>`);
  if (d.feedback || d.before) body.push(`<details class="fold"><summary>返工依据与上次检查</summary>
    ${d.before ? testReport(d.before, '上一稿 · ') : ''}<p class="copy">${esc(d.feedback)}</p></details>`);
  if (d.history_of) body.push(`<button data-task="${esc(d.history_of)}">返回已交付任务</button>`);
  if (d.attempts?.length) body.push(`<details class="fold"><summary>历史尝试 · ${d.attempts.length}</summary>${d.attempts.map(a =>
    `<p>${date(a.updated)} · ${a.jobs} 个回合 · 未交付</p><p>${esc(a.reason)}</p>
    <button data-task="${esc(a.id)}">查看检查记录</button>`).join('')}</details>`);
  if (d.assignments.length) body.push('<h3>对话分工</h3>' + d.assignments.map(a =>
    `<div class="note"><div class="bar"><strong>${esc(a.title)}</strong>${pill(a.status)}</div>
      <p>登记模型 ${label(a.model)} ${esc(a.reasoning)}</p></div>`).join(''));
  if (d.jobs.length) body.push(`<details class="fold" ${row.active && !d.graph ? 'open' : ''}><summary>全部执行记录 · ${d.jobs.length} 个回合</summary><ol class="timeline">` +
    d.jobs.map(j => `<li><div class="row"><strong>${esc(j.title)}</strong>
      ${pill(j.verdict || j.status)}<time>${date(j.updated)} · ${elapsed(j)}</time></div>${jobLine(j)}
      <p>${esc(j.summary || j.progress)}</p></li>`).join('') + '</ol></details>');
  if (!d.jobs.length && !d.assignments.length && !d.graph) body.push(empty('这条任务尚无 Agent 执行记录。'));
  const goal = d.goal || row.title;
  if (d.goal || goal !== row.headline) body.push(`<details class="fold"><summary>${d.goal ? '原始要求' : '完整任务名'}</summary>
    <p class="copy">${esc(goal)}</p></details>`);
  return body.join('');
}

function render() {
  const project = choice();
  $('project').textContent = project ? project.name : '尚无项目';
  $('path').textContent = project ? project.root : '可以先添加目录，也可以直接在原对话里开始。';
  $('path').title = project?.root || '';
  $('linked').hidden = !project?.linked;
  const ledger = project?.linked ? project.ledger : state.ledger;
  $('ledger').textContent = (project?.linked ? '只读记录库' : '本机记录库') + (ledger ? ' · ' + ledger : '');
  $('ledger').title = ledger || '';
  $('add').disabled = state.readonly || !state.ledger;
  $('overview').hidden = !project || !!state.linkError;
  $('context').hidden = !state.policy;
  $('editRepair').hidden = !state.repair;
  if (project && state.policy) {
    const c = state.context, pref = state.policy.context;
    const usage = c?.window ? `<progress value="${Number(c.used)}" max="${Number(c.window)}"></progress>上次采样 ${(100*c.used/c.window).toFixed(1)}% · ` : '';
    const strategy = {off:'自动交接未开启',notice:'仅提醒 '+pref.warn+'%',ask:'交接前确认 '+pref.at+'%',auto:'自动交接 '+pref.at+'%'};
    $('context').innerHTML = `${icon('context',16)}${usage}${esc(strategy[pref.mode])}`;
    $('context').title = '上下文与主控交接' + (c?.window ? ' · 上次采样 '+date(c.at) : '');
    $('context').disabled = false;
  }
  update('owner',threadLink(state.owner,'当前主对话'));
  update('projects', state.projects.map(p => `<div class="project-item" data-current="${p === project}">
    <button data-project="${esc(p.id)}" aria-current="${p === project}" title="${esc(p.root)}">
      ${icon(p.linked ? 'database' : 'folder',17)}<span>${esc(p.name)}${p.status === 'paused' ? ' · 暂停' : ''}</span></button>
    <button class="more" data-settings="${esc(p.id)}" aria-label="${esc(p.name)} 项目设置" title="项目设置" aria-haspopup="menu" aria-expanded="false">${icon('more',18)}</button>
    </div>`).join(''));
  $('models').disabled = !state.preference;
  $('stop').disabled = false;
  $('bin').disabled = state.readonly;
  const binLabel = '回收站 · ' + state.trash.length;
  $('bin').setAttribute('aria-label', binLabel);
  $('bin').innerHTML = icon('archive') + '<span>' + binLabel + '</span>';
  list();
}

function showDetail(tasks) {
  const selected = tasks.find(t => t.id === state.detail?.id);
  const hint = state.detail && !selected ? (tasks.length ? '选择一条筛选结果查看详情。' : '调整筛选条件后再查看任务。') : '';
  const key = JSON.stringify([state.project, state.readonly, state.linkError, hint || state.detail, selected]);
  if (key === shown || $('screen').open) return;
  const pane = $('detail'), same = pane.dataset.task === selected?.id && pane.dataset.project === state.project;
  const open = same ? [...pane.querySelectorAll('details.fold')].map(el => el.open) : [];
  const html = hint ? empty(hint) : detailMarkup(state);
  if (pane.rendered !== html || !same) {
    if (!same) pane.scrollTop = 0;
    update('detail', html);
    pane.querySelectorAll('details.fold').forEach((el,i) => { if (i < open.length) el.open = open[i]; });
    MonitorGraph.attach(state.detail);
  }
  pane.dataset.project = state.project || '';
  pane.dataset.task = selected?.id || '';
  shown = key;
}

async function refresh(project = state?.project, task = state?.detail?.id, force = false) {
  if (stopped) return;
  const id = ++revision;
  clearTimeout(timer);
  const params = new URLSearchParams();
  if (project) params.set('project', project);
  if (task) params.set('task', task);
  try {
    const next = await request('observe?' + params);
    if (id !== revision) return;
    const changed = state?.project !== next.project || state?.nonce !== next.nonce;
    if (state?.project !== next.project) {
      $('find').value = $('status').value = '';
      $('list').scrollTop = 0;
    }
    state = next;
    render();
    if (changed) {
      closeOptions();
      const current = $('projects').querySelector('[aria-current=true]');
      if (current && matchMedia('(max-width:1080px)').matches) {
        $('projects').scrollLeft = current.parentNode.offsetLeft - $('projects').offsetLeft;
      }
    }
    if (changed || force) revealSelection();
    const selection = new URLSearchParams();
    if (state.project) selection.set('p', state.project);
    if (state.detail) selection.set('t', state.detail.id);
    const hash = state.project ? '#task?' + selection : '';
    if (location.hash !== hash) history.replaceState(null, '', location.pathname + location.search + hash);
    $('sync').textContent = state.paused ? '已暂停新分工' : '本机 · ' + new Date().toLocaleTimeString('zh-CN', {hour12:false});
    $('sync').classList.toggle('online', !state.paused);
    $('notice').hidden = Boolean(state.ledger);
    if (!state.ledger) $('notice').textContent = '本机查看服务仍在运行旧版。空闲时重启服务，即可添加项目、设置交接并查看成果。';
    refreshGit(state.project, changed || force);
  } catch (error) {
    if (id !== revision) return;
    $('sync').textContent = '暂未同步';
    $('sync').classList.remove('online');
    $('notice').textContent = '读取暂停，已保留上次结果。' + error.message;
    $('notice').hidden = false;
  } finally {
    if (id === revision) timer = setTimeout(() => refresh(), document.hidden ? 60000 : 6000);
  }
}

function revealSelection() {
  const box = $('list'), selected = box.querySelector('[aria-current=true]');
  if (!selected || document.activeElement?.matches('input')) return;
  if (selected.offsetTop < box.scrollTop || selected.offsetTop + selected.offsetHeight > box.scrollTop + box.clientHeight)
    box.scrollTop = selected.offsetTop - 6;
}
new ResizeObserver(revealSelection).observe($('list'));

function modal(title, body) {
  $('modalTitle').textContent = title;
  $('content').innerHTML = body;
  $('error').hidden = true;
  if (!$('modal').open) $('modal').showModal();
  $('modal').scrollTop = 0;
}

async function act(action) {
  if (busy) return;
  busy = true;
  $('error').hidden = true;
  try { await action(); }
  catch (e) {
    if (!$('modal').open) modal('未完成操作', '');
    $('error').textContent = e.message; $('error').hidden = false;
  }
  finally { busy = false; }
}

function choice(view=state) { return view.projects.find(p => p.id === view.project); }

const identity = p => ({project_id:p.id, created_at:p.created_at});
const folderAction = cmd => request('project-records', cmd);
const openFolder = (p, receipt=0) => act(() => folderAction({action:'open', ...identity(p), receipt}));

function addProject() {
  modal('添加项目', `<label class="field">本机项目文件夹<input id="root" placeholder="粘贴完整路径" autocomplete="off"></label>
    <button data-choose="root">选择项目文件夹…</button>
    <label class="field">显示名称<input id="alias" maxlength="100" placeholder="默认使用文件夹名"></label>
    <label class="check"><input type="checkbox" id="link">关联另一套 Continuum 的项目记录（只读）</label>
    <div id="linkFields" hidden>
      <label class="field">对应的程序文件夹<input id="runtime" placeholder="含 records/live/control.db 的目录" autocomplete="off"></label>
      <button data-choose="runtime">选择程序文件夹…</button>
      <p class="muted">只读取与项目目录匹配的记录和对应的已验收文件。不会复制记录或更改原来的设置。</p>
    </div>
    <p id="localHelp">可选空目录或已有项目。仅登记路径，任务从原对话发起。</p>
    <div class="actions"><button id="register" class="primary">添加项目</button></div>`);
  $('link').onchange = () => {
    const linked = $('link').checked;
    $('linkFields').hidden = !linked;
    $('localHelp').hidden = linked;
    $('register').textContent = linked ? '只读关联' : '添加项目';
  };
  $('content').querySelectorAll('[data-choose]').forEach(button => {
    button.onclick = () => act(async () => {
      const root = $(button.dataset.choose), result = await folderAction({action:'choose'});
      if (result?.root && root.isConnected) root.value = result.root;
    });
  });
  $('register').onclick = () => act(async () => {
    const action = $('link').checked ? {action:'link', runtime:$('runtime').value} : {action:'add'};
    const {project} = await folderAction({...action, root:$('root').value, name:$('alias').value});
    $('modal').close();
    await refresh(project, null, true);
  });
}

function contextSettings(view=state) {
  const p = choice(view), {context, revision} = view.policy, c = view.context;
  const last = c?.window ? `${date(c.at)} · ${(100*c.used/c.window).toFixed(1)}% · ${Number(c.used).toLocaleString()} / ${Number(c.window).toLocaleString()}
    <br><small>任务 ${esc(c.task)} · 当次阈值 ${esc(c.threshold)}% · 历史读数</small>` : '目前没有采样记录。';
  modal('上下文与主控交接', `<p>${esc(p.name)} · 最近采样</p><p>${last}</p>
    <label>交接策略<select id="mode">${Object.entries(modes).map(([k,v]) =>
      `<option value="${k}" ${context.mode === k ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
    <label>提醒阈值 (%)<input type="number" min="1" max="100" id="warn" value="${context.warn}"></label>
    <label>交接阈值 (%)<input type="number" min="1" max="100" id="at" value="${context.at}"></label>
    <p>按协作阶段检查，临近交付时直接完成。允许交接时沿用主控模型，保留已有成果和剩余回合。</p>
    <p class="muted">仅设置后续协作偏好。实际采样和同项目建聊分别在对话中授权。不会修改桌面 Hook。</p>
    <div class="actions"><button id="saveContext" class="primary">保存偏好</button></div>`);
  lockSettings(view);
  if (!$('saveContext')) return;
  $('saveContext').onclick = () => act(async () => {
    await request('agent-models', {...identity(p), revision,
      context:{mode:$('mode').value, warn:Number($('warn').value), at:Number($('at').value)}});
    $('modal').close();
    await refresh();
  });
}

function lockSettings(view) {
  if (!view.readonly && !choice(view).linked) return;
  $('content').querySelectorAll('input,select').forEach(control => { control.disabled = true; });
  $('content').querySelector('.actions').innerHTML = '<p>仅供查看。请在原记录库中更改设置。</p>';
}

function settings(view=state) {
  const project = choice(view), pref = view.preference;
  modal('Agent 模型', `<p><strong>${esc(project.name)}</strong> · 下一次对话协作</p>
    <p>本次正在运行的任务保持原模型。已有对话的主控由宿主决定。用户单独指定的模型优先。</p>` +
    Object.entries(view.roles).map(([role, title]) => `<label>${esc(title)}
      <select data-role="${esc(role)}">${view.channels.map(model =>
        `<option value="${esc(model)}" ${model === pref.models[role] ? 'selected' : ''}>${label(model)} High</option>`
      ).join('')}</select></label>`).join('') + `<p class="muted">偏好不代表套餐可用。任务详情按宿主回执显示实际模型。</p>
      <div class="actions"><button class="primary" id="saveModels">保存偏好</button></div>`);
  lockSettings(view);
  if (!$('saveModels')) return;
  $('saveModels').onclick = () => act(async () => {
    const next = Object.fromEntries([...$('content').querySelectorAll('select')].map(s => [s.dataset.role, s.value]));
    await request('agent-models', {project_id:project.id, created_at:project.created_at, revision:pref.revision, models:next});
    $('modal').close();
    await refresh();
  });
}

function repairSettings(view) {
  const p = choice(view), pref = view.repair;
  const titles = {checks:'每回合自检上限', turns:'子回合总预算', minutes:'时限（分钟，0 不限）',
    after:'连续失败几次后评审', audits:'评审上限（0 关闭）', pause:'累计失败几次后暂停'};
  const number = key => {
    const [min,max] = pref.ranges[key];
    return `<label>${titles[key]}<input type="number" required name="${key}" min="${min}" max="${max}"></label>`;
  };
  modal('自主执行与纠错', `<div class="repair-scope">
    <label>设置范围<select id="repairScope"><option value="project">当前项目 · ${esc(p.name)}</option><option value="global">全局默认</option></select></label>
    <label class="check" id="inheritRow"><input type="checkbox" id="inheritRepair">继承全局策略</label></div>
    <form id="repairForm"><div class="repair-body">
    <fieldset id="repairFields">
      <section><h3>执行预算</h3>${number('checks')}${number('turns')}${number('minutes')}</section>
      <section><h3>返工失败处理</h3>${number('after')}${number('pause')}${number('audits')}</section>
      <label class="field">独立评审方式<select name="mode"><option value="auto">自动选择</option>
        <option value="agent">附检查报告</option><option value="blind">独立分析，不附结论</option></select></label>
      <label class="field">评审模型<select name="model"><option value="review">沿用独立验收模型</option>
        ${view.channels.map(m=>`<option value="${esc(m)}">${label(m)} High</option>`).join('')}</select></label>
      <label class="check"><input name="early" type="checkbox">重复提交失败稿时提前评审，无评审余量则暂停</label>
    </fieldset>
    <p id="repairHint" role="status"></p>
    <p class="muted" id="repairApplies"></p></div>
    <div class="actions"><button type="button" id="resetRepair">恢复推荐值</button><button type="submit" class="primary">保存策略</button></div>
    </form>`);
  const form = $('repairForm'), scope = $('repairScope'), inherit = $('inheritRepair');
  const control = k => form.elements.namedItem(k);
  const drafts = {project:pref.repair, global:pref.shared};
  const values = () => Object.fromEntries(Object.keys(pref.defaults).map(k =>
    [k, k === 'early' ? control(k).checked : control(k).value]));
  let current;
  function update() {
    const linked = current === 'project' && inherit.checked;
    $('repairFields').disabled = linked;
    const n = k => Number(control(k).value);
    const budget = 3 + 2*n('pause') + Math.min(n('audits'), Math.max(0,n('pause')-1));
    const bad = n('audits') > 0 && n('after') >= n('pause');
    control('after').setCustomValidity(bad ? '请将评审阈值设在人工暂停之前。' : '');
    if (!n('audits') && !control('after').validity.valid) control('after').value = pref.defaults.after;
    for (const k of ['after','mode','model']) control(k).disabled = !n('audits');
    const invalid = Object.keys(titles).some(k => !control(k).validity.valid);
    $('repairHint').classList.toggle('warning', invalid || budget > n('turns'));
    $('repairHint').textContent = bad ? '评审阈值需小于人工暂停阈值。' : invalid ? '请按字段范围填写整数。' :
      `每稿测试一次、最后验收一次，预计最多需 ${budget} 个子回合。预算 ${n('turns')} 个${budget > n('turns') ? '，可能提前用尽。' : '。'}`;
    $('repairApplies').textContent = (current === 'global' ? '适用于继承全局策略的项目。' :
      linked ? '取消继承后可单独调整本项目。' : '仅适用于当前项目。') + '保存只影响新任务，不增加权限或恢复已暂停的任务。';
  }
  function fill(values) {
    for (const [k,v] of Object.entries(values)) control(k)[k === 'early' ? 'checked' : 'value'] = v;
    update();
  }
  inherit.checked = pref.inherited;
  scope.onchange = inherit.onchange = () => {
    if (current && !$('repairFields').disabled) drafts[current] = values();
    current = scope.value;
    $('inheritRow').hidden = current === 'global';
    fill(current === 'project' && inherit.checked ? pref.shared : drafts[current]);
  };
  form.oninput = update;
  scope.onchange();
  if (view.readonly || p.linked) return lockSettings(view);
  $('resetRepair').onclick = () => {
    if (current === 'project') inherit.checked = false;
    fill(pref.defaults);
  };
  form.onsubmit = e => {
    e.preventDefault();
    const repair = current === 'project' && inherit.checked ? null : values();
    if (repair) for (const key of Object.keys(titles)) repair[key] = Number(repair[key]);
    act(async () => {
      await request('agent-models', {...identity(p), revision:pref.revision, scope:scope.value, repair});
      $('modal').close();
      await refresh();
    });
  };
}

const operations = {trash:'移入回收站', restore:'恢复项目', purge:'永久清除记录'};
function confirmChange(p, operation) {
  const cmd = {project_id:p.id, version:p.version, operation};
  return act(async () => {
    const preview = await request('project-records', {...cmd, action:'preview'});
    const purge = operation === 'purge';
    modal(operations[operation], `<p><strong>${esc(preview.name)}</strong></p><p class="muted">${esc(preview.root)}</p>
      <p>${preview.counts.tasks} 项任务 · ${preview.counts.jobs} 个回合 · ${preview.counts.versions} 份已存版本</p>
      <p>仅处理本机管理记录，保留项目目录、成果文件、对话和独立备份。</p>
      ${purge ? `<p>清除后不能从回收站恢复。请输入完整项目编号 <code>${esc(p.id)}</code></p>
        <input id="typed" aria-label="完整项目编号" autocomplete="off">` : ''}
      <div class="actions"><button id="cancel">取消</button>
      <button id="confirm" class="${operation === 'restore' ? 'primary' : 'danger'}">${operations[operation]}</button></div>`);
    $('cancel').onclick = () => $('modal').close();
    if (purge) {
      $('confirm').disabled = true;
      $('typed').oninput = () => { $('confirm').disabled = $('typed').value !== p.id; };
    }
    $('confirm').onclick = () => act(async () => {
      await request('project-records', {...cmd, action:'confirm', ticket:preview.ticket, typed:purge ? $('typed').value : ''});
      $('modal').close();
      if (operation === 'restore') await refresh(p.id,null,true);
      else if (state.project === p.id) await refresh(null,null,true);
      else await refresh();
    });
  });
}

$('add').onclick = addProject;
$('context').onclick = () => contextSettings();
$('detail').onclick = event => {
  const button = event.target.closest('button');
  if (!button) return;
  const {task,add,open,file} = button.dataset, p = choice();
  if (add != null) return addProject();
  if (task) {
    $('find').value = $('status').value = '';
    return openTask(state.project, task, true);
  }
  const receipt = state.detail?.receipt;
  if (open != null) return openFolder(p, receipt);
  if (file != null) act(async () => {
    const data = await folderAction({action:'view',...identity(p),receipt,index:Number(file)});
    modal(data.name, `${data.png ? `<img src="data:image/png;base64,${esc(data.png)}" alt="已验收的静态预览">` : ''}
      <p>${esc(data.note || '查看已核对的文件内容，不执行脚本。')}</p>
      <details ${data.png ? '' : 'open'}><summary>文件正文</summary><pre>${esc(data.text)}</pre></details>
      <div class="actions"><button id="location">打开成果目录</button></div>`);
    $('location').onclick = () => openFolder(p, receipt);
  });
};
document.querySelectorAll('[data-icon]').forEach(el => el.insertAdjacentHTML('afterbegin', icon(el.dataset.icon)));
let trigger;
function closeOptions(focus=false) {
  if (!trigger) return;
  $('options').hidden = true;
  trigger.setAttribute('aria-expanded','false');
  if (focus) trigger.focus({preventScroll:true});
  trigger = null;
}
function projectOptions(button) {
  const same = trigger === button;
  closeOptions();
  if (same) return;
  const p = state.projects.find(item => item.id === button.dataset.settings);
  if (!p) return;
  trigger = button;
  trigger.setAttribute('aria-expanded','true');
  const menu = $('options');
  const actions = [
    ['openFolder','folder','打开目录'], ['copyPath','file','复制路径'], ['rename','edit','重命名'],
    ['agents','sliders','Agent 模型'], ['repair','sliders','自主执行与纠错'], ['handoff','context','上下文与交接'],
    p.linked ? ['unlink','close','取消只读关联'] : ['trash','archive','移入回收站']
  ];
  menu.innerHTML = `<strong title="${esc(p.root)}">${esc(p.name)}${p.linked ? ' · 只读' : ''}</strong>` +
    actions.map(([key,glyph,title]) => `<button role="menuitem" data-command="${key}" ${state.readonly && !['agents','repair','handoff','copyPath'].includes(key) ? 'disabled' : ''}>${icon(glyph,16)}${title}</button>`).join('');
  menu.hidden = false;
  const rect = button.getBoundingClientRect();
  menu.style.left = Math.min(innerWidth - menu.offsetWidth - 10, Math.max(10,rect.right - 30))+'px';
  menu.style.top = Math.max(8,Math.min(innerHeight - menu.offsetHeight - 8,rect.bottom + 3))+'px';
  const entries = [...menu.querySelectorAll('button:enabled')];
  entries[0].focus({preventScroll:true});
  menu.onkeydown = e => {
    if (e.key === 'Escape') closeOptions(true);
    if (e.key === 'Tab') closeOptions(true);
    if (['ArrowDown','ArrowUp','Home','End'].includes(e.key)) {
      e.preventDefault();
      const i = entries.indexOf(document.activeElement) + (e.key === 'ArrowDown' ? 1 : -1);
      entries[e.key === 'Home' ? 0 : e.key === 'End' ? entries.length-1 : (i+entries.length)%entries.length].focus();
    }
  };
  menu.onclick = e => {
    const cmd = e.target.closest('[data-command]')?.dataset.command;
    if (!cmd) return;
    closeOptions(true);
    if (cmd === 'trash') return confirmChange(p,'trash');
    if (cmd === 'openFolder') return openFolder(p);
    if (cmd === 'copyPath') return act(async () => {
      await navigator.clipboard.writeText(p.root);
      $('sync').textContent = '已复制项目路径';
    });
    if (['agents','repair','handoff'].includes(cmd)) return act(async () => {
      const v = state.project === p.id ? state : await request('observe?project='+encodeURIComponent(p.id));
      if (v.project !== p.id || !v.policy || choice(v)?.created_at !== p.created_at) throw Error(v.linkError || '项目已变化，请刷新。');
      if (cmd === 'agents') settings(v);
      else if (cmd === 'repair') repairSettings(v);
      else contextSettings(v);
    });
    if (cmd === 'unlink') {
      modal('取消只读关联', `<p>从列表移除 ${esc(p.name)} 的关联。原记录库、项目文件和对话均保留，可随时重新关联。</p>
        <div class="actions"><button id="detach" class="danger">取消关联</button></div>`);
      $('detach').onclick = () => act(async () => {
        await folderAction({action:'unlink',...identity(p)});
        $('modal').close();
        await refresh(state.project === p.id ? null : state.project, state.project === p.id ? null : state.detail?.id, true);
      });
      return;
    }
    modal('重命名项目', `<p class="muted">${esc(p.root)}</p>
      <label class="field">显示名称<input id="alias" value="${esc(p.name)}" maxlength="100"></label>
      <div class="actions"><button class="primary" id="rename">保存名称</button></div>`);
    $('alias').select();
    $('rename').onclick = () => act(async () => {
      await folderAction({action:p.linked ? 'rename-link' : 'rename',...identity(p),previous:p.name,name:$('alias').value});
      $('modal').close();
      await refresh();
    });
  };
}
$('projects').onclick = event => {
  const opt = event.target.closest('[data-settings]');
  if (opt) return projectOptions(opt);
  const btn = event.target.closest('[data-project]');
  if (btn && btn.dataset.project !== state.project) refresh(btn.dataset.project, null, true);
};
document.addEventListener('pointerdown', e => {
  if (!$('options').contains(e.target) && !trigger?.contains(e.target)) closeOptions();
});
$('projects').onscroll = () => closeOptions();
window.addEventListener('resize', () => closeOptions());

$('toggleRail').onclick = () => {
  const hidden = document.body.classList.toggle('collapsed'), btn = $('toggleRail');
  btn.setAttribute('aria-expanded',String(!hidden));
  btn.setAttribute('aria-label',btn.title = hidden ? '展开项目栏' : '收起项目栏');
};

function splitter(handle, pane, property, low, max) {
  let start;
  const resize = w => document.body.style.setProperty(property,Math.max(low,Math.min(max(),w))+'px');
  handle.onpointerdown = e => {
    if (e.button || !e.isPrimary) return;
    start = {x:e.clientX,width:pane.offsetWidth};
    handle.setPointerCapture(e.pointerId);
  };
  handle.onpointermove = e => {
    if (start && handle.hasPointerCapture(e.pointerId)) resize(start.width+e.clientX-start.x);
  };
  handle.onlostpointercapture = () => { start = null; };
  handle.ondblclick = () => document.body.style.removeProperty(property);
  handle.onkeydown = e => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault();
      resize(pane.offsetWidth+(e.key === 'ArrowRight' ? 16 : -16));
    } else if (e.key === 'Home') handle.ondblclick();
  };
  new ResizeObserver(() => {
    if (!pane.offsetWidth || !handle.offsetWidth) return;
    handle.setAttribute('aria-valuemin',low);
    handle.setAttribute('aria-valuemax',max());
    handle.setAttribute('aria-valuenow',pane.offsetWidth);
  }).observe(pane);
}
splitter($('railSize'),$('rail'),'--rail',168,()=>Math.min(330,Math.floor(innerWidth*.26)));
splitter($('taskSize'),$('tasks'),'--list',242,()=>Math.floor($('tasks').parentNode.clientWidth*.44));
$('totals').onclick = e => {
  const group = e.target.closest('[data-filter]')?.dataset.filter;
  if (!group) return;
  $('status').value = $('status').value === group ? '' : group;
  list();
};
$('screen').onclose = () => list();
async function openTask(project, task, force = false) {
  const clicked = document.activeElement?.matches('button');
  await refresh(project, task, force);
  const pane = $('detail');
  if (task && pane.dataset.task === task && (clicked || pane.querySelector('.chart')) && matchMedia('(max-width:780px)').matches) {
    if (clicked) pane.focus({preventScroll:true});
    pane.scrollIntoView();
  }
}
$('list').onclick = event => {
  const btn = event.target.closest('[data-task]');
  if (btn) openTask(state.project, btn.dataset.task);
};
$('find').oninput = $('status').onchange = list;
$('refresh').onclick = () => refresh(undefined, undefined, true);
$('close').onclick = () => $('modal').close();
$('models').onclick = () => settings();
$('editRepair').onclick = () => repairSettings(state);
$('stop').onclick = () => {
  modal('停止查看服务', '<p>仅在空闲时停止。不会取消正在进行的工作。再次打开可运行 start.cmd。</p>' +
    '<div class="actions"><button id="stopNow">确认停止</button></div>');
  $('stopNow').onclick = () => act(async () => {
    await request('local', {action:'stop',confirm:'idle-only'});
    stopped = true;
    ++revision;
    clearTimeout(timer);
    $('modal').close();
    $('sync').textContent = '服务已停止 · 本页仅保留上次结果';
    $('sync').classList.remove('online');
    document.querySelectorAll('button').forEach(btn => { btn.disabled = true; });
  });
};
$('bin').onclick = () => {
  const trash = state.trash;
  modal('回收站', trash.map((p,i) => `<div class="trash-item"><strong>${esc(p.name)}</strong>
    <p class="muted">${esc(p.root)}</p><div class="actions">
    <button data-i="${i}" data-op="restore">恢复项目</button>
    <button data-i="${i}" data-op="purge" class="danger">永久清除记录</button></div></div>`).join('') || empty('回收站为空。'));
  $('content').querySelectorAll('[data-op]').forEach(btn => {
    btn.onclick = () => confirmChange(trash[btn.dataset.i], btn.dataset.op);
  });
};
document.addEventListener('visibilitychange', () => refresh());
window.addEventListener('pagehide', () => {
  clearTimeout(timer);
  if (state) request('local', {action:'leave',page}, {keepalive:true}).catch(() => {});
});
function fromLink() {
  const params = new URLSearchParams(location.hash.split('?')[1]);
  return openTask(params.get('p'), params.get('t'), true);
}
window.addEventListener('hashchange', fromLink);
fromLink();
