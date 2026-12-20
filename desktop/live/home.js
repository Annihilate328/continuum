'use strict';
// The home page owns no permissions. Every click is checked against a current ledger record.
const HomeDesk=(()=>{
 const kinds={one:'单次只读',team:'只读协作',dev:'隔离开发'};
 const template=pid=>db.templates.find(t=>t.project_id===pid);
 const stages={reasoning:['分析任务','已完成本步分析'],agentMessage:['组织答复','已提供阶段反馈'],
  commandExecution:['执行本地检查','已完成本步检查'],plan:['规划分工','已更新计划'],
  fileSearch:['查找文件','已完成查找'],fileChange:['修改获准文件','已完成本次修改']};
 function progress(j,stage){
  if(!j)return labels[stage]||'等待派发';
  if(waiting(j.project_id,j.task_id).some(v=>v.evidence.agent===j.request_id))return '等待审批';
  if(incomplete(j))return j.status==='unknown'?'原回合待核对':'已中断，保留快照';
  if(j.status==='completed'){
   return ({accepted:'成果已验收',planned:'分工已确定',decision:'等待主控裁决',confirm:'等待确认分工',
    reported:'已交回，等待验收',verified:'独立核验通过',revise:'等待修订',pending:'回合结束，等待核验',
    stoppedFlow:'本组已停止',replaced:'已由新回合接替'})[stage]||labels[stage]||'已收到回执';
  }
  if(j.status==='failed')return '执行未通过，查看原因';
  const [key,action]=(j.progress||'').split(' · ');
  return stages[key]?.[action==='已完成'?1:0]||(key==='Codex 已启动'?'已启动':key)||labels[stage]||'等待回报';
 }
 function activity(n,runs,j,stage){
  // Usage is cumulative per request. Never add successive token notifications.
  const rows=[...new Map(runs.map(r=>[r.request_id,r])).values()];
  const known=rows.filter(r=>!incomplete(r)&&[r.used,r.cached,r.input_tokens,r.output_tokens].every(Number.isSafeInteger));
  const live=!!j&&['running','starting','queued'].includes(j.status);
  const missing=rows.filter(r=>!known.includes(r)&&(!live||r!==j)).length;
  const attempt=rows.filter(r=>r.turn_id||r.thread_id||r.receipts?.sending);
  const currentMissing=live&&!known.includes(j)&&known.length>0;
  const text=currentMissing?'本次等待计量 · '+progress(j,stage):progress(j,stage);
  const lastMeter=known.at(-1)?.context?.at;
  return window.BranchActivity.render({activity:text,at:j?.updated_at||null,meterAt:lastMeter||null,
   attempts:attempt.length,used:sum(known,'used'),cached:sum(known,'cached'),missing,
   live:live&&!currentMissing,partial:!!j&&!!incomplete(j),offline});
 }
 function timeLabels(){
  const today=new Date(db.read_at).toDateString();
  for(const el of document.querySelectorAll('.activity-meta time[datetime]')){
   const stamp=new Date(el.dateTime);
   el.textContent=stamp.toDateString()===today?clock(stamp):stamp.toLocaleDateString('zh-CN',{month:'numeric',day:'numeric'})+' '+clock(stamp).slice(0,5);
  }
 }
 const requestView=r=>r.kind==='host.prompt'?ReviewDesk.gate(r):null;
 function approvalButton(r){
  if(r.reply||offline)return '';
  if(r.kind!=='host.prompt'&&!InboxControl.pendingFor({...pathOf(r),ref:r.id}))return small('仅核对原记录');
  if(r.kind!=='host.prompt')return b('receipt','登记外部回执','edit','',{...pathOf(r),ref:r.id});
  const v=requestView(r);
  return (v?.mode==='waiting'?b('desk.permission','在本机核对','shield','',{ref:r.id}):'')+small(hostHint(r));
 }
 function actions(pid){
  const items=[];
  const add=(kind,t,detail,next,key,handle,caption='',ref=null)=>{
   if(!t||pid&&t.project_id!==pid)return;
   items.push({kind,pid:t.project_id,ref,project:project(t.project_id).name,task:t.id,title:t.title,detail,action:next,
    key:JSON.stringify([kind,t.project_id,t.id,t.version,key]),handle,caption});
  };
  for(const r of waiting()){
   const live=r.kind==='host.prompt',t=task(r.project_id,r.task_id);
   const hint=live?hostHint(r):r.evidence.reason;
   const v=requestView(r);
   const label=v?.mode==='waiting'?'在本机核对':v?.mode==='presenting'?'等待本人选择':'等待回执';
   add(live?'permission':'receipt',t,hint,live?label:'登记外部回执',r.id,
    event=>live?permission(r,event):action('receipt',{...pathOf(r),ref:r.id}),'',r);
  }
  for(const f of db.flows){
   const t=task(f.project_id,f.task_id);
   if(!t||closed(t)||Board.ended(f))continue;
   const show=k=>()=>route==='home'&&(!q.section||q.section==='collaboration')?Navigation.branch(f,k):
    Navigation.go(target('home',{p:f.project_id,section:'collaboration',flow:f.id,pick:k,inspect:'1'}));
   const ref=[f.id,f.revision];
   if(f.phase==='confirm')add('plan',t,f.team?.waiting?'规划建议 '+f.team.proposed.length+' 人执行，等你确认':'确认两支目标与验收条件',
     '核对分工',ref,f.team?.waiting?()=>action('flow.coordinate',{id:f.id}):show('plan'));
   else if(f.phase==='decision'){
    const bad=Object.keys(f.branches).filter(k=>f.review?.[k]?.verdict!=='pass');
    if(bad.length){
     const exhausted=f.development&&f.development.used_rounds>=f.development.rounds;
     add('revision',t,bad.map(k=>k.toUpperCase()).join('、')+' 支未通过'+(exhausted?' · 返工次数已用完':''),
         exhausted?'查看验收意见':'核对并退回',ref,show('review'));
    }
    else add('review',t,'所有分支均已通过独立验收',f.development?'核对并集成':'核对并采纳',ref,show('review'));
   }else if(f.phase==='integrating')add('blocked',t,'已登记集成，等待回读','核对现场',ref,show('review'));
   else if(f.phase==='blocked'||f.restart||f.paused){
    const k=f.nodes[f.blocked_key]?f.blocked_key:(f.nodes.review?'review':'plan');
    add('blocked',t,f.reason||Board.phase(f),'核对分支',ref,show(k));
   }
  }
  for(const t of db.tasks){
   if(closed(t)||t.parent||Board.managing(t)||waiting(t.project_id,t.id).length)continue;
   const j=latest(t),f=Board.tied(t);
   if(t.stage==='reviewed'&&(!f||f.phase==='accepted')){
    const evidence=f?(f.development?'集成版本已回读':'成果已采纳'):'结果已登记验收';
    add('close',t,evidence+'，主任务待结案','验收结案',f?.id||j?.request_id,()=>closeTask(t,f));
   }else if(j&&!j.flow_id&&j.stage==='pending'&&j.status==='completed'){
    add('review',t,'回合已结束，业务成果待核对','查看结果',j.request_id,()=>reviewJob(t,j),'单次任务待验收');
   }else if(['blocked','failed','unknown'].includes(t.stage)&&!f)
    add('blocked',t,j?.progress||labels[t.stage],j?'查看回执':'查看任务',j?.request_id,
     ()=>Navigation.go(j?target('agent',jobPath(j)):target('task',loc(t))));
  }
  return ReviewDesk.sorted(items);
 }
 function closeTask(t,f){
  const report=f?.review?.summary||f?.summary||latest(t)?.review?.evidence?.reason||'已登记验收，请复核任务依据。';
  const proof=f?.development?.integration;
  const summary='<section class="desk-proof"><strong>'+esc(project(t.project_id).name+' / '+t.id)+'</strong>'+
    '<p>'+esc(t.title)+'</p><p>'+esc(report)+'</p>'+(f?small(usageLine(f.usage)):'')+
    (proof?small('集成版本 · SHA-256')+'<code>'+esc(proof.sha256)+'</code>':'')+'</section>';
  action('status',{...loc(t),status:'completed'},summary);
 }
 function reviewJob(t,j){
  const result='<section class="desk-proof"><b>'+esc(t.id+' · '+t.title)+'</b>'+levels(j)+
   small(model(j.model)+' · '+money(j.used)+' · 缓存 '+num(j.cached))+
   '<div class="desk-verdict"><button type="button" id="jump-verdict">填写验收意见'+icon('right',15)+'</button></div>'+
   Board.result(j)+'</section>';
  action('review',{...loc(t),a:j.request_id},result);
  const verdict=$('form select[name=verdict]');
  $('#jump-verdict').onclick=()=>{verdict.focus({preventScroll:true});verdict.closest('label').scrollIntoView({block:'start'})};
  const back=document.createElement('button');
  back.type='button';back.className='plain';back.textContent='回看结果';back.id='jump-proof';
  back.onclick=()=>{$('#fields').scrollTop=0;$('#jump-verdict').focus({preventScroll:true})};
  verdict.closest('label').after(back);
 }
 function notice(msg,error=false){
  $('#alert').textContent=msg;$('#alert').className=error?'':'confirmed';
 }
 function inbox(items){
  const html=window.ActionInbox.render(items);
  if(!items.length)return html;
  const tpl=document.createElement('template');
  tpl.innerHTML=html;
  for(const button of tpl.content.querySelectorAll('[data-home-key]')){
   const item=items.find(v=>v.key===button.dataset.homeKey);
   if(item)ReviewDesk.describe(item,button);
  }
  return tpl.innerHTML;
 }
 function statistics(items){
  return '<button type="button" data-op="desk.inbox" class="metric desk-counter'+(items.length?' warn':'')+'">'+
   '<span>待我处理'+icon('right',15)+'</span><b>'+items.length+'</b>'+
   small('审批 '+waiting(ProjectScope.current()).length+' · 分工与验收 '+items.filter(i=>['plan','revision','review','close'].includes(i.kind)).length+
    ' · 受阻 '+items.filter(i=>i.kind==='blocked').length)+'</button>';
 }
 function singleJobs(){
  const rows=db.jobs.filter(j=>scoped(j,ProjectScope.current())&&!j.flow_id&&active(j));
  if(!rows.length)return '';
  return box('单次任务',rows.map(j=>{
   const t=task(j.project_id,j.task_id);
   return '<div class="desk-single">'+line('<strong>'+esc(t.title)+'</strong> '+pill(j.stage)+
    small(t.id+' · '+model(j.model)+' · '+progress(j,j.stage)+' · '+clock(j.updated_at)),
    '<span>'+money(j.used)+' · 缓存 '+num(j.cached)+'</span>'+link('agent','执行回执',jobPath(j),'button'))+'</div>';
  }).join(''));
 }

 function launch(defaults={}){
  const saved=new Map();
  let p=project(defaults.p||db.execution),mode=defaults.mode||'team',existing=defaults.t||'';
  let serial=crypto.randomUUID();
  const projectList=()=>db.projects.filter(p=>p.id===db.execution||template(p.id)?.value);
  if(p&&!projectList().includes(p))return action('new',{p:p.id,goal:defaults.goal||''});
  if(!p)p=projectList()[0];
  if(!p)return notice('当前没有可下达任务的项目，请先核对项目配置。',true);
  if(defaults.goal)saved.set(p.id+'\n'+existing,{goal:defaults.goal,title:[...defaults.goal.replace(/\s+/g,' ')].slice(0,56).join('')});
  const form=()=>$('dialog form');
  function remember(){
   if(!form().querySelector('.desk-compose'))return;
   const v=Object.fromEntries(new FormData(form()));
   const key=p.id+'\n'+existing;
   saved.set(key,{...saved.get(key),...v,...(form().elements.manual?{manual:!!v.manual}:{})});
  }
  function configure(){
   const conf=template(p.id),read=p.id===db.execution;
   if(!read)mode='dev';
   const modes=Object.keys(kinds).filter(key=>key==='dev'?conf?.value?.targets.b.length:read);
   if(!modes.includes(mode))mode=modes[0];
   if(!mode)throw Error('本项目已无可用的任务方式，请重新选择项目');
   const targets=db.tasks.filter(t=>t.project_id===p.id&&t.status==='running'&&
    !t.parent&&!t.flow_id&&!t.assignments.length&&!executions(t).length);
   const t=targets.find(t=>t.id===existing);
   existing=t?.id||'';
   const draft=saved.get(p.id+'\n'+existing)||{};
   const modelValue=t?.policy?.model||p.policy.model||db.models[0];
   const block=p.status!=='active'?'项目已暂停':db.global_hold.paused?'全局已暂停新派发':
    mode==='dev'&&conf?.bound?'本项目开发范围仍绑定 '+conf.bound+'，结案后可再次确认':
    mode==='one'&&p.gate?p.gate:'';
   const selector=(name,caption,options,current)=>field(name,caption,dropdown(name,options,current));
   const info={one:'只读执行 1 个回合，结束后由你验收。',team:'Astra 规划、两支 Sol 并行、Astra 独立验收。首轮 4 个只读回合。',
    dev:'两支在各自副本开发。确认范围后先规划，分工确认后才写入。'};
   const tabs='<div class="desk-modes" role="group" aria-label="任务方式">'+modes.map(key=>
    '<button type="button" data-mode="'+key+'" aria-pressed="'+(mode===key)+'">'+icon(key==='dev'?'code':key==='team'?'agents':'tasks',16)+kinds[key]+'</button>').join('')+'</div>';
   const scope=mode==='dev'?'<details class="desk-files"><summary>授权模板 #'+conf.revision+' · 查看输入和两支目标</summary>'+
    ProjectConsole.fileList(conf.value)+'</details>':'';
   const subject=t?'<p>'+esc(t.id+' · '+t.title)+'</p>':'<div class="desk-pair desk-names">'+
    input('title','任务名称',draft.title||'','text','required maxlength="80"')+
    input('task_id','任务编号（可自动生成）',draft.task_id||'','text','maxlength="80" placeholder="留空自动分配"')+'</div>';
   const goal=field('goal',mode==='one'?'任务指令':'目标与验收要求',
    '<textarea name="goal" rows="3" required maxlength="'+(mode==='one'?3500:1200)+'" placeholder="说明要做什么、交付什么、如何判断完成">'+esc(draft.goal||'')+'</textarea>');
   const sources=field('files','只读依据 · 每行一个项目相对路径，最多 8 个',
    '<textarea name="files" rows="2" required maxlength="1600" spellcheck="false">'+esc(draft.files||'')+'</textarea>');
   const body='<div class="desk-compose">'+tabs+'<p class="desk-explain">'+info[mode]+'</p>'+
    '<div class="desk-pair">'+selector('project','项目',projectList().map(v=>[v.id,v.name]),p.id)+
    selector('existing','关联任务',[['','新建任务'],...targets.map(v=>[v.id,v.id+' · '+v.title])],existing)+'</div>'+
    (block?'<p class="desk-warning" role="status">'+esc(block)+'</p>':'')+subject+goal+scope+
    (mode==='team'?sources+'<label class="checkline"><input type="checkbox" name="manual" '+(draft.manual===false?'':'checked')+'>分发前先让我确认分工</label>':
     mode==='one'?chooseModel(draft.model||modelValue):'')+
    small('仅用现有 ChatGPT 套餐 · High · 确认前不建任务或线程')+'</div>';
   const prepare=async v=>{
    if(block)throw Error(block);
    const checkDestination=()=>{
     const actual=project(p.id);
     if(offline||!actual||actual.name!==p.name||actual.root!==p.root||actual.status!=='active'||db.global_hold.paused||
        !TargetGuard.matches(TargetPanel.ids(),p.id,v.project,p.id)||
        (mode==='dev'?template(p.id)?.revision!==conf.revision||template(p.id)?.bound:p.id!==db.execution||actual.gate))
      throw Error('下达项目或可执行范围已变化，请返回重新核对。');
    };
    checkDestination();
    const id=serial,dev=mode==='dev',team=mode==='team';
    const tid=t?.id||v.task_id.trim()||(dev?'DEV-':team?'TEAM-':'RUN-')+id.slice(0,10);
    const title=(t?.title??v.title).trim(),goal=v.goal.trim();
    if(!goal||!title||!/^[^\s\u0000-\u001f\u007f]{1,80}$/u.test(tid))throw Error('请核对名称、目标和任务编号，编号不能含空格或控制字符');
    if(!t&&task(p.id,tid))throw Error('任务编号已存在，请选择空闲任务或更换编号');
    const scope={project_id:p.id,task_id:tid};
    const creation={...scope,expected_version:t?.version||0,...(!t?{title}:{})};
    const files=team?v.files.split(/\r?\n/).map(s=>s.trim().replaceAll('\\','/')).filter(Boolean):[];
    if(team&&(!files.length||files.length>8||new Set(files.map(p=>p.toLowerCase())).size!==files.length))
     throw Error('请列出 1 至 8 个不重复的依据文件');
    if(mode==='one'&&t?.gates[v.model])throw Error(t.gates[v.model]);
    remember();
    let plan=null;
    if(dev){
     panel.inert=true;
     try{plan=await post('setup',{action:'template.preview',...creation,revision:conf.revision,goal,request_id:crypto.randomUUID()})}
     finally{panel.inert=false}
     if(!panel.isConnected||!form().closest('dialog').open)return;
    }
    const instruction=dev?'只启动规划。5 分钟内有效，分工须再次确认。':
     team?(v.manual?'先规划，待你确认分工后再派发。':'规划通过后自动派发并独立验收，共 4 个只读回合。'):'确认后仅发出这次请求。';
    const recap='<div class="desk-check"><strong>'+esc(p.name+' · '+tid)+'</strong>'+(goal.startsWith(title)?'':'<p>'+esc(title)+'</p>')+small(p.root)+
     '<p class="desk-goal">'+esc(goal)+'</p><div class="desk-impact">'+IntentBar.effect(mode,dev?4+plan.scope.rounds*3:null)+'</div>'+ 
     (dev?ProjectConsole.fileList(plan.scope,plan.baselines)+'<p>模板 #'+conf.revision+' · 最多 '+plan.scope.parallel+' 位 · 可修订 '+plan.scope.rounds+' 轮</p>':team?files.map(f=>'<code>'+esc(f)+'</code>').join(''):'')+
     small(mode==='one'?model(v.model)+' · High':'GPT-6.3 Astra High 规划与独立验收 · GPT-6.2 Sol High × 2')+
     '<p>'+instruction+'</p><button type="button" class="plain" id="desk-revise">返回修改</button></div>';
    openForm('确认下达 · '+kinds[mode],recap,async()=>{
     checkDestination();
     if(mode==='one'){
      let version=t?.version;
      if(!t){
       const created=await post('command',{...scope,request_id:id+'-create',action:'task.create',title});
       const started=await post('command',{...scope,request_id:id+'-start',action:'task.transition',
        status:'running',expected_version:created.entity.version});
       version=started.entity.version;
      }
      const job=await post('run',{...scope,expected_version:version,model:v.model,instruction:goal,request_id:id});
      await refresh(true);
      notice(tid+' 已登记。进度和结果在本页更新。');
      document.querySelector('.desk-single')?.scrollIntoView({block:'nearest'});
     }else{
      const f=await post('flow',{...creation,request_id:id,action:'start',goal,confirm_plan:dev||!!v.manual,
       files:dev?plan.scope.inputs:files,...(dev?{mode:'development',ticket:plan.ticket}:{})});
      await refresh(true);Navigation.showFlow(f);
     }
    },dev?'确认范围并下达规划':team?'确认下达协作':'确认下达只读任务');
    $('#desk-revise').onclick=()=>{if(!$('dialog .primary').disabled){serial=crypto.randomUUID();configure()}};
   };
   openForm('下达任务',body,prepare,mode==='dev'?'核对授权范围':'核对任务');
   const panel=$('.desk-compose');
   panel.querySelectorAll('[data-mode]').forEach(btn=>btn.onclick=()=>{
    if(mode===btn.dataset.mode)return;
    remember();mode=btn.dataset.mode;configure();
    $('.desk-modes button[aria-pressed=true]').focus({preventScroll:true});
   });
   panel.onchange=e=>{
    if(!['project','existing'].includes(e.target.name))return;
    remember();
    if(e.target.name==='project'){p=project(e.target.value);existing=''}
    else existing=e.target.value;
    configure();form().elements[e.target.name].focus({preventScroll:true});
   };
   $('dialog .primary').disabled=!!block;
  }
  configure();
  if(defaults.preview&&defaults.mode==='one'&&mode==='one'&&defaults.goal?.trim()&&
     form().querySelector('.desk-compose')&&!$('dialog .primary').disabled&&form().checkValidity()){
   // The initial form only creates a preview. Never programmatically submit the confirmation.
   form().requestSubmit();
  }
 }

 let opening=null;
 const hostHint=r=>ReviewDesk.hint(r);
 async function permission(r,event){
  if(!r||!event?.isTrusted||!navigator.userActivation?.isActive||!document.hasFocus()||document.hidden)return;
  if(opening||r.kind!=='host.prompt'||!InboxControl.canOpen({pid:r.project_id,task:r.task_id,ref:r,kind:'permission'}))return;
  const v=requestView(r);
  if(v?.mode!=='waiting'){notice(hostHint(r));return}
  opening=r.id;
  try{
   const result=await post('permission',{project_id:r.project_id,task_id:r.task_id,agent:r.evidence.agent,
    ref:r.id,digest:r.evidence.digest,action:'present'});
   if(result.ref!==r.id||result.status!=='presenting')throw Error();
   notice('请求 #'+r.id+' 已交给本机确认框。关闭或超时均不批准。');
  }catch{notice('未能确认显示，请核对原请求和已打开的确认框。不会自动重试。',true)}
  finally{opening=null;await refresh(true)}
 }
 function handle(op,x){
  if(op==='desk.launch')return launch(GoalDesk.context(x));
  if(op==='desk.inbox'){
   const head=$('.action-inbox');
   if(head){head.scrollIntoView({block:'center'});head.querySelector('button:not(:disabled)')?.focus({preventScroll:true});return}
   return openForm('待我处理','<p>当前没有待处理的审批、分工、验收或受阻任务。</p>'+small('最近回读 '+date(db.read_at)),null);
  }
 }
 document.addEventListener('click',e=>{
  const button=e.target.closest('[data-op="desk.permission"]');
  if(button&&db){
   const {ref}=JSON.parse(button.dataset.args);
   return permission(db.approvals.find(r=>r.id===ref),e);
  }
  const item=e.target.closest('button[data-home-key]');
  if(!item||!db)return;
  const a=actions().find(v=>v.key===item.dataset.homeKey);
  if(!a||!e.isTrusted||!InboxControl.canOpen(a)){notice('状态已变化，请刷新核对。',true);return}
  a.handle(e);
 });
 return {actions,inbox,singleJobs,statistics,activity,progress,approvalButton,handle,timeLabels};
})();
