'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path'), fs=require('node:fs'), vm=require('node:vm');
const read=file=>fs.readFileSync(path.resolve(__dirname,'..',file),'utf8');
const monitor=read('monitor.js'), operations=read('operations.js');

test('Task graph renders branch dependencies and chronological turns without changing their order',()=>{
  const {render}=vm.runInNewContext(read('team_graph.js')+'\nwindow.TeamGraph',
    {window:{},esc:v=>String(v).replaceAll('<','&lt;')});
  const graph=(nodes,flow)=>render(nodes,String,flow);
  const node=(...depends)=>({depends});
  const branch=graph({review:node('a','b'),b:node('plan'),plan:node(),a:node('plan')},{});
  const ids=html=>[...html.matchAll(/data-team-graph-node="(\w+)"/g)].map(m=>m[1]);
  const edges=html=>[...html.matchAll(/data-from="(\w+)" data-to="(\w+)"/g)].map(m=>m[1]+'-'+m[2]);
  assert.deepEqual(ids(branch),['plan','a','b','review']);
  assert.equal(branch.match(/class="team-graph__level"/g).length,3);
  assert.deepEqual(edges(branch),['plan-a','plan-b','a-review','b-review']);
  assert.match(graph({plan:node()},{reason:'<draft>'}),/&lt;draft>/);
  const turns=graph({0:node(),1:node('0'),2:node('1')});
  assert.deepEqual(ids(turns),['0','1','2']);
  assert.deepEqual(edges(turns),['0-1','1-2']);
  assert.doesNotMatch(graph({0:node()}),/planning/);
});

test('Project menu verifies native dispatch preferences and the original project identity',async()=>{
  const p={id:'p',created_at:'today'}, data={project:'p',policy:{},repair:{},dispatch:{},p};
  const view=vm.runInNewContext(monitor.slice(monitor.indexOf('async function projectView('),
    monitor.indexOf('function contextSettings('))+'projectView',{request:async()=>data,choice:v=>v.p});
  assert.equal(await view(p),data);
  await assert.rejects(view({...p,created_at:'old'}),/项目已变化/);
  delete data.dispatch;
  data.preference={};
  await assert.rejects(view(p),/项目已变化/);
});

test('Model comparison leaves selections intact and labels missing evidence',()=>{
  const advice=vm.runInNewContext(monitor.slice(monitor.indexOf('function modelAdvice('),
    monitor.indexOf('function settings('))+'modelAdvice',{esc:String,label:String});
  const view={roles:{plan:'主控',build:'制作',test:'测试'},preference:{models:{build:'A'}}};
  assert.match(advice(view),/可比证据不足/);
  view.advice={build:{rows:['A','B'].map(model=>({model,count:3,good:3,revise:0,ms:400,tokens:125})),
    suggestion:'B',files:2,testing:true,mode:'current'}};
  const before=JSON.stringify(view), html=advice(view);
  assert.match(html,/建议参考 B/);
  assert.match(html,/双检通过 3\/3 · 需修改 0 次 · 0.4 秒 · 125 Token/);
  assert.doesNotMatch(html,/<select|<input|<button/);
  assert.equal(JSON.stringify(view),before);
});

