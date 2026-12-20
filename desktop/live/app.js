'use strict';
// All navigation keys include project and task. Display titles never identify records.
const $=q=>document.querySelector(q);
const icon=Visual.icon;
const esc=x=>String(x??'未知').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';');
const num=x=>x==null?'未知':x.toLocaleString('zh-CN');
const date=x=>x?new Date(x).toLocaleString('zh-CN',{hour12:false}):'未知';
const clock=x=>x?new Date(x).toLocaleTimeString('zh-CN',{hour12:false}):'未知';
const money=x=>x==null?'未知':num(x)+' token';
const labels={
  planned:'已拆解',reported:'已交回',confirm:'待确认',decision:'待裁决',revise:'待修订',verified:'复核通过',
  replaced:'此前尝试',stoppedFlow:'协作停止',depends:'等待上游',open:'待开始',running:'进行中',active:'执行中',paused:'已暂停',blocked:'受阻',unknown:'待核对',
  issued:'已下达',returned:'停写待验',accepted:'已验收',rejected:'已退回',cancelled:'已取消',
  completed:'已完成',failed:'下达失败',queued:'已预留',starting:'连接中',pending:'待验收',inqueue:'排队中',
  reviewed:'已验待结案',executing:'宿主执行中',waiting:'待审批',ended:'回合结束',superseded:'已处理',
  confirmed:'已记外部同意',declined:'已记外部拒绝',withdrawn:'已撤回',stopped:'已停写',
  sent_accept:'已发送单次同意',sent_decline:'已发送拒绝',expired:'已到期',unverified:'送达待核实'
};
const names={
  home:'总览台',git:'Git 仓库',receipt:'交付凭据',search:'搜索结果',watch:'运行提醒',memory:'项目记忆',quality:'质量与版本',local:'本机维护',plan:'项目计划',projects:'项目中心',tasks:'任务列表',agents:'分工记录',approvals:'待办',
  usage:'用量统计',project:'项目控制台',task:'任务控制台',agent:'分工记录',schedule:'项目调度'
};
const sources={host:'宿主回执',native:'原生分工登记',manual:'主控历史快照'};
const kinds={'task.amend':'修改登记目标','idea.start':'申请整理想法','idea.finish':'需求助手用量','quality.version':'登记验收版本','quality.restore':'恢复源码副本','quality.workspace':'恢复可启动工作区','flow.start':'发起协作','flow.planned':'主控拆解','flow.branch':'分支登记','flow.reported':'分支交回',
  'flow.workload':'分工负载快照','flow.ready_order':'就绪分支排序','roadmap.saved':'保存计划','roadmap.link':'关联执行任务','roadmap.step':'计划登记','roadmap.verified':'主控实测',
  'host.prompt':'宿主单次请求','host.choice':'人工选择','host.reply':'原通道发送记录','host.resolved':'宿主结束请求',
  'flow.correction':'登记单支追加授权',
  'flow.coordinate':'确认并派发','flow.assignment_confirmed':'确认人员与职责','flow.handoff':'核对并交接前置成果',
  'git.committed':'本机提交回执','git.commit.intent':'本机提交核对','git.push.intent':'确认推送','git.push.stopped':'发送前拦截',
  'git.push.submitted':'Git 响应','git.push.uncertain':'发送结果待核验','git.push.verified':'目标提交一致','git.push.included':'目标已包含提交',
  'git.push.changed':'推送目标有变化','git.push.unknown':'无法核验目标','git.push.absent':'目标未收到更新','git.push.retired':'测试仓库已回收',
  'task.supervision':'主控跟进',
  'flow.auto_plan':'自动核对分工','flow.hold':'等待你决定','goal.delivered':'分支集成凭据','quality.plan':'整版必测清单','quality.testing':'整版开始核验',
  'quality.checked':'整版功能结果','quality.released':'整版交付',
  'delivery.verified':'联合交付并回读',
  'control.capacity':'全局执行位','control.priority':'任务优先级','template.save':'保存模板','template.remove':'移除模板',
  'flow.recheck_request':'请求重新核对交付','flow.recheck':'已重新核对并登记集成','flow.integrate':'登记集成意图','flow.recover':'核对并恢复集成','flow.integrated':'主控集成并回读',
  'flow.joined':'汇合分支','flow.reviewed':'独立验收','flow.accept':'采纳成果','flow.stop':'停止协作','flow.approve':'确认分工',
  'flow.return':'退回修订','flow.feedback':'修订要求','flow.blocked':'协作受阻','flow.gate':'派发检查','flow.pause':'暂停协作','flow.resume':'恢复协作',
  'project.create':'登记项目','task.create':'新建任务','project.transition':'项目状态',
  'task.transition':'任务登记','task.correct':'更正验收','assignment.create':'分工下达',
  'assignment.transition':'分工回执','control.model':'模型暂停设置','control.policy':'后续调度',
  'control.global':'全局暂停设置','approval.open':'登记审批','approval.receipt':'外部回执',
  'host.request':'宿主请求','job.review':'结果验收','job.finding':'业务核查','job.resolved':'后续解决',review:'核验记录',
  note:'进度记录',diagnostic:'本机诊断',changes:'变更',permission:'授权',evidence:'证据'};
