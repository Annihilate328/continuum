'use strict';
// Configuration is persistent. No executable ticket is stored in a route or browser storage.
const ProjectConsole=(()=>{
 const levels=['低','普通','高'];
 const config=pid=>db.templates?.find(item=>item.project_id===pid);
 const claims=g=>g?.claims||(g?.bound?[{event:g.scope_event,task_id:g.bound}]:[]);
 const grant=t=>claims(config(t.project_id)).find(c=>c.task_id===t.id);
 const scopeText=value=>value.inputs.length+' 份只读输入 · '+(value.targets.a.length+value.targets.b.length)+' 个目标 · 最多 '+value.parallel+' 位';
 const split=s=>s.split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
 const name=n=>levels[n]||'普通';
 const counts=(max,min=0)=>Array.from({length:max-min+1},(_,index)=>[index+min,String(index+min)]);
 const hint='<p>默认由 Astra High 规划和独立验收，Sol High 开发。只用现有 ChatGPT 套餐。</p>';
 function button(p,t){
  const g=config(p.id);
  if(!g||!t||t.status!=='running'||t.priority.owner!==t.id||g.bound||
     db.flows.some(f=>f.project_id===p.id&&f.task_id===t.id&&f.development))return '';
  if(g.value&&!g.value.targets.b.length)return b('setup.edit','查看文件范围','sliders','',loc(t));
  return g.value?b('setup.new','核对开发目标','edit','',loc(t)):
   b('setup.edit','配置开发范围','sliders','primary',loc(t));
 }
 function priorityButton(t){
  if(!t||!t.priority||closed(t))return '';
  const owner=t.priority.owner;
  return owner!==t.id?link('task','继承主任务 · '+name(t.priority.level),{p:t.project_id,t:owner},'button'):
   b('pool.priority','优先级 · '+name(t.priority.level),'sliders','priority-'+t.priority.level,loc(t));
 }
 function prepared(){
  const pid=ProjectScope.current();
  const items=db.tasks.filter(t=>scoped(t,pid)&&!t.parent&&['open','running','paused'].includes(t.status)&&!t.flow_id&&!t.assignments.length&&
   !db.events.some(e=>e.kind==='task.supervision'&&scoped(e,t.project_id,t.id))&&
   !db.jobs.some(j=>scoped(j,t.project_id,t.id))&&!Roadmap.assigned(t)&&!grant(t));
  if(!items.length)return '';
  const hasFlow=db.flows.some(f=>scoped(f,pid));
  if(!hasFlow&&items.length===1&&items[0]===db.tasks.filter(t=>scoped(t,pid)).at(-1)&&items[0].status!=='running')return '';
  const row=t=>{
   const p=project(t.project_id),running=t.status==='running';
   const status={open:'已登记',running:'手动进行中',paused:'已暂停'}[t.status];
   return line(link('task',t.id+' · '+t.title,loc(t),'strong')+small(p.name+' · '+status+' · 未派发 Agent'),
    running?priorityButton(t)+button(p,t):link('task','查看任务',loc(t),'button','right'));
  };
  const ordered=items.sort((a,b)=>b.updated_at.localeCompare(a.updated_at));
  return box('手动跟进的任务',ordered.slice(0,3).map(row).join('')+(ordered.length>3?
   '<details data-log="manual-tasks"><summary>其余 '+(ordered.length-3)+' 项</summary>'+ordered.slice(3).map(row).join('')+'</details>':''));
 }
 function card(p){
  const g=config(p.id);
  if(!g)return '';
  const title='开发授权模板';
  const buttons=g.bound?claims(g).map(c=>link('task',claims(g).length>1?c.task_id:'查看授权任务',{p:p.id,t:c.task_id},'button')).join(''):
   b('setup.edit',g.value?'修改模板':'配置模板','sliders','',{p:p.id})+
   (g.value?b('setup.remove','移除模板','','plain',{p:p.id}):'');
  const t=g.value;
  const details=t?'<details data-log="template-'+esc(p.id)+'"><summary>'+esc(scopeText(t))+'</summary>'+
   (p.id===db.execution?small('首页可从允许修改的文件中勾选本次范围，A、B 分组只用于分步开发。'):'')+
   fileList(t,null,p.id===db.execution)+hint+small('模板版本 #'+g.revision+' · 最多 '+t.rounds+' 轮修订')+'</details>':
   small('可配置范围 '+g.policy.prefix+' · 仅保存本地配置');
  return box(title,(g.bound?claims(g).map(c=>pill('active','已绑定 '+c.task_id)+small('#'+c.event+' · '+(c.files?.join('、')||'限本次开发'))).join('')+small('各任务结案时分别失效'):
   pill('open',g.value?'已保存 · 无执行权':'尚未配置')+'　'+esc('每次下达前核对范围并确认'))+details,buttons);
 }
 function fileList(t,hashes,adaptive=false){
  const groups=adaptive?[['允许修改',Object.values(t.targets).flat()]]:[['开发 A',t.targets.a],['开发 B',t.targets.b]];
  return '<div class="scope-list">'+[['只读输入',t.inputs],...groups].filter(([,paths])=>paths.length).map(([role,files])=>
   '<section><strong>'+role+'</strong>'+files.map(p=>'<div><code>'+esc(p)+'</code>'+
    (hashes?hashes[p]?'<details><summary>现有版本 '+esc(hashes[p].slice(0,12))+'…</summary>'+
     small('SHA-256')+'<code>'+esc(hashes[p])+'</code></details>':small('新建文件'):'')+'</div>').join('')+'</section>').join('')+'</div>';
 }
 function bar(p,t){
  const cfg=config(p.id),f=Board.tied(t);
  if(!cfg&&!f?.development)return '';
  const text=closed(t)&&f?.development?'开发已结束 · 无执行权':
   grant(t)?'授权 #'+grant(t).event+' · 仅限这次开发':
   t.parent?'继承主任务授权范围':
    cfg?.value?'模板已保存 · 下达时确认范围':'未绑定开发授权';
  return '<section class="scope-bar">'+line(esc(text),
    priorityButton(t)+link('schedule','调度记录',{qp:p.id},'button','timer'))+'</section>';
 }
 function pool(){
  const c=db.capacity;
  if(!c||!db.execution)return '';
  const used=db.jobs.filter(active).length;
  return b('pool.capacity',used>c.limit?'正缩容至 '+c.limit+' 位':'执行位 '+used+' / '+c.limit,'sliders',used>c.limit?'priority-2':'');
 }
 function info(){
  const c=db.capacity,held=db.jobs.filter(active).length;
  if(!c)return '';
  const changes=db.events.filter(e=>['control.capacity','control.priority'].includes(e.kind)).reverse();
  const current=held>c.limit?'已下调，等待 '+(held-c.limit)+' 个在途回合归还位置。':'';
  const records=changes.map(e=>{
   const v=e.evidence,isTask=e.kind==='control.priority';
   const change=isTask?name(v.before)+' → '+name(v.level):v.before+' → '+v.limit+' 个执行位';
   return [esc(date(e.recorded_at)),isTask?link('task',e.task_id,{p:e.project_id,t:e.task_id},'strong'):'全局',
    esc(change),esc(v.occupied)+' 位',esc('#'+e.id)];
  });
  return '<details class="review-record" data-log="capacity"><summary>优先级和执行位　'+
   esc(current||changes.length+' 次调整')+'</summary><p>可用请求按优先级从高到低选择。同级先照顾尚未占位的项目，再照顾该项目中尚未占位的自动任务，其余按入队顺序，每等待 '+
   esc(db.aging_seconds/60)+' 分钟提升一级，最高到高。调整只影响后续放行。已发送的回合继续。</p>'+
   table(['调整时间','范围','决定','当时占用','记录'],records)+'</details>';
 }
 function edit(p,g,draft=null){
  const t=draft||g.value||{inputs:[g.policy.probe],targets:{a:[],b:[]},rounds:g.policy.rounds,parallel:g.policy.max_slots};
  const adaptive=p.id===db.execution;
  const paths=(key,label,items)=>field(key,label,'<textarea name="'+key+'" rows="2"'+(adaptive&&key==='b'?'':' required')+' maxlength="1400" spellcheck="false">'+esc(items.join('\n'))+'</textarea>');
  openForm('配置授权模板 · '+p.name,
   '<div class="setup-form">'+small(p.root+' · 可用目录 '+g.policy.prefix)+
    (draft?'<p class="profile-warning">待确认的范围草稿。保存将替换项目模板 #'+esc(g.revision)+'，其他任务仍需分别确认。取消会保留原目标和模板。</p>':'')+
    '<p>每行一个相对路径，不能重复。只读输入须保留 '+esc(g.policy.probe)+'。</p>'+
    (adaptive?'<p>自动执行时，两组文件合并规划。每人负责 1 至 4 个文件，共 1 至 4 人。只填 A 也可以。分步开发按 A、B 分组，需两组都填写。</p>':'')+
    paths('inputs','只读输入',t.inputs)+paths('a','允许修改的文件 A · 最多 4 个',t.targets.a)+paths('b',adaptive?'允许修改的文件 B · 可选，最多 4 个':'开发 B 允许改动',t.targets.b)+
    '<div class="scope-pair">'+field('parallel','本组最多占位',dropdown('parallel',counts(g.policy.max_slots,1),t.parallel))+
    field('rounds','最多修订轮数',dropdown('rounds',counts(g.policy.rounds),t.rounds))+'</div>'+
    hint+'<p>只保存模板，不会启动 Codex。</p></div>',
    v=>post('setup',{action:'template.save',project_id:p.id,request_id:crypto.randomUUID(),revision:g.revision,
     value:{inputs:split(v.inputs),targets:{a:split(v.a),b:split(v.b)},rounds:Number(v.rounds),parallel:Number(v.parallel)}}),'保存模板');
 }
 function launch(p,t,g){
  const id=crypto.randomUUID();
  openForm('下达开发任务 · '+t.id,'<div class="setup-form">'+small(p.name+' · 模板 #'+g.revision)+
   '<p>'+esc(t.title)+'</p>'+field('goal','本次目标和验收要求','<textarea name="goal" rows="6" maxlength="1200" required>'+esc(IntentBar.latest(t))+'</textarea>')+
   '<p>下一步会核对项目原件并列出本次授权范围。预览不创建线程。</p></div>',
   async values=>{
    const review=await post('setup',{action:'template.preview',project_id:p.id,task_id:t.id,request_id:crypto.randomUUID(),
      expected_version:t.version,revision:g.revision,goal:values.goal.trim()});
    const v=review.scope;
    openForm('确认这次开发 · '+v.task_id,
     '<div class="setup-form">'+small(v.root+' · 模板 #'+v.template_event)+'<p class="scope-goal">'+esc(v.goal)+'</p>'+
     fileList(v,review.baselines)+hint+
     '<p>最多 '+v.parallel+' 个执行位，首轮 4 回合，允许修订 '+v.rounds+' 轮，合计至多 '+(4+3*v.rounds)+' 回合。</p>'+
     '<p>仅对本任务生效。先启动只读规划，核对分工后再派发。预览 '+review.ttl/60+' 分钟内有效。</p></div>',
     async()=>{
      const flow=await post('flow',{action:'start',mode:'development',request_id:id,project_id:p.id,task_id:t.id,
       expected_version:t.version,confirm_plan:true,files:v.inputs,goal:v.goal,ticket:review.ticket});
      await refresh(true);Navigation.showFlow(flow);
     },'确认范围并下达规划');
   },'核对授权范围');
 }
 function action(op,p,t){
  const g=config(p?.id);
  if(op==='setup.edit'&&g&&!g.bound)return edit(p,g);
  if(op==='setup.remove'&&g&&!g.bound)return openForm('移除模板 · '+p.name,
   '<p>移除后需重新配置才能发起开发。保留此前的验收记录。</p>',
   ()=>post('setup',{action:'template.remove',project_id:p.id,request_id:crypto.randomUUID(),revision:g.revision}),'移除模板');
  if(op==='setup.new'&&g?.value&&!g.bound&&t)return launch(p,t,g);
  if(op==='pool.priority'||op==='pool.capacity'){
   const priority=op==='pool.priority';
   const old=priority?t.priority:db.capacity;
   const command={action:priority?'control.priority':'control.capacity',request_id:crypto.randomUUID(),
     project_id:priority?t.project_id:db.execution,task_id:priority?t.id:null,revision:old.revision};
   return openForm(priority?'调整优先级 · '+t.id:'调整全局执行位',
    field('value',priority?'主任务与分支的优先级':'下一次放行的全局上限',dropdown('value',
     priority?levels.map((v,i)=>[i,v]):counts(old.maximum,1),priority?old.level:old.limit))+
    (priority?'<p>用于本任务的协作队列，包含未派发的分支和验收。同级先让尚未占位的项目取得一席，再分给该项目中尚未占位的自动任务，其余按入队顺序放行，等待满 '+esc(db.aging_seconds/60)+' 分钟提升一级。单次只读执行没有队号。</p>':
     '<p>当前占用 '+db.jobs.filter(active).length+' 位。上调后立即重新检查队列，下调不会终止在途任务。项目和授权上限仍然有效。</p>'),
     async v=>{await post('dispatch',{...command,value:Number(v.value)});await refresh(true)},'应用调整');
  }
 }
 function projection(){
  const tasks={},seats=[];
  const jobs=new Map(db.jobs.map(j=>[j.request_id,j]));
  const queue=new Map(db.queue.map(r=>[r.request_id,r]));
  // A competing candidate can still be waiting or have since been withdrawn.
  // It must have a name even if no execution receipt exists yet.
  for(const q of db.queue){
   const j=jobs.get(q.request_id);
   tasks[String(q.seq)]={project:q.project_id,task:q.task_id,name:project(q.project_id)?.name||q.project_id,
    model:model(q.model)+' · High',agent:q.request_id,status:j?.receipts.finished?.outcome||j?.status||q.state};
  }
  for(const d of db.decisions||[]){
   const q=queue.get(d.request_id),j=jobs.get(d.request_id);
   if(!q||!j||!d.digest||d.seq!==q.seq||!q.admitted_at||d.candidates[0]?.seq!==d.seq||
      d.candidates.some(c=>!tasks[c.seq]))return null;
   seats.push({seq:d.seq,request:d.digest,parent:d.candidates[0].parent,queued_at:q.queued_at,at:d.at,
    admitted_at:q.admitted_at,limit:d.seat_limit,occupied:d.occupied,
    eligible:d.candidates.map(({seq,level,effective,parent,parent_busy,project_id,project_busy})=>({seq,level,effective,parent,parent_busy,project_id,project_busy}))});
  }
  const changes=db.events.filter(e=>['control.capacity','control.priority'].includes(e.kind)).map(e=>{
   const v=e.evidence,cap=e.kind==='control.capacity';
   return {at:e.recorded_at,kind:cap?'capacity':'priority',project:cap?null:e.project_id,
    task:cap?null:e.task_id,before:v.before,value:cap?v.limit:v.level,occupied:v.occupied};
  });
  return {seats,tasks,changes};
 }
 function sharing(){
  const v=db.share_summary;
  if(!v)return '';
  if(v.unverified)return box('共享执行位',empty('已有回执存在时间或用量冲突。请打开下方放行依据核实，统计已暂停。'));
  const sec=us=>us==null?'待核对':(us/1e6).toLocaleString('zh-CN',{maximumFractionDigits:3})+' 秒';
  const overview=(m)=>'峰值 '+num(m.peak)+' 席 · 跨项目同时占位 '+sec(m.overlap_us);
  const entries=m=>table(['项目','回合','累计等待','最长等待','非缓存 token','缓存 token'],
   Object.entries(m.projects||{}).map(([id,row])=>[link('project',project(id)?.name||id,{p:id},'strong'),num(row.turns),sec(row.wait_us),sec(row.longest_us),num(row.used),num(row.cached)]));
  const audit=db.events.filter(e=>e.kind==='share.verified'&&e.evidence?.type==='local.cross.audit.v1'&&e.project_id===db.execution).at(-1);
  const a=audit?.evidence;
  const claim=a&&db.resources?.find(r=>r.id===a.report&&r.sealed&&r.digest===a.sha256);
  const blocked=a?db.resources?.filter(r=>r.state==='blocked'&&a.blocked?.includes(r.id))||[]:[];
  const report=a&&claim&&a.totals?'<div id="share-proof">'+line('<h3>最近一次联合核验 · '+num(a.count)+' 个回合</h3>',b('report.open','独立报告','checked','',{id:claim.id}))+
   '<p>'+overview(a.totals)+' · '+esc(date(audit.recorded_at))+'</p>'+entries(a.totals)+
   (blocked.length?'<details data-log="share-blocked"><summary>已拦截 '+blocked.length+' 次重复写入 · 原报告 #'+num(claim.id)+' 保留</summary>'+
    blocked.map(r=>'<p>#'+num(r.id)+'　'+esc(r.reason)+(r.owner?' · 持有记录 #'+num(r.owner):'')+'</p>').join('')+'</details>':'')+'</div>':'';
  return '<div id="share-totals">'+box('共享执行位',report+
   '<details data-log="share-all"'+(report?'':' open')+'><summary>全部项目 · 已核实 '+num(v.known)+' 个回合 · 未计入 '+num(v.excluded)+' 个</summary>'+
   (v.known?'<p>'+overview(v)+'</p>'+entries(v):empty('暂无完整的放行和结束回执。'))+
   small('仅统计回执完整、用量对账通过的已结束回合。排除在途、结果待核和计量缺失的放行。')+'</details>'+
   small('等待从排队算到放行。跨项目同时占位按重叠区间计时，不能据此推算节省工时。'))+'</div>';
 }
 function decisions(){
  if(!window.DecisionView)return '';
  const view=projection();
  if(!view)return box('放行依据',empty('调度记录与占位没有完全对应，请核对原始队列。'));
  const cross=view.seats.filter(s=>window.ShareReason?.describe(s.eligible)==='project');
  const wins=view.seats.filter(s=>s.eligible.some(item=>item.seq<s.seq&&item.effective<s.eligible[0].effective));
  const shared=view.seats.filter(s=>s.eligible[0].parent_busy===false&&s.eligible.some(c=>c.parent_busy===true&&
    c.project_id===s.eligible[0].project_id&&c.parent!==s.parent&&c.seq<s.seq&&c.effective===s.eligible[0].effective));
  return '<details class="review-record" data-log="decisions"><summary>逐次放行依据　'+
   view.seats.length+' 次决定　'+(cross.length?cross.length+' 次跨项目首位分配　':'')+wins.length+' 次优先放行'+(shared.length?'　'+shared.length+' 次同级首位分配':'')+'</summary>'+
   '<p>仅显示有调度决定原件的回合。候选范围取决定时已通过授权、暂停和资源检查的请求。占位包含已中断的回合。</p>'+
   '<p class="history-note">调度次数、优先放行和峰值按当前页显示。调度变更保留全部历史。</p>'+
   WorkHistory.page('decisions',[...view.seats].sort((a,b)=>b.at.localeCompare(a.at)||b.seq-a.seq),15,
    seats=>window.DecisionView.render({...view,seats}))+'</details>';
 }
 function flowLink(uid){
  const f=db.flows.find(f=>f.id===uid);
  return f?link('task',f.task_id,{p:f.project_id,t:f.task_id,flow:f.id},'strong'):'';
 }
 function published(){
  return db.events.filter(e=>e.kind==='delivery.verified'&&
   db.flows.some(f=>f.id===e.evidence.sender&&e.project_id===f.project_id&&e.task_id===f.task_id)).reverse();
 }
 function awaiting(){
  const live=db.flows.filter(f=>f.development?.template_event&&claims(config(f.project_id)).some(c=>c.task_id===f.task_id)&&
   f.phase!=='stopped');
  const scope=(pair)=>live.find(f=>{
   const names=Object.values(f.development.targets).flat();
   return names.length===pair.length&&pair.every(k=>names.includes(k));
  });
  const a=scope(['desktop/live/schedule_export.py','desktop/live/decision_view.js']);
  const b=scope(['inspector/priority.py','inspector/priority_report.py']);
  if(!a||!b||published().some(e=>e.evidence.sender===a.id))return null;
  return {sender:a.id,receiver:b.id,steps:[a,b]};
 }
 function completionHint(t){
  const bound=!!grant(t);
  const pair=awaiting();
  if(bound&&pair?.steps.some(f=>f.id===t.flow_id))return '<p class="measurement-note">联合交付尚未完成。结案后本次授权失效，无法继续向核验项目交付。请先核对调度记录。</p>';
  return bound?'<p>结案后本次授权失效，保留可复用的配置和验收证据。</p>':'';
 }
 function delivery(task){
  const matches=s=>!task||[s.sender,s.receiver].includes(task.flow_id);
  const ready=db.delivery_ready;
  const list=published().filter(e=>matches(e.evidence));
  const pair=s=>flowLink(s.sender)+' → '+flowLink(s.receiver);
  const pending=awaiting();
  const prompt=ready&&matches(ready)?box('已集成 · 待联合交付',
    line(pair(ready))+'<p>在两项任务结案前，导出最小调度凭据，由 Inspector 独立重算并封存报告。</p>',
    b('delivery.publish','核验并交付','checked','primary')):
    pending&&matches(pending)?box('联合交付 · 尚未完成',pending.steps.map(f=>{
     const needs=Object.entries(f.review||{}).filter(([k,v])=>['a','b','c','d'].includes(k)&&v.verdict!=='pass');
     const why=needs.length?needs.map(([k,v])=>esc(k.toUpperCase()+' 支 · '+v.reason)).join('<br>'):'';
     const exhausted=needs.length&&f.development.used_rounds>=f.development.rounds;
     return line(flowLink(f.id)+'　'+esc(Board.phase(f)),link('task','定位'+f.task_id+' 验收',
      {p:f.project_id,t:f.task_id,flow:f.id,pick:'review',inspect:1},'button'))+
      (why?'<p class="measurement-note">'+why+(exhausted?'<br>本组修订轮次已用完，需另行授权。':'')+'</p>':'');
    }).join('')+'<p>两项任务都完成集成后可交付。提前结案会使本次授权失效。</p>'):'';
  if(!list.length)return prompt;
  const entries=list.map(e=>{
   const s=e.evidence;
   const missing=s.interrupted?'<p class="measurement-note">中断 '+s.interrupted+' 回合，最终用量未知。最后快照 '+
    money(s.partial_used)+'，缓存 '+num(s.partial_cached)+'，均在完成用量之外。</p>':'';
   return '<section class="delivered">'+line(pair(s)+small(date(e.recorded_at)+' · #'+e.id),
     b('report.open','查看核验报告','checked','',{id:s.report}))+
    '<div class="facts">'+fact('核实占位',num(s.turns)+' 次')+fact('正常完成',num(s.completed)+' 回合')+
    fact('完成回合 token',num(s.used))+fact('缓存输入 · 单列',num(s.cached))+'</div>'+missing+
    '<details data-log="verified-'+e.id+'"><summary>核对交付摘要和原件</summary>'+
    ['source_sha','checker_sha','document','sha256'].map((key,i)=>small(['发送方集成','核验方集成','调度凭据','核验报告'][i]+' · SHA-256')+'<code>'+
     esc(s[key])+'</code>').join('')+'</details></section>';
  });
  return prompt+box('联合交付记录',entries.join(''));
 }
 function publish(request_id){
  const binding=db.delivery_ready;
  if(!binding)return;
  const f=db.flows.find(f=>f.id===binding.sender),g=db.flows.find(f=>f.id===binding.receiver);
  if(!f||!g)return;
  return openForm('核验并交付',
   '<p>仅在本机交换执行摘要、项目和任务标识、队号、优先级、执行位、时间与 token。中断用量单列。不包含源码、对话或线程 ID。</p>'+
   small(f.task_id+' · 发送方已验集成版本')+'<code>'+esc(binding.source_sha)+'</code>'+
   small(g.task_id+' · 核验方已验集成版本')+'<code>'+esc(binding.checker_sha)+'</code>'+
   '<p>在核验项目下新建 schedule.json 与 priority.md，已有原件不会被覆盖。由已集成的本机核验工具运行，不启动 Codex 回合。</p>'+
   '<code>'+esc(g.development.root+'/evidence/'+g.id+'/')+'</code>',
   async()=>{
    await post('delivery',{action:'delivery.publish',request_id,...binding});
    await refresh(true);
   },'确认交付');
 }
 return {card,bar,button,pool,info,priorityButton,action,edit,name,sharing,decisions,delivery,publish,completionHint,prepared,fileList};
})();
