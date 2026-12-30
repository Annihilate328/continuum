'use strict';

const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[<>&"']/g, c => ({
  '<': '&lt;', '>': '&gt;', '&': '&amp;', '"': '&quot;', "'": '&#39;'
})[c]);
const {icon} = Visual;
const models = {'gpt-6.2-sol': 'GPT-6.2 Sol', 'gpt-6.3-astra': 'GPT-6.3 Astra'};
const label = id => esc(Object.hasOwn(models,id) ? models[id] : id || '未指定');
const modelReport = (id, effort) => label(id) + (effort ? ' ' + esc(effort === 'high' ? 'High' : effort) : '');
const statusText = {
  running:'进行中', executing:'执行中', queued:'排队中', starting:'启动中', open:'待开始', pending:'待验收',
  reviewed:'待交付', checking:'待检查', blocked:'受阻', approval:'待确认', failed:'失败', unknown:'待核对',
  saved:'已保存', pass:'检查通过', revise:'需要修改', handoff:'交接中',
  cancelled:'已取消', stopped:'已停止', completed:'已完成', reported:'已回传', accepted:'已验收',
  active:'进行中', issued:'已分工', returned:'已交回', rejected:'已退回', planned:'已规划', paused:'已暂停'
};
const bucket = (status, attention) => ['cancelled','stopped','accepted','completed','pass'].includes(status) ? 'done'
  : attention || ['blocked','approval','unknown','failed','pending','rejected','reviewed','revise','saved'].includes(status) ? 'issue' : 'live';