test('Acceptance checks and blockers do not disclose unescaped text',()=>{
  const progress=vm.runInNewContext(operations.slice(operations.indexOf('function checkProgress('),
    operations.indexOf('function agents('))+'checkProgress',
    {esc:value=>String(value).replaceAll('<','&lt;'),gauge:String});
  const html=progress({alerts:[{title:'额度受限'}],acceptance:{required:2,missing:['安全复核'],
    retries:1,waiting:['<work>'],pending:true}});
  assert.match(html,/必需职责 1 \/ 2/);
  assert.match(html,/先回收并固定版本 · &lt;work>/);
  assert.match(html,/额度受限/);
  assert.doesNotMatch(html,/<work>/);
  assert.match(operations,/alerts:'M18/);
  assert.doesNotMatch(operations,/opBy|tokens:|用量明细|Token 分布/);
});

function topology() {
  return vm.runInNewContext(operations.replace('return {names,has,render,handle,selectedLive};','return {agents,filters,selectedLive,view:id=>perspective=id};')+
    '\nControlRoom',{esc:String,models:{},statusText:{},document:{addEventListener(){}}});
}

test('Ten native assignments share a rail without conflating reused identifiers or inventing a model',()=>{
  const {agents,filters}=topology();
  const rows=[{id:'t',p:{id:'p'},status:'running',title:'main',owner:'lead',
    agents:Array.from({length:10},(_,i)=>({id:String(i),status:'accepted',title:'item'+i,
      thread:'/root/check'+(i%7),inferred:true,depends:[]}))}];
  const html=agents({rows,scoped:true});
  assert.match(html,/10 个分工 · 7 个分工对话标识/);
  assert.equal((html.match(/class="op-rail"/g)||[]).length,1);
  assert.equal((html.match(/class="op-branch"/g)||[]).length,10);
  assert.equal((html.match(/class="node-thread"/g)||[]).length,11);
  assert.equal((html.match(/<small>同标识 2\/2/g)||[]).length,3);
  assert.match(html,/没有执行模型回执/);
  assert.doesNotMatch(html,/op-dependency|node-model|未上报/);
  filters.node='7';
  const selected=agents({rows,scoped:true});
  assert.match(selected,/data-op-node="7" aria-pressed="true"/);
  assert.match(selected,/\/root\/check0 · 同标识 2\/2/);
  assert.equal((selected.match(/class="op-branch is-selected"/g)||[]).length,1);
});

test('Only declared dependencies have arrows and each model retains its source',()=>{
  const {agents,filters}=topology();
  const rows=[{id:'t',p:{id:'p'},title:'main',status:'running',ownerSessionModel:'session',
    agents:[{id:'a',title:'A',status:'accepted',requested:'declared',depends:[]},
      {id:'b',title:'B',status:'running',role:'execution',model:'actual',requested:'plan',depends:['a']}]}];
  agents({rows,scoped:true});
  filters.node='b';
  const html=agents({rows,scoped:true});
  assert.equal((html.match(/class="op-branch"/g)||[]).length,1);
  assert.equal((html.match(/class="op-dependency is-selected"/g)||[]).length,1);
  assert.match(html,/会话模型<\/span><strong class="node-model">session/);
  assert.match(html,/登记模型<\/span><strong class="node-model">declared/);
  assert.match(html,/执行模型<\/span><strong class="node-model">actual/);
  assert.match(html,/前置分工<\/dt><dd>A（已验收）/);
});

test('A direct dependency spanning an intermediate tier bypasses the card',()=>{
  const layout=vm.runInNewContext(operations.slice(operations.indexOf('function layout('),
    operations.indexOf('function modelInfo('))+'layout');
  const list=[['',[]],['a',[]],['b',['a']],['c',['a','b']]].map(([id,depends])=>({id,depends,displayModel:''}));
  const graph=layout(list,list[3]);
  assert.equal((graph.wires.match(/op-dependency/g)||[]).length,3);
  assert.equal((graph.wires.match(/op-dependency is-selected/g)||[]).length,2);
  const lane=graph.wires.match(/H([0-9.]+)V([0-9.]+)H([0-9.]+)V/);
  assert.ok(lane && +lane[1]<list[2].x && +lane[2]<list[2].y && +lane[3]>list[2].x+graph.w);
});

function relationFixture(){
  const agent=(id,thread,status,extra={})=>({
    id,nodeKey:'a:'+id,thread,title:id,roleLabel:'核对',status,edges:[],collaboration:'原生协作',...extra
  });
  const node=(id,kind,parents=[],rounds=[])=>({
    id,kind,thread:id,title:id,roleLabel:kind,status:'registered',parents,rounds
  });
  const agents=[agent('build','child','accepted'),agent('first','checker','rejected',{edges:['a:build']}),
    agent('next','checker','accepted',{retryOf:'a:first',parentKey:'a:build'}),
    agent('old','older','issued',{inferred:true})];
  const nodes=[node('lead','lead',[{id:'prior',kind:'handoff'}]),node('source','origin'),
    node('prior','previous',[{id:'source',kind:'origin'}]),node('child','agent',[{id:'lead',kind:'delegate'}],['a:build']),
    node('checker','agent',[{id:'child',kind:'delegate'}],['a:first','a:next']),node('older','agent',[],['a:old'])];
  const events=['登记分工','退回','重新派发','验收通过'].map((kind,i)=>({kind,title:'已核实',nodeKey:i<2?'a:first':'a:next'}));
  return {id:'test',p:{id:'p'},title:'main',status:'registered',owner:'lead',agents,relations:{nodes,events}};
}

test('Dialogue and round graphs have distinct edges, focus, and immutable source records',()=>{
  const {agents,filters,view}=topology();
  const rows=[relationFixture()];
  const input=JSON.stringify(rows), show=()=>agents({rows,scoped:true});
  const initial=show();
  assert.match(initial,/data-op-node="lead" aria-pressed="true"/);
  assert.match(initial,/data-op-view="threads" aria-pressed="true"/);
  assert.match(initial,/data-op-lead="lead"/);
  assert.equal((initial.match(/<path class="op-delegate/g)||[]).length,2);
  assert.equal((initial.match(/<path class="op-handoff/g)||[]).length,1);
  assert.equal((initial.match(/<path class="op-origin/g)||[]).length,1);
  assert.equal((initial.match(/data-op-node=/g)||[]).length,6);
  assert.doesNotMatch(initial,/op-rail|op-branch|op-dependency|op-retry/);
  filters.node='checker';
  const details=show();
  assert.equal((details.match(/data-op-round=/g)||[]).length,2);
  assert.match(details,/第 2 轮/);
  filters.node='older';
  assert.match(show(),/上级对话<\/dt><dd>未知/);
  view('assignments');
  filters.node='a:next';
  const work=show();
  assert.equal((work.match(/data-op-node=/g)||[]).length,4);
  assert.equal((work.match(/<path class="op-dependency/g)||[]).length,1);
  assert.equal((work.match(/<path class="op-retry/g)||[]).length,1);
  assert.match(work,/派发方<\/dt><dd>核对 · build/);
  assert.doesNotMatch(work,/op-rail|op-delegate|op-handoff/);
  view('events');
  assert.match(show(),/登记分工[\s\S]+退回[\s\S]+重新派发[\s\S]+验收通过/);
  assert.equal(JSON.stringify(rows),input);
});

test('A controller change keeps paths separate, an unclaimed handoff has no controller action',()=>{
  const {agents,view}=topology();
  const t=relationFixture();
  t.owner=null;
  t.relations.nodes.shift();
  t.agents[1].thread=t.agents[2].thread='/root/check';
  t.agents[1].dialogueKey='before';
  t.agents[2].dialogueKey='after';
  const show=()=>agents({rows:[t],scoped:true});
  assert.doesNotMatch(show(),/data-op-lead|打开任务主控/);
  view('assignments');
  assert.doesNotMatch(show(),/第 1 \/ 2 轮/);
  t.agents[1].dialogueKey='after';
  assert.match(show(),/第 1 \/ 2 轮/);
});

test('Unresolved work and missing independent checks stay visible even with no other gaps',()=>{
  const t=relationFixture();
  t.acceptance={required:0,missing:[],waiting:[],retries:1,unresolved:['draft'],needsCheck:true};
  const html=topology().agents({rows:[t],scoped:true});
  assert.match(html,/已派发分工，尚未登记必需的独立检查职责/);
  assert.match(html,/退回后尚未验收修复的分工 · draft/);
  assert.doesNotMatch(html,/待主控结案/);
});

test('Seven direct delegates use one explicit trunk with separate selectable branches',()=>{
  const {agents,filters}=topology(), t=relationFixture();
  const delegates=Array.from({length:7},(_,i)=>({id:'worker-'+i,kind:'agent',
    thread:'agent-'+i,roleLabel:'执行',title:'分工'+i,status:'active',parents:[{id:'lead',kind:'delegate'}]}));
  t.relations.nodes=[{...t.relations.nodes[0],parents:[]},...delegates];
  const show=()=>agents({rows:[t],scoped:true});
  show();
  filters.node='worker-5';
  const html=show();
  assert.equal((html.match(/<path class="op-rail op-tree"/g)||[]).length,1);
  const ends=Array.from(html.matchAll(/<path class="op-delegate[^"]*" d="M([\d.]+) ([\d.]+)H/g));
  assert.equal(ends.length,7);
  assert.equal(new Set(ends.map(m=>m[1])).size,1);
  assert.equal(new Set(ends.map(m=>m[2])).size,7);
  assert.equal((html.match(/<path class="op-delegate is-selected"/g)||[]).length,1);
});

function liveFixture() {
  const at='2026-01-02T00:00:01Z';
  const nodes=['/root','/root/feature','/root/feature/review'].map((path,i)=>({
    path,id:'n'+i,thread:'uuid-'+i,kind:i?'agent':'lead',roleLabel:i?'子 Agent':'主控',
    title:path.split('/').at(-1),status:['observed','executing','finished'][i],
    parents:i?[{kind:'delegate',id:'n'+(i-1)}]:[],updated:at
  }));
  const events=[{kind:'派发',at,thread:nodes[1].thread,title:nodes[1].path,status:'observed'}];
  return {id:'p',ops:[relationFixture()],nativeLive:{id:'native-live',title:'当前对话 · 原生实况',
    live:true,status:'observed',owner:nodes[0].thread,agents:[],relations:{nodes,events},expires:at}};
}

function liveUI(globals={}){
  const controls=operations.replace('return {names,has,render,handle,selectedLive};',
    'return {team,meter,filters,handle,view:id=>perspective=id};');
  const calls=[];
  const ui=vm.runInNewContext(controls+'\nControlRoom',{
    choice:s=>s.p,esc:v=>String(v??'').replaceAll('<','&lt;').replaceAll('"','&quot;'),
    models:{},statusText:{},document:{addEventListener(){}},date:String,refresh:(...args)=>calls.push(args),...globals
  });
  return {...ui,calls};
}

test('Scoped live observation follows actual paths without adding task details or simulated acceptance',()=>{
  const {team,filters,view,handle,calls}=liveUI(), p=liveFixture();
  const before=JSON.stringify(p), s={project:'p',p,runTab:'team'};
  const html=team(s);
  assert.match(html,/自动跟随 · 当前对话 · 原生实况/);
  assert.match(html,/Codex 宿主 · 仅显示授权后新建的下级/);
  assert.match(html,/授权至 2026-01-02/);
  assert.match(html,/2 个下级 Agent/);
  assert.equal((html.match(/data-op-node=/g)||[]).length,3);
  assert.equal((html.match(/<path class="op-delegate/g)||[]).length,2);
  assert.match(html,/已发现/);
  assert.match(html,/执行中/);
  assert.match(html,/回合结束/);
  assert.doesNotMatch(html,/已验收|在岗|已完成|data-op-open|data-op-round|分工依赖|必需职责|待主控结案/);
  filters.node='n2';
  const focus=team(s);
  assert.match(focus,/Agent 路径<\/dt><dd>\/root\/feature\/review/);
  assert.match(focus,/对话标识<\/dt><dd>uuid-2/);
  assert.match(focus,/委派<\/dt><dd>子 Agent · feature · uuid-1/);
  view('events');
  const events=team(s);
  assert.match(events,/op-log[\s\S]+派发[\s\S]+uuid-1/);
  assert.doesNotMatch(events,/data-op-round|登记间隔|分工依赖/);
  const pinned=team({...s,teamTask:'test'});
  assert.match(pinned,/data-op-open="test"/);
  assert.match(pinned,/data-op-live/);
  assert.doesNotMatch(pinned,/uuid-1/);
  assert.equal(handle({dataset:{opLive:''}},'run',s),true);
  assert.deepEqual(calls[0].slice(0,5),['p',true,false,'run',true]);
  assert.match(team({...s,teamTask:true}),/value=" " selected/);
  assert.equal(JSON.stringify(p),before);
});

test('A historical task named native-live remains distinct from the live channel',()=>{
  const {team}=liveUI(), p=liveFixture();
  p.ops[0].id='native-live';
  p.nativeLive.session='live-session';
  const s={p,project:'p',canControl:true,teamTask:'native-live'};
  const html=team(s);
  assert.match(html,/data-op-open="native-live"/);
  assert.doesNotMatch(html,/data-op-stop-live/);
  assert.equal((html.match(/ selected/g)||[]).length,1);
  assert.match(team({...s,teamTask:true}),/data-op-stop-live/);
  delete p.nativeLive;
  assert.match(team(s),/data-op-open="native-live"/);
});

test('Live status distinguishes unobserved, limited and expired authorizations without leaking into linked projects',()=>{
  const {team}=liveUI(), p=liveFixture(), s={p,teamTask:true};
  const live=p.nativeLive;
  p.ops=[];
  live.relations.nodes.length=1;
  assert.match(team(s),/等待主控派发新的 Agent/);
  live.relations.nodes.length=0;
  live.issue='<数据>暂不可读';
  live.truncated=true;
  const issue=team(s);
  assert.match(issue,/&lt;数据>暂不可读/);
  assert.match(issue,/已达到显示上限/);
  assert.match(issue,/暂未取得原生对话关系/);
  assert.doesNotMatch(issue,/<数据>|data-op-open|在岗/);
  p.linked=true;
  assert.doesNotMatch(team(s),/暂不可读/);
  p.linked=false;
  delete p.nativeLive;
  p.ops.push(relationFixture());
  assert.match(team(s),/原生实况未启用或授权已结束/);
  assert.doesNotMatch(team(s),/data-op-node|uuid-|data-op-open/);
  assert.match(team({p}),/data-op-open="test"/);
});

test('Live deep links keep the selection and only poll the visible live graph every second',async()=>{
  const p=liveFixture(), settings=[], urls=[], routes=[], cursors=[];
  const panel={hidden:true,dataset:{},replaceChildren(){},classList:{toggle(){}},querySelector(){return null}};
  const context={ControlRoom:{has:()=>false,selectedLive:topology().selectedLive},URLSearchParams,clearTimeout(){},cards:new Map(),
    setTimeout(fn,delay){settings.push(delay);context.poll=fn;},
    location:{hash:'',pathname:'/',search:''},document:{hidden:false},
    history:{pushState(s,t,url){urls.push(url);},replaceState(s,t,url){urls.push(url);}},
    choice:()=>p,$:()=>panel,MonitorGraph:{attach(){}},closeOptions(){},render(){},revealSelection(){},
    remember(){},nodeStatus(){},window:{scrollTo(){}},request:async (url,body,opt)=>{
      routes.push(url);
      cursors.push(opt?.liveCursor);
      return {project:'p',projects:[p],tasks:[],ledger:'test',workspace:'workspace',viewRevision:'seen'};
    }};
  const refresh=vm.runInNewContext(`let state,section='home',revision=0,stopped=false,timer,
    missing,shown,group,lastTask,offline,trigger,lastSync,gitRead;
    ${monitor.slice(monitor.indexOf('async function refresh('),monitor.indexOf('function revealSelection('))}
    refresh`,context);
  const visit=(task,runTab='team')=>refresh('p',task,true,'run',true,{runTab});
  await visit(true);
  assert.equal(urls.at(-1),'/#run?p=p&tab=team&live=1');
  assert.equal(routes.at(-1),'observe?project=p&agents=1');
  await context.poll();
  assert.equal(urls.at(-1),'/#run?p=p&tab=team&live=1');
  await visit('test');
  await visit(true,'meter');
  await visit('');
  delete p.nativeLive;
  await context.poll();
  context.document.hidden=true;
  await context.poll();
  assert.deepEqual(settings,[1000,1000,3000,3000,1000,3000]);
  context.document.hidden=false;
  Object.assign(p,multipleRoots());
  const [,pinned]=p.nativeSessions;
  await refresh('p',true,true,'run',true,{runTab:'team',teamOwner:pinned.owner});
  const link='/#run?p=p&tab=team&live=1&owner='+pinned.owner;
  assert.equal(urls.at(-1),link);
  assert.equal(settings.at(-1),10000);
  p.nativeSessions.reverse();
  for (const interval of [30,3,1,10]) {
    pinned.interval=interval;
    await context.poll();
    assert.equal(settings.at(-1),interval*1000);
    assert.equal(urls.at(-1),link);
  }
  pinned.cursor='current-graph';
  await context.poll();
  assert.equal(settings.at(-1),200);
  assert.equal(cursors.at(-1),'current-graph');
  pinned.interval=1;
  await context.poll();
  assert.ok(!cursors.at(-1));
  assert.equal(settings.at(-1),1000);
  pinned.interval=30;
  context.document.hidden=true;
  await context.poll();
  assert.ok(!cursors.at(-1));
  context.document.hidden=false;
  await visit(true,'meter');
  assert.ok(!cursors.at(-1));
  assert.equal(routes.at(-1),'observe?project=p&agents=1');
  assert.equal(settings.at(-1),3000);
  await visit(true);
  assert.equal(urls.at(-1),link);
  p.nativeSessions=p.nativeSessions.filter(t=>t.owner!==pinned.owner);
  await context.poll();
  assert.equal(settings.at(-1),3000);
  assert.equal(urls.at(-1),link);
});

test('Stopping observation binds the live session and never posts from a historical or read-only view',async()=>{
  const p=liveFixture(), s={p,canControl:true,project:'p',runTab:'team',teamTask:true};
  p.nativeLive.session='current-session';
  const posts=[];
  let action;
  const {team,handle,calls}=liveUI({
    act:fn=>{action=fn()},request:async (url,payload)=>posts.push([url,{...payload}]),
    notify(){},state:s,section:'run'
  });
  const stop=state=>handle({dataset:{opStopLive:''}},'run',state);
  for (const extra of [{readonly:true},{canControl:false},{demo:true},{teamTask:'test'},
                        {p:{...p,linked:true}},{p:{...p,nativeLive:{...p.nativeLive,session:null}}}]) {
    const scoped={...s,...extra};
    assert.doesNotMatch(team(scoped),/data-op-stop-live/);
    stop(scoped);
  }
  assert.equal(posts.length,0);
  assert.match(team(s),/data-op-stop-live/);
  assert.doesNotMatch(team(s),/current-session/);
  stop(s);
  await action;
  assert.deepEqual(posts,[['native-live',{action:'stop',project:'p',owner:'uuid-0',session:'current-session'}]]);
  assert.deepEqual(calls[0].slice(0,5),['p',null,true,'run',false]);
});

function multipleRoots() {
  const p=liveFixture();
  const entry=(suffix,interval,state='active')=>{
    const t=liveFixture().nativeLive;
    const owner='12345678-0000-4000-8000-000000'+suffix;
    t.relations.nodes[0].thread=owner;
    t.relations.nodes[1].path+='/'+suffix;
    return {...t,state,interval,owner,session:'session-'+suffix,expires:null,
      context:{action:'ok',used:500,window:1000,percent:50,threshold:75,at:'2026-01-02T00:00:01Z'}};
  };
  p.nativeSessions=[entry('111111',3),entry('222222',10),entry('333333',30,'stopped')];
  p.nativeLive=p.nativeSessions[0];
  return p;
}

test('Pinned sessions survive reprioritization, retain stop history and never substitute another project',async()=>{
  const p=multipleRoots(), [a,b,c]=p.nativeSessions;
  const s={project:p.id,p,runTab:'team',teamTask:true,teamOwner:b.owner,canControl:true};
  let change,action;
  const posts=[];
  const {team,handle,calls}=liveUI({section:'run',state:s,notify(){},
    document:{addEventListener(event,fn){if(event==='change')change=fn;}},
    act:fn=>{action=fn()},request:async (url,data)=>posts.push([url,{...data}])});
  const select=value=>change({target:{dataset:{opField:'teamOwner'},value}});
  select('missing');
  assert.equal(calls.length,0);
  select(c.owner);
  assert.equal(calls.at(-1)[5].teamOwner,c.owner);
  for (const order of [[a,b,c],[c,b,a]]) {
    p.nativeSessions=order;
    const html=team(s);
    assert.match(html,/123456…111111/);
    assert.match(html,/123456…222222/);
    assert.match(html,/\/root\/feature\/222222/);
    assert.match(html,/持续跟随 · 10 秒刷新/);
    assert.match(html,/3 层（含主控） · 执行中 1 · 已发现 0 · 回合结束 1/);
    assert.doesNotMatch(html,/\/root\/feature\/111111|授权至|session-222222/);
  }
  const stop=x=>handle({dataset:{opStopLive:''}},'run',x);
  for (const other of [{teamOwner:c.owner},{teamOwner:'missing'},{p:{...p,linked:true}}]) {
    const next={...s,...other};
    const html=team(next);
    assert.doesNotMatch(html,/data-op-stop-live|\/root\/feature\/222222|\/root\/feature\/111111/);
    if (other.teamOwner===c.owner) assert.match(html,/已停止自动采集/);
    if (other.p) assert.doesNotMatch(html,/333333|222222|111111/);
    stop(next);
  }
  assert.equal(posts.length,0);
  stop(s);
  await action;
  assert.deepEqual(posts,[['native-live',{action:'stop',project:p.id,owner:b.owner,session:b.session}]]);
  assert.equal(calls.at(-1)[5].teamOwner,b.owner);
  assert.equal(calls.at(-1)[1],true);
});

test('Confirmed handoffs have their own edge and do not count as a delegation level',()=>{
  const p=multipleRoots(), t=p.nativeLive;
  const lead=t.relations.nodes[0];
  const oldOwner=p.nativeSessions.at(-1).owner;
  const old={...lead,id:oldOwner,kind:'previous',thread:oldOwner,status:'closed'};
  t.relations.nodes.unshift(old);
  lead.parents=[{id:old.id,kind:'handoff'}];
  const html=liveUI().team({p});
  assert.match(html,/前任主控/);
  assert.match(html,/已交接/);
  assert.match(html,/查看上任主控/);
  const history=liveUI().team({p,teamTask:true,teamOwner:oldOwner});
  assert.match(history,/查看接任主控/);
  assert.match(html,/已确认的主控交接/);
  assert.match(html,/<path class="op-handoff/);
  assert.match(html,/3 层（含主控）/);
  assert.equal((html.match(/<path class="op-delegate/g)||[]).length,2);
});

test('Live and meter views share real context, suppress expired advice and escape host messages',()=>{
  const p=multipleRoots(), [a,b,c]=p.nativeSessions;
  p.ops=[];
  a.context={...a.context,action:'critical',percent:85,used:850,message:'建议更换主控 <script>'};
  b.context={action:'unavailable',message:'暂无可信样本',percent:null,used:null,window:null};
  c.context={...a.context,message:'过期提醒'};
  const {team,meter,handle,calls}=liveUI();
  const status=team({p});
  assert.match(status,/主控上下文 85\.0%/);
  assert.match(status,/role="status"/);
  assert.match(status,/建议更换主控 &lt;script>/);
  assert.doesNotMatch(status,/<script>|过期提醒|暂无可信样本/);
  const s={p,project:p.id,runTab:'meter'};
  const readings=meter({rows:[]},p);
  for(const html of [status,readings]) {
    assert.match(html,/<dt>已用<\/dt><dd>850 Token/);
    assert.match(html,/<dt>剩余<\/dt><dd>150 Token/);
    assert.match(html,/<dt>实际窗口<\/dt><dd>1,000 Token/);
    assert.match(html,/<dt>来源<\/dt><dd>Codex 自动识别/);
  }
  assert.match(readings,/历史读数，已停止更新/);
  assert.match(readings,/暂无可信样本/);
  assert.doesNotMatch(readings,/过期提醒|暂无任务|NaN/);
  handle({dataset:{opOwner:b.owner}},'run',s);
  assert.equal(calls.at(-1)[5].teamOwner,b.owner);
  const unavailable=team({p,teamTask:true,teamOwner:b.owner});
  assert.match(unavailable,/暂无读数/);
  assert.doesNotMatch(unavailable,/0\.0%|建议更换主控/);
  b.context={action:'off'};
  assert.match(team({p,teamTask:true,teamOwner:b.owner}),/已按项目偏好关闭/);
  assert.doesNotMatch(meter({rows:[]},{...p,linked:true}),/850|更换主控/);
});

test('Live and meter render the same adaptive reasons without deriving advice from occupancy',()=>{
  const p=multipleRoots(), t=p.nativeLive, c=t.context;
  p.ops=[];
  p.nativeSessions=[t];
  const {team,meter}=liveUI();
  Object.assign(c,{policy:'adaptive',stage:'checkpoint',used:850,percent:85,threshold:90,
    criticalThreshold:95,message:'核对进度 <样本>',growthPerMinute:1234,activeAgents:2,
    workload:{tasks:2,ready:1,remaining:3,pending:1}});
  for(const html of [team({p}),meter({rows:[]},p)]) {
    assert.match(html,/核对进度 &lt;样本>/);
    assert.match(html,/动态提醒 90% · 建议更换主控 95%/);
    assert.match(html,/近期增长 1,234 Token\/分钟/);
    assert.match(html,/未结任务 2（可收尾 1） · 未完成职责 3 · 待回收分工 1 · 未结束的下级 2/);
    assert.match(html,/op-live-context mint/);
  }
  Object.assign(c,{stage:'prepare',action:'warn',message:'准备交接',threshold:85,
    growthPerMinute:null,workload:null});
  const warn=team({p});
  assert.match(warn,/op-live-context gold" role="status"/);
  assert.match(warn,/动态提醒 85%/);
  assert.match(warn,/准备交接/);
  assert.match(warn,/增长速度待采样 · 任务状态未知/);
  t.state='stopped';
  assert.doesNotMatch(meter({rows:[]},p),/准备交接|增长速度|未结束的下级|建议更换主控/);
  t.state='active';
  Object.assign(c,{policy:'fixed',threshold:72,criticalThreshold:84});
  const fixed=team({p});
  assert.match(fixed,/固定提醒 72% · 建议更换主控 84%/);
  assert.doesNotMatch(fixed,/增长速度|未结束的下级/);
});

test('Window details follow the selected host sample and never fabricate missing capacity',()=>{
  const {team,meter}=liveUI(), p=multipleRoots(), t=p.nativeLive, c=t.context;
  p.nativeSessions=[t];
  for(const [used,window,remaining] of [[0,1000,'1,000'],[79123,258400,'179,277'],[800,800,'0']]) {
    Object.assign(c,{used,window,percent:100*used/window});
    for(const html of [team({p}),meter({rows:[]},p)]) {
      assert.ok(html.includes('<dt>剩余</dt><dd>'+remaining+' Token'));
      assert.equal((html.match(/op-window-stats/g)||[]).length,1);
    }
  }
  t.state='stopped';
  assert.match(meter({rows:[]},p),/历史读数，已停止更新[\s\S]*Codex 自动识别/);
  t.state='active';
  for(const sample of [{used:801},{used:-1},{window:0},{used:0.5},{window:2**53},{action:'off'},{action:'unavailable'}]) {
    t.context={...c,...sample};
    assert.doesNotMatch(team({p}),/op-window-stats|Codex 自动识别|NaN/);
  }
});

test('Task window remaining is distinct from threshold headroom and uses the last valid receipt',()=>{
  const {meter}=liveUI({modes:{ask:'确认'}}), p={name:'project',contextPolicy:{mode:'ask',warn:75,at:80}};
  const r={at:'2026-01-02T00:00:01Z',window:1000,used:634,threshold:80,trigger:'stage'};
  const t={p,status:'running',monitoring:{lastReading:r,context:r}};
  const render=(demo=false)=>meter({rows:[t],s:{demo}},p);
  assert.match(render(),/距交接确认阈值还差 166 Token/);
  assert.match(render(),/<dt>剩余<\/dt><dd>366 Token/);
  assert.match(render(),/任务回执 · 阶段检查/);
  assert.match(render(true),/来源<\/dt><dd>演示数据/);
  t.monitoring.context={action:'unavailable',trigger:'stage'};
  r.trigger='PostToolUse';
  assert.match(render(),/历史读数[\s\S]*任务回执 · Hook 检查/);
  delete r.trigger;
  assert.match(render(),/来源<\/dt><dd>任务回执<\/dd>/);
  delete t.monitoring.lastReading;
  assert.doesNotMatch(render(),/op-window-stats|Codex 自动识别|NaN/);
});

test('Default Skill reminders never post an implicit off. An explicit change keeps the revision',()=>{
  const ui={mode:{value:'default'},warn:{valueAsNumber:75,validity:{valid:true},setCustomValidity(){}},
    at:{valueAsNumber:80,validity:{valid:true}},modeHelp:{classList:{toggle(){}}},saveContext:{},modal:{close(){}}};
  for (const input of [ui.warn,ui.at]) input.closest=()=>input;
  const saves=[],view={p:{},policy:{revision:0,context:{mode:'off',warn:75,at:80}}};
  let html;
  const {settings,bindContext}=vm.runInNewContext(monitor.slice(monitor.indexOf('function contextSettings('),
    monitor.indexOf('function lockSettings('))+'({settings:contextSettings,bindContext})',{
    $:id=>ui[id],choice:v=>v.p,esc:String,modal:(title,text)=>html=text,lockSettings:()=>false,contextReport:()=>'',modes:{off:'关闭',notice:'仅提醒'},
    saveSettings:(p,data)=>saves.push(data)});
  settings(view);
  assert.match(html,/value="default" selected/);
  assert.match(ui.modeHelp.textContent,/增长速度.*Agent.*更换主控/);
  assert.ok(ui.warn.hidden && ui.at.hidden);
  assert.equal(JSON.stringify({context:bindContext(view.policy.context)()}),'{}');
  ui.saveContext.onclick();
  assert.equal(saves.length,0);
  ui.mode.value='off';
  ui.mode.onchange();
  assert.equal(ui.warn.hidden,false);
  ui.saveContext.onclick();
  assert.equal(saves[0].context.mode,'off');
  assert.equal(saves[0].revision,0);
  view.policy.revision=9;
  settings(view);
  assert.doesNotMatch(html,/value="default"/);
  assert.match(html,/value="off" selected/);
});