const model=v=>v?v.replace(/^gpt-/,'GPT-').replace('-astra',' Astra').replace('-sol',' Sol'):'未知模型';
const pill=(s,title)=>'<span class="pill '+esc(s)+'">'+esc(title||labels[s]||s)+'</span>';
const b=(op,title,ic='',cl='',args={})=>'<button type="button" class="'+cl+'" data-op="'+op+'" data-args="'+esc(JSON.stringify(args))+'">'+(ic?icon(ic,16):'')+esc(title)+'</button>';
const target=(page,params={})=>{
 if(page==='schedule')return target('home',{section:params.qp?'queue':'dispatch',...params});
 const query=new URLSearchParams(Object.entries(params).filter(([k,v])=>k&&v!=null&&v!=='')).toString();
 return '#'+page+(query?'?'+query:'');
};
const link=(page,title,params={},cl='',ic='')=>'<a class="'+cl+'" href="'+esc(target(page,params))+'">'+(ic?icon(ic,17):'')+esc(title)+'</a>';
const line=(left,right='')=>'<div class="line"><div>'+left+'</div><div class="actions">'+right+'</div></div>';
const title=(name,sub,tools='')=>line('<h1 tabindex="-1">'+esc(name)+'</h1><p>'+esc(sub)+'</p>',tools);
const box=(name,body,action='')=>'<article>'+line('<h2>'+esc(name)+'</h2>',action)+body+'</article>';
const empty=msg=>'<p class="empty">'+esc(msg)+'</p>';
const small=v=>'<small>'+esc(v)+'</small>';
const loc=t=>({p:t.project_id,t:t.id});
const pathOf=j=>({p:j.project_id,t:j.task_id});
const active=j=>['queued','starting','running','unknown'].includes(j.status);
const closed=t=>['completed','cancelled'].includes(t.status);
const sum=(rows,k='used')=>rows.length&&rows.every(r=>r[k]!=null)?rows.reduce((n,r)=>n+r[k],0):null;
// Keep the canonical total unknown when a receipt is missing. Subtotals
// exclude incomplete rows, whose last snapshots have a separate display.
const measuredRows=rows=>rows.filter(r=>['used','cached','input','output'].every(k=>Number.isSafeInteger(r[k])&&r[k]>=0)&&r.used===r.input+r.output);
const counted=(rows,key='used')=>sum(measuredRows(rows),key);
const meteringRows=()=>window.UsageBook?UsageBook.normalize(db.allocations):db.usage?.rows??db.allocations.filter(r=>r.origin==='host');
const gap=rows=>rows.length-measuredRows(rows).length;
const scopedCost=rows=>num(counted(rows))+(gap(rows)?small('已知小计 · 缺 '+gap(rows)+' 项'):'');
const incomplete=j=>j?.receipts?.finished?.reconciled||j?.status==='unknown';
function usageLine(u){
 const known=u.known||u;
 if(known.used==null&&known.cached==null)return '用量待核对'+(u.missing?' · '+u.missing+' 项暂无完整计量':'');
 return (u.missing?'已知小计 ':'')+money(known.used)+' · 缓存 '+num(known.cached)+(u.missing?' · '+u.missing+' 项缺数':'');
}
function gapNotice(rows){
 const gaps=rows.filter(r=>r.partial);
 return gaps.length?'<div class="measurement-note">以下回合缺少最终用量，最后快照单列，不计入已知小计。'+gaps.map(r=>
  '<p>'+link('agent',r.task_id+' · '+model(r.model),{...pathOf(r),a:r.agent,src:'host'},'strong')+
  '　回执更新于 '+date(r.at)+' · 非缓存输入 '+num(r.partial.input)+' · 输出 '+num(r.partial.output)+' · '+money(r.partial.used)+' · 缓存 '+num(r.partial.cached)+'</p>').join('')+'</div>':'';
}
const opt=(value,text,current)=>'<option value="'+esc(value)+'"'+(String(value)===String(current??'')?' selected':'')+'>'+esc(text)+'</option>';
const dropdown=(key,pairs,value)=>'<select name="'+key+'">'+pairs.map(([v,t])=>opt(v,t,value)).join('')+'</select>';
const table=(heads,rows)=>rows.length?'<div class="table"><table><thead><tr>'+heads.map(h=>'<th>'+esc(h)+'</th>').join('')+'</tr></thead><tbody>'+
 rows.map(row=>'<tr>'+row.map((cell,i)=>'<td data-label="'+esc(heads[i])+'">'+cell+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>':empty('当前范围没有记录');
let db,route='home',q={},ticket=0,pending=null,offline=true;
const project=p=>db.projects.find(v=>v.id===p);
const task=(p,t)=>db.tasks.find(v=>v.project_id===p&&v.id===t);
const scoped=(x,p,t)=>(!p||x.project_id===p)&&(!t||x.task_id===t);
const executions=t=>db.jobs.filter(j=>scoped(j,t.project_id,t.id));
const latest=t=>executions(t).at(-1);
const ledger=(p,t)=>db.allocations.filter(r=>scoped(r,p,t));
function taskGroup(p,t){
 return new Set(TaskTree.members(p,t));
}
function inRange(x){
 return scoped(x,q.p)&&(!q.t||x.task_id===q.t||q.family!=='0'&&q.p&&taskGroup(q.p,q.t).has(x.task_id));
}
function groupToggle(){
 const n=taskGroup(q.p,q.t).size-1;
 if(!n)return '';
 return '<div class="tabs group-tabs">'+link(route,'仅本单',{...q,family:0,list:null,listPage:null},q.family==='0'?'selected':'')+
  link(route,'含 '+n+' 张关联任务单',{...q,family:1,list:null,listPage:null},q.family==='0'?'':'selected')+'</div>';
}
const events=(p,t)=>db.events.filter(e=>scoped(e,p,t));
const approvals=(p,t)=>db.approvals.filter(r=>scoped(r,p,t));
const waiting=(p,t)=>approvals(p,t).filter(r=>!r.reply);
const ps=p=>pill(p.status,p.status==='active'?'已启用':null);
const taskLink=t=>link('task',t.title,loc(t),'strong')+small(t.id+' · '+project(t.project_id).name);
const jobPath=j=>({...pathOf(j),a:j.request_id,src:'host'});
const eventBody=e=>typeof e.evidence==='string'?e.evidence:e.evidence?JSON.stringify(e.evidence,null,2):'';
const evidence=e=>'<details data-log="'+e.id+'"><summary><time>'+date(e.observed_at)+'</time> '+esc(kinds[e.kind]||e.kind)+' '+esc(e.assignment_id||'')+' '+(e.status?pill(e.status):'')+'</summary>'+
 small('#'+e.id+' · '+e.source+' · 入库 '+date(e.recorded_at))+'<pre>'+esc(eventBody(e))+'</pre></details>';
const log=(p,t,a)=>box('操作与证据',events(p,t).filter(e=>!a||e.assignment_id===a).reverse().map(evidence).join('')||empty('无证据记录'));
function agents(){
 const all=[];
 for(const t of db.tasks){
  for(const a of t.assignments){
   const cost=ledger(t.project_id,t.id).find(r=>r.agent===a.id&&r.origin==='native');
   all.push({...a,key:a.id,src:'native',cost,stage:a.status,heading:a.title,phase:
    ['accepted','returned','rejected'].includes(a.status)?'已交回写入权':'按主控回执'});
  }
 }
 for(const j of db.jobs){
  const t=task(j.project_id,j.task_id);
  all.push({...j,key:j.request_id,src:'host',stage:Board.jobsStage(j),
    heading:j.flow_id?Board.label(j):t.title,phase:j.finding?.evidence.reason||HomeDesk.progress(j,Board.jobsStage(j)),cost:db.allocations.find(r=>r.agent===j.request_id)});
 }
 return all.sort((a,b)=>Number(['blocked','unknown','pending','running'].includes(b.stage))-Number(['blocked','unknown','pending','running'].includes(a.stage))||b.updated_at.localeCompare(a.updated_at));
}
const agentPath=a=>({...pathOf(a),a:a.key,src:a.src});
const agentName=a=>a.src==='native'?a.key+' · '+a.heading:Board.label(a);
const agentLink=a=>link('agent',agentName(a),agentPath(a),'strong')+small(sources[a.src]+' · '+date(a.updated_at));
function agentTable(list){
 return table(['Agent / 最近记录','项目 / 任务','模型与档位','阶段与依据','计入 token'],list.map(a=>[
   agentLink(a),link('task',a.task_id,pathOf(a))+small(project(a.project_id).name),
   esc(model(a.model)) +small(a.src==='native'?'下达参数 · '+(a.reasoning||'未知'):a.turn_id?'宿主核实 · High':'下达参数 · High'),
   pill(a.stage)+small(a.phase),'<b>'+num(a.cost?.used)+'</b>'+small('缓存 '+num(a.cost?.cached))]));
}
function metric(label,value,sub,page,params={},tone=''){
 return '<a class="metric '+tone+'" href="'+esc(target(page,params))+'"><span>'+esc(label)+icon('right',15)+'</span><b>'+esc(value)+'</b>'+small(sub)+'</a>';
}
function metrics(p,items){
 const list=agents().filter(a=>scoped(a,p));
 const ts=db.tasks.filter(t=>!p||t.project_id===p);
 const costs=ledger(p),missing=gap(costs);
 const problems=ts.filter(t=>['failed','blocked','unknown','pending'].includes(t.stage)).length;
 return '<div class="metrics">'+metric('主任务',TaskTree.list(ts,false).length,ts.length+' 条记录 · '+ts.filter(t=>TaskTree.type(t)==='branch').length+' 个分支','tasks',{p})+
 metric('执行中 Agent',list.filter(a=>['active','running'].includes(a.stage)).length,'在途含预留 '+list.filter(a=>['active','running','issued','starting','queued'].includes(a.status)).length,'agents',{p,status:'live'})+
 (items?HomeDesk.statistics(items):metric('受阻或待验',problems,'审批待核对 '+waiting(p).length,'tasks',{p,status:'issues'},problems?'warn':''))+
 (window.UsageBook&&db.usage&&!RecordHelp.emptyMeter()?UsageBook.metricFor(p):metric(RecordHelp.emptyMeter()?'未接入执行':db.usage?(missing?'非缓存 token · 已知':'非缓存 token'):'宿主已知 token',!costs.length?'未计量':num(counted(costs)),
  !costs.length?'执行后可查用量':'缓存 '+num(counted(costs,'cached'))+(missing?' · 缺 '+missing+' 项':'')+
  (db.usage?'':' · 原线程快照缺失'),'usage',{p}))+'</div>';
}
function alertCard(t){
 const f=Board.tied(t);
 if(f&&!Board.ended(f)){
  const inspect=f.phase==='confirm'?'plan':f.blocked_key||(!f.nodes.review?'plan':'review');
  return '<div class="issue">'+icon('agents',21)+'<div>'+line('<strong>'+esc(f.task_id)+' · '+esc(Board.phase(f))+'</strong>',
   link('task','进入协作',{p:f.project_id,t:f.task_id,flow:f.id,pick:inspect,inspect:1},'button'))+
   '<p>'+esc(f.reason||f.review?.summary||f.summary||f.goal)+'</p></div></div>';
 }
 const j=latest(t);
 const why=j?.review?.evidence.reason||j?.finding?.evidence.reason||j?.progress||'请核对任务登记与回执';
 const next=j?.finding?.evidence.next||(t.stage==='pending'?'打开分工记录，核对真实成果再登记验收。':
  t.stage==='unknown'?'使用分工记录中的只读核对。未取得唯一回执前不重发。':'先核对原始回执，避免重复执行。');
 return '<div class="issue">'+icon('warning',21)+'<div>'+line('<strong>'+esc(t.id)+' · '+esc(t.title)+'</strong> '+pill(t.stage),
  j?link('agent','查看回执',jobPath(j),'button'):link('task','查看任务',loc(t),'button'))+
  '<p>'+esc(why)+'</p><p>下一步　'+esc(next)+'</p></div></div>';
}
function taskTable(list){
 return table(['任务 / 项目','业务状态','分工与执行','审批','非缓存 token','操作'],list.map(t=>{
  const ids=TaskTree.ids(t),all=TaskTree.jobs(t),p=t.project_id;
  const n=waiting(p).filter(r=>ids.includes(r.task_id)).length;
  const native=ids.reduce((k,id)=>k+task(p,id).assignments.length,0),j=all.at(-1);
  const count=all.filter(job=>job.turn_id).length;
  return [taskLink(t)+small(TaskTree.label(t)+(ids.length>1?' · 含 '+(ids.length-1)+' 张关联任务单':'')),
    pill(t.stage)+small('登记 · '+labels[t.status]),
    link('agents',(native?native+' 分工 · ':'')+count+' 回合',loc(t))+small(all.length!==count?(all.length-count)+' 个请求未确认回合':j?'有宿主回执':RecordHelp.state(t).status.label),
    n?link('approvals',n+' 待核对',ids.length>1?{p}:loc(t)):'—',TaskTree.amount(t),
    link('task','进入'+TaskTree.label(t),loc(t),'button')];
 }));
}
function projectTable(){
 return table(['项目 / 路径','项目开关','任务','审批待核对','宿主累计 · 非缓存 token','控制'],db.projects.map(p=>[
  link('project',p.name,{p:p.id},'strong','folder')+small(p.root),ps(p),
  link('tasks',TaskTree.description(db.tasks.filter(t=>t.project_id===p.id)),{p:p.id}),
  link('approvals',waiting(p.id).length,{p:p.id}),window.UsageBook?UsageBook.projectCell(p.id):scopedCost(ledger(p.id)),
  b('project.toggle',p.status==='active'?'暂停项目':'恢复项目','', 'plain',{p:p.id})]));
}
function executionButton(p,t){
 if(!p||p.id!==db.execution||Board.managing(t))return '';
 const blocked=t?db.models.every(m=>t.gates[m]):p.gate;
 return b('run',blocked?'下达受限 · 查看原因':t?'下达任务':'下达 Codex 任务',blocked?'shield':'send',blocked?'plain':'',{p:p.id,t:t?.id});
}
function home(){
 if(!db.projects.length)return title('总览台','从本机项目开始')+FirstEntry.welcome();
 const pid=ProjectScope.current(),data=ProjectScope.subset(),p=project(pid||db.execution),items=HomeDesk.actions(pid);
 const waitingCount=data.waiting;
 const jumps=[['collaboration','谁在做什么','agents'],['network','跨任务对比','tasks'],
  ...(data.flows.some(f=>f.continuation||f.team&&!Board.ended(f))?[['run-watch','长任务','timer']]:[]),
  ['delivery','交付与验收','checked'],['dispatch','项目调度','sliders'],['queue','排队与放行','timer'],['activity','最近分工','pulse']];
 if(HomeSummary.compact())return HomeSummary.page(pid,data,p,items,jumps);
 const tab=jumps.some(([key])=>key===q.section)?q.section:'collaboration';
 const hasBoard=tab==='collaboration'&&Board.chosen();
 const totals=ProjectScope.plan()+metrics(pid,items);
 const body=()=>{
  if(tab==='network')return Overview.section();
  if(['delivery','dispatch','queue'].includes(tab))return management(tab);
  if(tab==='activity')return '<section id="activity" class="overview-region">'+
   box('最近分工',agentTable(agents().filter(a=>scoped(a,pid)).slice(0,5)),link('agents','查看分工记录',{p:pid},'button','agents'))+ProjectScope.activity(pid)+'</section>';
  if(tab==='run-watch')return RunDesk.panel()+HomeDesk.singleJobs();
  return ProjectConsole.prepared()+HomeDesk.singleJobs()+(hasBoard?'':Overview.section())+Board.panel()+(hasBoard?totals:'')+GoalDesk.progress(Board.chosen())+RunDesk.panel();
 };
 return title('总览台',(pid?p.name:db.projects.length+' 个项目')+' · '+data.live+' 个回合在途 · '+waitingCount+' 项排队',
   (items.length&&typeof HomeFocus!=='undefined'?HomeFocus.head(items):'')+ProjectConsole.pool()+(GoalDesk.available()?'':b('desk.launch',p?'分步下达':'记录任务',p?'send':'plus','',{p:(p||db.projects[0]).id})))+
 (GoalDesk.available()?'<div id="goal-panel"></div>':'')+
 ProjectScope.bar(data)+(hasBoard?'':totals)+
 (pid&&p?.gate?'<p class="gate">'+icon('shield',16)+' '+esc(p.name)+' · '+esc(ProjectScope.gate(p))+'　'+link('project','核对项目权限',{p:p.id})+'</p>':'')+
 HomeDesk.inbox(items)+CompactAccess.sections(pid,jumps,tab,hasBoard?Board.chosen():null)+(hasBoard?Overview.section():'')+body();
}
function controls(p,t){
 const args=t?loc(t):{p:p.id},cfg=t?t.policy:p.policy;
 const held=t?db.models.filter(m=>t.holds[m].paused).map(model):[];
 const modelChoice=cfg.model||p.policy.model;
 const local=cfg.cap==null?'未设':num(cfg.cap);
 return box('调度设置','<div class="facts">'+
 fact('后续模型',modelChoice?model(modelChoice)+' · High':'下达时选择')+
 fact('项目并发上限',p.policy.parallel||db.budget.parallel)+fact(t?'任务归属上限':'项目上限',local)+
 fact('暂停范围',db.global_hold.paused?'全局':p.status==='paused'?'项目':t?.status==='paused'?'任务':held.join('、')||'无本地暂停')+'</div>'+
 '<p>只影响新的管理台派发。不会暂停宿主进程，也不会替代已派发 Agent 的停写回执。</p>'+
 (t?'<div class="channels">'+db.models.map(m=>line('<strong>'+esc(model(m))+' · High</strong>'+small(ProjectScope.gate(p,t.gates[m])||'可手动下达只读任务'),b('model',t.holds[m].paused?'恢复该模型':'暂停该模型','', '',{...args,model:m}))).join('')+'</div>':
 '<p>'+esc(ProjectScope.gate(p)||'可手动下达只读任务')+'</p>'),b('policy','修改设置','sliders','',args));
}
function projectPages(list,key,render,size,what){
 const source=list.map(key);
 if(!window.HistorySlice)return small('页面组件正在更新，请刷新后查看'+what+'。');
 const page=HistorySlice.page(source,q.page,size);
 const at=k=>link('project',k===1&&page.page>2?'首页':k===page.page-1?'上一页':k===page.page+1?'下一页':'末页',
  {...q,page:k===1?null:k},'button');
 const prev=page.page>1?(page.page>2?at(1):'')+at(page.page-1):'';
 const next=page.page<page.pages?at(page.page+1)+(page.page+1<page.pages?at(page.pages):''):'';
 const controls='<nav class="project-pager" aria-label="'+esc(what)+'翻页">'+prev+
  '<span>第 '+page.page+' / '+page.pages+' 页　共 '+num(page.total)+' 条</span>'+next+'</nav>';
 return '<div data-project-page="'+page.page+'" data-pages="'+page.pages+'" data-total="'+page.total+'">'+
  controls+render(list.slice(page.start,page.end))+(page.keys.length>8?controls:'')+'</div>';
}
function projectSection(p,list){
 const id=p.id,items=TaskTree.list(list,false);
 const active=items.filter(t=>!closed(t)),pending=waiting(id);
 const links=[['overview','概况'],['tasks','任务'],['agents','分工'],['approvals','审批'+(pending.length?' '+pending.length:'')],
   ['delivery','交付'],['events','活动']];
 const section=links.some(([s])=>s===q.section)?q.section:'overview';
 const url=(s,params={})=>({p:id,section:s,...params});
 const nav='<nav class="project-sections" aria-label="项目操作">'+links.map(([s,label])=>'<a '+(section===s?'aria-current="page" ':'')+
   'data-part="'+s+'" href="'+esc(target('project',url(s)))+'">'+esc(label)+'</a>').join('')+'</nav>';
 const notices='<div class="project-shortcuts">'+
  link('project','待办 '+active.length,url('tasks',{scope:'active'}),'button')+
  link('tasks','受阻或待验',{p:id,status:'issues'},'button')+
  link('plan','项目计划',{p:id},'button')+link('usage','项目用量',{p:id},'button')+'</div>';
 if(section==='tasks'){
  const live=q.scope==='active';
  return nav+box(live?'待办任务':'项目任务',projectPages(live?active:items,t=>t.id,taskTable,12,'任务'),
   link('project',live?'全部任务':'只看待办',url('tasks',live?{}:{scope:'active'}),'button')+
   link('tasks','筛选任务',{p:id},'button','filter'));
 }
 if(section==='agents')return nav+box('分工与模型',projectPages(agents().filter(a=>a.project_id===id),
  a=>JSON.stringify([a.src,a.task_id,a.key]),agentTable,12,'分工'),link('agents','查找分工',{p:id},'button','filter')+
  link('usage','趋势与效率',{view:'analysis',p:id},'button','usage'));
 if(section==='approvals')return nav+box('审批与授权',approvalList(pending)+small('这里只列出本项目未答复的登记请求。可在待办核对宿主请求和历史授权。'),
   link('approvals','查看项目待办',{p:id},'button'));
 if(section==='delivery')return nav+ProjectScope.scopedDelivery(id);
 if(section==='events'){
  const kinds={accept:'验收',scope:'授权',work:'调度与执行'};
  const matches={accept:/^(?:quality\.|roadmap\.verified|goal\.delivered|flow\.reviewed|delivery\.)/,
   scope:/^(?:permission$|template\.|approval\.)/,work:/^(?:flow\.|job\.|control\.|dispatch\.)/};
  const group=Object.hasOwn(matches,q.kind)?q.kind:'';
  const rows=events(id).filter(e=>!group||matches[group].test(e.kind)).reverse();
  return nav+box('操作与证据','<nav class="plan-filter" aria-label="活动类型">'+
   [['','全部活动'],...Object.entries(kinds)].map(([k,label])=>link('project',label,url('events',{kind:k}),k===group?'button primary':'button')).join('')+
   '</nav>'+projectPages(rows,e=>String(e.id),part=>part.map(evidence).join('')||empty('没有对应的活动记录。'),50,'活动'));
 }
 const recent=[...active,...items.filter(closed)].slice(0,5);
 return nav+notices+Roadmap.strip(id)+metrics(id)+Board.panel()+
  box('项目任务',taskTable(recent),link('project','全部 '+items.length+' 项',url('tasks'),'button','right'))+
  GitDesk.anchor(p,'card')+ProjectStart.help(p)+ProjectProfile.card(p)+ProjectConsole.card(p)+controls(p);
}
function projectView(p){
 const list=db.tasks.filter(t=>t.project_id===p.id).reverse();
 const quick=GoalDesk.available()&&p.id===db.execution&&p.status==='active'&&db.templates.some(t=>t.project_id===p.id&&RunDesk.spare(t));
 const toggle=b('project.toggle',p.status==='active'?'暂停项目':'恢复项目','', '',{p:p.id});
 const first=FirstEntry.panel(p,list,toggle);
 if(first!==null)return first;
 return title(p.name,p.root+' · '+p.id,toggle+link('quality','质量与版本',{p:p.id},'button','shield')+
 b('new','新建任务','plus','',{p:p.id})+b('plan.new','规划任务','tasks','',{p:p.id})+
 (p.id===db.execution?b('desk.launch','分步下达','send','',{p:p.id}):Board.startButton(p))+
 (quick?b('goal.focus','输入目标','play','primary',{p:p.id}):''))+
 projectSection(p,list);
}
function fact(k,v){return '<div>'+small(k)+'<strong>'+esc(v)+'</strong></div>'}
function levels(j){
 const f=j.finding?.evidence;
 return '<div class="facts">'+fact('接入链路',j.turn_id?'已核实线程与回合':j.thread_id?'已建线程':'未确认线程')+
 fact('宿主回合',j.receipts.finished?.outcome==='interrupted'?'已中断':j.status==='completed'?'已结束':j.turn_id?labels[j.status]:j.status==='failed'?'未启动':'未确认')+
 fact('业务结果',j.resolved?(j.turn_id?'曾受阻 · 已处理':'未执行 · 已处理'):labels[Board.jobsStage(j)]||j.stage)+
 fact('结果验收',j.review?j.review.source+' · '+labels[j.review.evidence.verdict]:'未登记')+'</div>';
}
function taskTools(t,p,j,locked){
 const args=loc(t);
 if(Roadmap.assigned(t))return Navigation.origin()+ReceiptDesk.forTask(t)+link('plan','查看计划',{p:p.id},'button')+b('note','记进度','edit','',args);
 let primary=Navigation.origin()+(closed(t)&&!t.parent?ReceiptDesk.forTask(t):''),options=(PlanDrafts.eligible(t)?b('plan.new','关联到计划','tasks','',args):'')+b('ask','登记审批','inbox','',args);
 if(!closed(t)){
  if(t.status==='running'){
   const develop=ProjectConsole.button(p,t);
   primary+=develop||Board.startButton(p,t);
   if(develop)options+=Board.startButton(p,t);
   options+=executionButton(p,t);
   options+=b('status','暂停新派发','pause','',{...args,status:'paused'});
  }else primary+=b('status',t.status==='open'?'标记为进行中':'恢复任务',t.status==='open'?'edit':'play','primary',{...args,status:'running'});
  if(!locked&&!Board.managing(t)){
   if(t.status!=='open'&&(!j||j.stage==='accepted'))options+=b('status','验收结案','check','',{...args,status:'completed'});
   options+=b('status','取消任务','stop','danger',{...args,status:'cancelled'});
  }
 }
 return b('note','记进度','edit','',args)+
  '<details class="task-more" data-log="task-tools"><summary class="button">'+icon('more',17)+'任务操作</summary><div>'+
  options+'</div></details>'+primary;
}
function taskView(t){
 const p=project(t.project_id),args=loc(t),runs=executions(t),j=latest(t),locked=runs.some(active);
 const actions=taskTools(t,p,j,locked);
 const facts=events(p.id,t.id).filter(e=>['diagnostic','permission','review','changes','task.correct'].includes(e.kind));
 const f=Board.tied(t),family=db.flows?.filter(v=>v.project_id===t.project_id&&v.task_id===t.id)||[];
 const selected=Board.chosen(),member=selected&&Object.keys(selected.nodes).find(k=>selected.nodes[k].task_id===t.id);
 const related=t.parent&&f?'<div class="jumpbox">'+line('分支任务 · '+link('task',t.parent,{p:p.id,t:t.parent,flow:f.id,pick:member},'strong'),
   b('branch','查看本分支','agents','',{k:member}))+'</div>':'';
 const sections=[['overview','任务概况'],['team','分工与执行'],['settings','调度与审批'],['history','操作记录']];
 const section=sections.some(([key])=>key===q.section)?q.section:'overview';
 const tabs='<div id="task-details" tabindex="-1" class="tabs task-tabs">'+sections.map(([key,name])=>
  link('task',name,{...q,section:key,inspect:null,big:null},key===section?'selected':'')).join('')+
  (selected?b('to-board','回到协作图','agents','plain'):'')+'</div>';
 const linked=TaskTree.jobs(t),grouped=TaskTree.ids(t).length>1;
 const body={
 overview:()=>(Roadmap.assigned(t)?box('所属计划',Roadmap.related(t)||'<p>此项尚未关联执行回合，请按计划顺序开展。</p>'):'')+box('任务状态　'+labels[t.stage],IntentBar.source(t)+RecordHelp.card(t)+(j?levels(j):'')+TaskTree.related(t)+
 '<p>登记状态 '+esc(labels[t.status])+' · 回执与验收分别保存，登记时间 '+date(t.updated_at)+'</p>',
 link('usage',grouped?'含分支用量':'任务用量',grouped?{...args,family:1,group:'task'}:args,'button','usage'))+
 (family.length?box('协作记录',family.reverse().map(v=>'<div class="entry">'+
 line('<strong>'+esc(Board.phase(v))+' · '+date(v.created_at)+'</strong>'+small(usageLine(v.usage)),
 link('task','查看本次协作',{...args,flow:v.id,pick:v.nodes.review?'review':'plan',inspect:1},'button','agents'))+
 '<p>'+esc(v.goal)+'</p></div>').join('')):'')+
 (facts.length?box('授权、变更与验收',facts.reverse().map(e=>'<div class="entry"><b>'+esc(kinds[e.kind])+'</b>'+small(e.source+' · '+date(e.observed_at))+'<p>'+esc(eventBody(e))+'</p></div>').join('')):'')+
 (!family.length&&runs.length?box('最近执行',line(link('agent',Board.label(j)+' · '+model(j.model),jobPath(j),'strong')+' '+pill(Board.jobsStage(j))+
 small(date(j.updated_at)+' · '+(j.finding?.evidence.reason||j.progress||'等待宿主')),link('agent','查看分工',jobPath(j),'button'))):''),
 team:()=>box(grouped?'分工和模型 · 含分支':'分工和模型',
  (linked.length||RecordHelp.state(t).native?agentTable(agents().filter(a=>scoped(a,p.id)&&taskGroup(p.id,t.id).has(a.task_id))):RecordHelp.card(t,true)),
  link('agents','筛选分工',grouped?{...args,family:1}:args,'button')),
 settings:()=>controls(p,t)+box('审批记录',approvalList(approvals(p.id,t.id)),b('ask','登记审批','inbox','',args)),
 history:()=>log(p.id,t.id)
 };
 return title(t.title,t.id+' · '+p.name+' · '+labels[t.stage],actions)+TaskTree.breadcrumb(t)+related+ProjectConsole.bar(p,t)+
  (selected?.task_id===t.id?GoalDesk.progress(selected,true):'')+Board.panel()+
 (!t.parent?ProjectConsole.delivery(t):'')+
 (!Board.managing(t)&&['blocked','unknown','failed','pending'].includes(t.stage)?alertCard(t):'')+tabs+body[section]();
}
function receiptView(a){
 const r=a.receipts;
 if(!r?.sandbox)return '';
 const check=r.thread&&a.turn_id&&['completed','failed','unknown'].includes(a.status)&&
  (a.project_id===db.execution||db.reconcilable_flows?.includes(a.flow_id));
 const own=r.sandbox.own_write&&r.sandbox.main_denied&&r.sandbox.peer_denied;
 return box('执行核验','<div class="facts">'+fact('隔离引擎',r.sandbox.engine)+fact('文件权限',own?'副本可写 · 跨分支与主工程写入被拒':r.sandbox.write_denied?'读取通过 · 拒绝写入':'未知')+
 (r.thread?.workspace?fact('工作副本',r.thread.workspace)+fact('隔离进程',r.finished?.process_closed?'已退出':'待核实'):'')+
 fact('宿主开始',r.started?.host_start?date(r.started.host_start*1000):'未确认')+
 fact('宿主结束',r.finished?.host_end?date(r.finished.host_end*1000):'未确认')+'</div>'+
 '<p>隔离探针 · SHA-256</p><code>'+esc(r.sandbox.sha256)+'</code>'+
 '<p>启动回执 '+esc(r.started?.at||'待接收')+' · '+(r.finished?.reconciled?'事后核对 ':'结束回执 ')+esc(r.finished?.at||'待接收')+'</p>'+
 (a.status==='unknown'&&!check?'<p>未取得完整线程和回合 ID，请保留占位并在宿主核对。</p>':''),
 check?b('reconcile','只读核对宿主','pulse','',{request_id:a.key}):'');
}
function agentView(a){
 const args=pathOf(a),isHost=a.src==='host',cost=a.cost;
 const t=task(args.p,args.t);
 const jobs=a.src==='host'?events(args.p,args.t).filter(e=>e.evidence?.job===a.key||e.evidence?.agent===a.key||e.kind==='diagnostic'&&a.stage==='blocked'):[];
 return title(agentName(a),project(args.p).name+' / '+args.t+' · '+sources[a.src],
 link('task','关联任务',args,'button','tasks')+(a.flow_id?link('task','定位分支',{p:args.p,t:Board.get(a.flow_id).task_id,
   flow:a.flow_id,pick:a.node,inspect:1},'button','agents'):'')+b('ask','登记审批','inbox','',{...args,agent:a.key}))+
 box(a.heading,(isHost?levels(a):'<p>'+esc(a.phase)+' · 写入范围 '+esc(a.write_paths.join('、')||'只读')+'</p>')+
 '<dl>'+[['分工编号',a.key],['线程',a.thread_id],['回合',a.turn_id],['模型',model(a.model)+' · '+(isHost?'High':a.reasoning)+' · '+(a.turn_id?'宿主已核实':'仅下达参数')],
 ['阶段',a.phase],['更新时间',date(a.updated_at)]].map(([k,v])=>'<dt>'+k+'</dt><dd>'+esc(v)+'</dd>').join('')+'</dl>',pill(a.stage))+
 (isHost?receiptView(a)+box('宿主结果',Board.result(a))+
 box('业务核查与验收',jobs.map(e=>'<p>'+esc(e.evidence.reason||eventBody(e))+'</p>'+small(e.source+' · '+date(e.observed_at))+
 (e.evidence.next&&!a.resolved?'<p>下一步　'+esc(e.evidence.next)+'</p>':'')).join('')||empty('没有验收结论'),
 a.stage==='pending'&&!Board.managing(t)?b('review','核对结果','check','primary',agentPath(a)):''):'')+
 box('计量依据','<div class="facts">'+fact('非缓存输入',num(cost?.input))+fact('输出',num(cost?.output))+
 fact('计入 token',num(cost?.used))+fact('缓存输入',num(cost?.cached))+'</div>'+
 (cost?gapNotice([cost]):'')+'<p>最近来源 '+date(cost?.at)+'　'+(cost?.cap?'本次额度 '+num(cost.cap):'')+'</p>',link('usage','按模型核对',{...args,group:'model'},'button'))+
 (isHost?'':log(args.p,args.t,a.key));
}
function filters(statuses,extended=false){
 const field=(k,name,opts)=>'<label>'+name+dropdown(k,[['','全部'],...opts],q[k])+'</label>';
 return '<div class="filters">'+field('p','项目',db.projects.map(p=>[p.id,p.name]))+
 field('t','任务',db.tasks.filter(t=>!q.p||t.project_id===q.p).map(t=>[JSON.stringify([t.project_id,t.id]),t.id+' · '+project(t.project_id).name]))+
 (statuses?field('status','状态',statuses):'')+
 (extended?field('model','模型',db.models.map(m=>[m,model(m)]))+field('src','来源',[['host','宿主回执'],['native','主控登记']]):'')+
 '<label class="search">关键词<input id="find" type="search" placeholder="'+(route==='agents'?'编号、标题、职责或模型':'名称、ID 或模型')+'" value="'+esc(q.text||'')+'"></label>'+link(route,'清除筛选',{p:project(q.p)?.id},'button')+'</div>';
}
const matches=(...values)=>!q.text||values.join(' ').toLowerCase().includes(q.text.trim().toLowerCase());
function listAgents(){
 const rows=agents().filter(a=>inRange(a)&&(!q.src||q.src===a.src)&&(!q.model||q.model===a.model)&&
  (!q.status||q.status===a.stage||q.status==='live'&&['active','issued','running','starting','queued'].includes(a.stage)||
   q.status==='issues'&&['failed','unknown','blocked','pending','revise','decision','confirm'].includes(a.stage))&&
   WorkHistory.matches(a));
 return title(names.agents,'按主任务汇总，先列在途和需处理的任务，再看最近记录。输入编号、标题、职责或模型查找。')+WorkspaceNav.taskLinks()+
 filters([['live','执行与预留'],['issues','失败或待验'],...Array.from(new Set(agents().map(a=>a.stage))).map(k=>[k,labels[k]||k])],true)+
 groupToggle()+WorkHistory.roles(rows);
}
function listTasks(){
 const list=db.tasks.filter(t=>scoped({project_id:t.project_id,task_id:t.id},q.p,q.t)&&
 (!q.status||q.status===t.stage||q.status==='issues'&&['failed','unknown','blocked','pending'].includes(t.stage)||
 q.status==='waiting'&&waiting(t.project_id,t.id).length)&&matches(t.title,t.id,project(t.project_id).name));
 const direct=Boolean(q.status||q.t),detail=q.expand==='1'||direct;
 const roots=TaskTree.list(list.slice().reverse(),direct);
 const all=direct?roots:roots.flatMap(t=>TaskTree.ids(t).map(id=>task(t.project_id,id)));
 const visible=detail?all:roots;
 return title(names.tasks,'按主任务汇总。展开后，主单含下级用量，请勿与分支相加。',q.p?b('new','新建任务','plus','',{p:q.p}):'')+WorkspaceNav.taskLinks()+
 filters([['issues','受阻或待验'],['waiting','待审批'],...Array.from(new Set(db.tasks.map(t=>t.stage))).map(k=>[k,labels[k]||k])])+
 box(TaskTree.description(all),taskTable(visible),q.status||q.t?small('逐条显示命中项'):
  link(route,detail?'只看主任务':'展开执行单与分支',{...q,expand:detail?null:1},'button'));
}
function approvalList(rows){
 return rows.length?rows.slice().reverse().map(e=>'<div class="entry">'+line(
  link('task',project(e.project_id).name+' / '+e.task_id,pathOf(e),'strong')+' '+pill(e.reply?e.reply.evidence.decision:'waiting')+
  small('请求 #'+e.id+' · '+e.source+' · '+date(e.observed_at)+' · '+e.evidence.agent),
  HomeDesk.approvalButton(e))+
  '<p>'+esc(e.evidence.reason)+'</p>'+(e.reply?small(e.reply.evidence.reason+' · '+date(e.reply.observed_at)):'')+
  (e.resolved?small(e.resolved.evidence.reason):'')+'</div>').join(''):
 empty('当前范围无已登记请求。宿主全局审批队列未接入。');
}
function listApprovals(){return ReviewDesk.page()}
function budgetInfo(){
 const empty=RecordHelp.emptyMeter();if(empty)return empty;
 const u=db.usage,v=db.budget;
 const rows=meteringRows(),missing=gap(rows);
 if(!u)return box(v.unlimited?'全库累计 · 不设 token 上限':'当前派发预算',
  '<div class="facts">'+fact('非缓存输入',num(counted(rows,'input')))+fact('输出',num(counted(rows,'output')))+
   fact('宿主已知 token',num(counted(rows)))+fact('缓存输入 · 单列',num(counted(rows,'cached')))+'</div>'+
  '<p class="measurement-note">原线程快照缺失，完整合计未知。'+
  (rows.length?'仅汇总宿主回执。'+(missing?'另有 '+missing+' 项暂无完整计量。':''):'暂无宿主计量。')+
  (v.unlimited?'有额度限制的派发须核验用量。':'新派发已阻止，核验后再继续。')+'</p>',
  db.execution?b('measure','单次核对','pulse'):'');
 if(v.unlimited)return box('全库累计 · 不设 token 上限',
  '<div class="facts">'+fact('非缓存输入',num(counted(rows,'input')))+fact('输出',num(counted(rows,'output')))+fact(missing?'已知 token':'合计 token',num(counted(rows)))+fact('缓存输入 · 单列',num(counted(rows,'cached')))+'</div>'+
  (missing?'<p class="measurement-note">'+missing+' 项未取得完整计量。上方仅显示已知小计，完整合计未知。</p>':'')+
  '<p>原线程快照 '+date(u?.checked)+' · 独立执行随 Codex 通知更新。缓存不计入合计，仅使用现有套餐。</p>',
  db.execution?b('measure','单次核对','pulse'):'');
 return box('当前派发预算',
 '<div class="facts">'+fact('已计 / 上限',num(u.used)+' / '+num(u.limit))+fact('已预留 · 在途',num(v.held))+
 fact('收尾余量',num(v.buffer))+fact('可分配 token',v.available==null?'需核对':num(v.available))+'</div>'+
 '<progress max="'+Number(u.limit)+'" '+(u.used==null?'':'value="'+Number(u.used)+'"')+'></progress>'+
 '<p>原线程快照 '+date(u.checked)+' · '+(v.fresh?'核验有效期 2 分钟':'核验已过期或缺数，暂停新派发')+'。每次执行预留 '+num(v.turn)+' token，缓存 '+num(u.cached)+' 单列。</p>',
 db.execution?b('measure','单次核对','pulse'):'');
}
function usage(){
 if(q.view==='analysis')return Insights.page();
 const selected=q.p&&q.t?TaskCost.select(db.allocations,q.p,q.family==='0'?[q.t]:TaskTree.members(q.p,q.t)).rows:db.allocations;
 const selectedRows=selected.filter(r=>inRange(r)&&matches(...TaskTree.matchesOwner(r.project_id,r.task_id),r.id,r.agent,r.role,r.model,r.task_id,project(r.project_id)?.name));
 const book=window.UsageBook?.scoped(selectedRows,false);
 const rows=book?.rows||selectedRows;
 const groups=[['project','项目'],['task','任务'],['agent','Agent'],['model','模型'],['thread','线程']];
 const group=groups.some(([k])=>k===q.group)?q.group:'project';
 const by=new Map();
 for(const r of rows){
  const key={project:[r.project_id],task:[r.project_id,r.task_id],agent:[r.project_id,r.task_id,r.agent,r.id],
   model:[r.model,r.origin],thread:[r.id||r.request_id]}[group];
  const id=JSON.stringify(key);
  if(!by.has(id))by.set(id,[]);
  by.get(id).push(r);
 }
 function cell(list){
  const r=list[0],p=project(r.project_id),t=task(r.project_id,r.task_id);
  if(group==='project')return p?link('usage',p.name,{...q,p:p.id,t:null,group:'task'},'strong'):'未归项目';
  if(group==='task')return t?link('usage',t.id,{...q,...loc(t),group:'agent',family:0},'strong')+small(p.name):'主控 · 未分摊'+small(p?.name);
  if(group==='model')return esc(model(r.model))+small(r.origin==='native'?'下达参数，未独立核实':r.origin==='host'?'宿主核实':'未取得模型');
  if(group==='thread')return esc(r.role)+small(r.id);
  const j=r.request_id&&db.jobs.find(v=>v.request_id===r.request_id);
  return r.agent?link('agent',j?.flow_id?Board.label(j):r.role,{...pathOf(r),a:r.agent,src:r.origin},'strong')+small(r.task_id+' · '+(r.cap?'该轮额度 '+num(r.cap):'独立执行')):esc(r.role)+small(r.id);
 }
 const cost=r=>[num(counted(r,'input')),num(counted(r,'output')),'<b>'+num(counted(r))+'</b>'+
  (gap(r)?small('已知小计 · 缺 '+gap(r)+' 项'):''),num(counted(r,'cached'))];
 const history=db.historical;
 if(RecordHelp.emptyMeter())return title(names.usage,'手工登记和实际执行分别记录。')+IdeaEditor.usage()+RecordHelp.emptyMeter();
 return title(names.usage,'非缓存输入加输出，缓存单列。宿主口径与趋势页一致。',link('usage',q.t||q.text?'项目趋势与效率':'趋势与效率',{view:'analysis',p:q.p,scope:q.scope,series:q.series},'button primary','usage'))+
 (book?UsageBook.panel(book)+(q.t?link('task','回到任务',{p:q.p,t:q.t},'button'):'')+(!book.host&&!q.p&&!q.t&&!q.text?budgetInfo():''):TaskTree.overview(rows))+
 IdeaEditor.usage()+filters(null)+groupToggle()+'<div class="tabs">'+groups.map(([k,name])=>link('usage',name,{...q,group:k},group===k?'selected':'')).join('')+'</div>'+
 box('范围汇总',gapNotice(rows)+table(['分组','非缓存输入','输出','计入 token','缓存输入'],[...Array.from(by.values(),rs=>[cell(rs),...cost(rs)]),...(rows.length?[[!db.usage||gap(rows)?'范围已知小计':'范围合计',...cost(rows)]]:[])])+
 '<p>主控跨任务用量单列，不按比例分摊。原生分工按线程在交回点切分；同一线程续办只计增量。模型下达参数和宿主确认分列。</p>')+
 box('计量来源',table(['线程 / 来源','最近记录','非缓存 token','缓存'],rows.map(r=>[
 esc(r.role)+small(sources[r.origin]),date(r.at),num(r.used),num(r.cached)]))+
 (!book?.host&&!q.t&&!q.p&&!q.text&&history?'<p>历史结案快照 '+date(history.checked)+' · '+money(history.used)+'，缓存 '+num(history.cached)+'。仅供对照，未重复计入。</p>':''));
}
function parallelView(compact=false){
 const windows=db.overlaps||[];
 const pairs=(compact?windows.slice(0,1):windows).map(row=>{
  const pair=[row.first,row.second].map(key=>db.jobs.find(j=>j.request_id===key));
  const links='<div class="parallel-links">'+pair.map(j=>link('agent',j.task_id+' · '+model(j.model),jobPath(j),'strong')).join('<span>＋</span>')+'</div>';
  return '<div class="entry">'+line(links,'<b>'+row.observed_s.toFixed(2)+' 秒重叠</b>')+
   small('按本机回执计算 · 宿主整秒时间戳重叠 '+num(row.host_s)+' 秒 · 非缓存 '+money(sum(pair))+' · 缓存 '+num(sum(pair,'cached'))) +
   (compact?'':table(['独立回合','宿主开始','宿主结束','业务状态','非缓存 token','缓存输入'],pair.map(j=>[
    link('agent',j.task_id,jobPath(j),'strong')+small(j.turn_id),date(j.receipts.started.host_start*1000),
    date(j.receipts.finished.host_end*1000),pill(Board.jobsStage(j)),num(j.used),num(j.cached)])))+'</div>';
 });
 return box(compact?'最近并行记录':'并行实测',pairs.join('')||empty('暂无两个独立回合的完整重叠证据'),
  compact?link('schedule','查看时间与用量',{},'button','timer'):'');
}
function queueReason(row){
 const f=db.flows.find(f=>f.id===row.workflow);
 const prior=f?.restart?'服务曾重启，须在协作图确认恢复':row.reason||'等待执行位';
 const r=row.priority;
 return r?prior+' · '+(r.effective>r.level?'等待晋级 '+ProjectConsole.name(r.level)+' → ':'优先级 ')+ProjectConsole.name(r.effective):prior;
}
function dispatchSummary(compact=false){
 const runs=db.jobs.filter(active),queue=(db.queue||[]).filter(v=>v.state==='waiting');
 const live=runs.length+queue.length;
 const heading=runs.length+' / '+db.budget.parallel+' 位占用　'+queue.length+' 项排队';
 const controls=link('schedule','项目调度',{},'button','sliders');
 const content='<div class="dispatch-strip">'+db.projects.map(p=>{
  const running=runs.filter(r=>r.project_id===p.id),waiting=queue.filter(r=>r.project_id===p.id);
  const here=running.length+' / '+(p.policy.parallel||db.budget.parallel)+' 位　'+waiting.length+' 排队';
  return '<section>'+line(link('project',p.name,{p:p.id},'strong')+' '+ps(p),here)+
   running.map(r=>line(link('agent',Board.label(r),jobPath(r),'strong')+' '+pill(r.status)+
    small(model(r.model)+' · '+clock(r.updated_at)),money(r.used))).join('')+
   waiting.map(r=>line(link('task','#'+r.seq+' '+(task(r.project_id,r.task_id)?.title||r.task_id),pathOf(r),'strong')+
    small(model(r.model)+' · '+queueReason(r)),pill('inqueue'))).join('')+
   (running.length+waiting.length?'':small('当前没有在途或排队请求'))+'</section>';
 }).join('')+'</div>';
 if(compact&&!live)return db.projects.length>1?line('<strong>项目调度</strong>　'+esc(heading),controls):'';
 return box('跨项目调度　'+heading,content,compact?controls:'');
}
function queueHistory(){
 if(!db.queue?.length)return '';
 const selected=project(q.qp||q.p)?.id;
 const chips='<div class="tabs queue-tabs">'+[['','全部项目'],...db.projects.map(p=>[p.id,p.name])].map(([id,name])=>
  link('home',name+' · '+db.queue.filter(r=>!id||r.project_id===id).length,{section:'queue',p:id,qp:id},(selected||'')===id?'selected':'')).join('')+'</div>';
 const ordered=db.queue.filter(r=>!selected||r.project_id===selected).reverse().sort((a,b)=>Number(b.state==='waiting')-Number(a.state==='waiting'));
 const grid=WorkHistory.page('queue',ordered,20,part=>table(['序号','项目与模型','任务','入队和等待时长','当前状态','等待原因变更'],part.map(r=>{
  const j=db.jobs.find(j=>j.request_id===r.request_id);
  const changes=db.queue_history.filter(e=>e.seq===r.seq&&e.reason);
  const status=r.state==='waiting'?pill('inqueue')+small(queueReason(r)):
   r.state==='withdrawn'?pill('withdrawn'):j?link('agent',labels[Board.jobsStage(j)]||'查看回执',jobPath(j),'strong'):small('需核对回执');
  const duration=r.admitted_at?Math.max(0,Date.parse(r.admitted_at)-Date.parse(r.queued_at)):null;
  const workflow=db.flows.find(f=>f.id===r.workflow);
  const node=workflow?.nodes[r.node];
  return ['<span data-queue-seq="'+esc(r.seq)+'">'+esc('#'+r.seq)+'</span>',link('project',project(r.project_id)?.name,{p:r.project_id})+
   small(model(r.model)+' · High'),link('task',r.task_id,{...pathOf(r),flow:r.workflow},'strong')+small(node?.title||r.node),
   esc(date(r.queued_at))+small(r.admitted_at?'占位 '+clock(r.admitted_at)+' · '+(duration/1000).toFixed(2)+' 秒':'尚未占位'),status,
   changes.map(e=>small(clock(e.at)+' '+e.reason)).join('')||'—'];
 })));
 return box('排队与放行记录','<p>先检查权限和可用执行位，再按生效优先级放行。同级先看项目和任务是否已有执行位，再按排队顺序。暂停保留队位。实际开始由宿主单独确认。</p>'+
  chips+grid);
}
function fleetView(){
 if(!window.Fleet)return dispatchSummary();
 const occupied=db.jobs.filter(active);
 const wait=(db.queue||[]).filter(r=>r.state==='waiting');
 const projects=db.projects.map(p=>{
  const jobs=db.jobs.filter(j=>j.project_id===p.id&&!(j.status==='failed'&&!j.turn_id));
  const running=occupied.filter(j=>j.project_id===p.id);
  const waiting=wait.filter(r=>r.project_id===p.id);
  const costs=db.allocations.filter(a=>a.origin==='host'&&a.project_id===p.id);
  const rows=running.map(j=>({
   seq:db.queue?.find(r=>r.request_id===j.request_id)?.seq??null,task:j.task_id,
   title:j.flow_id?Board.label(j):task(p.id,j.task_id)?.title,model:model(j.model)+' · High',
   state:j.status,reason:j.status==='unknown'?j.progress:'',at:date(j.updated_at)
  })).concat(waiting.map(r=>({
   seq:r.seq,task:r.task_id,title:task(p.id,r.task_id)?.title,model:model(r.model)+' · High',
   state:'waiting',reason:queueReason(r),at:date(r.updated_at)
  })));
  return {id:p.id,name:p.name,paused:p.status==='paused',limit:p.policy.parallel||db.budget.parallel,
   running:running.length,waiting:waiting.length,rows,
   used:jobs.length?num(counted(costs)):0,cached:jobs.length?num(counted(costs,'cached')):0};
 });
 const content=document.createElement('template');
 content.innerHTML=window.Fleet.render({projects,limit:db.budget.parallel,running:occupied.length,waiting:wait.length});
 for(const card of content.content.querySelectorAll('.fleet-project')){
  const p=project(card.querySelector('button[data-p]').dataset.p);
  const desc=card.querySelector('.fleet-stats');
  const missing=gap(db.allocations.filter(a=>a.origin==='host'&&a.project_id===p.id));
  desc.prepend(missing?'已知小计 · 缺 '+missing+' 项 · ':'项目累计 · ');
  card.insertAdjacentHTML('beforeend',projectWork(p));
 }
 return '<section class="fleet-panel" aria-label="跨项目实时调度">'+content.innerHTML+
  '<p>项目累计只统计管理台的宿主回合，缓存另计。暂停仅拦截后续派发。'+link('usage','分层用量')+'</p></section>';
}
function projectWork(p){
  const last=db.flows.filter(f=>f.project_id===p.id).at(-1);
  const granted=db.development_permits?.find(g=>g.project_id===p.id);
  const t=granted?task(p.id,granted.task_id):last?task(p.id,last.task_id):null;
  const cfg=db.templates?.find(g=>g.project_id===p.id);
  const grant=cfg?.bound?(cfg.claims||[{event:cfg.scope_event,task_id:cfg.bound}]).map(c=>'授权 #'+c.event+' · 限 '+c.task_id).join(' / '):cfg?.value?
   '模板 #'+cfg.revision+' · 无开发执行权':granted?'限定开发已登记':
   last?.development&&!['accepted','stopped'].includes(last.phase)?'限本次开发':
   p.id===db.execution?'允许下达只读任务':'仅登记与回看';
  const group=last&&t?.id===last.task_id?last:null;
  const usage=group?.usage;
  return '<div class="fleet-focus">'+
   (t?line(link('task',t.id+' · '+t.title,{...loc(t),flow:group?.id},'strong'),pill(t.stage)):'')+
   (usage?'<div class="fleet-cost">'+link('usage','本组含分支',{...loc(t),family:1,group:'task'})+
    ' <strong>'+esc(usageLine(usage))+'</strong></div>':'')+
   line(esc(grant),(t?ProjectConsole.priorityButton(t):'')+link('project','项目设置',{p:p.id},'plain','sliders'))+'</div>';
}
function reportTable(text,requests){
 // The local exporters produce headings, paragraphs and simple tables. Treat all cells as text.
 const lines=text.split(/\r?\n/);let html='';
 const cells=s=>s.slice(1,-1).split('|').map(t=>t.trim().replace(/^`|`$/g,''));
 for(let i=0;i<lines.length;i++){
  const line=lines[i];
  if(!line||line.startsWith('# '))continue;
  if(line.startsWith('|')&&/^\|\s*:?-{3,}/.test(lines[i+1]||'')){
   const heads=cells(line),rows=[];i++;
   while(lines[i+1]?.startsWith('|'))rows.push(cells(lines[++i]).map((v,index)=>{
    const job=requests.get(v);
    if(job)return link('agent',job.task_id+' · '+model(job.model),jobPath(job),'strong')+
     small(project(job.project_id)?.name+' · '+v.slice(0,10)+'…');
    if(index>0&&/^\d+$/.test(v)&&Number.isSafeInteger(Number(v)))return num(Number(v));
    return esc(v);
   }));
   html+=table(heads,rows);
  }else html+=line.startsWith('## ')?'<h3>'+esc(line.slice(3))+'</h3>':'<p>'+esc(line.replaceAll('**',''))+'</p>';
 }
 return html;
}
async function showReport(id){
 const claim=db.resources?.find(r=>r.id===id&&r.sealed);
 if(!claim)return;
 const dialog=$('#report'),body=$('#report-body');
 dialog.dataset.claim=String(id);
 $('#report-name').textContent=claim.task_id+' · '+(claim.destination.endsWith('priority.md')?'调度独立核验报告':
  claim.destination.endsWith('audit.md')?'独立核验报告':'执行凭据汇总');
 body.textContent='正在核对封存摘要';
 dialog.showModal();
 try{
  const r=await fetch('/api/report?claim='+encodeURIComponent(id),{headers:{'X-Continuum':db.nonce}});
  const report=await r.json();
  if(!r.ok||report.id!==id||report.digest!==claim.digest)throw Error();
  const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(report.text));
  const sha=Array.from(new Uint8Array(bytes),v=>v.toString(16).padStart(2,'0')).join('');
  if(sha!==claim.digest)throw Error();
  const requests=new Map(await Promise.all(db.jobs.filter(j=>j.flow_id).map(async j=>{
   const raw=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(j.request_id));
   return [Array.from(new Uint8Array(raw),v=>v.toString(16).padStart(2,'0')).join(''),j];
  })));
  if(!dialog.open||dialog.dataset.claim!==String(id))return;
  body.innerHTML=small('封存于 '+date(claim.finished_at)+' · 已核对 SHA-256')+
   '<code>'+esc(sha)+'</code>'+reportTable(report.text,requests)+
   '<details><summary>查看 Markdown 原文</summary><pre>'+esc(report.text)+'</pre></details>';
 }catch{
  if(dialog.dataset.claim===String(id))body.textContent='未能核对封存报告，请刷新后核实管理库。';
 }
}
function publicationView(){
 const items=db.resources||[];
 if(!items.length)return '';
 const rejected=items.filter(r=>r.state==='blocked'),open=items.filter(r=>r.state==='held');
 const rows=items.slice().reverse().map(r=>[
  esc('#'+r.id)+small(date(r.claimed_at)),link('task',r.task_id,pathOf(r),'strong')+small(project(r.project_id).name),
  (r.sealed?b('report.open','查看 '+r.destination.split(/[\\/]/).at(-1),'','plain',{id:r.id}):esc(r.destination.split(/[\\/]/).at(-1)))+small(r.destination),
  r.state==='blocked'?pill('blocked','已拦截')+small(r.reason+(r.owner?' · 持有记录 #'+r.owner:'')):
   r.state==='held'?pill('inqueue','持有中'):pill('accepted','已写入并回读')+small(date(r.finished_at)),
  '<code>'+esc(r.digest)+'</code>']);
 return '<details class="review-record" data-log="publications"><summary>共享输出　'+
  (items.length-open.length-rejected.length)+' 份已写入　'+rejected.length+' 次拦截　'+open.length+' 项持有中</summary>'+
  '<p>同一路径仅允许一个持有者。已有文件不会被替换。摘要对应申请写入的内容。</p>'+
  table(['申请时间','归属','目标','结果','内容 SHA-256'],rows)+'</details>';
}
function management(tab){
 const grouped=db.overlaps.filter(row=>{
  const pair=[row.first,row.second].map(key=>db.jobs.find(j=>j.request_id===key));
  return pair[0]?.project_id!==pair[1]?.project_id;
 });
 const live=db.jobs.filter(active).length;
 const back=link('home','回到总览',{p:q.p,flow:q.flow,layout:q.layout},'overview-jump','home');
 const top=section=>'<div class="overview-caption">'+line('<h2>'+section+'</h2>',back)+'</div>';
 if(tab==='dispatch')return '<section class="overview-region" id="dispatch"><div class="overview-caption">'+
 line('<h2>全局项目调度 · 所有项目共享</h2>',b('project','添加已有文件夹','plus')+link('projects','项目中心',{},'button','folder')+back)+'</div>'+
 link('usage','趋势与效率',{view:'analysis'},'button','usage')+Allocation.panel()+fleetView()+ProjectConsole.info()+
 '<details class="review-record" data-log="scopes"><summary>暂停与权限范围</summary>'+
 '<div class="facts">'+fact('全局新派发',db.global_hold.paused?'已暂停':'允许检查')+
 fact('独立执行占位',live+' / '+db.budget.parallel)+fact('可直接下达只读任务',project(db.execution)?.name||'无')+
 fact('原生分工停写','以宿主回执为准')+'</div><p>全局恢复保留项目、任务和模型各自的暂停。审批、权限和预算仍会拦截新请求，未确认的宿主状态会阻止重发。</p>'+
 db.projects.map(p=>'<details data-log="policies-'+esc(p.id)+'"><summary>'+esc(p.name)+' · 全部任务与限制</summary>'+
 table(['任务','登记状态','新派发','控制'],db.tasks.filter(t=>t.project_id===p.id).reverse().map(t=>[taskLink(t),pill(t.status),
 closed(t)?'已结案':esc(Array.from(new Set(Object.values(t.gates).map(v=>v||'可派发'))).join(' · ')),
 link('task','进入任务',loc(t),'button')]))+'</details>').join('')+'</details></section>';
 if(tab==='delivery'&&ProjectScope.current())return '<section class="overview-region" id="delivery">'+top('交付与验收')+ProjectScope.scopedDelivery(q.p)+'</section>';
 if(tab==='delivery')return '<section class="overview-region" id="delivery">'+top('交付与验收')+link('quality','质量与版本',{p:db.execution},'button','shield')+
 GoalDesk.deliveries()+(ProjectConsole.delivery()||box('联合交付',empty('当前没有待交付的核验批次。')))+publicationView()+'</section>';
 return '<section class="overview-region" id="queue">'+top('全局放行记录 · 下方队列可按项目筛选')+ProjectConsole.sharing()+ProjectConsole.decisions()+
 '<details class="review-record" data-log="parallel"><summary>并行实测　'+grouped.length+' 对跨项目重叠　'+db.overlaps.length+' 对全部重叠</summary>'+
 parallelView()+'</details>'+queueHistory()+'</section>';
}
function render(changed=false){
 if(!db||(!changed&&$('#find')?.dataset.composing==='true'))return;
 if(HomeRead.defer())return;
 if(changed)$('#menu-toggle').setAttribute('aria-expanded','false');
 const searchEl=$('#flow-search')||$('#mem-query input');
 const searchDraft=!changed&&searchEl?{value:searchEl.value,caret:searchEl.selectionStart}:null;
 const focused=!changed?Navigation.point(document.activeElement):null;
 const menuState=!changed&&CompactAccess.remember();
 const boardScroll=$('.team.big')?.scrollTop||0;
 const tabsPosition=!changed&&$('.overview-nav')?.scrollLeft;
 const tableScroll=changed?[]:[...document.querySelectorAll('.table')].map(el=>el.scrollLeft);
 if(route==='receipt'&&!q.p){
  const e=ReceiptDesk.find(q.id);
  if(e){q.p=e.project_id;history.replaceState(history.state,'',target(route,q))}
 }
 const p=project(q.p),t=task(q.p,q.t),a=route==='agent'&&agents().find(v=>v.project_id===q.p&&v.task_id===q.t&&v.key===q.a&&v.src===q.src);
 const pages={home,git:GitDesk.page,receipt:ReceiptDesk.page,search:Finder.page,watch:Attention.page,plan:Roadmap.page,memory:ProjectMemory.page,quality:Quality.page,local:LocalDesk.page,projects:()=>title('项目中心','选择项目查看任务、进度和执行权限',db.projects.length?link('plan','项目计划',{},'button','checked')+b('project','添加已有文件夹','plus','primary'):'')+
  (db.projects.length?box('全部项目',projectTable()):FirstEntry.welcome()),
  project:()=>p&&projectView(p),tasks:listTasks,task:()=>t&&taskView(t),agents:listAgents,agent:()=>a&&agentView(a),
  approvals:listApprovals,usage};
 const savedPanels=new Map(changed?[]:[...document.querySelectorAll('details[data-log]')].map(el=>[el.dataset.log,el.open]));
 $('#nav').innerHTML=WorkspaceNav.navigation();
 WorkspaceNav.sync();
 $('#projects').innerHTML=db.projects.map(v=>link('project',v.name,{p:v.id},p===v?'selected':'','folder')).join('');
 $('#crumb').innerHTML=Navigation.crumbs();
 $('#scope-label').textContent=p?.name||'全部项目';
 document.title=(names[route]||'管理台')+' · Continuum';
 const focus=document.activeElement===document.querySelector('#find'),pos=focus?$('#find').selectionStart:0;
 const strip=offline||db.global_hold.paused?'<div class="strip">'+icon('info',15)+
  (offline?'离线 · 上次读取 '+date(db.read_at):'')+
  (db.global_hold.paused?' 全局已暂停新派发':'')+'</div>':'';
 GoalDesk.render((HomeSummary.compact()||(!db.jobs.length&&!db.usage&&!offline&&!db.global_hold.paused)?'':strip)+
 (Object.hasOwn(pages,route)&&pages[route]()||empty('未找到对应记录')));
 FirstEntry.mount();
 ProjectMemory.sync();
 Quality.sync();
 ReceiptDesk.sync();
 GitDesk.sync();
 ChangeDesk.sync();
 PublishDesk.sync();
 LocalDesk.sync();
 PlanEditor.bars();
 Overview.sync();
 Attention.sync();
 HomeDesk.timeLabels();
 Board.sync();
 window.StateUpdates?.sync();
 for(const panel of document.querySelectorAll('.team-timing,.team-transfer,.team-report')){
  const key=panel.closest('#inspector')?.dataset.key||q.flow||'';
  panel.querySelectorAll('details').forEach((d,i)=>{d.dataset.log=panel.className+'-'+key+'-'+i});
 }
 if(menuState)CompactAccess.restore(menuState);
 if(!changed&&$('.team.big'))$('.team.big').scrollTop=boardScroll;
 if(tabsPosition&&$('.overview-nav'))$('.overview-nav').scrollLeft=tabsPosition;
 for(const d of document.querySelectorAll('details[data-log]')){
  if(savedPanels.has(d.dataset.log))d.open=savedPanels.get(d.dataset.log);
 }
 document.querySelectorAll('.table').forEach((el,i)=>{el.scrollLeft=tableScroll[i]||0});
 const selector=$('.filters select[name=t]');
 if(selector)selector.value=q.t?JSON.stringify([q.p,q.t]):'';
 if(focus&&$('#find')){$('#find').focus({preventScroll:true});$('#find').setSelectionRange(pos,pos)}
 else if(focused)Navigation.locate(focused)?.focus({preventScroll:true});
 const restored=$('#flow-search')||$('#mem-query input');
 if(searchDraft&&restored){
  restored.value=searchDraft.value;
  restored.setSelectionRange(searchDraft.caret,searchDraft.caret);
 }
}
document.addEventListener('change',e=>{
 if(!e.target.closest('.filters'))return;
 const {name,value}=e.target;
 if(!name||e.target.id==='find')return;
 delete q.list;delete q.listPage;
 if(route==='search')delete q.pg;
 if(['p','t'].includes(name))delete q.family;
 if(name==='t') {if(value)[q.p,q.t]=JSON.parse(value);else delete q.t}
 else {q[name]=value;if(name==='p')delete q.t}
 Navigation.replace(q);
});
document.addEventListener('compositionstart',e=>{if(e.target.id==='find')e.target.dataset.composing='true'});
document.addEventListener('compositionend',e=>{
 if(e.target.id==='find'){
  delete e.target.dataset.composing;q.text=e.target.value;delete q.pg;delete q.list;delete q.listPage;Navigation.replace(q);
 }
});
document.addEventListener('input',e=>{
 if(e.target.id==='find'&&!e.isComposing){
  q.text=e.target.value;delete q.pg;delete q.list;delete q.listPage;Navigation.replace(q);
 }
});
const field=(name,label,body)=>'<label>'+esc(label)+body+'</label>';
const input=(name,label,value='',type='text',attrs='required')=>field(name,label,'<input name="'+name+'" type="'+type+'" '+attrs+' value="'+esc(value)+'">');
const textArea=(key,label)=>field(key,label,'<textarea required rows="4" maxlength="3500" name="'+key+'"></textarea>');
const reason=()=>textArea('reason','原因与可核对的依据');
const chooseModel=(cur,inherit=false)=>field('model',inherit?'后续默认模型':'本次模型',dropdown('model',[
 ...(inherit?[['','下达时选择或继承']]:[]),...db.models.map(m=>[m,model(m)+' · High'])],cur));