const pill = status => `<span class="pill ${status === 'cancelled' ? '' : bucket(status)}">${esc(statusText[status] || status)}</span>`;
const date = iso => new Date(iso).toLocaleString('zh-CN', {month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
const empty = text => `<p class="empty">${esc(text)}</p>`;
let group = 'all', toastTimer;

function notify(text) {
  clearTimeout(toastTimer);
  $('toast').textContent = text;
  $('toast').hidden = false;
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 2600);
}
async function copy(value, title) {
  try { await navigator.clipboard.writeText(value); notify(title+'已复制'); }
  catch {
    modal('复制'+title, `<label class="field">请手动复制<input readonly id="copyValue" value="${esc(value)}"></label>`);
    $('copyValue').select();
  }
}
const modes = {off:'关闭', notice:'仅提醒', ask:'交接前确认', auto:'授权内自动交接'};
const threadLink = (id, title) => !state?.demo && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(id)
  ? `<a href="codex://threads/${id}" title="${id}">${title} ↗</a>` : '';
const elapsed = job => {
  const live = ['starting','running'].includes(job.status);
  const ms = job.duration ?? ((live ? Date.now() : Date.parse(job.updated)) - Date.parse(job.started));
  if (!Number.isFinite(ms) || ms < 0) return '时长未知';
  const source = job.duration != null ? (job.partial ? '部分回执' : '宿主耗时') : live ? '登记至今' : '登记至更新';
  const s = Math.round(ms/1000);
  return source+' '+(s >= 60 ? Math.floor(s/60)+' 分 ' : '') + s%60+' 秒';
};
let offline = false, state, revision = 0, timer, gitRead, shown = '', busy = false, stopped = false;

async function request(path, body, options = {}) {
  if (body && (offline || stopped)) throw Error('请先刷新并核实本机连接。');
  const headers = {};
  if (state) headers['X-Continuum'] = state.nonce;
  const linked = new URLSearchParams(location.hash.split('?')[1]).get('w');
  const workspace = state?.workspace || history.state?.workspace || linked;
  if (workspace && (!/^[0-9a-f]{64}$/.test(workspace) || (linked && workspace !== linked)))
    throw Error('任务链接属于其他工作区，请核实原入口。');
  if (workspace) headers['X-Continuum-Workspace'] = workspace;
  if (options.viewRevision) headers['X-Continuum-View'] = options.viewRevision;
  if (options.liveCursor) headers['X-Continuum-Live'] = options.liveCursor;
  if (body) headers['Content-Type'] = 'application/json';
  const reply = await fetch('/api/' + path, {method:body ? 'POST' : 'GET', headers,
    body:body && JSON.stringify(body), cache:'no-store', ...options});
  const data = await reply.json();
  if (reply.ok && path.startsWith('observe') && !data.unchanged)
    data.viewRevision = reply.headers.get('X-Continuum-View');
  if (workspace && (reply.status === 403 || (path.startsWith('observe') && reply.ok && data.workspace !== workspace)))
    throw Error('无法确认此工作区，请核对工作区和端口。');
  if (!reply.ok) throw Object.assign(Error(data.error || '无法核对本机记录，请刷新。'), {status:reply.status});
  return data;
}

const branchArt = `<svg viewBox="0 0 310 163" preserveAspectRatio="xMaxYMid slice" aria-hidden="true"><defs><linearGradient id="g"><stop stop-color="#f83866" stop-opacity="0"/><stop offset=".55" stop-color="#ff4778"/><stop offset="1" stop-color="#ed4267"/></linearGradient><pattern id="dots" width="14" height="14" patternUnits="userSpaceOnUse"><circle cx="7" cy="7" r=".8" fill="#fff" opacity=".18"/></pattern></defs><rect width="100%" height="100%" fill="url(#dots)"/><g fill="none" stroke-width="2.6"><path d="M76 127H153C205 127 177 53 230 53H324" stroke="url(#g)"/><path d="M100 91H240Q268 91 268 120T310 149M117 91Q145 91 145 62T188 33H310" stroke="#b1abce" opacity=".23"/><path d="M144 127H244Q281 127 281 90T320 53" stroke="#fe6683" opacity=".36"/></g><g fill="#242b40" stroke-width="2.5" stroke="#f55278"><circle cx="154" cy="127" r="5"/><circle cx="193" cy="88" r="5"/><circle cx="251" cy="53" r="7" fill="#fff"/><circle cx="251" cy="53" r="14" opacity=".2" fill="none"/></g></svg>`;
const hashButton = id => id ? `<button class="hash" data-hash="${esc(id)}" title="复制完整提交号 ${esc(id)}"><code>${esc(id.slice(0,7))}</code>${icon('file',14)}</button>` : '';
const delta = lines => lines ? `<span class="delta"><b>+${lines[0]}</b> <b>−${lines[1]}</b></span>` : '';
let checkingRemote = false;
const remoteTargets = git => Object.fromEntries((git.remotes || []).filter(r=>r.refreshable).map(r=>[r.name,r.fetch]));

function branchRows(git) {
  const {branches=[],remotes=[]} = git;
  const canCheck = remotes.some(r=>r.refreshable);
  const group = (title,rows,info='') => `<div class="refGroup"><h3>${esc(title)} <small>${info || rows.length}</small></h3>` +
    rows.map(r=>{
      const track = r.track?.replace('ahead ','领先 ').replace('behind ','落后 ').replace('gone','跟踪记录缺失');
      const label = r.local ? (r.upstream ? r.upstream+' · '+(track || '一致'):'未设置上游') : r.status || '本机跟踪记录';
      const name = `<strong>${icon('code',16)} ${esc(r.name)} ${r.current?'<em>当前</em>':''}</strong>`;
      return `<div class="entry ref" data-branch="${esc(r.name)}">
        ${r.ref ? `<button class="inspect" data-ref="${esc(r.ref)}" data-current="${r.current}" title="查看本机提交记录">
          ${name}<small>${r.at?date(r.at):''}　${esc(r.subject)}</small></button>` :
          `<div class="inspect">${name}<small>暂无本机跟踪记录</small></div>`}
        <span>${esc(label)}${r.other ? hashButton(r.other) : ''}
        <small>${r.current?'当前工作区':r.unique==null?'':r.unique?'有独有提交':'已包含在当前提交中'}</small></span>${r.other?'<small>本机</small>':''}${hashButton(r.id)}</div>`;
    }).join('')+'</div>';
  const local = branches.filter(b=>b.local), remote = branches.filter(b=>!b.local);
  const names = new Set([...remotes.map(r=>r.name).filter(Boolean), ...remote.map(b=>b.name.split('/')[0])]);
  const groups = [...names].sort().map(key=>{
    const config = remotes.find(r=>r.name===key), snap = config?.snapshot;
    const rows = remote.filter(b=>b.name.startsWith(key+'/'));
    const count = rows.length;
    let info = config?.refreshable ? '尚未查询' : '仅本机记录';
    if (snap?.at) {
      const tips = new Map(snap.branches.map(b=>[key+'/'+b.name,b.id]));
      info = `远端 ${tips.size} · 上次成功 ${date(snap.at)}`;
      rows.forEach((b,i)=>{
        const id = tips.get(b.name);
        rows[i] = {...b,status:!id?'仅本机跟踪':id===b.id?'与远端一致':'远端提交',other:id!==b.id && id};
        tips.delete(b.name);
      });
      for (const [name,id] of tips) rows.push({name,id,status:'仅远端'});
    }
    if (snap?.failed) info = `<em>查询失败，${snap.at?'保留上次结果':'请检查连接和访问权'}</em>${snap.at?' · '+info:''}`;
    return group('远程跟踪 · '+key,rows,`本机 ${count} · ${info} ${esc(config?.fetch)}`);
  }).join('');
  return `<div class="bar"><h2>分支</h2><div class="row"><label class="search">${icon('search',16)}<input id="branchSearch" type="search" placeholder="搜索分支" aria-label="搜索分支"></label>
    ${canCheck?`<button id="checkRemote" ${checkingRemote?'disabled':''}>${icon('restart',16)}${checkingRemote?'正在查询…':'刷新远端分支'}</button>`:''}</div></div>
    <p class="muted">${canCheck?'手动刷新会用已有 Git 身份查询 GitHub HTTPS 远端，不拉取代码。':remotes.length?'当前只显示本机记录。':'未配置远端。'}点击分支查看本机历史。</p>`+
    group('本地分支',local) + groups + (!branches.length && !groups ? empty('尚无分支记录') : '') +
    '<p id="noRef" hidden>没有匹配的分支。</p>';
}

function commitRows(git,ref) {
  const {branches=[], commits=[], offset=0}=git;
  const current=branches.find(b=>b.current);
  return `<div class="bar"><h2>提交记录</h2><select id="historyRef" aria-label="查看分支历史">
    <option value="">当前 · ${esc(current?.name || git.branch || '分离头指针')}</option>
    ${branches.filter(b=>!b.current).map(b=>`<option value="${esc(b.ref)}" ${ref===b.ref?'selected':''}>${b.local?'本地':'远程'} · ${esc(b.name)}</option>`).join('')}</select></div>
    <p class="muted">仅查看本地记录，不切换工作区。选择提交查看说明和文件变化。</p>
    ${commits.map(c=>`<div class="entry"><button class="inspect" data-commit="${esc(c.id)}"><strong>${esc(c.subject)}</strong>
    <small>${date(c.at)} ${branches.filter(b=>b.id===c.id).map(b=>`<em>${esc(b.name)}</em>`).join('')}</small></button>${hashButton(c.id)}</div>`).join('') || empty('暂无提交记录')}
    <div class="bar">${offset?`<button data-offset="${Math.max(0,offset-30)}">上一页</button>`:''}
    ${git.more?`<button data-offset="${offset+commits.length}">下一页</button>`:''}</div>`;
}

function gitLine(git, full, tab='work', ref='') {
  if (git.state !== 'repository') return empty(git.message || 'Git 状态待核对')+
    (ref ? '<button data-tab="history">回到当前分支</button>' : '');
  const {tracking:t,changed,counts:c,lines,commits=[],head,branch} = git;
  const relation = {untracked:'未设置上游', unavailable:'缺少跟踪记录',unknown:'差异待核对',unborn:'暂无提交'}[t.state] ||
    `领先 ${esc(t.ahead)}　落后 ${esc(t.behind)}`;
  const time = commits[0]?.at ? '最近提交 · '+date(commits[0].at) : '';
  const summary = `<div class="top"><article class="hero">${branchArt}
    <div class="bar"><strong>Git 版本</strong><small>${time}</small></div>
    <div class="row">${icon('code',24)}<h2>${esc(branch || '分离头指针')}</h2>${hashButton(head)}</div>
    <p>${esc(git.subject || (head ? '提交摘要暂不可用' : '尚无提交'))}</p>
    <button class="refs" data-tab="branches">${git.local ?? '—'} 个本地分支　${git.remote ?? '—'} 个远程跟踪分支 ${icon('right',15)}</button>
    <div class="foot">${t.state==='same' ? `<b>${icon('checked',16)}与本地跟踪记录一致</b>` : ''}
      <code>${esc(git.upstream)}</code>${relation}</div></article>
    <article class="panel work"><div class="bar"><h2>工作区</h2>
      ${!full && changed ? `<button class="go" data-tab="work" data-changes>查看改动 ${icon('right',15)}</button>` : ''}</div>
    <h3>${changed ?? '—'}<small>${changed == null ? '无法核对改动' : changed ? '个文件有改动' : '工作区干净'}</small></h3>
    ${lines ? `<div class="row">${delta(lines)}<small>已跟踪文本行</small></div>
      <meter min="0" max="${lines[0]+lines[1] || 1}" value="${lines[0]}" aria-label="新增行占比" ${lines[0]+lines[1] ? '' : 'hidden'}></meter>` : ''}
    ${c ? `<div class="bar"><small>未暂存 ${c.unstaged}</small><small>已暂存 ${c.staged}</small>
      <small>未跟踪 ${c.untracked}</small>${c.conflicts ? `<small>冲突 ${c.conflicts}</small>` : ''}</div>` : ''}</article></div>`;
  if (!full) return summary;
  const tabs = `<div class="tabs">${[['history','提交记录'],['branches','分支 · '+(git.local ?? '—')],['work','工作区 · '+(changed ?? '—')]].map(([key,title])=>
    `<button data-tab="${key}" aria-pressed="${key===tab}">${title}</button>`).join('')}</div>`;
  if (tab!=='work') return tabs+`<section class="panel pad">${tab==='branches'?branchRows(git):commitRows(git,ref)}</section>`;
  const rows = git.files?.map(f => {
    const [x,y] = f.status;
    const type = x==='?' ? '未跟踪' : f.conflict ? '冲突' : x===' ' ? '未暂存' : y===' ' ? '已暂存' : '部分暂存';
    const action = {M:'修改',D:'删除',A:'新增',R:'重命名',T:'类型变化'}[x===' '?y:x] || '';
    return `<div class="entry"><button class="inspect" data-file="${esc(f.token)}"><code>${f.original?esc(f.original)+' → ':''}${esc(f.name)}</code></button> <span>${delta(f.lines)} ${action} ${type}</span></div>`;
  }).join('');
  return tabs + `<section class="panel pad" id="changes"><div class="bar"><h2>工作区改动 · ${esc(branch || "分离头指针")}</h2>${delta(lines)}</div>
    <p>${c ? `已暂存 ${c.staged}　未暂存 ${c.unstaged}　未跟踪 ${c.untracked}${c.conflicts?'　冲突 '+c.conflicts:''}` : ''}</p>
    <p class="muted">${git.captured ? date(git.captured)+' · ' : ''}仅比较本地记录。部分暂存的文件在两组中分别计数。行数相对当前提交统计，不含二进制与未跟踪文件。</p>
    ${rows || empty(changed===0 ? '工作区干净' : '改动详情待核对。')}
    ${git.files?.length < changed ? `<small>仅列前 ${git.files.length} 个文件</small>` : ''}</section>
    `;
}

function gitQuery(project,full,ref,offset) {
  const args = new URLSearchParams({project});
  if (full) args.set('details','1');
  if (ref) args.set('ref',ref);
  if (offset) args.set('offset',offset);
  return 'git?'+args;
}

async function refreshGit(project, force, full=false, options={}) {
  const box = $('git');
  const {tab='history',ref='',offset=0}=options;
  const key = JSON.stringify([project,full,ref,offset]);
  const same = gitRead?.key===key;
  if (!same) box.replaceChildren();
  else if (!force && Date.now() - gitRead.at < 60000) {
    if (gitRead.tab===tab) return;
    // Tabs share the same snapshot, including an in-flight request.
    gitRead.tab=tab;
    if (gitRead.data) box.innerHTML=gitLine(gitRead.data,full,tab,ref);
    return;
  }
  const current = {project,key,tab,at:Date.now()};
  gitRead = current;
  if (!project) return;
  const git = await request(gitQuery(project,full,ref,offset))
    .catch(() => ({message:'Git 状态读取失败，请刷新本机记录。'}));
  if (current !== gitRead || stopped || (git.project && git.project !== project)) return;
  current.data=git;
  const search = same && box.querySelector?.('#branchSearch');
  const focused = search && search===document.activeElement;
  box.innerHTML = gitLine(git,full,current.tab,ref);
  if (search && $('branchSearch')) {
    $('branchSearch').value = search.value;
    if (focused) $('branchSearch').focus({preventScroll:true});
    $('branchSearch').dispatchEvent(new Event('input',{bubbles:true}));
  }
}

function filterResult(rows, selected, key, group) {
  const counts = {all:0, live:0, issue:0, done:0};
  const tasks = rows.filter(t => {
    if (t.history_of && !key && t.id !== selected) return false;
    if (key && !(t.title + ' ' + t.id + ' ' + (t.headline || '')).toLowerCase().includes(key)) return false;
    const kind = bucket(t.status,t.attention);
    counts.all++;
    counts[kind]++;
    return group === 'all' || group === kind;
  });
  return {tasks, counts};
}

function taskLabel(t) {
  return t.attention && bucket(t.status)!=='done' ? `<span class="pill issue">${esc(t.attention)}</span>` : pill(t.status);
}

function list() {
  if (!state || section!=='task') return;
  const key = $('find').value.trim().toLowerCase();
  const {tasks, counts} = filterResult(state.tasks, state.detail?.id, key, group);
  $('count').textContent = tasks.length;
  $('resetFilter').hidden = !key;
  update('totals', [['all','全部'],['live','进行中'],['issue','待处理'],['done','已结束']].map(([k,v]) =>
    `<button data-filter="${k}" aria-pressed="${k === group}">${v}<b>${counts[k]}</b></button>`).join(''));
  const html = tasks.map(t => {
    const activity = t.history_of ? '历史尝试' : t.edition ? `版本 ${esc(t.edition)} · ${t.returned ? '已交付' : '已保存'}` :
      t.working ? esc(t.working) : t.running ? t.running+' 个回合执行中' : t.jobs ? t.jobs+' 个回合' :
      t.assignments ? t.assignments+' 项分工' : '';
    return `<button class="task" data-task="${esc(t.id)}" aria-current="${state.detail?.id === t.id}">
      <span class="bar">${taskLabel(t)}<time>${date(t.updated)}</time></span>
      <strong title="${esc(t.title)}">${esc(t.headline || t.title)}</strong>
      <span class="bar"><code>${esc(t.id)}</code><span>${activity}</span></span></button>`;
  }).join('');
  update('list', html || empty(state.linkError ? '关联记录暂不可用。' : counts.all ? `其他状态有 ${counts.all} 条结果，点“全部”查看。` : state.tasks.length ? '没有符合条件的任务。' : '项目还没有任务。'));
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

function jobLine(job) {
  const actual = job.actual ? modelReport(job.actual, job.effort) : '暂无宿主回执';
  return `<div class="line">实报 ${actual} <span>·</span> 请求 ${label(job.requested)}</div>`;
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

function nativeTeam(team, status) {
  const gaps = team.gaps.join('、');
  const repair=team.unresolved?.length && status!=='cancelled';
  const stage = status === 'cancelled' ? '已取消' : team.restriction ? '验收受限' :
    team.needs_check ? '待补独立检查' : repair ? '待修复退回分工' :
    team.pending ? '待回收' : gaps ? '待独立验收' : !team.planned.length ? '主控核验' :
    status === 'completed' ? '独立检查已登记' : '待主控结案';
  const early = new Set(team.profile?.before_cutoff || []);
  const historical = a => early.has(a.id) || (a.status==='accepted' && a.basis && team.basis &&
    (a.kind==='check' || team.kinds?.[a.role]==='check' || ['test','review','security'].includes(a.role)) && a.basis!==team.basis);
  const agents = team.agents.map(a => {
    const prior = historical(a);
    return `<li><div class="bar"><strong>${esc(a.label)} · ${esc(a.title)}</strong>
      ${prior && a.status==='accepted' ? '<span class="pill">历史验收</span>' : pill(a.status)}</div>
      ${prior ? `<p class="gap">${early.has(a.id)?'早于最近变更或上游裁决':'检查版本与当前依据不一致'}，不能作为当前版本的验收依据。</p>` : ''}
      ${a.owner?`<p>派发方　${esc(a.parent || a.owner)}${a.depends?.length?' · 前置分工 '+esc(a.depends.join('、')):''}${a.retry_of?' · 退回轮次 '+esc(a.retry_of):''}</p>`:''}
      <p>${threadLink(a.thread,'子对话') || esc(a.thread)} · 同标识登记 ${esc(a.registrations ?? '未知')} 次 · 登记模型 ${modelReport(a.model,a.reasoning)}</p>
      ${a.basis ? `<p>检查版本 <code>${esc(a.basis)}</code></p>` : ''}
      ${a.report || a.decision ? `<details data-fold="agent-${esc(a.id)}"><summary>查看依据与裁决</summary>
        <p>子 Agent 回报　${esc(a.report || '未提供')}</p><p>主控裁决　${esc(a.decision || '待核对')}</p></details>` : ''}
    </li>`;
  }).join('');
  return `<section class="note nativeTeam"><div class="bar"><strong>原生分工 · 主控登记</strong>
    <span class="pill ${status==='cancelled'?'':team.restriction||team.needs_check||repair||gaps?'issue':team.pending?'live':'done'}">${stage}</span></div>
    ${team.owner?`<p>任务主控　${threadLink(team.owner,'打开主控对话') || esc(team.owner)}</p>`:''}
    ${team.origin?`<p>来源对话　${threadLink(team.origin,'打开来源对话') || esc(team.origin)}</p>`:''}
    ${team.plans.map(p=>`<p><b>${esc(p.label)}</b>　${esc(p.reason)}</p>`).join('')}
    ${status==='cancelled' ? '' : team.planned.length ? `<div class="roleChecks">${team.planned.map(label=>
      `<span class="${team.gaps.includes(label)?'needed':'recorded'}">${esc(label)} · ${team.gaps.includes(label)?'待核实':'已登记'}</span>`).join('')}</div>` : team.needs_check ? '' : '<p>主控直接核验</p>'}
    ${team.needs_check && status!=='cancelled'?'<p class="gap">已派发分工，尚未登记必需的独立检查职责。</p>':''}
    ${repair?`<p class="gap">退回后尚未验收修复的分工　${esc(team.unresolved.join('、'))}</p>`:''}
    ${team.restriction ? `<p class="gap">受限原因　${esc(team.restriction)}</p>` : ''}
    ${gaps && status !== 'cancelled' ? `<p class="gap">尚缺有效回执　${esc(gaps)}</p>` : ''}
    ${team.profile?.hint && !['cancelled','completed','paused'].includes(status) ? `<p>${esc(team.profile.hint)}</p>` : ''}
    ${team.rejections && status!=='cancelled' ? `<p>已退回 ${team.rejections} 次，按最新版本核对复验结果。</p>` : ''}
    ${team.basis ? `<p>最近检查版本　<code>${esc(team.basis)}</code></p>` : ''}
    ${agents ? '<small>仅按登记标识核对角色。宿主身份、实际复用和独立性需另查回执。</small>' : ''}
    ${agents ? `<details class="agentDetails" data-fold="agents" ${team.agents.length<=3?'open':''}><summary>主控 · 已登记 ${team.agents.length} 项分工</summary><ul>${agents}</ul></details>` :
      team.planned.length ? '<p>尚无子 Agent 登记。计划不代表已派发。</p>' : ''}
  </section>`;
}

function timingProfile(profile) {
  const registered = !!profile.registered_us;
  const row = profile.registered_us || profile.host_s;
  if (!row) return '';
  const seconds = n => n == null ? '未知' : (n/(registered ? 1000000 : 1)).toLocaleString('zh-CN',{maximumFractionDigits:6})+' 秒';
  const title = registered ? '登记至回传' : '宿主执行';
  const labels = {plan:'规划', build:'制作', test:'测试', audit:'诊断', review:'验收', repair:'返工', retest:'复测', other:'其他'};
  const stages = Object.entries(profile.stages_s || {}).filter(([key,n]) => Object.hasOwn(labels,key) && Number.isFinite(n)).sort((a,b) => b[1]-a[1]);
  const q = profile.queue;
  return `<section class="timing"><div class="bar"><strong>${title}</strong><small>可核时间 ${row.measured}/${row.total} ${registered?'项分工':'个请求'}</small></div>
    <div class="timingTotals">累计 ${seconds(row.cumulative)} · 区间并集 ${seconds(row.covered)}</div>
    ${stages.length ? `<div class="stageBars" aria-label="按阶段累计的宿主秒数">${stages.map(([key,n]) =>
      `<div class="stage ${key}"><span>${labels[key]} ${seconds(n)}</span>
        <meter aria-label="${labels[key]}占已测累计时长" min="0" max="${row.cumulative || 1}" value="${n}"></meter></div>`).join('')}</div>` : ''}
    ${q ? `<p>放行等待 · 有效 ${q.measured}/${q.admitted} · 最长 ${q.max_us == null ? '未知' : q.max_us/1000000+' 秒'} · 等待中 ${q.waiting} · 撤回 ${q.withdrawn}</p>` : ''}
    <small>${registered ? '仅按原生登记时点计算，无法核实实际运行。' : '仅计已核实的正常完成回合，精度为秒。'}重叠时段在并集中只计一次。用户等待时间未知。</small>
  </section>`;
}

function repairSignal(d, status) {
  const r = d.repair;
  if (!r || d.stop || d.files || ['cancelled','completed','paused','approval','unknown','handoff'].includes(status)) return '';
  const signal = r.manual ? ['等待人工审核',r.manual] :
    r.review_only ? ['仅余验收机会','修复回合不足。只可独立验收仍符合条件的旧稿。'] :
    r.unconfirmed ? ['检查结果待核实','先核实原检查与环境。未确认的结果不能单独认定为缺陷。'] :
    r.needs_audit ? ['需独立诊断','先核实根因和原始失败条件，再判断是否返工。'] :
    r.audit_at_risk ? ['诊断额度风险','若同阶段再次退回，余额可能不足以完成诊断、修复和验收。'] : null;
  return signal ? `<div class="signal"><strong>${esc(signal[0])}</strong><p>${esc(signal[1])}</p></div>` : '';
}

function investigationTrail(items) {
  if (!items?.length) return '';
  const progress = {same:'原问题仍在',partial:'部分改善',regression:'独立回归',unknown:'证据不足'};
  const groups = new Map();
  for (const item of items) {
    if (!groups.has(item.issue_id)) groups.set(item.issue_id,[]);
    groups.get(item.issue_id).push(item);
  }
  const value = (title,text) => text ? `<div><dt>${title}</dt><dd>${esc(text)}</dd></div>` : '';
  const draft = item => `第 ${esc(item.draft)} 稿${item.materialized?'':'（尚无候选）'}`;
  return `<section class="investigations"><div class="bar"><h3>问题追溯</h3><small>按本任务编号关联 · 主控记录</small></div>
    ${[...groups.entries()].sort((a,b)=>b[1].at(-1).draft-a[1].at(-1).draft).map(([id,attempts])=>{
      const latest = attempts.at(-1);
      const state = item => Object.hasOwn(progress,item.progress) ? progress[item.progress] : '待核实';
      return `<details class="issueChain" data-fold="issue-${esc(id)}"><summary>
        <strong>${esc(id)}</strong> · ${attempts.length} 次尝试
        <small>${latest.compares ? '第 '+esc(latest.compares)+' 稿 '+state(latest)+' · 本轮 ' : ''}${draft(latest)}</small></summary>
        <ol>${attempts.slice().reverse().map(item=>`<li>
          ${item.compares ? `<div class="previousFinding"><b>第 ${esc(item.compares)} 稿 · ${state(item)}</b>
            <dl>${value('复验依据',item.finding)}${value('排除依据',item.exclusion)}</dl></div>` : ''}
          <strong>${draft(item)} · 本轮调查</strong>
          <dl>${value('重开依据',item.reopen)}${value('假设',item.hypothesis)}${value('检查',item.probe)}</dl>
        </li>`).join('')}</ol></details>`;
    }).join('')}</section>`;
}

function contextSummary(view) {
  if (!view.policy?.context) return '';
  const {context,revision}=view.policy;
  if (revision===0 && !choice(view)?.linked) return '随 Skill 动态提醒 · 任务交接关闭';
  return modes[context.mode] + (context.mode==='off' ? '' : ' · 提醒 '+context.warn+'%');
}

function contextReport(view, project=view) {
  const c = view.context, last = view.lastReading, t = view.transfer;
  const reason = {below:'低于提醒阈值', notice:'仅提醒', confirm:'等待本次确认', permission:'没有建聊许可',
    unavailable:'读数不可核实', checkpoint:'待核实交接条件', ready:'待核实交接条件', finish:'可以直接收尾',
    inflight:'在途工作未回收', changed:'版本、读数或窗口已变化', approval:'审批未决', policy:'偏好或暂停状态变化',
    stopped:'任务已停写', limit:'没有剩余次数', frozen:'已冻结'};
  const errors = {compaction:'压缩后尚无新读数', replay:'旧读数重复上报', turn:'无法核对当轮归属',
    awaiting_count:'尚无当轮读数', host:'宿主不可用', hook:'信号缺失或失效', reading:'读数过期或无效'};
  const stage = {frozen:'已停写，待接管',accepted:'已接管',transferred:'交付已回读',released:'原主控已恢复'};
  const expected = contextSummary(project) || '未知';
  const current = c ? c.action==='unavailable' ? '无法采样' : c.trigger==='PostToolUse' ? '收到 Hook 信号' : '阶段检查' : '未知';
  const why = c ? (errors[c.detail] || reason[c.reason] || '未知') : '没有检查记录';
  const metric = last?.window ? (100*last.used/last.window).toFixed(1)+'%' : '未知';
  const time = last?.observed_at || last?.at;
  const left = t && t.remaining != null ? t.remaining : c?.remaining ?? '未知';
  return `<section class="contextReport"><div class="bar"><strong>上下文与交接</strong><small>项目偏好 · ${esc(expected)}</small></div>
    <dl><div><dt>最后有效读数</dt><dd>${metric} ${time ? '<small>'+date(time)+'</small>' : ''}</dd></div>
    <div><dt>最近检查</dt><dd>${current} · ${esc(why)}</dd></div>
    <div><dt>交接进度</dt><dd>${esc(stage[t?.stage] || '未知')} · 剩余次数 ${esc(left)}</dd></div></dl>
    ${last ? `<small>历史读数 · ${esc(last.task)} · ${esc(last.used)} / ${esc(last.window)} · 当次阈值 ${esc(last.threshold ?? '未知')}%</small>` : ''}
    ${t ? `<p>${date(t.at)} · ${esc(t.task)}　${threadLink(t.owner,t.stage==='frozen'?'查看原对话':'在当前主控继续')}</p>` : ''}
    </section>`;
}

function detailMarkup(view) {
  const d = view.detail, folders = view.ledger && !view.readonly;
  if (!d) return empty('从原对话开始协作，进度和检查结果会回到这里。');
  const row = view.tasks.find(t => t.id === d.id);
  const linked = new Set([view.owner]);
  function link(id,title) {
    if (!id || linked.has(id)) return '';
    linked.add(id);
    return threadLink(id,title);
  }
  const source = (d.draft_task ? `<button data-task="${esc(d.draft_task)}">查看未交付的原稿</button>` : '') +
    (d.parent?.task_id && d.parent.task_id !== d.draft_task ? `<button data-task="${esc(d.parent.task_id)}">查看来源版本 ${esc(d.parent.edition)}</button>`
    : d.parent && !d.parent.task_id ? '<small>来源为项目中选定的文件</small>' : '');
  const body = [`<div class="bar detail-meta"><div class="row">${pill(row.status)}<code>${esc(d.id)}</code><time>更新于 ${date(row.updated)}</time></div>
    <div class="row">${link(d.owner || d.native,'任务原对话')}
      <button data-copy>复制任务链接</button><button data-back>返回列表</button></div></div><h2>${esc(row.headline || row.title)}</h2>`];
  const closed = bucket(row.status)==='done';
  const needsReview = !closed && (d.manual || row.status==='approval');
  if (d.monitoring || d.native) body.push(contextReport(d.monitoring || {},view));
  if (d.stop || needsReview) body.push(`<section class="hold">${icon('warning',18)}
    <div><strong>${closed ? '历史停止原因' : d.manual ? '等待人工审核' : row.status==='approval' ? '等待确认' : '任务已停止'}</strong>
    <p>${esc(d.stop)}</p>${needsReview ? '<p>请在原对话核对依据并说明调整意见。更改策略不会重启任务。</p>' : ''}
      ${!d.owner && !d.native && !view.owner ? '<button data-reason>复制任务编号和原因</button>' : ''}</div></section>`);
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
  body.push(repairSignal(d, row.status));
  if (d.profile || d.team?.profile) {
    body.push(`<section class="execution">${d.profile ? timingProfile(d.profile) : ''}
      ${d.team?.profile ? timingProfile(d.team.profile) : ''}</section>`);
  }
  if (d.team) body.push(nativeTeam(d.team, row.status));
  else if (d.native) body.push('<p class="line">旧版原生任务未记录分工计划，独立验收状态未知。</p>');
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
  }
  if (d.repair) {
    const passLabel = v => v == null ? '待核对' : v ? '通过' : '未通过';
    body.push(investigationTrail(d.issues));
    if (d.audit) body.push(`<p>独立评审 · ${esc(d.audit)}</p>`);
    if (d.history?.length) body.push(`<details class="fold"><summary>历次修改与未解决问题</summary>${d.history.map((h,i) =>
      `<p><strong>第 ${i+1} 稿</strong> · ${esc(h.summary)}</p><p>${esc(h.issue)}</p>${h.audit ? `<p>评审 · ${esc(h.audit)}</p><p>下一稿项目测试 · ${passLabel(i+1 < d.history.length ? d.history[i+1].passed : d.verification?.passed)}</p>` : ''}`).join('')}</details>`);
  }
  if (d.handoffs?.length) body.push(`<details class="fold"><summary>主控交接 · ${d.handoffs.some(h => h.stage === 'accepted') ? '已接管' : '待接管'}</summary>
    ${d.handoffs.map(h => `<p>${date(h.at)} · ${h.stage === 'frozen' ? `原主控停写 · 占用 ${(100*h.used/h.window).toFixed(1)}% · 阈值 ${esc(h.threshold)}%` :
    h.stage === 'accepted' ? link(h.owner,'新主控已接管') || '新主控已接管' : '接管结果已核对'}${h.remaining != null ? ' · 余 '+esc(h.remaining)+' 个子回合' : ''}</p>`).join('')}
    ${d.returned && d.handoffs.at(-1).target ? link(d.handoffs.at(-1).target,'在接管对话继续修改') : ''}</details>`);
  if (d.feedback || d.before) body.push(`<details class="fold"><summary>返工依据与上次检查</summary>
    ${d.before ? testReport(d.before, '上一稿 · ') : ''}<p class="copy">${esc(d.feedback)}</p></details>`);
  if (d.history_of) body.push(`<button data-task="${esc(d.history_of)}">返回已交付任务</button>`);
  if (d.attempts?.length) body.push(`<details class="fold"><summary>历史尝试 · ${d.attempts.length}</summary>${d.attempts.map(a =>
    `<p>${date(a.updated)} · ${a.jobs} 个回合 · 未交付</p><p>${esc(a.reason)}</p>
    <button data-task="${esc(a.id)}">查看检查记录</button>`).join('')}</details>`);
  if (d.assignments.length && !d.team) body.push('<h3>对话分工</h3>' + d.assignments.map(a =>
    `<div class="note"><div class="bar"><strong>${esc(a.title)}</strong>${pill(a.status)}</div>
      <p>登记模型 ${label(a.model)} ${esc(a.reasoning)}</p></div>`).join(''));
  if (d.jobs.length) body.push(`<details class="fold" ${row.active && !d.graph ? 'open' : ''}><summary>全部执行记录 · ${d.jobs.length} 个回合</summary><ol class="timeline">` +
    d.jobs.map(j => `<li><div class="row"><strong>${esc(j.title)}</strong>
      ${pill(j.verdict || j.status)}<time>${date(j.updated)} · ${elapsed(j)}</time></div>${jobLine(j)}
      <p>${esc(j.summary || j.progress)}</p></li>`).join('') + '</ol></details>');
  if (!d.jobs.length && !d.assignments.length && !d.graph && !d.team) body.push(empty('这条任务尚无 Agent 执行记录。'));
  const goal = d.goal || row.title;
  if (goal !== (row.headline || row.title)) body.push(`<details class="fold"><summary>${d.goal ? '原始要求' : '完整任务名'}</summary>
    <p class="copy">${esc(goal)}</p></details>`);
  return body.join('');
}

const cards = new Map();
let homeFilter = 'all';
function homeData(project) {
  const rows = project.activity || [];
  const issues = rows.filter(t=>bucket(t.status,t.attention)==='issue');
  const live = rows.filter(t=>bucket(t.status,t.attention)==='live').length;
  const running = rows.reduce((n,t)=>n+(t.running || 0),0);
  const native = rows.reduce((n,t)=>n+(t.native_active || 0),0);
  return {project,issues,live,running,native,updated:project.latest || project.created_at,all:project.total ?? rows.length};
}

function homeView(force=false) {
  const list = state.projects.map(homeData).sort((a,b)=>b.updated.localeCompare(a.updated));
  const stats = [['all','管理项目','folder',list.length],['live','活跃项目','pulse',list.filter(p=>p.live).length],
    ['run','宿主执行中','timer',list.reduce((n,p)=>n+p.running,0)],['issue','待处理','warning',list.reduce((n,p)=>n+p.issues.length,0)]];
  $('partial').hidden = !list.some(p=>p.project.unavailable);
  const registered = list.reduce((n,p)=>n+p.native,0);
  update('summaryStats', stats.map(([k,title,glyph,n])=>`<button data-scope="${k}" aria-pressed="${k===homeFilter}">
    <i class="tag ${k==='run'?'done':k}">${icon(glyph,21)}</i><span><small>${title}</small><b>${n}</b>${k==='run' && registered ? '<small>另有原生登记 '+registered+' 项</small>' : ''}</span></button>`).join(''));
  const key = $('projectSearch').value.toLowerCase().trim();
  const filtered = list.filter(({project:p,live,running,native,issues}) =>
    (p.name+' '+p.root).toLowerCase().includes(key) && ({all:true,live,run:running || native,issue:issues.length})[homeFilter]);
  $('shelfTitle').textContent = ({all:'我的项目',live:'活跃项目',run:'宿主执行或原生登记中的项目',issue:'有待处理事项的项目'})[homeFilter]+' · '+filtered.length;
  update('cards',filtered.map(({project:p,issues,live,running,native,all,updated})=>`<button class="panel card" data-card="${esc(p.id)}">
    <span class="bar"><strong>${icon(p.linked?'database':'folder',20)} ${esc(p.name)}</strong>
      ${p.unavailable ? pill('unknown') : p.status==='paused' ? pill('paused') :
      `<span class="pill ${running?'done':native||live?'live':issues.length?'issue':''}">${running?'宿主执行中':native?'原生登记中':live?'活跃':issues.length?'待处理':'空闲'}</span>`}</span>
    <small>${p.linked?'只读关联 · ':''}${esc(p.root)}</small>
    <span class="repo"></span>
    <span class="bar"><span>${p.unavailable?'记录暂不可用':`${all} 个任务　${live} 进行中${native?'　原生登记 '+native+' 项':''}${issues.length?'　'+issues.length+' 待处理':''}`}</span>
    <small>${all?'最近活动':'添加于'} ${date(updated)}</small></span></button>`).join('') ||
    empty(list.length?'没有匹配的项目。':state.readonly?'暂无项目。':'点击「添加项目」，选择一个已有文件夹或空目录。'));
  const alerts = filtered.flatMap(({project:p,issues})=>issues.map(t=>`<button class="taskRow" data-jump="${esc(p.id)}" data-task="${esc(t.id)}">
    <span>${esc(t.headline)}<small class="mobileProject">${esc(p.name)}</small></span><span>${esc(p.name)}</span><span>${taskLabel(t)}</span><span>查看任务 ${icon('right',14)}</span></button>`));
  update('attention',alerts.length ? `<section class="panel recent"><div class="bar"><h2>需要关注</h2><small>${alerts.length} 项</small></div>${alerts.join('')}</section>` : '');
  for (const id of cards.keys()) if (!list.some(p=>p.project.id===id)) cards.delete(id);
  for (const b of $('cards').querySelectorAll('[data-card]')) {
    const p = state.projects.find(p=>p.id===b.dataset.card), prev = cards.get(p.id);
    if (force || !prev || prev.created!==p.created_at || Date.now()-prev.at>60000)
      cards.set(p.id,{at:Date.now(),created:p.created_at,html:prev?.created===p.created_at?prev.html:null});
    const job = cards.get(p.id);
    b.querySelector('.repo').innerHTML = job.html || '正在读取本机版本…';
    if (job!==prev) loadCard(p.id,job);
  }
}

let loading = 0;
const waiting = [];
async function loadCard(id,job) {
  if (loading>=2) await new Promise(resolve=>waiting.push(resolve));
  else loading++;
  try {
    if (section!=='home' || cards.get(id)!==job || stopped) return;
    const git = await request('git?project='+encodeURIComponent(id)+'&brief=1').catch(()=>({}));
    if (cards.get(id)!==job || stopped) return;
    job.html = git.state==='repository' && git.project===id ?
      `<b>${icon('code',17)} ${esc(git.branch || '分离头指针')}</b><small>${git.local} 个本地分支</small><span>${git.changed==null?'改动待核对':git.changed?git.changed+' 个文件有改动':'工作区干净'}</span>` :
      git.state==='directory'?'未使用独立 Git 仓库':'Git 状态待核对';
    const card = [...$('cards').children].find(b=>b.dataset.card===id);
    if (card) card.querySelector('.repo').innerHTML = job.html;
  } finally {
    if (waiting.length) waiting.shift()();
    else loading--;
  }
}

$('projectSearch').oninput = () => homeView();
$('landing').onclick = e => {
  const b=e.target.closest('button');
  if (!b || stopped) return;
  const {scope,card,jump,task}=b.dataset;
  if (scope) { homeFilter=scope; homeView(); }
  if (card) refresh(card,null,false,'overview',true);
  if (jump) openTask(jump,task,false,{group:'all'});
};

const pageNames = {...ControlRoom.names,home:'项目管理',overview:'项目总览',task:'任务列表',team:'Agent 协作',run:'运行监控',versions:'Git 版本',settings:'协作设置'};
let gitView = {};
function gitOptions(params) {
  const tab = params.get('tab');
  if (['branches','work'].includes(tab)) return {tab};
  return {tab:'history',ref:params.get('ref')||'',offset:Number(params.get('offset'))||0};
}
function showVersion(tab,ref='',offset=0) {
  refresh(state.project,null,false,'versions',true,{git:{tab,ref,offset}});
}
$('git').oninput = e => {
  if (e.target.id!=='branchSearch') return;
  const key=e.target.value.trim().toLowerCase();
  let count=0;
  for (const b of $('git').querySelectorAll('[data-branch]')) {
    b.hidden=!b.dataset.branch.toLowerCase().includes(key);
    if (!b.hidden) count++;
  }
  for (const group of $('git').querySelectorAll('.refGroup')) group.hidden=!!key && !group.querySelector('.ref:not([hidden])');
  $('noRef').hidden=!key || !!count;
};
$('git').onchange = e => {
  if (e.target.id==='historyRef') showVersion('history',e.target.value);
};
async function checkRemote(button) {
  const {project,data} = gitRead;
  if (!data || checkingRemote || project!==state.project) return;
  checkingRemote = button.disabled = true;
  button.textContent = '正在查询…';
  try {
    await request('git/branches',{project,remotes:remoteTargets(data)});
  } catch (e) {
    notify(e.message);
  } finally {
    checkingRemote = false;
    if (gitRead?.project===project) gitRead.at = 0;
    if (!stopped && section==='versions' && gitView.tab==='branches') refreshGit(state.project,true,true,gitView);
  }
}
$('git').onclick = e => {
  const b=e.target.closest('button');
  if (!b || stopped) return;
  if (b.id==='checkRemote') return checkRemote(b);
  const {tab,ref,commit,file,offset}=b.dataset;
  if (tab) return showVersion(tab);
  if (ref) return showVersion('history',b.dataset.current==='true'?'':ref);
  if (offset!=null) return showVersion('history',gitView.ref,Number(offset));
  if (!commit && !file) return;
  const current=gitRead, title=commit?'提交详情':'文件变化';
  act(async()=>{
    const data=await request(gitQuery(state.project,true,gitView.ref,gitView.offset)+(commit?'&commit='+commit:'&file='+file));
    if (current!==gitRead || current.tab!==gitView.tab || data.project!==state.project || section!=='versions') return;
    if (data.state!=='repository') throw Error(data.message);
    const d=data.detail;
    modal(title, d ? `<code>${esc(commit)}</code><pre>${esc(d.body)}</pre>
      ${d.changes.map(([status,path])=>`<div class="entry"><code>${esc(status)}　${esc(path)}</code></div>`).join('')}
      ${d.limited?'<small>仅显示前 12000 字和最多 300 个文件。</small>':''}` :
      `<strong>${esc(b.textContent)}</strong><pre>${esc(data.patch || '没有可显示的文本变化')}</pre>${data.limited?'<small>仅显示前 50000 字。</small>':''}`);
  });
};
let lastTask, section = 'home', missing = '', lastSync = '';
function overview(rows) {
  const {counts,tasks:current} = filterResult(rows, null, '', 'all');
  const active = current.reduce((n,t) => n + (t.running || 0), 0);
  const registered = current.reduce((n,t) => n + (t.native_active || 0), 0);
  const needs = current.filter(t=>t.attention);
  const latest = current.sort((a,b) => b.updated.localeCompare(a.updated)).slice(0,5);
  return `<section class="panel status"><div class="bar"><h2>任务概况</h2><small>当前执行回合 ${active}${registered ? ' · 原生登记中 '+registered+' 项' : ''}</small></div>
    <div class="stats">${[['all','全部任务','list'],['live','进行中','timer'],['issue','待处理','warning'],['done','已结束','checked']].map(([k,name,glyph]) =>
      `<button data-group="${k}"><i class="tag ${k}">${icon(glyph,21)}</i><span><small>${name}</small><b>${counts[k]}</b></span></button>`).join('')}</div></section>
    ${needs.length ? `<section class="panel attentionList"><div class="bar"><h2>需要关注 · ${needs.length}</h2><button data-group="issue">查看待处理</button></div>
      ${needs.slice(0,3).map(t=>`<button class="attentionItem" data-task="${esc(t.id)}">${taskLabel(t)}<span>${esc(t.headline || t.title)}</span>${icon('right',15)}</button>`).join('')}</section>` : ''}
    <section class="panel recent"><div class="bar"><h2>最近任务</h2><small>按任务记录时间显示</small></div>
    ${latest.length ? `<div class="taskRow"><span>任务名称</span><span>编号</span><span>状态</span><span>记录时间</span></div>` : empty('从原对话开始协作，进度会显示在这里。')}
    ${latest.map(t => `<button class="taskRow" data-task="${esc(t.id)}" title="${esc(t.title)}"><span>${esc(t.headline || t.title)}</span><code>${esc(t.id)}</code><span>${taskLabel(t)}</span><time>${date(t.updated)}</time></button>`).join('')}</section>`;
}

function displaySection(force) {
  const p = choice(), error = state.linkError || missing;
  const home = section==='home', room = ControlRoom.has(section);
  $('landing').hidden = !home;
  $('home').setAttribute('aria-current',String(home));
  $('path').hidden = home || room;
  $('addHome').hidden = !home || state.readonly;
  $('addHome').disabled = $('add').disabled;
  document.title = [pageNames[section],p?.name,'Continuum 1.5 试用版'].filter(Boolean).join(' · ');
  $('title').textContent = pageNames[section];
  $('total').textContent = state.tasks.filter(t => !t.history_of).length;
  for (const b of $('pages').children) b.setAttribute('aria-current',String(b.dataset.page === section));
  $('missing').hidden = home || room || (!!p && !error);
  if (!$('missing').hidden) update('missing',error ? `${esc(error)} <button id="recover">${state.linkError ? '重新读取' : p ? '返回项目总览' : '返回首页'}</button>` :
    state.readonly ? '目前没有可查看的项目。' : '点我的项目旁的 ＋，添加项目或只读关联。');
  const tasks = section==='task' && p && !error;
  $('dashboard').hidden = !room && !home && (!p || !!error || tasks);
  $('columns').hidden = $('totals').hidden = !tasks;
  $('git').hidden = !['overview','versions'].includes(section);
  $('overview').hidden = section!=='overview';
  $('preferences').hidden = section!=='settings';
  // The graph needs the visible viewport to center its registered controller.
  ControlRoom.render(section,state);
  if (home) homeView(force);
  else if (tasks) list();
  else if (section==='overview' && p && !error) update('overview',overview(state.tasks));
  else if (section==='settings' && p && !error) {
    const rule = state.repair?.repair, pref = contextSummary(state);
    const descriptions = {models: state.dispatch && dispatchSummary(state.dispatch),
      editRepair:rule && `${state.repair.inherited ? '继承全局' : '项目独立'} · 连续失败 ${rule.after} 次评审 · 累计 ${rule.pause} 次暂停`,
      context:pref && esc(pref) +
        (state.lastReading?.window ? ' · 历史读数 '+(100*state.lastReading.used/state.lastReading.window).toFixed(1)+'%' : '')};
    for (const [id,title,glyph] of [['models','Agent 模型','models'],['editRepair','纠错策略','sliders'],['context','上下文与交接','context']]) {
      $(id).hidden = !descriptions[id];
      update(id,`${icon(glyph,20)}<span><strong>${title}</strong><small>${descriptions[id] || ''}</small></span>${icon('right',16)}`);
    }
  }
}

const compactRail = matchMedia('(max-width:1080px)');
// Navigation and disclosure are independent. A poll must not undo a user's collapse.
let projectsFolded = false, foldedProject = null;
const projectToggle = $('toggleProjects');
projectToggle.insertAdjacentHTML('beforeend',icon('right',15));
function placePages(nav) {
  $('projects').hidden = projectsFolded;
  projectToggle.setAttribute('aria-expanded',String(!projectsFolded));
  projectToggle.title = projectsFolded ? '展开项目列表' : '收起项目列表';
  const current = $('projects').querySelector('[data-current=true]');
  nav.hidden = !current || projectsFolded || foldedProject === state?.project;
  const parent = current && !compactRail.matches ? current.parentNode : $('rail');
  if (parent !== nav.parentNode) parent.insertBefore(nav, parent === $('rail') ? $('rail').querySelector('.spacer') : null);
  if (current) {
    const button = current.querySelector('[data-project]');
    button.setAttribute('aria-controls','pages');
    button.setAttribute('aria-expanded',String(!nav.hidden));
    nav.setAttribute('aria-label',button.textContent.trim()+' 项目导航');
  }
}
projectToggle.onclick = () => {
  closeOptions();
  projectsFolded = !projectsFolded;
  placePages($('pages'));
};
compactRail.addEventListener('change', () => placePages($('pages')));

function render(force) {
  const project = choice();
  $('project').textContent = project ? project.name : ControlRoom.has(section) ? '运行监控' : section==='home' ? '项目管理' : '尚无项目';
  $('path').textContent = project ? project.root : '可以先添加目录，也可以直接在原对话里开始。';
  $('path').title = project?.root || '';
  $('linked').hidden = !project?.linked;
  const ledger = project?.linked ? project.ledger : state.ledger;
  $('ledger').textContent = (project?.linked ? '只读记录库' : '本机记录库') + (ledger ? ' · ' + ledger : '');
  $('ledger').title = ledger || '';
  $('preferences').inert = false;
  $('add').disabled = state.readonly || !state.ledger;
  update('owner',threadLink(state.owner,'当前主对话'));
  const pages = $('pages');
  update('projects', state.projects.map(p => `<div class="project-group"><div class="project-item" data-current="${p === project}">
    <button data-project="${esc(p.id)}" aria-current="${p === project}" aria-expanded="false" title="${esc(p.root)}">
      ${icon(p.linked ? 'database' : 'folder',17)}<span>${esc(p.name)}${p.status === 'paused' ? ' · 暂停' : ''}</span>${icon('right',14)}</button>
    <button class="more" data-settings="${esc(p.id)}" aria-label="${esc(p.name)} 项目设置" title="项目设置" aria-haspopup="menu" aria-expanded="false">${icon('more',18)}</button>
    </div></div>`).join(''));
  placePages(pages);
  $('stop').disabled = false;
  $('bin').disabled = state.readonly;
  const binLabel = '回收站 · ' + state.trash.length;
  $('bin').setAttribute('aria-label', binLabel);
  $('bin').innerHTML = icon('archive') + '<span>' + binLabel + '</span>';
  displaySection(force);
}

function showDetail(tasks) {
  const selected = tasks.find(t => t.id === state.detail?.id);
  const hint = state.detail && !selected ? (tasks.length ? '选择一条结果查看详情，或在搜索框中按 Enter 打开第一条。' : '清除筛选后可返回原任务。') : '';
  const key = JSON.stringify([state.project, state.readonly, state.linkError, state.owner, state.policy?.context, hint || state.detail, selected]);
  if (key === shown) return;
  const pane = $('detail'), same = pane.dataset.task === selected?.id && pane.dataset.project === state.project;
  const keys = () => {
    const seen = new Map();
    return [...pane.querySelectorAll('details')].map(el => {
      if (el.dataset.fold) return ['key:'+el.dataset.fold,el];
      const title = el.querySelector('summary').textContent.trim().split(' · ')[0];
      const n = seen.get(title) || 0;
      seen.set(title,n+1);
      return [title+n,el];
    });
  };
  const open = new Map(same ? keys().map(([k,el]) => [k,el.open]) : []);
  const html = hint ? empty(hint) : detailMarkup(state);
  if (pane.rendered !== html || !same || $('screen').open) {
    if (!same) pane.scrollTop = 0;
    pane.rendered = null;
    update('detail', html);
    for (const [k,el] of keys()) if (open.has(k)) el.open = open.get(k);
    MonitorGraph.attach(selected && state.detail, same && !!pane.querySelector('.chart'));
  }
  pane.dataset.project = state.project || '';
  pane.dataset.task = selected?.id || '';
  shown = key;
}

function remember() {
  if (!history.state || missing) return;
  history.replaceState({...history.state, group, find:$('find').value, top:$('list').scrollTop, detail:$('detail').scrollTop},'');
}

let nodeRead = 0;
async function nodeStatus(probe = false) {
  const target = $('nodeStatus'), id = ++nodeRead;
  const project = choice();
  target.hidden = section !== 'settings' || state.readonly || !project || project.linked;
  const title = target.hidden ? '刷新本机记录' : '刷新本机记录并检查 Node.js';
  $('refresh').title = title;
  $('refresh').setAttribute('aria-label', title);
  if (target.hidden) return;
  target.textContent = probe ? '正在检查本机 Node.js…' : '正在查找本机 Node.js…';
  try {
    const result = await (probe ? request('local', {action:'check-node'}) : request('local?node'));
    if (id === nodeRead) target.textContent = '本机 · ' + result.text +
      (probe ? '' : '　点击右上角刷新可检查 Node.js');
  } catch {
    if (id === nodeRead) target.textContent = '未能核对本机 Node.js，请刷新后重试。';
  }
}

async function refresh(project=state?.project, task=state?.teamTask ?? state?.detail?.id, force=false, nextPage=section, push=false, saved=null) {
  if (stopped) return;
  const id = ++revision, previousTask = state?.detail?.id;
  clearTimeout(timer);
  if (push) remember();
  const params = new URLSearchParams();
  // Older #team links and the project overview both open the scoped monitoring tab.
  if (nextPage==='team') {
    nextPage=project?'run':'agents';
    saved={...saved,runTab:'team'};
  }
  if (nextPage==='run' && !project) nextPage='monitor';
  const selectedTab=saved?.runTab ?? (section==='run' && project===state?.project?state?.runTab:null);
  const runTab=nextPage==='run' && ['watch','meter','timeline'].includes(selectedTab)?selectedTab:'team';
  const teamView=nextPage==='run' && runTab==='team';
  const liveTarget=()=>teamView && state && (!state.teamTask || state.teamTask===true)
    && ControlRoom.selectedLive(state,choice());
  const idleCursor=t=>t?.state==='active' && t.interval>1 && t.cursor;
  if (ControlRoom.has(nextPage)) { project=null; params.set('operations','1'); }
  else if (nextPage==='home') { project=null; params.set('home','1'); }
  else if (project) params.set('project',project);
  if (task && nextPage==='task') params.set('task',task);
  if (teamView || (nextPage==='run' && runTab==='meter')) params.set('agents','1');
  else if (project && (nextPage==='overview' || nextPage==='run')) params.set('panel','1');
  try {
    const polling = !force && !push && !saved && !offline && !missing && !state?.linkError && section===nextPage;
    const data = await request('observe?'+params, null, polling ? {
      viewRevision:state?.viewRevision,liveCursor:!document.hidden && idleCursor(liveTarget())
    } : {});
    if (id !== revision) return;
    if (data.unchanged && (!polling || !state?.viewRevision || data.revision!==state.viewRevision ||
        data.workspace!==state.workspace)) throw Error('请重新核实查看服务。');
    const next = data.unchanged ? state : data;
    if (state?.workspace && next.workspace !== state.workspace) throw Error('查看服务已更换工作区，请核实原入口。');
    const switched = state?.project !== next.project, changed = switched || state?.nonce !== next.nonce;
    if (nextPage==='run') next.runTab=runTab;
    const entered = changed || section !== nextPage || state?.runTab !== next.runTab;
    const absent = (project && project !== next.project) || (nextPage==='task' && task && !next.linkError && task !== next.detail?.id);
    const previousMissing = missing;
    missing = absent ? `没有找到指定的项目或任务（${[project,task].filter(Boolean).join(' / ')}）。` : '';
    if (absent) {
      next.detail = null;
      if (project && project !== next.project) {
        next.project = null; next.tasks = []; delete next.owner;
      }
    }
    if ((switched || (missing && !previousMissing) || (next.linkError && !state?.linkError)) && $('modal').open && !busy) $('modal').close();
    if (switched || absent || next.linkError) {
      shown = '';
      MonitorGraph.attach(null,false);
      $('detail').rendered = null;
      $('detail').replaceChildren();
      $('detail').dataset.task = '';
      $('detail').dataset.project = '';
    }
    if (entered || absent) {
      closeOptions();
      if ($('screen').open) $('screen').dispatchEvent(new Event('cancel'));
      $('dashboard').scrollTop = 0;
      if (push) window.scrollTo(0,0);
    }
    if (switched || saved) {
      group = saved?.group || 'all';
      $('find').value = saved?.find || '';
      $('list').scrollTop = 0;
    }
    if (switched) {
      lastTask = null;
      foldedProject = null;
      if (next.project) projectsFolded = false;
    }
    if (nextPage==='task') lastTask = next.linkError ? task : next.detail?.id;
    if (nextPage==='run') {
      const rows=choice(next)?.ops || [];
      next.teamTask=task && (task===true || next.linkError || rows.some(row=>row.id===task)) ? task : null;
      // URL selection wins over prior state, even if an owner has disappeared.
      next.teamOwner=next.teamTask===true ? (saved && Object.hasOwn(saved,'teamOwner')
        ? saved.teamOwner : switched ? null : state?.teamOwner) : null;
    }
    if (nextPage==='versions' && (entered || saved?.git)) {
      gitView=saved?.git || {tab:'history'};
      $('dashboard').scrollTop=0;
    }
    section = nextPage;
    state = next;
    offline = false;
    if (section!=='home' || changed) cards.clear();
    // Keep clocks and alert thresholds live, avoid redrawing unchanged static views.
    if (!data.unchanged || (!teamView && !['agents','settings','home'].includes(section))) render(force);
    if (entered || previousMissing || absent) nodeStatus();
    if (changed || (trigger && !trigger.isConnected)) {
      closeOptions();
      const current = $('projects').querySelector('[data-project][aria-current=true]');
      if (current && compactRail.matches)
        $('projects').scrollLeft = current.parentNode.offsetLeft - $('projects').offsetLeft;
      else if (current && !compactRail.matches) current.parentNode.parentNode.scrollIntoView({block:'nearest'});
    }
    if (saved && saved.top != null) {
      $('list').scrollTop = saved.top || 0;
      $('detail').scrollTop = saved.detail || 0;
    } else if (entered || force || previousTask !== next.detail?.id) revealSelection();
    const selection = new URLSearchParams();
    if (next.project) selection.set('p', next.project);
    if (section==='task' && lastTask) selection.set('t',lastTask);
    if (section==='run' && next.runTab!=='watch') selection.set('tab',next.runTab);
    if (section==='run' && next.teamTask===true) {
      selection.set('live','1');
      if (next.teamOwner) selection.set('owner',next.teamOwner);
    }
    else if (section==='run' && next.teamTask) selection.set('t',next.teamTask);
    if (section==='versions') {
      if (gitView.tab!=='history') selection.set('tab',gitView.tab);
      if (gitView.ref) selection.set('ref',gitView.ref);
      if (gitView.offset) selection.set('offset',gitView.offset);
    }
    const hash = ControlRoom.has(section) ? '#'+section : section==='home' ? '#home' : next.project ? '#'+section+'?'+selection : '';
    if (!missing && (location.hash !== hash || !history.state || history.state.workspace !== next.workspace)) {
      history[push && location.hash !== hash ? 'pushState' : 'replaceState']({...saved,workspace:next.workspace},'',location.pathname+location.search+hash);
    }
    lastSync = new Date().toLocaleTimeString('zh-CN',{hour12:false});
    $('sync').textContent = '本机 · '+lastSync;
    $('sync').classList.toggle('online', !state.paused);
    const globalHold=state.paused && !choice()?.linked;
    $('notice').hidden = !!state.ledger && (!globalHold || ['monitor','run','watch'].includes(section));
    $('notice').textContent = globalHold ? '本机全局派发已暂停，已有任务仍可查看。' : !state.ledger ? '查看服务版本过旧，请在空闲时更新。' : '';
    if (changed || absent || next.linkError) { gitRead = null; $('git').replaceChildren(); }
    if (!missing && !next.linkError && !$('git').hidden) refreshGit(next.project,changed || force,section==='versions',section==='versions'?gitView:{});
  } catch (error) {
    if (id !== revision) return;
    offline = true;
    closeOptions();
    $('sync').textContent = '暂未同步';
    $('sync').classList.remove('online');
    $('notice').textContent = '连接未核实，请刷新。'+(lastSync ? '保留上次结果 '+lastSync+'。' : '')+error.message;
    $('notice').hidden = false;
    $('addHome').disabled = $('add').disabled = $('stop').disabled = $('bin').disabled = true;
    $('preferences').inert = true;
  } finally {
    if (id === revision && !stopped && !document.hidden) {
      let delay=['run','overview'].includes(section)?3000:6000;
      if (nextPage==='run' && !offline && !missing && !state?.linkError && (teamView || runTab==='meter')) {
        const p=choice(), sessions=p?.nativeSessions || [];
        const cadence=t=>[1,3,10,30].includes(t.interval)?t.interval:1;
        if (p && !p.linked && !p.unavailable) {
          if (runTab==='meter') {
            const active=sessions.filter(t=>t.state==='active');
            if (active.length) delay=1000*Math.min(...active.map(cadence));
          } else {
            const t=liveTarget();
            if (idleCursor(t) && state.viewRevision) delay=200;
            else if (t && (!t.state || t.state==='active')) delay=1000*cadence(t);
            else if (t && state.teamTask===true) delay=30000;
          }
        }
      }
      timer = setTimeout(() => missing || state?.linkError ? refresh(project,task) : refresh(),delay);
    }
  }
}

function revealSelection() {
  const box = $('list'), selected = box.querySelector('[aria-current=true]');
  if (!selected) return;
  if (selected.offsetTop < box.scrollTop || selected.offsetTop + selected.offsetHeight > box.scrollTop + box.clientHeight)
    box.scrollTop = selected.offsetTop - 6;
}
new ResizeObserver(revealSelection).observe($('list'));

function modal(title, body) {
  $('modalTitle').textContent = title;
  $('content').innerHTML = body;
  $('content').onkeydown = e => {
    if (!e.isComposing && e.key === 'Enter' && e.target.matches('#alias,#root,#runtime')) {
      e.preventDefault();
      ($('register') || $('rename'))?.click();
    }
  };
  $('content').oninput = () => { $('error').hidden = true; };
  $('error').hidden = true;
  if (!$('modal').open) $('modal').showModal();
  $('modal').scrollTop = 0;
}

async function act(action) {
  if (busy) return;
  busy = true;
  $('error').hidden = true;
  const dialog = $('modal');
  if (dialog.open) { dialog.setAttribute('aria-busy', 'true'); $('content').inert = true; }
  try { await action(); }
  catch (e) {
    if (!$('modal').open) modal('未完成操作', '');
    $('error').textContent = e.message; $('error').hidden = false;
  }
  finally { busy = false; dialog.removeAttribute('aria-busy'); $('content').inert = false; }
}

function choice(view=state) { return view.projects.find(p => p.id === view.project); }

const identity = p => ({project_id:p.id, created_at:p.created_at});
const folderAction = cmd => request('project-records', cmd);
const openFolder = (p, receipt=0) => act(() => folderAction({action:'open', ...identity(p), receipt}));

function addProject() {
  const {initial}=state;
  const pathField = (id,title,hint)=>`<label class="field">${title}<span class="pick">
    <input required id="${id}" placeholder="${hint}" autocomplete="off"><button type="button" data-choose="${id}">${icon('folder',16)}选择目录</button></span></label>`;
  modal('添加项目',`<div id="setup">
    ${pathField('root','本机项目文件夹','选择目录或粘贴完整路径')}
    <label class="field">显示名称<input id="alias" maxlength="100" placeholder="默认使用文件夹名"></label>
    <label class="check"><input type="checkbox" id="link">关联另一套 Continuum 的项目记录（只读）</label>
    <div id="linkFields" hidden>${pathField('runtime','对应的安装目录','含 records/live/control.db 的目录')}
      <p class="muted">只读取匹配的记录和已验收文件，沿用原项目设置。</p></div>
    <div id="localHelp"><h3>初始协作设置</h3>
      <details open><summary>${icon('models')} Agent 模型</summary><div id="initialDispatch"></div></details>
      <details><summary>${icon('context')} 上下文与交接 <small id="modeSummary"></small></summary>${contextFields(initial.context,true)}</details>
      <details><summary>${icon('sliders')} 纠错策略 <small id="repairSummary"></small></summary><div id="initialRepair"></div></details>
      <p class="muted">仅保存新项目偏好。重复添加保留原设置。调用 Skill 时默认监测上下文并提醒，建聊需单独授权。</p>
    </div></div><div class="actions"><button class="primary" id="register">添加项目</button></div>`);
  const dispatch=settings(initial,true);
  const context=bindContext(initial.context);
  const repair=repairSettings(initial,true);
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
    const linked=$('link').checked;
    if (!$('root').reportValidity() || (linked && !$('runtime').reportValidity())) return;
    if (!linked) {
      const invalid=$('localHelp').querySelector('input:invalid,select:invalid');
      if (invalid) {
        invalid.closest('details').open=true;
        invalid.reportValidity();
        return;
      }
    }
    const action = linked ? {action:'link', runtime:$('runtime').value} :
      {action:'add',initial:{dispatch:dispatch(),context:context(),repair:repair()}};
    const {project,existing} = await folderAction({...action,root:$('root').value,name:$('alias').value});
    $('modal').close();
    notify(existing?'项目已存在，保留原设置':linked?'已关联只读项目':'已添加项目');
    await refresh(project,null,true,'overview',true);
  });
}

