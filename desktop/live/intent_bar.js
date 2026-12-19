'use strict';
// Suggestions never create a task, start a turn or select permissions.
const IntentBar=(()=>{
 const names={record:'仅记录',plan:'拆成计划',one:'只读检查',team:'只读协作',dev:'隔离开发'};
 const assessment=g=>/(?:审阅|分析|检查|核对|评估|走查|查看|只读|体验|列出|优化方向|review|inspect|assess|audit)/i.test(g);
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
  const {preferred,available}=context(pid,goal,ready,held);
  const recommended=goal&&preferred!=='record'?preferred:'';
  const buttons=available.map(mode=>{
   const active=mode===recommended;
   return '<button type="button" data-intent="'+mode+'" class="'+(active?'suggested':'')+'"'+
    (busy||offline?' disabled':'')+'>'+icon(({record:'edit',plan:'tasks',one:'search',team:'agents',dev:'code'})[mode],15)+
    names[mode]+(active?'<span>建议</span>':'')+'</button>';
  });
  const read=available.includes('one');
  const tip=held?'请先核对上次的请求。':!goal?'选择方式后再核对项目和范围。':
   recommended==='dev'?'按上方范围执行，验收通过后依本次授权交付。':
   read?'只读检查可直接预览。确认前不启动 Agent。':'先记录或规划目标。执行权限请在项目设置核对。';
  const html='<div class="intent-options" role="group" aria-label="用这个目标">'+buttons.join('')+'</div><span>'+esc(tip)+'</span>';
  if(el.dataset.last!==html){
   const focused=el.contains(document.activeElement)?document.activeElement.dataset.intent:null;
   el.innerHTML=html;el.dataset.last=html;
   if(focused)el.querySelector('[data-intent="'+focused+'"]')?.focus({preventScroll:true});
  }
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
     pane.open=true;
     pane.querySelector('summary')?.focus();
     pane.scrollIntoView({block:'nearest'});
    }else $('#goal-input').focus();
    return;
   }
   HomeDesk.handle('desk.launch',{...draft,mode,preview:mode==='one'&&!!draft.goal});
  };
 }
 function source(t){
  const original=events(t.project_id,t.id).find(e=>e.kind==='task.create'&&typeof e.evidence==='string');
  return original?'<div class="record-source"><strong>登记目标</strong><p>'+esc(original.evidence)+'</p></div>':'';
 }
 return {render,effect,source};
})();