function openForm(name,body,submit,confirm='确认'){
 const editor=$('dialog');
 $('#idea-footer')?.remove();
 if(!editor.open){
  // Polling may replace the trigger while this form is open. Keep its logical
  // location across edit / preview, including nested forms in a branch.
  const trigger=Navigation.point(document.activeElement),source=location.hash;
  editor.onclose=()=>{
   if(editor.open||location.hash!==source)return;
   const focus=document.activeElement;
   if(!focus||focus===document.body||editor.contains(focus)){
    const target=Navigation.locate(trigger);
    if(target?.getClientRects().length)target.focus({preventScroll:true});
   }
  };
 }
 pending=submit;
 $('dialog h2').textContent=name;
 $('#fields').innerHTML=body;
 $('#hint').textContent='';
 $('dialog .primary').hidden=submit===null;
 $('dialog [data-op=close]').textContent=submit===null?'关闭':'取消';
 $('dialog .primary').textContent=confirm;
 $('dialog .primary').disabled=false;
 if(!$('dialog').open)$('dialog').showModal();
 $('#fields').scrollTop=0;
}
async function post(path,cmd,signal){
 const r=await fetch('/api/'+path,{method:'POST',signal,headers:{'Content-Type':'application/json','X-Continuum':db.nonce},body:JSON.stringify(cmd)});
 const result=await r.json();
 if(!r.ok)throw Object.assign(Error(result.error||'请求未通过，请刷新后核对'),{definite:r.status>=400&&r.status<500,code:result.code,issue:result.issue});
 return result;
}
function action(op,x,summary=''){
 const p=project(x.p),t=task(x.p,x.t),request_id=crypto.randomUUID();
 if(typeof x.shownState==='boolean'){
  const f=op.startsWith('flow.')&&Board.get(x.id);
  const state=op==='global'?db.global_hold.paused:op==='status'?t?.status==='paused':op==='project.toggle'?p?.status==='paused':f&&!!(f.paused||f.restart);
  if(x.shownState!==state||op==='status'&&(!t||!['running','paused'].includes(t.status))||
     op==='project.toggle'&&!p||op.startsWith('flow.')&&(!f||!Board.automatic(f)))
   return openForm('派发状态已变化','<p>尚未变更任何开关。请关闭后重新选择暂停范围。</p>',null);
 }
 if(op.startsWith('local.'))return LocalDesk.action(op,x,request_id);
 if(op.startsWith('quality.'))return Quality.action(op,x);
 if(op.startsWith('desk.'))return HomeDesk.handle(op,x);
 if(op==='git.inventory')return ChangeDesk.sync(true);
 if(op==='git.refresh')return GitDesk.sync(true);
 if(op==='delivery.publish')return ProjectConsole.publish(request_id);
 if(op.startsWith('setup.')||op.startsWith('pool.'))return ProjectConsole.action(op,p,t);
 if(op==='flow.develop')return Board.develop(p,t,request_id);
 if(op==='flow.new')return Board.start(p,t,request_id);
 if(op.startsWith('flow.'))return Board.decide(op,x,request_id);
 const ids={project_id:x.p,task_id:x.t};
 const command=(action,values)=>post('command',{...ids,request_id,action,...values});
 const control=(kind,revision,evidence,scope=ids)=>post('control',{request_id,kind,revision,evidence,project_id:scope.project_id,task_id:scope.task_id||null});
 if(op==='dispatch.choose')return WorkspaceNav.controls();
 if(op==='result.find')return db.landing?HomeRead.after(()=>ResultDesk.search(x.p)):ResultDesk.search(x.p);
 if(op==='goal.focus')return GoalDesk.choose(x.p);
 if(op==='goal.adjust'&&t)return IntentBar.adjust(t);
 if(op==='plan.draft'){const {p,goal}=GoalDesk.context({});return PlanEditor.create(p,goal)}
 if(op==='plan.new')return PlanEditor.create(x.p,x.goal,x.t);
 if(op==='plan.edit')return PlanEditor.edit(x.p,x.series);
 if(op==='profile.read')return ProjectProfile.inspect(p);
 if(op==='profile.manual')return ProjectProfile.manual(p);
 if(op==='project')return ProjectStart.open();
 if(op==='new'){
  const submit=async v=>{
   if(x.fromIdea&&!x.valid())throw Error('原项目或目标已变化，请关闭后重新核对。');
   const task_id=v.task_id.trim()||'TASK-'+request_id.slice(0,10);
   await command('task.create',{...v,task_id});
   if(x.fromIdea)IdeaEditor.reset(x.p,x.fromTask);
   await refresh(true);Navigation.go(target('task',{p:x.p,t:task_id}));
  };
  submit.human=!!x.fromIdea;
  openForm((x.fromIdea?'核对登记内容 · ':'新建任务 · ')+p.name,
   input('title',x.fromIdea?'任务名称':'要完成什么？',x.title||FirstGoal.prepare(x.goal)?.title||'','text','required maxlength="80"')+
   (x.goal?field('evidence',x.fromIdea?'任务说明':'完整目标','<textarea name="evidence" required rows="4" maxlength="1200">'+esc(x.goal)+'</textarea>'):'')+
   '<details'+(x.customId?' open':'')+'><summary>自定义任务编号（可选）</summary>'+input('task_id','任务编号',x.customId||'','text','maxlength="80" placeholder="留空自动分配"')+'</details>'+
   '<p>'+IntentBar.effect('record')+'</p>'+(x.fromIdea?'<button type="button" id="idea-revise">返回编辑</button>':''),submit,x.fromIdea?'确认并创建任务':'记录任务');
  if(x.fromIdea)$('#idea-revise').onclick=()=>{
   if(pending!==submit||$('dialog .primary').disabled)return;
   if(!x.valid()){$('#hint').textContent='原项目或目标已变化，请关闭后重新核对。';return}
   const fields=new FormData($('form'));
   x.revise(fields.get('title'),fields.get('evidence'),fields.get('task_id'));
  };
  return;
 }
 if(op==='project.toggle'){
  const version=p.version,status=p.status==='active'?'paused':'active';
  const impact=DispatchImpact.describe('project',p.status==='paused');
  return openForm(impact.title+' · '+p.name,'<p>'+esc(impact.note)+'</p>',
   ()=>command('project.transition',{expected_version:version,status}),impact.title);
 }
 if(op==='status')return RecordHelp.status(t,x,summary,command);
 if(op==='note')return openForm('记录进度',textArea('evidence','进度与依据'),v=>command('event.record',{...v,kind:'note'}));
 if(op==='measure')return openForm('单次核对获准线程用量','<p>只读取获准四个线程的时间和 token 数，合并管理台执行回执。不启用定时监测。</p>',
  ()=>post('measure',{scope:'round',once:true}),'核对一次');
 if(op==='reconcile')return openForm('只读核对原回合','<p>仅查询此线程的回合 ID、状态和时间。不加载正文，不启动或重发回合。确认原回合终止后才会释放待核对占位，业务成果仍需单独验收。</p>',
  async ()=>{
   const host=await post('reconcile',{request_id:x.request_id});
   $('#alert').className='confirmed';
   $('#alert').textContent='已核对 '+host.turn_id+' · '+host.outcome+' · '+date(host.host_end*1000);
  },'核对原回合');
 if(op==='global'){
  const g=db.global_hold;
  const impact=DispatchImpact.describe('global',g.paused);
  return openForm(impact.title,'<p>'+esc(impact.note)+'</p>'+reason(),
   v=>control('control.global',g.revision,{...v,paused:!g.paused},{project_id:db.execution||db.projects[0]?.id}),impact.title);
 }
 if(op==='model'){
  const m=t.holds[x.model];
  return openForm((m.paused?'恢复':'暂停')+model(x.model),reason()+'<p>仅影响此任务后续使用该模型的管理台下达。</p>',
   v=>control('control.model',m.revision,{...v,paused:!m.paused,model:x.model}));
 }
 if(op==='policy'){
  const policy=(t||p).policy;
  return openForm('后续调度 · '+(x.t||p.name),chooseModel(policy.model,true)+
   input('cap','已归属用量上限，留空继承上层',policy.cap??'','number','min="0" max="9007199254740991" step="1"')+
   (t?'':field('parallel','项目并发上限',dropdown('parallel',[['','全局上限'],[1,'1'],[2,'2']],policy.parallel)))+
   '<p>不改变历史分工或权限。低于已用量会阻止新的派发，主控未分摊用量仍计入全局和项目。</p>',
   v=>control('control.policy',policy.revision,{model:v.model||null,cap:v.cap===''?null:Number(v.cap),parallel:v.parallel?Number(v.parallel):null}));
 }
 if(op==='ask'){
  const options=db.tasks.filter(z=>!x.p||z.project_id===x.p).map(z=>[JSON.stringify(loc(z)),project(z.project_id).name+' / '+z.id]);
  return openForm('登记真实审批请求',field('scope','项目与任务',dropdown('scope',options,t?JSON.stringify(loc(t)):null))+
   input('agent','Agent 或原请求标识',x.agent||'')+reason()+'<p>本机待核队列会阻止该任务的新派发，不向宿主发出申请。</p>',
   v=>{const {p,t}=JSON.parse(v.scope);return control('approval.open',0,{agent:v.agent,reason:v.reason},{project_id:p,task_id:t})});
 }
 if(op==='receipt'&&!InboxControl.pendingFor(x))return notice('请求已关闭或状态已变化，请核对原记录。',true);
 if(op==='receipt')return openForm('登记外部回执 #'+x.ref,field('decision','真实处理结果',dropdown('decision',[
  ['','请选择'],['confirmed','已在外部同意'],['declined','已在外部拒绝'],['withdrawn','已撤回']]))+
  reason()+'<p>只登记已有回执，不在 Codex 内审批或授予权限。</p>',v=>{
    if(!InboxControl.pendingFor(x))throw Error('请求已关闭或当前状态无法核实，请刷新核对记录。');
    return control('approval.receipt',x.ref,{...v,ref:x.ref});
   });
 if(op==='review')return openForm('人工验收 · '+x.t,summary+field('verdict','依据真实成果选择',dropdown('verdict',[['','请选择'],['blocked','受阻'],['accepted','验收通过']]))+
  reason()+'<p>验收结论将保留在操作记录中。确认已核对真实成果，不能仅凭回合结束结案。</p>',
  v=>control('job.review',0,{...v,job:x.a}));
 if(op==='run'){
  const selected=t?.policy.model||p.policy.model||db.models[0];
  const gate=t?db.models.every(m=>t.gates[m])&&t.gates[selected]:p.gate;
  if(gate)return Board.restriction(p,t,gate);
  const task_id=x.t||'RUN-'+crypto.randomUUID().slice(0,12),scope={project_id:p.id,task_id};
  return openForm('下达只读任务 · '+p.name,(t?'':input('title','标题'))+chooseModel(selected)+
   field('instruction','任务指令 · 本次只读，可修改','<textarea required rows="4" maxlength="3500" name="instruction">'+esc(IntentBar.latest(t))+'</textarea>')+
   '<p>确认后先核实只读隔离，再使用现有 ChatGPT 登录创建独立 Codex 回合。仅提供非敏感材料。</p>',
   async v=>{
    if(t&&t.gates[v.model])throw Error(t.gates[v.model]);
    let version=t?.version;
    if(!t){
     const created=await post('command',{...scope,request_id:request_id+'-create',action:'task.create',title:v.title});
     const started=await post('command',{...scope,request_id:request_id+'-start',action:'task.transition',status:'running',expected_version:created.entity.version});
     version=started.entity.version;
    }
    await post('run',{...scope,request_id,expected_version:version,instruction:v.instruction,model:v.model});
    location.hash=target('task',{p:p.id,t:task_id});
   },'确认下达');
 }
}
function search(){
 if(!db)return;
 if(route!=='search')Navigation.go(target('search',{p:project(q.p)?.id}));
 $('#find')?.focus();$('#find')?.select();
}
document.addEventListener('keydown',e=>{
 if(e.key==='Escape'&&!$('dialog[open]')){
  const extra=$('#nav details[open]');
  if(extra?.contains(document.activeElement)){extra.open=false;extra.querySelector('summary').focus();return}
  const more=$('.task-more[open]');
  if(more){more.open=false;more.querySelector('summary').focus()}
  if($('#menu-toggle').getAttribute('aria-expanded')==='true'){
   $('#menu-toggle').setAttribute('aria-expanded','false');$('#menu-toggle').focus();
  }
 }
 if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'&&!$('dialog[open]')){e.preventDefault();search()}
});
document.addEventListener('click',e=>{
 const button=e.target.closest('[data-op]');
 const more=$('.task-more[open]');
 if(more&&!e.target.closest('.task-more summary'))more.open=false;
 if(!button)return;
 const op=button.dataset.op;
 if(op==='menu'){button.setAttribute('aria-expanded',String(button.getAttribute('aria-expanded')!=='true'));return}
 if(op==='close')return $('dialog').close();
 if(op==='desk.permission')return;
 if(op==='report.close')return $('#report').close();
 if(op==='report.open')return showReport(JSON.parse(button.dataset.args).id);
 if(op==='nav.back')return Navigation.back();
 if(op==='nav.origin')return Navigation.original();
 if(op==='to-board'){
  $('#collaboration')?.scrollIntoView({block:'start'});
  $('.node[aria-pressed=true]')?.focus({preventScroll:true});return;
 }
 if(db&&Board.events(op,JSON.parse(button.dataset.args||'{}')))return;
 if(op==='source.info')return StatusInfo.open();
 if(op==='refresh'){
  if(serviceStopped){serviceStopped=false;return poll()}
  return refresh(true);
 }
 if(op==='search')return search();
 if(!db||offline){$('#alert').className='';$('#alert').textContent='服务未连接，无法提交操作。';return}
 action(op,op==='project.toggle'&&button.dataset.p?{p:button.dataset.p}:JSON.parse(button.dataset.args||'{}'));
});
$('form').onsubmit=async e=>{
 e.preventDefault();
 const confirm=$('dialog .primary');if(confirm.disabled||!pending)return;
 const submit=pending;
 if((submit.git||submit.human)&&(!e.isTrusted||!navigator.userActivation?.isActive||document.hidden||!document.hasFocus()))return;
 confirm.disabled=true;
 try{
  if(offline)throw Error('连接中断，请刷新核对');
  $('#alert').textContent='';
  await submit(Object.fromEntries(new FormData(e.target)));
  if(submit===pending)$('dialog').close();
 }catch(error){
  if(submit===pending&&!(error.folder&&AccessSteps.error(error.folder))){
   const message=String(error.message||'请求未完成').replace(/[。！!]+$/,'');
   $('#hint').textContent=message+'。'+(error.definite?'':'如连接中断，请先核对原记录。');
  }
 }
 finally{
  // A client-side preview switches forms, without changing the task ledger.
  if(submit===pending){confirm.disabled=!!$('dialog input[name=root]')?.validity.customError;await refresh(true)}
 }
};
// A periodic read must not supersede the readback awaited by a completed write.
let priorityRead=null;
async function refresh(force=false){
 if(serviceStopped)return;
 if(!force)return priorityRead||readState(false);
 const earlier=priorityRead;
 const own=(async()=>{if(earlier)await earlier;await readState(true)})();
 priorityRead=own;
 try{await own}finally{if(priorityRead===own)priorityRead=null}
}
async function readState(force){
 const n=++ticket;
 try{
  const next=window.StateUpdates?await StateUpdates.read(force||offline?null:db,HomeRead.compact()):
    await fetch('/api/state',{signal:AbortSignal.timeout(8500)}).then(r=>{if(!r.ok)throw Error();return r.json()});
  if(n!==ticket)return;
  const initial=!db,opening=!!$('#detail-read')&&!next.landing;
  const same=db&&db.sync_version&&db.sync_version===next.sync_version&&
    Attention.signature(db)===Attention.signature(next);
  const reconnect=offline;
  db=next;offline=false;
  if(!same||reconnect||force||opening)render(opening);
  if(n!==ticket||$('#detail-read'))return;
  if(initial||opening){
   Navigation.ready();
   if(route==='search'&&!history.state?.snapshot)$('#find')?.focus();
   if(initial)performance.mark('continuum-ready');
  }
  $('#health').textContent='服务在线 · '+clock(db.read_at);
  $('#health').className='online';
  CompactAccess.health();StatusInfo.sync();InboxControl.tick();
 }catch{
  if(n!==ticket)return;
  if(db&&!offline){
   try{
    const health=await fetch('/api/git/activity',{headers:{'X-Continuum':db.nonce},signal:AbortSignal.timeout(2400)});
    if(health.ok&&(await health.json()).checking===true&&n===ticket){
     $('#health').textContent='服务在线 · 正在核对提交 · 上次读取 '+clock(db.read_at);
     $('#health').className='online';return;
    }
   }catch{}
   if(n!==ticket)return;
  }
  const changed=!offline;
  offline=true;$('#health').removeAttribute('aria-label');$('#health').textContent='连接中断 · 显示上次记录';$('#health').className='offline';
  if(db&&changed)render();
  if(db){StatusInfo.sync();InboxControl.tick()}
 }
}
$('#logo').innerHTML=Visual.logo+'Continuum';
$('#reload').innerHTML=icon('restart',16);
Navigation.start();
let backgroundRead=null,timerId,serviceStopped=false;
async function poll(){
 clearTimeout(timerId);
 if(backgroundRead||serviceStopped)return;
 try{
  backgroundRead=refresh();
  await backgroundRead;
 }finally{
  backgroundRead=null;
  if(!serviceStopped)timerId=setTimeout(poll,2000);
 }
}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)poll()});
document.addEventListener('resume',()=>poll());
window.addEventListener('focus',()=>poll());
window.addEventListener('online',()=>poll());
poll();
