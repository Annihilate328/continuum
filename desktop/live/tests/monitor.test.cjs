'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path');
const root = fs.existsSync(path.join(__dirname,'monitor.html')) ? __dirname : path.resolve(__dirname,'..');
const read = file => fs.readFileSync(path.join(root,file),'utf8');
const html = read('monitor.html'), js = read('monitor.js') + '\n' + read('monitor_graph.js');

test('Monitor uses the packaged wordmark and no external assets', () => {
  assert.match(html, /class="brand" src="\/continuum\.svg"/);
  assert.doesNotMatch(html, /(?:src|href)="(?!\/[\w.-]+")/);
});
test('All direct control references have a corresponding element', () => {
  const ids = [...html.matchAll(/\bid="([\w-]+)"/g)].map(m => m[1]);
  assert.equal(new Set(ids).size, ids.length);
  const present = new Set([...ids, ...[...js.matchAll(/pathField\('([\w-]+)'/g)].map(m=>m[1]), ...[...js.matchAll(/\bid="([\w-]+)"/g)].map(m => m[1])]);
  for (const [,id] of js.matchAll(/\$\('([\w-]+)'\)/g)) assert(present.has(id),id);
});
test('Buttons without text have accessible names', () => {
  for (const [tag] of html.matchAll(/<button\b[^>]*><\/button>/g)) assert.match(tag, /aria-label="[^"]+"/);
  // The narrow layout hides the trash count and leaves just its icon.
  assert.match(js, /\$\('bin'\)\.setAttribute\('aria-label'/);
});
test('Graph controls and the router load before the viewer at every width', () => {
  assert.match(html, /team_graph\.js[\s\S]*monitor_graph\.js[\s\S]*monitor\.js/);
  assert.doesNotMatch(read('monitor.css'), /team-graph__wires[^{]*\{[^}]*display\s*:\s*none/);
  for (const key of ['in','out','fit','expand'])
    assert.match(js, new RegExp('data-map="' + key + '"[^>]+aria-label='));
  assert.match(js, /aria-haspopup="menu"/);
  assert.doesNotMatch(html, /id="manage"/);
});

test('A late Git response cannot clear or replace the active project', async () => {
  const box = {replaceChildren() { this.innerHTML = ''; }};
  const pending = [];
  const source = js.slice(js.indexOf('function gitQuery('), js.indexOf('function list()'));
  const refresh = require('node:vm').runInNewContext('let gitRead, stopped = false;\n' + source + '\nrefreshGit', {
    URLSearchParams, $: () => box, gitLine: data => data,
    request: () => new Promise(resolve => pending.push(resolve))
  });
  const first = refresh('a', true);
  await refresh('a', false);
  assert.equal(pending.length, 1);
  const second = refresh('b', true);
  const latest = refresh('a', true);
  await refresh('a', false);
  assert.equal(pending.length, 3);
  pending[2]('current');
  await latest;
  pending[0]('old');
  pending[1]('other');
  await Promise.all([first, second]);
  assert.equal(box.innerHTML, 'current');
  const changed = refresh('b', false);
  assert.equal(box.innerHTML, '');
  pending[3]('new');
  await changed;
  assert.equal(box.innerHTML, 'new');
});

test('Project and global repair edits stay separate until the selected scope is saved', async () => {
  const defaults = {checks:4, turns:10, minutes:0, after:2, audits:1, pause:3, early:true, mode:'auto', model:'review'};
  const fields = Object.fromEntries(Object.keys(defaults).map(k => [k, {validity:{valid:true}, setCustomValidity() {}}]));
  const ui = {repairForm:{elements:{namedItem:k => fields[k]}}, repairScope:{value:'project'},
    repairFields:{}, inheritRow:{}, inheritRepair:{}, repairHint:{classList:{toggle() {}}},
    repairApplies:{}, resetRepair:{}, modal:{close() {}}};
  const saved = [];
  const edit = require('node:vm').runInNewContext(js.slice(js.indexOf('function repairSettings('),
    js.indexOf('const operations =')) + '\nrepairSettings', {
    $:id => ui[id], choice:() => ({}), identity:() => ({}), esc:String, modal() {},
    saveSettings:(_,body) => saved.push(body)
  });
  edit({channels:[],repair:{defaults,shared:defaults,repair:defaults,inherited:true,ranges:new Proxy({}, {get:()=>[1,12]})}});
  const inherit = value => { ui.inheritRepair.checked = value; ui.inheritRepair.onchange(); };
  const scope = value => { ui.repairScope.value = value; ui.repairScope.onchange(); };
  const save = () => ui.repairForm.onsubmit({preventDefault() {}});
  assert(ui.repairFields.disabled);
  inherit(false);
  fields.checks.value = '6';
  inherit(true);
  scope('global');
  fields.checks.value = '7';
  save();
  assert.equal(saved[0].repair.checks,7);
  scope('project');
  assert(ui.repairFields.disabled);
  inherit(false);
  assert.equal(fields.checks.value,'6');
  fields.audits.value = '0';
  ui.repairForm.oninput();
  assert(fields.after.disabled && fields.mode.disabled && fields.model.disabled);
  save();
  assert.equal(saved[1].repair.checks,6);
  assert.equal(saved[1].repair.audits,0);
  inherit(true);
  save();
  assert.equal(saved[2].repair,null);
});

test('One filter counts the same rows it can display, including searchable history', () => {
  assert.doesNotMatch(html, /id="status"/);
  const select = require('node:vm').runInNewContext(
    js.slice(js.indexOf('const bucket'), js.indexOf('const pill')) +
    js.slice(js.indexOf('function filterResult('), js.indexOf('function list()')) + '\nfilterResult');
  const rows = ['completed','running','failed','pending'].map((status,id) =>
    ({status, id:'T'+id, title:'标题', history_of:id===2 ? 'T0' : null}));
  for (const [key, selected, total] of [['',null,3],['','T2',4],['标题',null,4],['t2',null,1],['missing',null,0]]) {
    for (const group of ['all','issue','live','done']) {
      const {counts,tasks} = select(rows,selected,key,group);
      assert.equal(counts.all,total);
      assert.equal(counts.live+counts.issue+counts.done,total);
      assert.equal(counts[group],tasks.length);
    }
  }
});

test('Preference changes retain project identity and close only after success', async () => {
  let closed = false, saved;
  const save = require('node:vm').runInNewContext(
    js.slice(js.indexOf('function saveSettings('),js.indexOf('function contextSettings(')) + '\nsaveSettings', {
      act:fn=>fn(), identity:p=>({project_id:p.id,created_at:p.created_at}), notify(){}, refresh(){},
      $:()=>({close(){closed=true;}}), request:async (_,body)=>{saved=body;if(!body.revision)throw Error('conflict');}
    });
  const project={id:'a',created_at:'date'};
  await assert.rejects(save(project,{revision:0}),/conflict/);
  assert.equal(closed,false);
  await save(project,{revision:1,repair:null});
  assert.equal(closed,true);
  assert.deepEqual({...saved},{project_id:'a',created_at:'date',revision:1,repair:null});
});

test('Overview scopes counts to primary tasks and separates actual running turns', () => {
  const load = (a,b) => js.slice(js.indexOf(a),js.indexOf(b));
  const overview = require('node:vm').runInNewContext(
    load('const bucket','const pill') + load('function filterResult(', 'function list()') +
    load('function overview(', 'function displaySection(') + '\noverview',
    {esc:String,icon:()=>'',date:String,pill:String});
  const rows = ['running','pending','completed','cancelled'].map((status,i) =>
    ({id:'t'+i, updated:String(i), status, active:0}));
  rows.push({...rows[1],id:'old',history_of:'t2'});
  const html = overview(rows);
  assert.match(html,/当前执行回合 0/);
  assert.match(html,/全部任务<\/small><b>4/);
  assert.match(html,/待处理<\/small><b>1/);
  assert.match(html,/已结束<\/small><b>2/);
  assert.doesNotMatch(html,/data-task="old"/);
  assert.deepEqual(rows.map(r=>r.id),['t0','t1','t2','t3','old']);
});

test('Native plans, receipts and blocked work stay distinct and escaped', () => {
  const clip = (a,b) => js.slice(js.indexOf(a),js.indexOf(b));
  const render = require('node:vm').runInNewContext(
    clip('const esc =','const date =') + 'const state={demo:false};\n' + clip('const threadLink =','const elapsed =') +
    clip('function nativeTeam(', 'function detailMarkup(') + '\n' + 'nativeTeam', {Visual:{}});
  const plan = {plans:[{label:'综合任务',reason:'<script>'}],planned:['独立验收'],gaps:['独立验收'],agents:[]};
  assert.match(render(plan,'running'),/待独立验收[\s\S]*尚无子 Agent 登记/);
  assert.match(render({...plan,restriction:'no budget'},'paused'),/验收受限[\s\S]*no budget/);
  const agent = {label:'独立验收',status:'accepted',title:'<unsafe>',report:'<img>',thread:'/root/check',
    decision:'ok',basis:'<v1>'};
  const done = render({...plan,agents:[agent],gaps:[],basis:'<v1>',rejections:1},'completed');
  assert.match(done,/已退回 1 次[\s\S]*已登记 1 项分工[\s\S]*主控裁决/);
  assert.doesNotMatch(done,/<(script|unsafe|img|v1)>|尚缺|尚无子/);
  assert.match(render({...plan,planned:[],gaps:[]},'running'),/主控直接核验/);
});

test('Known usage is summed without turning absent receipts into zero', () => {
  const usage = require('node:vm').runInNewContext(
    js.slice(js.indexOf('function jobUsage('),js.indexOf('function jobLine(')) + '\njobUsage');
  assert.match(usage([],true),/原生协作.*Token 用量不可用/);
  assert.match(usage([{used:5,cached:7},{used:4,cached:1},{}]),/非缓存 9 · 缓存 8 tokens · 1 个回合数据不全/);
  assert.match(usage([{used:0,cached:null}]),/非缓存 0 · 缓存 待核对/);
});

test('Timeline labels distinguish host duration and registration age', () => {
  const elapsed = require('node:vm').runInNewContext(
    js.slice(js.indexOf('const elapsed ='),js.indexOf('let offline =')) + '\nelapsed');
  const job = {started:'2026-01-01T00:00:00Z',updated:'2026-01-01T00:00:16Z'};
  assert.equal(elapsed(job), '登记至更新 16 秒');
  assert.equal(elapsed({...job,duration:3000}), '宿主耗时 3 秒');
  assert.equal(elapsed({...job,duration:3000,partial:{}}), '部分回执 3 秒');
  assert.equal(elapsed({}), '时长未知');
});

test('Timing reports distinguish registrations, measured host seconds and waits', () => {
  const render = require('node:vm').runInNewContext(
    js.slice(js.indexOf('function timingProfile('),js.indexOf('function detailMarkup(')) + '\ntimingProfile');
  const known = {measured:2,total:3,cumulative:12,covered:8};
  assert.match(render({registered_us:known}), /登记至回传.*2\/3[\s\S]*无法核实实际运行/);
  const report = render({host_s:known,stages_s:{repair:7,retest:5},
    queue:{measured:1,admitted:2,max_us:4000000,waiting:1,withdrawn:1}});
  assert.match(report, /累计 12 秒 · 区间并集 8 秒[\s\S]*返工 7 秒[\s\S]*max="12" value="7"[\s\S]*复测 5 秒[\s\S]*max="12" value="5"[\s\S]*最长 4 秒/);
  assert.match(render({host_s:{measured:0,total:1,cumulative:null,covered:null}}),/累计 未知/);
});

test('A native task needing a new check is actionable in home, project and task filters', () => {
  const load = (a,b) => js.slice(js.indexOf(a),js.indexOf(b));
  const {homeData,overview,filterResult} = require('node:vm').runInNewContext(
    load('const esc =','const date =') + load('function filterResult(', 'function list()') +
    load('function homeData(', 'function homeView(') + load('function overview(', 'function displaySection(') +
    '\n({homeData,overview,filterResult})', {Visual:{icon:()=>''},date:String});
  const alert={status:'running',id:'a',headline:'<alert>',updated:'1',attention:'需按新版本复测',running:0};
  const rows=[alert,{status:'running',id:'b',updated:'2',native_active:2,running:0}];
  const home=homeData({activity:rows});
  assert.deepEqual([home.running,home.native,home.live,home.issues.length],[0,2,1,1]);
  assert.equal(filterResult(rows,null,'','issue').tasks[0].id,'a');
  const html=overview(rows);
  assert.match(html,/当前执行回合 0 · 原生登记中 2 项/);
  assert.match(html,/attentionItem" data-task="a".*需按新版本复测.*&lt;alert&gt;/);
  assert.doesNotMatch(html,/<alert>/);
});

test('Issue timeline separates prior findings, current hypothesis, unavailable drafts and restart evidence', () => {
  const load=(a,b)=>js.slice(js.indexOf(a),js.indexOf(b));
  const {investigationTrail,repairSignal} = require('node:vm').runInNewContext(
    load('const esc =','const {icon}') + load('function repairSignal(', 'function detailMarkup(')+
    '\n({investigationTrail,repairSignal})');
  const items=[{issue_id:'<one>',draft:2,hypothesis:'A',probe:'P',materialized:true},
    {issue_id:'two',draft:3,hypothesis:'B',probe:'Q',materialized:true},
    {issue_id:'<one>',draft:4,materialized:false,compares:2,progress:'partial',finding:'<evidence>',
     exclusion:'<prior>',reopen:'<reason>',hypothesis:'<C>',probe:'<R>'}];
  const html=investigationTrail(items);
  assert.match(html,/&lt;one&gt;[\s\S]*第 2 稿 · 部分改善[\s\S]*&lt;prior&gt;[\s\S]*第 4 稿（尚无候选）[\s\S]*&lt;reason&gt;[\s\S]*&lt;C&gt;[\s\S]*&lt;R&gt;/);
  assert.doesNotMatch(html,/<(one|evidence|prior|reason|C|R)>/);
  assert.equal(html.match(/class="issueChain"/g).length,2);
  assert.equal(investigationTrail(undefined),'');
  const d={repair:{audit_at_risk:true}};
  assert.match(repairSignal(d,'checking'),/诊断额度风险/);
  assert.equal(repairSignal(d,'cancelled'),'');
  assert.equal(repairSignal({...d,stop:'hold'},'blocked'),'');
  assert.match(repairSignal({repair:{unconfirmed:true}},'checking'),/待核实/);
});

test('Historic approvals before cutoff never look like a current pass', () => {
  const clip = (a,b) => js.slice(js.indexOf(a),js.indexOf(b));
  const render = require('node:vm').runInNewContext(
    clip('const esc =','const date =') + 'const state={demo:false};\n' + clip('const threadLink =','const elapsed =') +
    clip('function nativeTeam(', 'function detailMarkup(') + '\nnativeTeam', {Visual:{}});
  const team={planned:['独立验收'],plans:[],gaps:['独立验收'],profile:{before_cutoff:['old'],hint:'<hint>'},
    agents:[{id:'old',title:'review',label:'独立验收',status:'accepted',basis:'v1'}]};
  const html=render(team,'running');
  assert.match(html,/&lt;hint&gt;[\s\S]*历史验收[\s\S]*不能作为当前版本/);
  assert.doesNotMatch(html,/已验收|<hint>/);
  assert.doesNotMatch(render(team,'cancelled'),/待核实|&lt;hint&gt;/);
  team.agents[0].role='test';
  const mixed=render({...team,profile:{},basis:'v2'},'running');
  assert.match(mixed,/历史验收[\s\S]*检查版本与当前依据不一致/);
  assert.doesNotMatch(mixed,/已验收/);
});

function detailRenderer() {
  const clip = (a,b) => js.slice(js.indexOf(a),js.indexOf(b));
  const render = require('node:vm').runInNewContext(
    clip('const esc =','let group =') + 'const state={demo:false};\n' + clip('const threadLink =','const elapsed =') +
    clip('function jobUsage(', 'const cards =') + '\ndetailMarkup', {Visual:{icon:()=>''}});
  return render;
}

test('Stopped manual review is historical on a cancelled task', () => {
  const render=detailRenderer();
  const detail={id:'x',jobs:[],assignments:[],manual:true,stop:'hold'};
  const draw=status=>render({detail,tasks:[{id:'x',title:'task',status}]});
  assert.match(draw('blocked'),/等待人工审核[\s\S]*请在原对话/);
  assert.match(draw('cancelled'),/已取消[\s\S]*历史停止原因[\s\S]*hold/);
  assert.doesNotMatch(draw('cancelled'),/等待人工审核|请在原对话/);
});

test('The current issue and its prior draft remain visible while a candidate is pending', () => {
  const render=detailRenderer();
  const pending={id:'x',jobs:[],assignments:[],repair:{},issues:[{
    issue_id:'R-02',draft:3,compares:2,hypothesis:'<next>',probe:'check again',
    materialized:false,progress:'same',finding:'still present'}],history:[{summary:'<earlier>'}]};
  const html=render({detail:pending,tasks:[{id:'x',title:'task',status:'running'}]});
  assert.match(html,/问题追溯[\s\S]*第 3 稿（尚无候选）[\s\S]*still present[\s\S]*&lt;next&gt;[\s\S]*&lt;earlier&gt;/);
  assert.doesNotMatch(html,/NaN|未用子回合|<next>|<earlier>/);
});

test('Partial host readings stay visible without entering the token total', () => {
  const {jobUsage,jobLine} = require('node:vm').runInNewContext(
    js.slice(js.indexOf('function jobUsage('), js.indexOf('function testReport(')) +
    '\n({jobUsage,jobLine})', {label:String});
  const incomplete = ['unknown','failed'].map(status =>
    ({status, used:null, cached:null, partial:{used:20,cached:5}}));
  const only = jobUsage(incomplete);
  assert.match(only,/非缓存 待核对 · 缓存 待核对.*2 个回合用量未确认/);
  assert.doesNotMatch(only,/非缓存 40|缓存 10/);
  const mixed = jobUsage([...incomplete, {used:7,cached:0}, {}]);
  assert.match(mixed,/非缓存 7 · 缓存 0 tokens · 1 个回合数据不全.*2 个回合用量未确认/);
  for (const job of incomplete) {
    assert.match(jobLine(job),/用量未确认.*部分读数.*非缓存 20 · 缓存 5 tokens/);
  }
  assert.match(jobLine({...incomplete[0],partial:{used:0,cached:null}}),/非缓存 0 · 缓存 待核对/);
  assert.match(jobUsage([{status:'running',used:2,cached:1}]),/进行中/);
  assert.doesNotMatch(jobUsage([{status:'completed',used:2,cached:1}]),/未确认|进行中/);
});

test('Version details are opt-in and distinguish missing data, untracked and partial changes', () => {
  const source = js.slice(js.indexOf('const branchArt'),js.indexOf('async function refreshGit('));
  const draw = require('node:vm').runInNewContext(source+'\ngitLine', {
    icon:()=>'',esc:x=>String(x??''),empty:String,date:String
  });
  const repo = {state:'repository',branch:'topic',tracking:{state:'unborn'},changed:2,
    counts:{staged:1,unstaged:1,untracked:1,conflicts:0},files:[
      {name:'one.txt',status:'MM'},{name:'two.txt',status:'??'}]};
  assert.doesNotMatch(draw(repo,false),/one.txt|two.txt/);
  assert.match(draw(repo,true),/one.txt.*部分暂存[\s\S]*two.txt.*未跟踪/);
  assert.match(draw({...repo,changed:undefined},false),/无法核对/);
  const branches=[{name:'topic',ref:'refs/heads/topic',local:true,current:true},
    {name:'up/topic',ref:'refs/remotes/up/topic',local:false,unique:true}];
  const html=draw({...repo,branches},true,'branches');
  assert.match(html,/当前[\s\S]*远程跟踪 · up[\s\S]*有独有提交/);
  assert.doesNotMatch(html,/one.txt/);
  assert.match(draw({...repo,branches},true,'history','refs/remotes/up/topic'),/up\/topic" selected/);
  assert.equal(draw({state:'directory',message:'目录'}),'目录');
});

test('Remote snapshots keep local history separate from remote-only tips and failed checks', () => {
  const draw = require('node:vm').runInNewContext(
    js.slice(js.indexOf('const branchArt'),js.indexOf('async function refreshGit('))+'branchRows',
    {icon:()=>'',esc:x=>String(x??''),date:String});
  const remote={name:'up',fetch:'github.com/test/repo',refreshable:true};
  const git={remotes:[remote],branches:['main','gone'].map(k=>({name:'up/'+k,ref:'refs/remotes/up/'+k,id:'aa'}))};
  assert.match(draw(git),/刷新远端分支[\s\S]*尚未查询/);
  remote.snapshot={at:'today',branches:[{name:'main',id:'bb'},{name:'新增',id:'cc'}]};
  const html=draw(git);
  assert.match(html,/远端 2 · 上次成功 today[\s\S]*远端提交[\s\S]*仅本机跟踪[\s\S]*仅远端/);
  assert.match(html,/data-hash="bb"/);
  assert.doesNotMatch(html,/data-ref="[^"]*新增/);
  remote.snapshot.failed=true;
  assert.match(draw(git),/保留上次结果[\s\S]*新增/);
  remote.snapshot={at:'tomorrow',branches:[]};
  assert.match(draw(git),/远端 0 · 上次成功 tomorrow/);
  assert.doesNotMatch(draw({remotes:[{name:'up'}]}),/刷新远端分支/);
});

test('Home excludes completed work from attention and counts only running jobs', () => {
  const project = require('node:vm').runInNewContext(
    js.slice(js.indexOf('const bucket'),js.indexOf('const pill'))+
    js.slice(js.indexOf('function homeData('),js.indexOf('function homeView('))+'homeData');
  const p=project({total:14,activity:['queued','executing','approval','unknown'].map(status=>
    ({status,running:status==='executing'?2:0}))});
  assert.deepEqual([p.all,p.live,p.running,p.issues.length],[14,2,2,2]);
});

test('Retry and background refresh preserve the selected linked project and task', async () => {
  const routes=[], urls=[];
  const panel={dataset:{},replaceChildren(){},classList:{toggle(){}},querySelector(){return null;}};
  const context={
    ControlRoom:{has:()=>false},
    URLSearchParams, cards:new Map(), clearTimeout(){}, setTimeout(fn){context.poll=fn;},
    location:{hash:'#overview?p=first',pathname:'/',search:''}, document:{hidden:false},
    history:{pushState(s,t,url){urls.push(url);},replaceState(s,t,url){urls.push(url);}},
    $:()=>panel, MonitorGraph:{attach(){}}, closeOptions(){}, render(){}, revealSelection(){},
    remember(){},nodeStatus(){},window:{scrollTo(){}}, request:async url=>{
      routes.push(url);
      return {project:'second',tasks:[],linkError:'unavailable',ledger:'local'};
    }
  };
  const refresh=require('node:vm').runInNewContext(`
    let state={project:'first'}, section='overview', revision=0, stopped=false, timer, missing,
        shown, group, lastTask, offline, trigger, lastSync, gitRead;
    ${js.slice(js.indexOf('async function refresh('),js.indexOf('function revealSelection('))}
    refresh`,context);
  await refresh('second','task-1',false,'task',true);
  assert.equal(urls[0],'/#task?p=second&t=task-1');
  await context.poll();
  assert.deepEqual(routes,['observe?project=second&task=task-1','observe?project=second&task=task-1']);
});

test('Node status is passive on entry and scoped to local settings', async () => {
  const calls=[], status={}, refresh={}, panel={nodeStatus:status,refresh};
  const ctx={section:'settings',state:{},choice:()=>({}),$:id=>panel[id],
    request:async (path,body)=>{ calls.push([path,body?.action]); return {text:'Node.js'}; }};
  refresh.setAttribute=()=>{};
  const show=require('node:vm').runInNewContext(
    js.slice(js.indexOf('let nodeRead'), js.indexOf('async function refresh('))+'\nnodeStatus',ctx);
  await show();
  assert.match(status.textContent,/刷新/);
  await show(true);
  assert.match(status.textContent,/Node\.js$/);
  ctx.choice=()=>({linked:true});
  await show(true);
  assert.ok(status.hidden);
  ctx.choice=()=>({});
  ctx.state.readonly=true;
  await show(true);
  assert.deepEqual(calls,[['local?node',undefined],['local','check-node']]);
});
