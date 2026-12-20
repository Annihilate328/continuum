'use strict';
// Suggestions never create a task, start a turn or select permissions.
const IntentBar=(()=>{
 const names={record:'仅记录',plan:'拆成计划',one:'只读检查',team:'只读协作',dev:'隔离开发'};
 const signal=goal=>{
  // A request to discuss or keep a note takes precedence over verbs quoted
  // in the idea. This only changes the suggested button, never permissions.
  if(/先(?:帮我)?(?:总结|梳理|整理)(?:一下)?(?:我的|我说的|我们的)?(?:想法|需求|意见|目标|思路)|(?:等我|我|本人)(?:确认|同意|批准)(?:之?后)?再(?:开始|执行|做|操作|动手|开发|进行工作)/u.test(goal))return 'record';
  if(/(?:先|暂时|目前)?(?:别|不要|不必|禁止|不|无需)(?:自动)?(?:执行|派发|开始开发|动手|动代码)|(?:只|仅|先)(?:讨论|整理想法|总结想法|记下来)|\b(?:do not|don't|never) (?:run|execute|dispatch)\b/iu.test(goal))return 'record';
  const kind=IntentSignal.classify(goal);
  return kind==='unknown'&&GoalHint.classify(goal)==='read'?'read':kind;
 };
 const assessment=goal=>signal(goal)==='read';
 function context(pid,goal,ready,hold){
  const cfg=db.templates.find(v=>v.project_id===pid),p=project(pid);
  return GoalModes.describe({read:pid===db.execution&&!p?.gate,
   dev:!!cfg?.value&&!cfg.bound&&(pid===db.execution||!!cfg.value.targets.b.length),
   blocked:!!(hold||db.global_hold.paused||p?.status!=='active'),
   matched:!!ready,hasGoal:!!goal,assessment:assessment(goal)});
 }
 function effect(mode,cap=null){
  const info=GoalImpact.describe(mode,cap);
  return esc([info.turns,info.write,info.review].join(' · '));
 }
 function render(pid,goal,ready,busy,held){
  const el=$('#intent-bar');if(!el)return;
  const {available}=context(pid,goal,ready,held);
  const read=available.includes('one'),kind=signal(goal);
  const checking=$('#goal-preview').dataset.state==='checking';
  const first=!goal||busy||held||checking?'':NextAction.suggest(kind,available,!!ready);
  const recommended=first;
  function option(mode){
   const active=mode===recommended;
   return '<button type="button" data-intent="'+mode+'" class="'+(active?'suggested':'')+'"'+
    (busy||offline?' disabled':'')+'>'+icon(({record:'edit',plan:'tasks',one:'search',team:'agents',dev:'code'})[mode],15)+
    (mode===first&&mode==='one'?'预览只读检查':names[mode])+(active&&mode!==first?'<span>建议</span>':'')+'</button>';
  }
  const rest=available.filter(mode=>mode!==first&&!['dev','team'].includes(mode)).map(option);
  const manual=read||available.includes('dev');
  if(manual)rest.push(b('desk.launch','分步下达','send','',{p:pid}));
  const tip=held?'请先核对上次的请求。':read?'分步下达可选择只读协作或可用的开发方式。':
   manual?'分步下达时可预览执行范围。':'记录和计划不启动 Agent。';
  const html=(first&&first!=='dev'?'<div class="intent-options first-intent" data-suggestion="'+first+'"><span>'+esc(GoalCheck.note(first,kind))+'</span>'+option(first)+'</div>':'')+
   '<details id="intent-more"><summary>其他方式</summary><div class="intent-options" role="group" aria-label="用这个目标">'+
   rest.join('')+'<p>'+esc(tip)+'</p></div></details>';
  if(el.dataset.last!==html||el.dataset.project!==pid){
   const previous=el.querySelector('#intent-more'),same=el.dataset.project===pid;
   const open=same&&previous?.open&&!checking;
   const focus=same&&el.contains(document.activeElement)?document.activeElement:null;
   el.innerHTML=html;el.dataset.last=html;el.dataset.project=pid;
   const more=el.querySelector('#intent-more');
   more.open=!!open;
   if(focus){
    const target=focus.dataset.intent?el.querySelector('[data-intent="'+focus.dataset.intent+'"]'):
     focus.dataset.op?el.querySelector('[data-op="desk.launch"]'):null;
    (target?.getClientRects().length?target:more.querySelector('summary')).focus({preventScroll:true});
   }
  }
  const launch=el.querySelector('[data-op="desk.launch"]');
  if(launch)launch.disabled=offline||busy||held;
  el.onclick=e=>{
   const button=e.target.closest('button[data-intent]');
   if(!button||!e.isTrusted||button.disabled||busy||offline)return;
   const mode=button.dataset.intent,draft=GoalDesk.context({});
   if(draft.p!==pid||!context(pid,draft.goal,ready,held).available.includes(mode))return;
   if(mode==='record')return action('new',draft);
   if(mode==='plan')return PlanEditor.create(pid,draft.goal);
   if(mode==='dev'&&pid===db.execution){
    const pane=$('#goal-scope');
    if(pane&&!pane.closest('[hidden]')){
     $('#goal-options').open=true;
     pane.open=true;
     pane.querySelector('summary')?.focus();
     pane.scrollIntoView({block:'nearest'});
    }else $('#goal-input').focus();
    return;
   }
   HomeDesk.handle('desk.launch',{...draft,mode,preview:mode==='one'&&!!draft.goal});
  };
  return first;
 }
 function latest(t){
  if(!t)return '';
  const record=events(t.project_id,t.id).findLast(e=>['task.create','task.amend'].includes(e.kind)&&typeof e.evidence==='string');
  return record?.evidence||db.flows.findLast(f=>f.project_id===t.project_id&&f.task_id===t.id)?.goal||'';
 }
 function editable(t){
  return !!t&&!t.parent&&!t.flow_id&&!t.assignments.length&&!executions(t).length&&
   ['open','running','paused'].includes(t.status)&&!Roadmap.assigned(t)&&
   events(t.project_id,t.id).every(e=>['task.create','task.amend','task.transition','note','control.priority','control.policy','control.model'].includes(e.kind));
 }
 function source(t){
  const goal=latest(t),canEdit=editable(t);
  if(!goal&&!canEdit)return '';
  const changes=events(t.project_id,t.id).filter(e=>e.kind==='task.amend');
  const prior=changes.length?link('task','查看修改记录',{...loc(t),section:'history'},'button','tasks'):'';
  return '<div class="record-source">'+line('<strong>'+(changes.length?'当前目标':'登记目标')+'</strong>',prior+
   b('goal.adjust',canEdit?'调整目标':'另拟任务','edit','',loc(t)))+
   '<p>'+esc(goal||t.title)+'</p>'+
   small(canEdit?'修改会保留原记录。不会启动 Agent 或改变权限。':
    '另拟只复制目标文字，不改变原任务、已发指令和授权。')+'</div>';
 }
 function adjust(t){
  const edit=editable(t),goal=latest(t)||t.title,scope=loc(t);
  const valid=()=>{
   const now=task(scope.p,scope.t);
   return route==='task'&&q.p===scope.p&&q.t===scope.t&&now?.version===t.version&&editable(now)===edit;
  };
  if(!valid())return;
  const save=({title,goal:next,valid:sourceValid,revise,customId})=>{
   if(!edit)return action('new',{p:scope.p,title,goal:next,fromIdea:true,fromTask:t.id,valid:sourceValid,revise,customId});
   if(next===goal&&title===t.title){$('#idea-note').textContent='尚未修改。可以直接关闭。';return}
   const request_id=crypto.randomUUID();
   const submit=async()=>{
    if(!valid()||!sourceValid())throw Error('任务已有变化，未覆盖。请关闭后重新核对。');
    await post('command',{action:'task.amend',project_id:scope.p,task_id:scope.t,expected_version:t.version,
      request_id,title,evidence:next});
    IdeaEditor.reset(scope.p,t.id);
    await refresh(true);
    const now=task(scope.p,t.id);
    if(now?.title!==title||latest(now)!==next)throw Error('已收到回执。请核对最新操作记录。');
    $('#alert').className='confirmed';$('#alert').textContent='已更新目标，原记录已保留。尚未派发。';
   };
   submit.human=true;
   openForm('核对修改 · '+t.id,'<div class="idea-compare"><b>修改前 · '+esc(t.title)+'</b><p>'+esc(goal)+'</p>'+
    '<b>修改后 · '+esc(title)+'</b><p>'+esc(next)+'</p>'+
    small('只调整这条记录。状态、权限和派发设置保持不变。')+
    '<button type="button" id="idea-revise">返回编辑</button></div>',submit,'确认修改');
   $('#idea-revise').onclick=()=>adjust(t);
  };
  IdeaEditor.launch(scope.p,goal,valid,save,{id:t.id,version:t.version,title:t.title,fork:!edit});
 }
 return {render,effect,source,assessment,signal,latest,adjust};
})();