function saveSettings(project, fields, message) {
  return act(async () => {
    try {
      await request('agent-models', {...identity(project), ...fields});
    } catch (error) {
      if (error.status !== 409) throw error;
      const latest = await projectView(project);
      const key = 'dispatch' in fields ? 'dispatch' : fields.scope ? 'repair' : 'policy';
      const pref = latest[key], global = fields.scope === 'global';
      const actual = global ? pref.shared : pref.preference || pref.repair || pref.context;
      const draft = fields.scope ? fields[key] ?? pref.shared : fields.context;
      const names = {...latest.roles, mode:'方式', warn:'提醒阈值', at:'交接阈值', checks:'自检上限', turns:'总预算',
        minutes:'时限', after:'评审阈值', pause:'暂停阈值', audits:'评审上限', model:'模型', reasoning_effort:'推理强度', early:'提前评审'};
      const diff = Object.keys(actual).filter(k => actual[k] !== draft[k]).map(k =>
        `<li>${esc(names[k] || k)}　${esc(actual[k])} → ${esc(draft[k])}</li>`);
      if (fields.scope === 'project' && pref.inherited !== (fields[key] === null))
        diff.unshift(`<li>继承全局　${pref.inherited ? '是 → 否' : '否 → 是'}</li>`);
      const box = $('error');
      box.hidden = false;
      box.innerHTML = `设置已更新。${diff.length ? '已保存 → 本次草稿' : '当前值与草稿一致。'}
        <ul>${diff.join('')}</ul><div class="row"><button id="reloadPref">载入最新值</button>
        ${diff.length ? '<button id="applyDraft">按所示草稿保存</button>' : ''}</div>`;
      $('reloadPref').onclick = () => {
        ({repair:repairSettings, dispatch:settings, policy:contextSettings})[key](latest);
        if (global) { $(key+'Scope').value = 'global'; $(key+'Scope').onchange(); }
      };
      if ($('applyDraft')) $('applyDraft').onclick = () => saveSettings(project,{...fields,revision:pref.revision},message);
      box.scrollIntoView({block:'nearest'});
      return;
    }
    $('modal').close();
    notify(message);
    await refresh();
  });
}

