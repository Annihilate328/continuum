'use strict';
// Input and choices live in memory. Only explicit Save persists goal text, never authority.
const GoalDesk=(()=>{
 const drafts=new Map(),choices=new Map();
 const picked=new Map(),memory=new Map();
 function range(t=conf()){
  const list=Object.values(t?.value?.targets||{}).flat();
  const used=new Map((t?.claims||[]).flatMap(c=>c.files.map(p=>[p,c.task_id])));
  if(picked.get(pid)?.revision!==t?.revision&&!drafts.get(pid))picked.delete(pid);
  const free=list.filter(p=>!used.has(p)),saved=picked.get(pid);
  const locked=t?.bound&&(!t.claims||t.claims.length>=2||!t.claims.every(c=>c.adaptive)||!free.length);
  // Keep a draft narrowed to the same files when another task finishes.
  if(t?.bound&&!saved&&!locked)picked.set(pid,{revision:t.revision,paths:free});
  const entry=picked.get(pid);
  const chosen=!entry?free:entry.revision===t?.revision?free.filter(p=>entry.paths.includes(p)):[];
  return {list,used,free,chosen,locked};
 }
 function intention(){
  const rule=choices.get(pid)||{confirm:false,planner:'gpt-6.3-astra'};
  const {list,chosen}=range();
  const ids=memory.get(pid)||[];
  return {...rule,...(chosen.length!==list.length?{files:chosen}:{}),...(ids.length?{memory:[...ids]}:{})};
 }
 function filesUI(){
  const el=$('#goal-scope'),info=range(),{list,used,chosen}=info;
  const stamp=JSON.stringify([pid,list,[...used]]);
  const group=$('#goal-paths');
  el.hidden=list.length<2&&chosen.length===list.length;
  if(group.dataset.stamp!==stamp){
   group.dataset.stamp=stamp;
   group.innerHTML=list.map(path=>'<label><input name="goal-output" type="checkbox" value="'+esc(path)+'"'+
     (used.has(path)?' disabled':'')+'><span><code>'+esc(path)+'</code>'+
     (used.has(path)?'<small>已由 '+esc(used.get(path))+' 占用</small>':'')+'</span></label>').join('');
  }
  for(const item of group.querySelectorAll('input')){
   item.checked=chosen.includes(item.value);
   item.disabled=busy||used.has(item.value);
  }
  el.querySelector('summary').textContent='本次文件 '+chosen.length+' / '+list.length+(used.size?' · '+used.size+' 个已占用':'');
  $('#goal-continue').checked=!!intention().continuation;
  $('#goal-continue').disabled=busy;
  const ids=memory.get(pid)||[],button=$('#mem-button'),rows=ProjectMemory.compact(pid,ids);
  button.hidden=!ids.length&&!(db.landing?.stats[pid]?.memory??ProjectMemory.accepted(pid).length);
  button.disabled=busy;
  button.classList.toggle('selected',!!ids.length);
  button.textContent='引用项目记忆'+(ids.length?' · '+ids.length:'');
  $('#mem-attached').hidden=!ids.length;
  $('#mem-attached').textContent=ids.length!==rows.length?'记忆来源已变化，请重新选择。':
    '本次规划将参考 '+rows.map(r=>r.task+' #'+r.event).join('、')+' · 不增加文件访问权限';
  const notice=$('#continuation-notice');
  notice.hidden=!intention().continuation;
 }
 const available=()=>!!(window.GoalEntry&&window.GoalDrafts&&window.GoalHint&&window.DraftText&&db.goal_ready);
 let workspace='',pid='',destination='',changed=0,timer,expiry,request,ready,detail,editing=false,busy=false,stale='',signature='',unknown=null;
 const conf=()=>db.templates.find(t=>t.project_id===pid);
 const primary=()=>$('#goal-run');
 const input=()=>$('#goal-input');
 const text=()=>input()?.value.trim()||'';
 const status=()=>JSON.stringify([pid,project(pid)?.root,project(pid)?.name,project(pid)?.gate,conf()?.revision,conf()?.claims,task(pid,conf()?.bound)?.stage,db.nonce,project(pid)?.status,
  db.execution,db.global_hold.paused,offline,intention()]);
 const group=f=>({p:f.project_id,t:f.task_id,flow:f.id});
 function controls(){
  const blocked=busy||offline||!pid;
  if(!input())return;
  input().disabled=busy||!pid;
  $('#goal-project').disabled=busy||!db.projects.length;
  TargetPanel.paint(pid,busy);
  $('#goal-create').disabled=busy||offline;
  $('#idea-open').disabled=busy||editing||!pid||!!unknown;
  primary().disabled=blocked||!ready||unknown!==null||!TargetPanel.allowed(pid,ready?.project_id);
  primary().textContent=busy?'正在下达…':intention().confirm?'预览分工方案':'预览开发任务';
  const choice=$('#team-choice');
  if(choice){
   choice.hidden=pid!==db.execution||!conf()?.value||!!range().locked;
   const options=$('#goal-options'),rule=intention();
   options.hidden=choice.hidden;
   if(!choice.hidden){
    filesUI();
    const notes=[rule.confirm?'先看分工':'',rule.continuation?'续跑':'',
     rule.files?'选定 '+rule.files.length+' 个文件':'',rule.memory?'引用 '+rule.memory.length+' 条记忆':''].filter(Boolean);
    const title='文件与分工'+(notes.length?' · '+notes.join('、'):'');
    const label=options.querySelector('summary');
    if(label.textContent!==title)label.textContent=title;
   }else{
    options.open=false;
    $('#goal-continue').checked=false;
    $('#goal-paths').replaceChildren();
    delete $('#goal-paths').dataset.stamp;
    $('#mem-attached').hidden=true;
    $('#mem-attached').textContent='';
   }
   $('#team-confirm').checked=intention().confirm;
   $('#team-planner').value=intention().planner;
   $('#team-planner').parentElement.hidden=!intention().confirm;
   $('#team-confirm').disabled=$('#team-planner').disabled=busy;
  }
  primary().setAttribute('aria-describedby','goal-destination-text goal-preview');
  $('#goal-tools').hidden=!pid;
  const recommended=pid?IntentBar.render(pid,text(),ready,busy||editing||input().value.length>1200,!!unknown):'';
  primary().hidden=!busy&&recommended!=='dev';
  primary().disabled=primary().disabled||primary().hidden;
  primary().setAttribute('aria-haspopup','dialog');
  GoalDrafts.refresh();
 }
 function workerRange(files){
  const min=Math.ceil(files/4),max=Math.min(4,files);
  return (min===max?String(max):min+' 至 '+max)+' 人';
 }
 function show(state,message,extra={},after=''){
  if(!input())return;
  const pane=$('#goal-preview');
  if(state==='ready'){
   const paths=Object.values(extra.targets).flat();
   const maximum=Math.min(4,paths.length);
   const n='可安排 '+workerRange(paths.length)+'开发';
   const list=items=>items.map(p=>'<code>'+esc(p)+'</code>').join('');
   pane.innerHTML='<strong class="confirm-target">'+esc(TargetWords.confirm(project(pid).name,project(pid).root))+'</strong>'+
    '<div class="team-scope"><strong>会修改项目文件 · 本次可修改 '+paths.length+' 个文件</strong>'+
    '<span>'+n+' · 最多同时执行 '+Math.min(maximum,extra.parallel,db.capacity?.limit||2)+' 人</span>'+
    '<div>'+list(paths)+'</div><details><summary>只读依据 · '+extra.inputs.length+' 个文件</summary>'+
    list(extra.inputs)+'</details></div>'+after;
  }else pane.innerHTML=GoalEntry.preview({state,message,...extra})+after;
  pane.dataset.state=state;
  controls();
 }
 function enrollment(){
  const p=project(pid),t=conf();
  const last=db.events.findLast(e=>e.project_id===pid&&e.kind==='permission'&&!e.task_id&&
    e.evidence?.type==='local.project.templates.v1');
  const status=t?.value?'可分步开发，自动执行需单独申请':last?.evidence.disabled?'上次执行授权已失效，可重新申请':
    t?'已登记项目范围，尚未配置文件':'未开通执行，可申请';
  const note='请核对项目 '+p.id+' 的执行范围。当前'+status+'。请先说明只读和写入范围、测试方式及所需权限，等待确认。本说明不授权执行。';
  return '<div class="scope-advice"><strong>'+esc(p.name)+' · '+esc(status)+'</strong>'+
   '<span>可先记录或拆计划。登记目标不会启动 Agent。</span>'+
   '<details><summary>查看申请说明</summary><label>复制给主控核对，尚未发送<textarea readonly rows="3">'+
   esc(note)+'</textarea></label></details></div>';
 }
 function advice(v,source){
  if(!v||v.project!==pid||v.revision!==source?.revision)return '';
  const p=project(pid);
  const files=(label,items)=>items.length?'<div><b>'+label+'</b>'+items.map(path=>'<code>'+esc(path)+'</code>').join('')+'</div>':'';
  const evidence=v.reference?link('receipt','查看原验收 #'+v.reference.id,{p:pid,id:v.reference.id},'strong'):'';
  const checks=[...new Set(Object.values(v.checks))];
  return '<div class="scope-advice" data-project="'+esc(pid)+'"><strong>'+esc(p.name)+' · 隔离开发申请 · 尚未授权</strong>'+
   (v.reason?'<span>'+esc(v.reason)+' '+evidence+'</span>':'')+
   files('只读依据',v.inputs)+files('建议修改',v.outputs)+
   (checks.length?'<span>预设检查　'+esc(checks.join('、'))+'</span>':'')+
   v.gaps.map(g=>'<span>'+esc(g)+'</span>').join('')+
   (v.draft&&!source.bound?'<div><button type="button" id="scope-review">核对范围草稿</button>'+
   '<small>保存会替换项目模板，另行点击才下达。</small></div>':'')+
   (!v.draft&&!source.bound?b('profile.read','从项目目录选择','folder','plain',{p:pid}):'')+'</div>';
 }
 function instruction(){
  const p=project(pid),settings=conf();
  if(!p)return '';
  if(settings&&pid===db.execution&&p.status==='active'&&!settings.bound&&!db.global_hold.paused)
   return '<div class="goal-help">'+b('setup.edit','查看或调整文件范围','sliders','plain',{p:pid})+'</div>';
  return '<div class="goal-help">'+link('project','查看项目和下一步',{p:pid},'button plain','folder')+'</div>';
 }
 function idle(){
  if(!pid)return show('blocked','没有找到下达项目，请从“下达给”重新选择。');
  const p=project(pid),t=conf();
  if(offline)return show('blocked','连接中断。草稿保留在此窗口，重连后重新核对。');
  if(db.global_hold.paused||p.status!=='active')return show('blocked',db.global_hold.paused?'全局已暂停新派发。':'项目已暂停。',{},instruction());
  if(pid!==db.execution||!t?.value)return show('idle',pid===db.execution?'先配置可修改的文件，再自动执行。':
   t?.value?'这个项目可用「分步下达」做隔离开发。自动执行需要单独授权。':
   '当前可记录目标，执行前先确认权限。',{},enrollment()+instruction());
  if(range(t).locked){
   if(t.claims?.length>1)return show('idle','两项任务正在使用当前模板。可以先写下一个目标，任一任务结案后再确认范围。',{});
   const current=task(pid,t.bound),closedSoon=current?.stage==='reviewed';
   const note=closedSoon?'上一个任务已集成，结案后可下达新目标。':
     '当前范围正在使用，可以先写下一个目标。';
   return show('idle',note,{},' '+link('task',closedSoon?'查看待结案任务':'查看当前任务',{p:pid,t:t.bound},'goal-current'));
  }
  const files=range(t).chosen.length;
  if(!files)return show('blocked','请在「文件与分工」展开「本次文件」，选择要修改的文件。',{},instruction());
  const capacity='可修改范围为 '+files+' 个文件。';
  show('idle',capacity+(intention().confirm?'先生成方案，核对职责、依赖和模型后再派发。':
   '输入后先看建议。点击预览并确认才派发，独立验收通过后写回本机。'),{},instruction());
 }
 function invalidate(){
  changed++;clearTimeout(timer);clearTimeout(expiry);ready=detail=null;
 }
 function schedule(delay=380){
  invalidate();
  if(!input()||busy)return;
  if(unknown){
   const job=db.flows.find(f=>f.project_id===unknown.project_id&&f.task_id===unknown.task_id);
   if(job){memory.delete(unknown.project_id);unknown=null;}
   else return show('blocked','上一次提交尚未确认，不会自动重发。请先刷新核对原任务。',{},
     ' '+link('tasks','核对任务',{p:unknown.project_id,text:unknown.task_id},'goal-current'));
  }
  const p=project(pid),t=conf(),goal=text();
  if(input().value.length>1200)return show('blocked','目标超过 1,200 个字符。原文已保留，可点「整理想法」或自行缩短后再预览。');
  if(goal&&IntentBar.signal(goal)==='record'&&!editing&&pid&&!offline)
   return show('idle','这里只记录想法。你可以先编辑或保存草稿，不需要选择文件。');
  if(!goal||offline||!pid||pid!==db.execution||p.status!=='active'||db.global_hold.paused||!t||range(t).locked||(t.value&&!range(t).chosen.length))return idle();
  if(editing)return controls();
  const seq=changed,from=status(),command={project_id:pid,goal,request_id:request,team:intention()};
  show('checking','正在核对可以修改的文件…');
  const valid=()=>input()&&seq===changed&&from===status()&&text()===goal&&!busy;
  timer=setTimeout(async()=>{
   if(!valid())return;
   try{
    const result=await post('goal',command);
    if(!valid())return;
    if(!result.matched){
     const files=range(t).chosen.map(p=>p.split('/').at(-1)).join('、');
     const reason=result.reason?.includes('目标过于简略')?'当前开发模板与目标不匹配。可选只读检查、仅记录，或核对允许修改的文件。':result.reason;
     const v=result.proposal;
     if(!v?.draft && IntentBar.assessment(goal)&&!p.gate){
      show('blocked','已按只读目标准备预览。',{},
       '<details class="read-intent"><summary>如果需要修改文件</summary><p>'+esc(reason)+'</p>'+advice(v,t)+instruction()+'</details>');
      return;
     }
     const reviewable=v?.draft||!v||!!t.bound;
     const hint=reviewable?advice(v,t)+instruction():
       '<details class="read-intent"><summary>需要开发时，查看可修改的文件</summary>'+advice(v,t)+instruction()+'</details>';
     show('blocked',reviewable?reason:'当前文件范围与目标不匹配。可以先记录，或补充要修改的内容。',
       reviewable?{suggestions:[files?'当前模板可修改 '+files:'没有可用模板']}:{},hint);
     const review=$('#scope-review');
     if(review)review.onclick=e=>{
      if(!e.isTrusted||!valid()||offline||conf()?.bound||v.revision!==conf()?.revision||v.project!==pid)return;
      ProjectConsole.edit(project(pid),conf(),v.draft);
     };
     return;
    }
    const hint=IntentBar.signal(goal);
    if(hint!=='write'){
     const text=hint==='read'?'已按只读目标准备预览。':hint==='plan'?'保存计划不会派发任务。':
      '提到了项目文件，尚未确认是否需要修改。需要开发时，请写明要改什么。';
     show('blocked',text,{},instruction());return;
    }
    if(!result.start?.automatic||result.revision!==t.revision||result.start.request_id!==request||
       !TargetPanel.allowed(pid,result.start.project_id)||result.start.goal!==goal||result.start.title==null||
       !result.template?.targets?.a?.length||!Array.isArray(result.template.targets.b)||
       result.start.team?.planner!==command.team.planner||result.start.team?.confirm!==command.team.confirm||
       result.start.team?.continuation!==command.team.continuation||
       JSON.stringify(result.start.team?.memory)!==JSON.stringify(command.team.memory)||
       !ProjectMemory.matches(pid,command.team.memory,result.context)||
       JSON.stringify(result.start.team?.files)!==JSON.stringify(command.team.files)||
       JSON.stringify(Object.values(result.template.targets).flat())!==JSON.stringify(range(t).chosen))
      throw Error('项目范围已变化，请重新核对。');
    ready=result.start;detail=result;
    show('ready',result.reason,result.template,
     '<div class="goal-ready-note">'+(intention().confirm?'仅先派发规划，确认分工后再执行':'Astra 规划和独立验收，Sol 开发 · High')+
     (intention().continuation?' · 允许安全续跑':' · 重启需手动恢复')+' · 本次授权 · 现有 ChatGPT 套餐 · 返工最多 '+result.template.rounds+' 次'+
     ' · '+IntentBar.effect('dev',result.max_turns)+' · 本机检查 '+esc([...new Set(Object.values(result.checks))].join('、'))+'</div>');
    expiry=setTimeout(()=>{
     if(!valid())return;
     invalidate();
     show('blocked','范围预览已过期。',{},'<button type="button" id="goal-recheck">重新核对</button>');
     $('#goal-recheck').onclick=()=>schedule(0);
    },Math.max(1,result.ttl-2)*1000);
   }catch(e){if(valid())show('blocked',e.message,{},instruction())}
  },delay);
 }
 async function start(){
  if(!ready||busy||offline||unknown||editing||primary().disabled)return;
  const cmd=ready,originWorkspace=workspace;
  if(cmd.goal!==text()||!TargetPanel.allowed(pid,cmd.project_id)||status()!==stale)return schedule();
  busy=true;invalidate();
  show('sending','正在下达，执行进度将在本页更新。');
  const origin=location.hash;
  let flow,error;
  try{flow=await post('flow',cmd)}
  catch(e){error=e}
  await refresh(true);
  flow=flow||db.flows.find(f=>f.project_id===cmd.project_id&&f.task_id===cmd.task_id);
  busy=false;
  if(!flow){
   if(!error?.definite)unknown=cmd;
   if(unknown)return schedule();
   show('blocked',(error?.message||'未能下达。')+' 请重新核对后再下达。',{},
    '<button type="button" id="goal-recheck">重新核对</button>');
   if($('#goal-recheck'))$('#goal-recheck').onclick=()=>schedule(0);
   return;
  }
  GoalDrafts.submitted(originWorkspace,cmd.project_id,cmd.goal);
  drafts.delete(cmd.project_id);choices.delete(cmd.project_id);picked.delete(cmd.project_id);memory.delete(cmd.project_id);request=crypto.randomUUID();
  if($('#goal-scope'))$('#goal-scope').open=false;
  if($('#goal-options'))$('#goal-options').open=false;
  stale=status();
  if(input()&&pid===cmd.project_id)input().value='';
  schedule();
  if(location.hash===origin&&route==='home'&&!$('dialog[open]'))Navigation.showFlow(flow);
 }
 function changeTarget(id,focusInput=false){
  if(busy||!TargetGuard.matches(TargetPanel.ids(),id,id,id))return;
  if(input()&&pid)drafts.set(pid,input().value);
  invalidate();
  destination=pid=id;
  choices.delete(id);memory.delete(id);
  request=crypto.randomUUID();
  signature='';editing=false;
  mount();
  if(focusInput)HomeFocus.goGoal();else $('#goal-project')?.focus({preventScroll:true});
 }
 function mount(){
  const el=$('#goal-panel');
  if(!el||!available()){invalidate();signature='';return}
  if(workspace!==db.workspace_tag){
   if(workspace)destination=pid='';
   workspace=db.workspace_tag;signature='';request=crypto.randomUUID();
   drafts.clear();choices.clear();memory.clear();picked.clear();invalidate();
  }
  const options=JSON.stringify(db.projects.map(p=>[p.id,p.name,p.root]));
  // Choose a starting project only on first entry. A later route is browsing only.
  if(!destination)destination=q.p||TargetGuard.select(TargetPanel.ids(),'','',db.execution||'');
  const next=TargetGuard.select(TargetPanel.ids(),destination,'',db.execution||'');
  if(next!==pid&&!busy){invalidate();pid=next;request=crypto.randomUUID();signature=''}
  if(signature!==options||!input()||$('#goal-project').value!==pid){
   signature=options;editing=false;
   request=request||crypto.randomUUID();
   el.innerHTML=GoalEntry.render({projects:db.projects,selected:pid,goal:drafts.get(pid)||''});
   el.querySelector('label[for="goal-project"]').textContent='下达给';
   TargetPanel.mount(changeTarget);
   $('#goal-preview').insertAdjacentHTML('beforebegin','<div id="goal-tools">'+
    '<button type="button" id="idea-open" aria-haspopup="dialog">'+icon('edit',15)+'整理想法</button>'+
    '<div id="goal-draft-tools"></div>'+
    '<details id="goal-options" hidden><summary>文件与分工</summary><div id="team-choice" hidden>'+
    '<label><input type="checkbox" id="team-confirm">先看分工，确认后派发</label>'+
    '<label hidden>规划模型 <select id="team-planner"><option value="gpt-6.3-astra">GPT-6.3 Astra · High</option>'+
    '<option value="gpt-6.2-sol">GPT-6.2 Sol · High</option></select></label>'+
    '<label><input type="checkbox" id="goal-continue" aria-describedby="continuation-notice">服务重启后安全续跑</label>'+
    '<details id="goal-scope"><summary>本次文件</summary><div id="goal-paths"></div></details>'+
    '<button type="button" id="mem-button" class="plain" hidden>引用项目记忆</button><div id="mem-attached" hidden></div>'+
    '<div id="continuation-notice" hidden>仅本任务有效。重启时核对已完成的步骤和文件，只继续检查点中尚未发送的工作。遇到变更、审批或未知结果会停下。</div></div></details>'+
    '<div id="intent-bar"></div></div>');
   function replaceText(value){
    invalidate();request=crypto.randomUUID();
    choices.delete(pid);picked.delete(pid);memory.delete(pid);
    $('#goal-options').open=$('#goal-scope').open=false;
    const other=$('#intent-more');if(other)other.open=false;
    if(value)drafts.set(pid,value);else drafts.delete(pid);
    input().value=value;stale=status();schedule(0);
   }
   GoalDrafts.mount(()=>({w:workspace,p:pid,value:input().value,locked:busy||!!unknown||editing||!pid||input().value.length>1200}),value=>{
    IdeaEditor.reset(pid);replaceText(value);
   });
   $('#idea-open').onclick=e=>{
    if(!e.isTrusted||busy||editing||unknown||!pid)return;
    const owner=pid,original=input().value;
    const valid=()=>route==='home'&&pid===owner&&input()?.value===original&&!busy&&!editing&&!unknown;
    IdeaEditor.launch(owner,original,valid,value=>{
     if(!valid())return false;
     replaceText(value);return true;
    });
   };
   $('#mem-button').onclick=()=>{
    const origin=pid;
    if(busy||offline)return;
    const choose=()=>ProjectMemory.choose(origin,memory.get(pid)||[],ids=>{
     if(pid!==origin||busy)throw Error('草稿项目已变化，请重新选择');
     memory.set(pid,ids);stale=status();schedule(0);
    });
    if(db.landing)return HomeRead.after(choose,()=>origin===pid&&!busy);
    choose();
   };
   $('#team-choice').onchange=e=>{
    const confirm=$('#team-confirm').checked;
    if(e.target.name==='goal-output'){
     const paths=[...$('#goal-paths').querySelectorAll('input:checked:not(:disabled)')].map(n=>n.value);
     picked.set(pid,{revision:conf().revision,paths});
    }
    choices.set(pid,{confirm,planner:confirm?$('#team-planner').value:'gpt-6.3-astra',
      ...($('#goal-continue').checked?{continuation:true}:{})});
    stale=status();schedule(0);
   };
   input().removeAttribute('maxlength');
   if(drafts.get(pid)?.length>1200)input().value=drafts.get(pid);
   input().placeholder='写下想做的事，也可以点「整理想法」让 AI 帮你写';
   input().rows=2;
   $('#goal-project').onchange=e=>{
    if(project(e.target.value))changeTarget(e.target.value);
    else {e.target.value=pid;invalidate();schedule()}
   };
   input().oncompositionstart=()=>{editing=true;invalidate();controls()};
   input().oncompositionend=()=>{editing=false;schedule()};
   input().oninput=()=>{if($('#intent-more'))$('#intent-more').open=false;drafts.set(pid,input().value);GoalDrafts.refresh(true);schedule()};
   $('#goal-run').onclick=e=>{
    if(!e.isTrusted||!ready||!detail||primary().disabled)return;
    const cmd=ready,requestDetail=detail;
    const valid=()=>!!input()&&cmd===ready&&requestDetail===detail&&!busy&&!offline&&!unknown&&!editing&&
     !primary().disabled&&!primary().hidden&&cmd.goal===text()&&TargetPanel.allowed(pid,cmd.project_id)&&status()===stale;
    GoalCheck.open(cmd,requestDetail,valid,start);
   };
   $('#goal-create').onclick=()=>{if(!offline&&!busy)action('project',{})};
   stale=status();schedule();controls();
  }else if(status()!==stale){
   stale=status();schedule();controls();
  }else if(unknown)schedule();
  else controls();
 }
 // Hold the original DOM subtree in place while the live ledger redraws around it.
 function render(html){
  const view=$('#view');
  const selector=route==='project'?'#first-entry':'#goal-panel',panel=$(selector);
  if(panel&&(route==='home'||route==='project'&&FirstEntry.reusable(panel))){
   const shell=document.createElement('template');
   shell.innerHTML=html;
   const before=document.createDocumentFragment();
   const slot=shell.content.querySelector(selector);
   while(shell.content.firstChild&&shell.content.firstChild!==slot)before.append(shell.content.firstChild);
   if(slot){
    slot.remove();
    for(const child of [...view.childNodes])if(child!==panel)child.remove();
    panel.before(before);panel.after(shell.content);
   }else view.innerHTML=html;
  }else view.innerHTML=html;
  mount();
 }
 function choose(id){
  if(busy||!project(id))return;
  destination=pid=id;invalidate();request=crypto.randomUUID();signature='';
  choices.delete(pid);memory.delete(pid);
  Navigation.go(target('home',{p:id}));
  mount();input()?.focus({preventScroll:true});
 }
 function context(fallback){
  if(route!=='home'||!input()||!project(pid))return fallback;
  return {...fallback,p:pid,goal:text()};
 }
 function milestones(f,delivered,held){
  const a=f.autonomy;
  const keys=Object.keys(f.branches),total=keys.length;
  const good=total>0&&keys.every(k=>f.review?.[k]?.verdict==='pass');
  const count=Object.keys(f.reports).length;
  const steps=[['规划分工',!!a.planned_at],
   [(f.development.used_rounds?'第 '+f.development.used_rounds+' 次修订 · 已交回':'执行分支')+(total?' '+count+'/'+total:''),total>0&&count===total],
   [f.development.used_rounds?'独立重验':'独立验收',good],
   ['预设检查',!!a.checks?.length],['集成',delivered]];
  const whole=delivered&&ReceiptDesk.stage(f);
  if(whole&&!whole.legacy)steps.push(['功能',!!whole.checked],['验收',!!whole.accepted],['交付',!!whole.shipped]);
  const current=steps.findIndex(([,ok])=>!ok);
  return '<ol class="goal-steps" aria-label="任务执行进度">'+steps.map(([name,ok],i)=>{
   const here=!ok&&i===current,cls=ok?'finished':here?(held?'hold':'current'):'later';
   const state=ok?'已通过':here?(held?'待核对':'当前阶段'):'未开始';
   return '<li class="'+cls+'" aria-label="'+esc(name+'，'+state)+'"'+(here?' aria-current="step"':'')+
    '><i aria-hidden="true">'+(ok?'✓':here&&held?'!':i+1)+'</i>'+esc(name)+'</li>';
  }).join('')+'</ol>';
 }
 function progress(f,detailed=false){
  if(!f?.autonomy)return '';
  const a=f.autonomy,d=f.development;

  const paused=f.paused||db.global_hold.paused||project(f.project_id)?.status==='paused'||
   task(f.project_id,f.task_id)?.status==='paused';
  const waitingForYou=Object.values(f.nodes).some(n=>waiting(f.project_id,n.task_id).length);
  const running=db.jobs.filter(j=>j.flow_id===f.id&&active(j)).length;
  const held=waitingForYou||paused||f.restart||['blocked','integrating','decision','confirm'].includes(f.phase)||a.state==='held';
  const route=DeliveryDesk.collect(f,held),delivered=route.gate.delivered;
  const disputed=a.state==='delivered'&&!delivered;
  const directed=!!(f.team&&d.correction);
  const label=disputed?'回执不完整，待核对':delivered?ReceiptDesk.stage(f).label:f.continuation?.standby?(f.continuation.ready?'已停在检查点':'正在收尾，准备重启'):f.phase==='stopped'?'已停止':f.restart?'服务重启，待核对':
   a.state==='manual'&&!directed?'已转人工':waitingForYou?'请处理审批':paused?'已暂停新派发':f.phase==='integrating'?'待核对集成':
   a.state==='held'||f.phase==='blocked'?'需要你决定':
   ({planning:'正在规划',working:d.used_rounds?'正在返工':running===2?'分支并行执行':running?'分支执行中':'准备派发',reviewing:d.used_rounds?'独立重验':'独立验收',
     confirm:'待核对分工',decision:'待核对验收'})[f.phase]||'核对进度';
  const proof=delivered?TeamEditor.delivered(f):null;
  const controls=delivered?(proof?.warning?'<p class="team-warning" role="alert">'+esc(proof.warning)+'</p>':'')+
   '<details data-log="delivered-'+esc(f.id)+'"><summary>'+a.checks.length+' 个文件 · '+(proof?.html?'查看分工与交付清单':'查看交付清单')+'</summary>'+
   '<p>'+esc(f.review.summary)+'</p>'+(proof?.html||a.checks.map(c=>'<div class="goal-file"><code>'+esc(c.path)+'</code>'+small(c.branch.toUpperCase()+' 支 · '+c.check+'通过 · SHA-256 '+c.sha256)+'</div>').join(''))+
   link('receipt','核对整版 #'+a.delivery,{p:f.project_id,id:a.delivery},'button','checked')+small('分支集成 #'+a.delivery+' · 执行单结案 #'+a.closed+' · '+date(a.at_end)+' · 本次授权已失效')+
   small('联合 SHA-256 '+d.integration.sha256)+'</details>':'';
  const note=disputed?'请核对分支验收、交付回执与写回指纹。':delivered?usageLine(f.usage):f.restart?'核对已发回合后手动恢复，不会重复下达。':f.reason||usageLine(f.usage);
  const mode=directed?(delivered?'主控确认集成':'定向修订'):a.state==='manual'?'人工接管':'自动执行';
  return '<section class="goal-progress'+(delivered?' done':'')+'"><div class="goal-banner"><div><strong>'+mode+' · '+
    esc(label)+'</strong>'+small(f.task_id+' · '+note)+'</div>'+
    ((a.state==='manual'&&!directed)||f.phase==='stopped'?'':milestones(f,delivered,held))+
    (detailed?'':link('task','任务详情',group(f),'button','right'))+'</div>'+DeliveryDesk.render(f,route)+controls+RunDesk.history(f)+'</section>';
 }
 function deliveries(p){
  return window.DeliveryShelf?DeliveryShelf.list(p):small('交付清单组件更新中，请刷新后查看。');
 }
 return {render,choose,progress,available,deliveries,context};
})();
