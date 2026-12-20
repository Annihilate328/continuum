'use strict';
// Group by the actual decision, never by title. Independent requests on one task stay separate.
const InboxControl=(()=>{
 function unique(items){
  const keys=items.map(i=>i.ref?JSON.stringify([i.pid,i.task,'request',i.ref.id]):i.key);
  return InboxKeys.unique(keys).map(n=>items[n]);
 }
 function canOpen(item){
  const t=task(item.pid,item.task);
  const mode=item.kind==='permission'?ReviewDesk.gate(item.ref).mode:'current';
  return InboxSafety.canOpen(item.kind,!offline,!t||closed(t)||!!item.ref?.reply,mode);
 }
 function who(i){
  const t=task(i.pid,i.task),flow=Board.tied(t);
  const j=i.ref?.evidence?.agent&&db.jobs.find(j=>j.project_id===i.pid&&j.task_id===i.task&&j.request_id===i.ref.evidence.agent);
  if(j?.node&&flow?.nodes?.[j.node])return RoleGuide.label(flow,j.node);
  if(flow?.blocked_key&&flow.nodes[flow.blocked_key])return RoleGuide.label(flow,flow.blocked_key);
  return ({plan:'规划',review:flow?'独立验收':'执行回合',revision:'独立验收',close:'主任务',
    permission:'Codex',receipt:'外部请求',blocked:flow?'分支执行':'当前任务'})[i.kind]||'待核对';
 }
 function annotate(i,button){
  const root=TaskTree.root(i.pid,i.task);
  const scope=button.querySelector('.inbox-location');
  const ref=i.ref?' · 请求 #'+i.ref.id:'';
  scope.textContent=i.project+' · '+(root?.id||i.task)+' · '+who(i)+ref;
  if(root&&root.id!==i.task){
   button.querySelector('.inbox-description strong').textContent=root.title;
   scope.title='执行记录 '+i.task;
  }
  if(!canOpen(i)){
   button.disabled=true;
   const kind=i.kind==='permission'?ReviewDesk.gate(i.ref).mode:'';
   button.querySelector('.inbox-action').textContent=offline?'离线 · 等待重连':
    kind==='expired'?'已过期 · 不批准':kind==='presenting'?'请在原确认框选择':'仅核对记录';
  }
  const read=document.createElement('a');
  read.className='inbox-origin';
  read.href=target('task',{p:i.pid,t:i.task,section:'history'});
  read.textContent='核对原记录';
  read.setAttribute('aria-label','核对 '+i.task+' 的原记录');
  button.after(read);
 }
 function scopedItems(p,t){
  return HomeDesk.actions(p).filter(i=>!t||t===i.task||t===TaskTree.root(i.pid,i.task)?.id);
 }
 function pendingFor(x){
  const ref=waiting(x.p,x.t).find(e=>e.id===x.ref&&e.kind!=='host.prompt');
  return !!ref&&canOpen({pid:x.p,task:x.t,kind:'receipt',ref});
 }
 function tick(){
  if(!$('[data-home-key]')&&!$('[data-op="desk.permission"]'))return;
  const items=new Map(HomeDesk.actions().map(i=>[i.key,i]));
  for(const b of document.querySelectorAll('button[data-home-key]')){
   const i=items.get(b.dataset.homeKey);
   if(!i||!canOpen(i)){
    b.disabled=true;
    if(i?.kind==='permission'&&ReviewDesk.gate(i.ref).mode==='expired'){
     b.querySelector('.inbox-detail').textContent=ReviewDesk.hint(i.ref);
     b.querySelector('.inbox-action').textContent='已过期 · 不批准';
    }
   }else if(i.kind==='permission')b.querySelector('.inbox-detail').textContent=ReviewDesk.hint(i.ref);
  }
  for(const b of document.querySelectorAll('[data-op="desk.permission"]')){
   const {ref}=JSON.parse(b.dataset.args);
   const r=waiting().find(v=>v.id===ref&&v.kind==='host.prompt');
   b.disabled=!r||!canOpen({pid:r.project_id,task:r.task_id,kind:'permission',ref:r});
  }
 }
 return {unique,canOpen,annotate,scopedItems,pendingFor,tick};
})();
