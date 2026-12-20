'use strict';
// Names come from the branch's own file scope and the confirmed test plan for this workflow.
// A letter identifies a branch, never a role. A historical plan may have no test assignment.
const RoleGuide=(()=>{
 function label(f,k){
  const matches=db.events.filter(e=>e.kind==='quality.plan'&&e.source===e.task_id+' · 主控核实'&&
   e.project_id===f.project_id&&e.evidence?.type==='quality.plan.v1'&&e.evidence.workflow===f.id);
  const assigned=matches.length===1&&DeliveryShelf.ownerOf(f)?.id===matches[0].task_id?matches[0].evidence.test_file:'';
  const row=f.team?.rows?.find(v=>v.key===k);
  return WorkRole.label(k,row?.files,assigned);
 }
 const keys=f=>['plan','a','b','c','d','review'].filter(k=>f.nodes[k]);
 const workers=f=>keys(f).filter(k=>k!=='plan'&&k!=='review');
 const caption=(f,k)=>k==='plan'?'拆解目标':k==='review'?'核对成果':f.nodes[k].title||label(f,k);
 function levels(f){
  const remaining=new Set(keys(f)),done=new Set(),tiers=[];
  while(remaining.size){
   const next=[...remaining].filter(k=>f.nodes[k].depends.every(p=>done.has(p)));
   if(!next.length)return [];
   tiers.push(next);
   for(const k of next){remaining.delete(k);done.add(k)}
  }
  return tiers;
 }
 function sequence(f){
  return WorkWords.sequence(levels(f).map(row=>row.map(k=>label(f,k))));
 }
 function waitingFor(f,k){
  const pending=f.nodes[k].depends.filter(d=>d==='plan'?!f.nodes[k].jobs.length&&f.phase==='planning':!f.reports[d]);
  return pending.length?WorkWords.waits(pending.map(d=>label(f,d))):'';
 }
 function headline(f){
  if(f.phase==='stopped')return '本次工作已停止。';
  if(f.phase==='accepted')return sequence(f);
  if(f.restart||f.paused||db.global_hold.paused||project(f.project_id)?.status==='paused'||task(f.project_id,f.task_id)?.status==='paused')
   return f.restart?'等待核对上次回合，确认后再继续。':'新派发已暂停，已发出的工作仍可能继续。';
  if(f.phase==='confirm')return '方案已返回，等你核对分工。';
  if(f.phase==='decision')return '独立验收已返回，等你核对结果。';
  if(f.phase==='blocked'||f.phase==='integrating')return f.reason||'需要核对后再继续。';
  const lines=levels(f);
  const current=k=>db.jobs.find(j=>j.request_id===f.nodes[k].jobs.at(-1));
  const held=keys(f).filter(k=>Board.stage(f,k)==='waiting');
  if(held.length)return held.map(k=>label(f,k)).join('、')+'在等你处理请求。';
  const unknown=keys(f).find(k=>current(k)?.status==='unknown');
  if(unknown)return label(f,unknown)+'的执行状态待核对，先检查原回合。';
  const running=keys(f).filter(k=>['starting','running'].includes(current(k)?.status));
  const waiting=lines.flat().find(k=>Board.stage(f,k)==='depends');
  const ready=lines.flat().find(k=>['inqueue','queued','open'].includes(Board.stage(f,k))||current(k)?.status==='queued');
  const now=running.map(k=>k==='plan'?'规划正在拆解目标':k==='review'?'独立验收正在核对成果':
   label(f,k)+' 正在处理「'+caption(f,k)+'」').join('，');
  const next=waiting&&waitingFor(f,waiting);
  const ahead=ready?label(f,ready)+' 等待派发':next?label(f,waiting)+' 在'+next+'成果':
   f.phase==='planning'?'完成后安排分工':f.phase==='reviewing'?'通过后检查与集成':'';
  return [now,ahead].filter(Boolean).join('。')||f.reason||Board.phase(f);
 }
 function guide(f){
  const keysNow=workers(f);
  if(!keysNow.length)return '';
  const order=sequence(f);
  const context=Board.ended(f)?'':headline(f);
  return '<div class="role-guide"><strong>'+esc(order||'依赖关系需核对')+'</strong>'+(context?'<span>'+esc(context)+'</span>':'')+
   '<span>箭头表示下一步需要前面的成果。可并行指分支间没有先后要求，实际同时工作情况见下方记录。</span></div>';
 }
 function breakdown(f){
  const counts=new Map();
  for(const k of workers(f)){
   const name=label(f,k).split(' ')[0];counts.set(name,(counts.get(name)||0)+1);
  }
  return [...counts].map(([name,n])=>name+' '+n+' 支').join('、');
 }
 return {label,caption,levels,sequence,waitingFor,guide,headline,breakdown};
})();