async function projectView(p) {
  const v = await request('observe?project='+encodeURIComponent(p.id));
  if (v.project !== p.id || !v.dispatch || !v.repair || !v.policy || choice(v)?.created_at !== p.created_at)
    throw Error(v.linkError || '项目已变化，请刷新。');
  return v;
}

function contextSettings(view=state) {
  const p = choice(view), {context, revision} = view.policy;
  modal('上下文与主控交接', `<p>${esc(p.name)}</p>${contextReport(view)}
    ${contextFields(context,revision===0 && !p.linked)}
    <p class="muted">原生实况只提醒更换主控。保存“关闭”会一并关闭实况的上下文监测。任务交接需另行授权，不会修改桌面 Hook。</p>
    <div class="actions"><button id="saveContext" class="primary">保存偏好</button></div>`);
  const values=bindContext(context);
  if (lockSettings(view)) return;
  $('saveContext').onclick = () => {
    const value=values();
    if (!value) return $('modal').close();
    return saveSettings(p,{revision,context:value},'交接偏好已保存');
  };
}

function contextFields(context,implicit=false) {
  return `<label>交接策略<select id="mode">${implicit?'<option value="default" selected>随 Skill 动态提醒</option>':''}${Object.entries(modes).map(([k,v]) =>
      `<option value="${k}" ${!implicit && context.mode === k ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
    <label>提醒阈值 (%)<input required type="number" min="1" max="100" id="warn" value="${context.warn}"></label>
    <label>交接阈值 (%)<input required type="number" min="1" max="100" id="at" value="${context.at}"></label>
    <p id="modeHelp" class="muted" role="status"></p>`;
}

function bindContext(context) {
  const mode = $('mode'), warn = $('warn'), at = $('at');
  const explain = () => {
    const adaptive = mode.value === 'default', off = mode.value === 'off' || adaptive;
    warn.closest('label').hidden = at.closest('label').hidden = adaptive;
    warn.disabled = off;
    at.disabled = off || mode.value === 'notice';
    if (off) warn.value = context.warn;
    if (at.disabled) at.value = Math.max(context.at, Math.min(100,Number(warn.value)));
    warn.setCustomValidity('');
    const invalid = !warn.validity.valid || !at.validity.valid || warn.valueAsNumber > at.valueAsNumber;
    $('modeHelp').classList.toggle('warning', invalid);
    $('modeHelp').textContent = invalid ? '请填 1 到 100 的整数，提醒不能晚于交接。' :
      adaptive ? '根据上下文增长速度、待办和 Agent 协作情况提醒更换主控。需要固定阈值时选择“仅提醒”。' :
      mode.value === 'off' ? '关闭时不触发提醒或交接，阈值保留。' :
      `达到 ${warn.value}% 时提醒。` + (mode.value === 'notice' ? '只提醒，不交接。' :
        `达到 ${at.value}% 时${mode.value === 'ask' ? '先征求确认' : '在已有授权内交接'}，接手时核实模型和剩余回合。`);
    warn.setCustomValidity(warn.valueAsNumber > at.valueAsNumber ? '提醒不能晚于交接。' : '');
    if ($('saveContext')) $('saveContext').disabled = invalid;
    if ($('modeSummary')) $('modeSummary').textContent=mode.selectedOptions[0].textContent+(off?'':' · '+warn.value+'% 提醒');
  };
  explain();
  mode.onchange = warn.oninput = at.oninput = explain;
  // Omit the default when serializing a new project. Explicit off still records a choice.
  return () => mode.value==='default' ? undefined : {mode:mode.value,warn:warn.valueAsNumber,at:at.valueAsNumber};
}

function lockSettings(view) {
  if (!view.readonly && !choice(view).linked) return;
  $('content').querySelectorAll('input,select').forEach(control => { control.disabled = true; });
  $('content').querySelector('.actions').innerHTML = '<p>仅供查看。请在原记录库中更改设置。</p>';
  return true;
}

function dispatchSummary({preference,inherited}) {
  const show=v=>v==='inherit'?'继承':v==='auto'?'智能':label(v);
  return `${inherited?'全局默认':'项目独立'} · 模型 ${show(preference.model)} · 推理 ${show(preference.reasoning_effort)}`;
}

function modelAdvice(view) {
  const cards=Object.entries(view.roles).map(([role,name])=>{
    const group=view.advice?.[role];
    const rows=group?.rows || [];
    const enough=rows.length>1 && rows.every(r=>r.count>=3);
    const tip=group?.suggestion ? '建议参考 '+label(group.suggestion) :
      role==='plan' ? '主控没有独立计量回执' :
      !enough ? '可比证据不足' : group.conflict ? '各组结论不一致' : '指标互有取舍或持平';
    const quality=role==='build'?'双检通过':'双检一致';
    const scope=group ? '<small>'+[group.edit?'修改':'新建',group.files+' 个文件',
      group.testing?'含项目测试':'普通检查',group.mode==='new'?'独立对话':'当前对话'].join(' · ')+'</small>' : '';
    const stats=rows.map(r=>'<p>'+label(r.model)+' · '+quality+' '+r.good+'/'+r.count+
      ' · 需修改 '+r.revise+' 次 · '+(r.ms/1000).toLocaleString('zh-CN')+' 秒 · '+
      r.tokens.toLocaleString('zh-CN')+' Token</p>').join('');
    return '<div class="adviceRow"><b>'+esc(name)+'</b> · '+tip+scope+stats+'</div>';
  });
  return '<section class="advice"><strong>本项目的模型建议</strong><p>仅供参考，保留当前选择。</p>'+
    cards.join('')+'<details><summary>比较依据</summary><p>只比较文件协作初稿。按对话方式、修改方式、文件数与扩展名、项目测试和搭档模型分组，展示双方覆盖最充分的一组。只纳入独立线程的完整宿主回执，每模型至少 3 个任务。</p>'+
    '<p>制作看两项检查都通过的比例。测试和验收看两项结论的一致率，一致仍可能出错。耗时和扣除缓存后的 Token 取中位数。三项均不差且至少一项领先、其他可比组无冲突才建议。任务难度仍可能有差异。</p></details></section>';
}

function settings(view=state,initial=false) {
  const project=initial?{name:'新项目'}:choice(view), {preference,shared,revision,inherited,catalog}=view.dispatch;
  const fields={model:'模型', reasoning_effort:'推理强度'};
  const html=`<div class="repair-scope">
    <label ${initial?'hidden':''}>设置范围<select id="dispatchScope"><option value="project">项目 · ${esc(project.name)}</option><option value="global">全局默认</option></select></label>
    <label id="inheritDispatchRow" class="check"><input type="checkbox" id="inheritDispatch">继承全局策略</label></div>
    <div class="modelGrid">${Object.entries(fields).map(([key,title])=>`<div>
      <label>${title}<select id="mode-${key}" data-role="${key}">
        <option value="auto">智能</option><option value="inherit">继承宿主</option><option value="pin">严格指定</option>
      </select></label>
      <label class="field" hidden>指定${title}标识<input required id="pin-${key}" maxlength="96" list="list-${key}" autocomplete="off"></label>
      <datalist id="list-${key}"></datalist></div>`).join('')}</div>
    <p>只影响后续派发的原生子 Agent，当前主控保持不变。智能由主控按需选择，继承由宿主决定。当次用户要求优先。</p>
    <p class="muted" id="dispatchHint"></p>`;
  if (initial) $('initialDispatch').innerHTML=html;
  else modal('Agent 模型', html + (Object.values(view.advice || {}).some(group=>group?.rows?.length)
      ? '<details><summary>历史文件协作对照</summary>'+modelAdvice(view)+'</details>' : '') +
    '<div class="actions"><button class="primary" id="saveModels">保存偏好</button></div>');
  const scope=$('dispatchScope'), inherit=$('inheritDispatch'), keys=Object.keys(fields);
  const drafts={project:preference,global:shared};
  const pinned=k=>$('mode-'+k).value==='pin';
  const value=k=>pinned(k)?$('pin-'+k).value.trim():$('mode-'+k).value;
  const read=()=>Object.fromEntries(keys.map(k=>[k,value(k)]));
  let current, linked;
  function update() {
    const options=catalog?.models||{}, model=value('model'), effort=value('reasoning_effort');
    const target=model==='inherit'?catalog?.parent:model;
    const levels=model==='auto'?new Set(Object.values(options).flat()):new Set(Object.hasOwn(options,target)?options[target]:[]);
    for (const key of keys) {
      const mode=$('mode-'+key), pin=$('pin-'+key);
      mode.disabled=linked;
      pin.closest('label').hidden=mode.value!=='pin';
      pin.disabled=linked||mode.value!=='pin';
      pin.setCustomValidity(!/^[a-zA-Z0-9][a-zA-Z0-9./_:+-]{0,95}$/.test(value(key)) || ['auto','inherit'].includes(value(key))?'请填写宿主提供的标识。':'');
      const choices=key==='model'?(catalog?.allow_model?Object.keys(options):[]):catalog?.allow_effort?[...levels]:[];
      $('list-'+key).innerHTML=choices.map(v=>`<option value="${esc(v)}"></option>`).join('');
    }
    const unsupported=(pinned('model')&&(!catalog?.allow_model||!Object.hasOwn(options,model))) ||
      (pinned('reasoning_effort')&&(!catalog?.allow_effort||!levels.has(effort)));
    $('dispatchHint').textContent=(catalog?'选项来自本项目 '+date(catalog.at)+' 的主控能力登记。':'首次派发时登记宿主能力后显示可选项，也可先填写标识。')+
      (unsupported?'当前无法确认支持此指定。':'')+'每次派发前重新核对。设置不授予权限，指定无法满足时停止派发。';
  }
  inherit.checked=inherited;
  scope.onchange=inherit.onchange=()=>{
    if (current&&!linked) drafts[current]=read();
    current=scope.value;
    $('inheritDispatchRow').hidden=current==='global';
    linked=current==='project'&&inherit.checked;
    for (const [key,v] of Object.entries(linked?shared:drafts[current])) {
      const mode=$('mode-'+key), pin=$('pin-'+key);
      mode.value=['auto','inherit'].includes(v)?v:'pin';
      pin.value=mode.value==='pin'?v:'';
      mode.onchange=pin.oninput=update;
    }
    update();
  };
  scope.onchange();
  const result=()=>linked?null:read();
  if (initial) return result;
  if (lockSettings(view)) return;
  $('saveModels').onclick=()=>{
    for (const k of keys) if (!$('pin-'+k).reportValidity()) return;
    saveSettings(project, {revision, scope:current, dispatch:result()}, '原生派发偏好已保存');
  };
}

function repairSettings(view, initial=false) {
  const p = initial ? {name:'新项目'} : choice(view), pref = view.repair;
  const titles = {minutes:'时限（分钟，0 不限）', after:'连续失败几次后评审', pause:'累计失败几次后暂停'};
  const number = key => {
    const [min,max] = pref.ranges[key];
    return `<label>${titles[key]}<input type="number" required name="${key}" min="${min}" max="${max}"></label>`;
  };
  const fields=`<div class="repair-scope">
    <label ${initial?'hidden':''}>设置范围<select id="repairScope"><option value="project">项目 · ${esc(p.name)}</option><option value="global">全局默认</option></select></label>
    <label class="check" id="inheritRow"><input type="checkbox" id="inheritRepair">继承全局策略</label></div>
    <form id="repairForm"><div class="repair-body">
    <fieldset id="repairFields">
      <section>${number('after')}${number('pause')}</section>
      <section>${number('minutes')}
        <label class="field">独立评审方式<select name="mode"><option value="auto">自动选择</option>
          <option value="agent">附检查报告</option><option value="blind">独立分析，不附结论</option></select></label></section>
    </fieldset>
    <p id="repairHint" role="status"></p>
    <p class="muted" id="repairApplies"></p></div>
    <div class="actions"><button type="button" id="resetRepair">使用内置推荐值</button><button type="submit" class="primary">保存策略</button></div>
    </form>`;
  if (initial) {
    $('initialRepair').innerHTML=fields;
    $('repairForm').querySelector('.actions').remove();
  } else modal('自主执行与纠错',fields);
  const form = $('repairForm'), scope = $('repairScope'), inherit = $('inheritRepair');
  const control = k => form.elements.namedItem(k);
  const drafts = {project:pref.repair, global:pref.shared};
  const keys = [...Object.keys(titles),'mode'];
  // Retain legacy file-work settings exactly; native work has no fixed turn count.
  const values = () => ({...drafts[current],...Object.fromEntries(keys.map(k =>
    [k,k==='mode'?control(k).value:control(k).valueAsNumber]))});
  let current;
  function update() {
    const linked = current === 'project' && inherit.checked;
    $('repairFields').disabled = linked;
    if (initial) $('repairSummary').textContent=(linked?'继承全局':'项目独立')+' · 累计失败 '+control('pause').value+' 次暂停';
    if ($('resetRepair')) $('resetRepair').disabled = linked;
    const n = k => Number(control(k).value);
    const bad = n('after') >= n('pause');
    control('after').setCustomValidity(bad ? '请将评审阈值设在人工暂停之前。' : '');
    const invalid = Object.keys(titles).some(k => !control(k).validity.valid);
    $('repairHint').classList.toggle('warning', invalid);
    $('repairHint').textContent = bad ? '评审阈值需小于人工暂停阈值。' : invalid ? '请按字段范围填写整数。' :
      '供原生主控判断何时复核、暂停。以用户上限为准，返工前预留复测和独立验收回合。';
    const other = current === 'global' ? 'project' : 'global';
    const unsaved = Object.keys(drafts[other]).some(k => String(drafts[other][k]) !== String((other === 'global' ? pref.shared : pref.repair)[k])) ||
      (other === 'project' && inherit.checked !== pref.inherited);
    $('repairApplies').textContent = (unsaved ? '另一范围有草稿，保存后仅保留当前范围。' : '') +
      (current === 'global' ? '适用于继承全局策略的项目。' :
      linked ? '继承已保存的全局策略。取消继承后可单独调整。' : '仅适用于当前项目。') + '保存只影响新任务，不增加权限或恢复已暂停的任务。';
  }
  function fill(values) {
    for (const k of keys) control(k).value = values[k];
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
  const readRepair = () => current==='project' && inherit.checked ? null : values();
  if (initial) {
    form.onsubmit=e=>e.preventDefault();
    return readRepair;
  }
  if (view.readonly || p.linked) return lockSettings(view);
  $('resetRepair').onclick = () => fill(pref.defaults);
  form.onsubmit = e => {
    e.preventDefault();
    const repair=readRepair();
    saveSettings(p, {revision:pref.revision, scope:current, repair},
      current === 'global' ? '全局纠错策略已保存' : repair ? '项目纠错策略已保存' : '已恢复继承全局策略');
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
    $('cancel').onclick = () => operation === 'trash' ? $('modal').close() : $('bin').click();
    if (purge) {
      $('confirm').disabled = true;
      $('typed').oninput = () => { $('confirm').disabled = $('typed').value !== p.id; };
    }
    $('confirm').onclick = () => act(async () => {
      await request('project-records', {...cmd, action:'confirm', ticket:preview.ticket, typed:purge ? $('typed').value : ''});
      $('modal').close();
      if (operation === 'restore') await refresh(p.id,null,true,'overview',true);
      else if (state.project === p.id) await refresh(null,null,true,'home',true);
      else await refresh();
    });
  });
}

$('addHome').onclick = $('add').onclick = addProject;
$('context').onclick = () => contextSettings();
$('detail').onclick = event => {
  const button = event.target.closest('button');
  if (!button) return;
  const {task,open,file} = button.dataset, p = choice();
  if (button.hasAttribute('data-reason')) return copy([state.detail.id,state.detail.stop].filter(Boolean).join(' · '),'任务信息');
  if (button.hasAttribute('data-copy')) {
    const url = new URL(location.href);
    const params = new URLSearchParams({p:state.project,t:state.detail.id});
    if (state.workspace) params.set('w',state.workspace);
    url.hash = 'task?'+params;
    return copy(url.href,'任务链接');
  }
  if (button.hasAttribute('data-back')) {
    const target = $('list').querySelector('[aria-current=true]') || $('find');
    target.focus({preventScroll:true});
    $('tasks').scrollIntoView({block:'start'});
    return;
  }
  if (task) {
    if (history.state?.source === task) return history.back();
    return openTask(state.project, task, true, {group:'all',source:state.detail.id});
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
  if (!p || offline) return;
  trigger = button;
  trigger.setAttribute('aria-expanded','true');
  const menu = $('options');
  const actions = [
    ['openFolder','folder','打开目录'], ['copyPath','file','复制路径'], ['rename','edit','重命名'],
    ...(p.id === state.project ? [] : [['agents','models','Agent 模型'], ['repair','sliders','纠错策略'], ['handoff','context','上下文与交接']]),
    p.linked ? ['unlink','close','取消只读关联'] : ['trash','archive','移入回收站']
  ];
  menu.innerHTML = `<strong title="${esc(p.root)}">${esc(p.name)}${p.linked ? ' · 只读' : ''}</strong>` +
    actions.map(([key,glyph,title]) => `<button role="menuitem" data-command="${key}" ${state.readonly && !['agents','repair','handoff','copyPath'].includes(key) ? 'disabled' : ''}>${icon(glyph,16)}${title}</button>`).join('');
  menu.hidden = false;
  positionOptions();
  const entries = [...menu.querySelectorAll('button:enabled')];
  entries[0].focus({preventScroll:true});
  menu.onkeydown = e => {
    if (e.key === 'Escape' || e.key === 'Tab') closeOptions(true);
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
    if (cmd === 'copyPath') return copy(p.root,'项目路径');
    if (['agents','repair','handoff'].includes(cmd)) return act(async () => {
      const v = await projectView(p);
      ({agents:settings, repair:repairSettings, handoff:contextSettings})[cmd](v);
    });
    if (cmd === 'unlink') {
      modal('取消只读关联', `<p>从列表移除 ${esc(p.name)} 的关联。原记录库、项目文件和对话均保留，可随时重新关联。</p>
        <div class="actions"><button id="detach" class="danger">取消关联</button></div>`);
      $('detach').onclick = () => act(async () => {
        await folderAction({action:'unlink',...identity(p)});
        $('modal').close();
        if (state.project === p.id) await refresh(null,null,true,'home',true);
        else await refresh();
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
  if (!btn) return;
  if (btn.dataset.project === state?.project) {
    closeOptions();
    foldedProject = foldedProject === state.project ? null : state.project;
    placePages($('pages'));
  } else refresh(btn.dataset.project,null,true,'overview',true);
};
document.addEventListener('pointerdown', e => {
  if (!$('options').contains(e.target) && !trigger?.contains(e.target)) closeOptions();
});
function positionOptions() {
  if (!trigger) return;
  const rect = trigger.getBoundingClientRect(), rail = $('projects').getBoundingClientRect();
  if (rect.bottom <= 0 || rect.top >= innerHeight || rect.right <= rail.left || rect.left >= rail.right || rect.top >= rail.bottom || rect.bottom <= rail.top) {
    return closeOptions();
  }
  const menu = $('options');
  menu.style.left = Math.max(8, Math.min(innerWidth - menu.offsetWidth - 8, rect.right - 30))+'px';
  menu.style.top = Math.max(8, Math.min(innerHeight - menu.offsetHeight - 8, rect.bottom + 3))+'px';
}
$('projects').onscroll = positionOptions;
window.addEventListener('scroll', positionOptions);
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
function filterTasks(next) {
  group = next;
  $('list').scrollTop = 0;
  list();
}
$('totals').onclick = e => {
  const filter = e.target.closest('[data-filter]')?.dataset.filter;
  if (!filter) return;
  filterTasks(filter);
  if (!$('list').querySelector('[aria-current=true]')) {
    const first = $('list').querySelector('[data-task]');
    if (first) refresh(state.project, first.dataset.task,false,'task',true);
  }
};
$('resetFilter').onclick = () => {
  $('find').value = '';
  filterTasks('all');
  $('find').focus();
  revealSelection();
};
$('screen').onclose = () => { if (section === 'task' && !missing) list(); };
async function openTask(project, task, force = false, saved = null) {
  const clicked = document.activeElement?.matches('button, #find');
  await refresh(project, task, force, 'task', true, saved);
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
$('find').oninput = () => filterTasks(group);
$('find').onkeydown = e => {
  if (e.isComposing) return;
  if (e.key === 'Enter') $('list').querySelector('[data-task]')?.click();
};
$('refresh').onclick = async ({currentTarget: button}) => {
  if (stopped || button.hasAttribute('aria-busy')) return;
  button.setAttribute('aria-busy','true');
  const spin = button.querySelector('svg').getAnimations().find(a => a.animationName === 'refresh-turn');
  try {
    if (missing || offline || state?.linkError) await fromLink();
    else await Promise.all([section === 'settings' && nodeStatus(true), refresh(undefined, undefined, true)]);
  } finally {
    // Finish the current turn even for an instant local response.
    if (spin) {
      const turns = Math.max(1, Math.ceil(spin.currentTime / spin.effect.getTiming().duration));
      spin.effect.updateTiming({iterations:turns});
      await spin.finished.catch(() => {}); // Motion preference changed during the request.
    }
    button.removeAttribute('aria-busy');
  }
};
$('modal').oncancel = e => { if (busy) e.preventDefault(); };
$('close').onclick = () => { if (!busy) $('modal').close(); };
$('models').onclick = () => settings();
$('editRepair').onclick = () => repairSettings(state);
$('stop').onclick = () => {
  modal('停止查看服务', '<p>仅在空闲时停止。不会取消正在进行的工作。再次打开请运行 Continuum.exe。</p>' +
    '<div class="actions"><button id="stopNow">确认停止</button></div>');
  $('stopNow').onclick = () => act(async () => {
    await request('local', {action:'stop',confirm:'idle-only'});
    stopped = true;
    ++revision;
    clearTimeout(timer);
    $('modal').close();
    $('notice').hidden = false;
    $('notice').textContent = '查看服务已停止。请关闭窗口后重新打开 Continuum.exe。当前页仅保留上次结果。';
    $('sync').textContent = '服务已停止';
    $('sync').classList.remove('online');
    document.querySelectorAll('input,select').forEach(field => { field.disabled = true; });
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
document.addEventListener('visibilitychange', () => {
  clearTimeout(timer);
  if (!document.hidden) missing || state?.linkError ? fromLink() : refresh();
});
window.addEventListener('pagehide', () => {
  clearTimeout(timer);
});
function fromLink() {
  const [name,query] = location.hash.slice(1).split('?');
  const params = new URLSearchParams(query);
  const saved=name==='versions'?{...history.state,git:gitOptions(params)}:
    name==='run'?{...history.state,runTab:params.get('tab') || 'watch',teamOwner:params.get('owner')}:history.state;
  const pinned=name==='run' && params.get('live')==='1' && !params.has('t') ? true : params.get('t');
  return refresh(params.get('p'),pinned,true,Object.hasOwn(pageNames,name) ? name : params.has('p') ? 'overview' : 'monitor',false,saved);
}
window.addEventListener('hashchange', fromLink);
document.addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b || stopped) return;
  const {page,hash,group:filter,task} = b.dataset;
  if (hash) return copy(hash,'提交号');
  if (ControlRoom.handle(b,section,state)) return;
  if (page==='home') { homeFilter='all'; $('projectSearch').value=''; return refresh(null,null,false,'home',true); }
  if (page) {
    if (page !== section || missing) {
      const target=page==='task' ? lastTask : ['team','run'].includes(page) && section==='task' ? state.detail?.id || null : null;
      refresh(state.project,target,false,page,true);
    }
    return;
  }
  if (b.id==='recover') return state.linkError ? fromLink() :
    refresh(state.project,null,true,state.project?'overview':'home',true);
  if (filter) {
    const rows = filterResult(state.tasks,null,'',filter).tasks;
    const first = filter==='issue' ? rows.find(t=>t.status==='approval') || rows[0] : rows[0];
    return refresh(state.project,first?.id || null,false,'task',true,{group:filter});
  }
  if (task && $('overview').contains(b)) openTask(state.project,task,false,{group:'all'});
});
fromLink();
