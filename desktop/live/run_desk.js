'use strict';
// This view never grants execution. Actions go through the live flow revision checks.
const RunDesk=(()=>{
 const open=f=>!Board.ended(f)&&f.team&&f.autonomy;
 const mayRun=f=>['planning','working','reviewing'].includes(f.phase);
 const detail=f=>link('home','查看分支',{p:ProjectScope.current(),flow:f.id,section:'collaboration'},'button','right');
 function shortTitle(f){
  const raw=task(f.project_id,f.task_id)?.title||f.task_id;
  const lead=raw.split(/[。！？\n]/u)[0].trim();
  return lead.length>=4&&lead.length<=32?lead:raw;
 }
 const journal=f=>f.continuation&&window.RunDetails&&window.SeatView?
  link('home','续跑与排队',{p:ProjectScope.current(),flow:f.id,section:'run-record'},'button','timer'):'';
 function spare(cfg){
  if(!cfg?.value)return false;
  if(!cfg.bound)return true;
  const claims=cfg.claims||[],busy=new Set(claims.flatMap(c=>c.files));
  return claims.length===1&&claims[0].adaptive&&Object.values(cfg.value.targets).flat().some(p=>!busy.has(p));
 }
 function situation(f,t,live,queue){
  const c=f.continuation;
  if(offline)return ['离线快照','状态可能已变化，请先重新连接。','held'];
  if(live.some(j=>j.status==='unknown'))return ['等待核实','宿主回合结果未知，核实前不能重发。','held'];
  if(c?.refusal)return ['续跑已拦截',c.refusal,'held'];
  if(Object.values(f.nodes).some(n=>waiting(f.project_id,n.task_id).length))
   return ['需要审批','在上方待办逐条处理，未获同意不会放行。','held'];
  if(f.restart)return ['待手动恢复','核对已发回合与文件后，再恢复后续派发。','held'];
  if(db.global_hold.paused||project(f.project_id)?.status==='paused'||t?.status==='paused')
   return ['暂停中','全局、项目或主任务仍处于暂停状态。','held'];
  if(f.paused)return ['已暂停派发',live.length?'在途回合正常结束，后续步骤等你恢复。':'不会自动继续，请手动恢复派发。','held'];
  if(c?.standby)return c.ready?['已保存检查点 #'+c.checkpoint,'已停在回合之间。重启时重新核对，或取消等待继续执行。','saved']:
   ['准备重启中',live.length?'等本任务在途回合结束，再核对文件和队号。':'等待可核验的检查点，请勿中断服务。','pending'];
  if(!mayRun(f))return [Board.phase(f),f.reason||'请打开分支查看下一步。','held'];
  const note=queue.length?queue.map(r=>'#'+r.seq+' '+queueReason(r)).join(' · '):
   live.length?live.map(j=>Board.label(j)+' · '+model(j.model)).join(' / '):f.reason||'正在核对上一阶段的结果。';
  return [live.length?(f.phase==='working'?'开发中':Board.phase({...f,reason:''})):queue.length?'排队中':'核对中',note,'running'];
 }
 function card(f){
  const t=task(f.project_id,f.task_id),c=f.continuation;
  const live=db.jobs.filter(j=>j.flow_id===f.id&&active(j));
  const queue=db.queue.filter(r=>r.workflow===f.id&&r.state==='waiting');
  const [label,why,kind]=situation(f,t,live,queue);
  const args={id:f.id,watch:true};
  const controls=mayRun(f)&&!offline?(f.paused||f.restart?
    b('flow.resume','恢复派发','play','',args):
    b('flow.pause','暂停派发','pause','',args)+(c&&f.autonomy.state==='active'?
     b(c.standby?'flow.release':'flow.standby',c.standby?'取消等待':'准备重启','timer','',args):'')):'';
  const mode=c?'安全续跑已开启'+(c.restored?' · 已接续 '+c.restored+' 次':''):'重启需手动恢复';
  return '<section class="run-card '+kind+'" data-run-id="'+esc(f.id)+'">'+
   '<div class="run-key"><span class="run-state">'+esc(label)+'</span><span>'+live.length+' 位占用 · '+queue.length+' 项排队</span></div>'+
   '<h3>'+link('task',shortTitle(f),{p:f.project_id,t:f.task_id,flow:f.id})+'</h3>'+
   small(f.task_id+' · '+mode)+'<p>'+esc(why)+'</p>'+
   '<div class="run-cost">'+esc(usageLine(f.usage))+'</div>'+
   '<div class="run-ops">'+controls+ProjectConsole.priorityButton(t)+journal(f)+detail(f)+'</div></section>';
 }
 function parallel(flows){
  const members=new Map(flows.map(f=>[f.id,f]));
  const writers=new Map(db.jobs.filter(j=>members.get(j.flow_id)?.branches?.[j.node])
    .map(j=>[j.request_id,j]));
  const pairs=db.overlaps.filter(o=>writers.has(o.first)&&writers.has(o.second)&&
   writers.get(o.first).flow_id!==writers.get(o.second).flow_id);
  if(!pairs.length)return '';
  const receipt=id=>{
   const j=writers.get(id),f=members.get(j.flow_id);
   return link('agent',shortTitle(f)+' · '+j.node.toUpperCase()+' 支',jobPath(j));
  };
  return '<details class="run-parallel" data-log="run-parallel-'+esc(flows.map(f=>f.id).join('-'))+'">'+
   '<summary>跨任务并行开发 · '+pairs.length+' 对回合重叠，最长 '+num(Math.max(...pairs.map(o=>o.host_s)))+' 秒</summary>'+
   small('包含本页列出的任务和折叠的长任务记录。只比较有独立宿主回执的开发回合。协作图中的峰值只统计所选任务。')+
   [...pairs].reverse().map(o=>'<div>'+receipt(o.first)+' <span>与</span> '+receipt(o.second)+
    small('宿主重叠 '+num(o.host_s)+' 秒 · 本机观测 '+num(o.observed_s)+' 秒')+'</div>').join('')+'</details>';
 }
 function restartNote(){
  const snap=db.restart_readiness;
  if(offline||!snap||!window.RestartAdvice)
   return '<div class="restart-note">无法核对全局状态，请先恢复连接并刷新。</div>';
  const {title,action}=window.RestartAdvice.describe(snap.state);
  const info=snap.counts,actual=[['unknown','待核实回合'],['active','在途'],['approvals','审批'],['writes','待回读'],['refused','受阻'],['manual','需人工'],['waiting','未就绪']];
  const labels=actual.filter(([key])=>info[key]).map(([key,label])=>label+' '+info[key]);
  return '<section class="restart-note" data-state="'+esc(snap.state)+'" aria-label="重启前检查">'+
    '<div><b>全部项目 · '+esc(title)+'</b><span>'+esc(date(db.read_at))+'</span></div>'+
    '<p>'+esc(action)+'</p>'+small(['有效检查点 '+snap.checked+' / '+snap.workflows,...labels].join(' · '))+'</section>';
 }
 function panel(){
  const rows=db.flows.filter(f=>scoped(f,ProjectScope.current()));
  const activeFlows=rows.filter(open);
  const finished=rows.filter(f=>f.continuation&&Board.ended(f)).reverse();
  if(!activeFlows.length&&!finished.length&&!(q.section==='run-watch'&&db.restart_readiness))return '';
  const n=db.jobs.filter(active).length,cap=db.capacity.limit;
  const note=activeFlows.some(f=>f.continuation?.standby)?'准备重启只影响所选任务。重启前请同时核对其他项目。':
    '同级任务优先分到首个执行位，等待满 '+(db.aging_seconds/60)+' 分钟可晋级。';
  const selected=Board.chosen()?.id;
  const row=f=>'<div class="run-past" data-run-id="'+esc(f.id)+'"><div>'+link('task',shortTitle(f),
    {p:f.project_id,t:f.task_id,flow:f.id})+(selected===f.id?'<span class="run-selected">当前查看</span>':'')+
    small(f.task_id+' · '+(f.autonomy.state==='delivered'?'已交付':Board.phase(f))+
     ' · 安全接续 '+f.continuation.restored+' 次')+'</div><span class="run-cost">'+esc(usageLine(f.usage))+'</span>'+journal(f)+detail(f)+'</div>';
  const recent=finished.slice(0,2),older=finished.slice(2);
  const past=recent.map(row).join('')+(older.length?
   '<details data-log="run-older-'+esc(ProjectScope.current()||'all')+'" class="run-older"'+
   (older.some(f=>f.id===selected)?' open':'')+'><summary>更早的长任务 · '+older.length+' 项</summary>'+
   older.map(row).join('')+'</details>':'');
  return '<article id="run-watch" aria-label="任务调度">'+
   line('<h2>'+(activeFlows.length?'正在处理':'最近的长任务')+'</h2>',
    '<span class="run-cap">'+(offline?'上次记录 · ':'')+'执行位 '+n+' / '+cap+'</span>')+
    (activeFlows.length||q.section==='run-watch'?restartNote():'')+
    (activeFlows.length?'<div class="run-list">'+activeFlows.map(card).join('')+'</div>'+small(note):'')+
    (activeFlows.length&&past?'<details data-log="run-past"><summary>已结束的长任务 · '+finished.length+' 项</summary>'+past+'</details>':past)+parallel([...activeFlows,...finished])+'</article>';
 }
 // Scope the renderers to the selected workflow. Keep results, host identifiers,
 // tool output, credentials and command bodies out of both components.
 function records(f){
  const same=e=>e.project_id===f.project_id&&e.task_id===f.task_id&&
   e.source==='Continuum · 安全续跑'&&e.evidence?.workflow===f.id;
  const read=kind=>db.events.filter(e=>same(e)&&e.kind===kind).map(e=>{
   const {queue,completed,checkpoint,at}=e.evidence;return {event:e.id,queue,completed,checkpoint,at};
  });
  const jobs=db.jobs.filter(j=>j.flow_id===f.id).map(({request_id,node,status,used,cached})=>
   ({request_id,node,status,used,cached}));
  const rows=db.queue.filter(r=>r.workflow===f.id).map(r=>
   r.state==='withdrawn'?{...r,state:'cancelled'}:r);
  const ids=new Set(rows.map(r=>r.request_id)),seqs=new Set(rows.map(r=>r.seq));
  const queue=rows.map(({seq,request_id,node,state,queued_at,admitted_at})=>({seq,request_id,node,state,queued_at,admitted_at}));
  const checkpoints=read('flow.checkpoint'),resumptions=read('flow.continued');
  const decisions=db.decisions.filter(d=>ids.has(d.request_id)||seqs.has(d.seq))
   .map(({seq,request_id,occupied,seat_limit,candidates})=>({seq,request_id,occupied,seat_limit,
    candidates:candidates.map(({seq,parent,level,effective,wait_us,parent_busy})=>({seq,parent,level,effective,wait_us,parent_busy}))}));
  return {activity:{jobs,queue},history:{checkpoints,resumptions},ledger:{decisions,
   rows:rows.map(({seq,request_id,node,state,reason})=>({seq,request_id,node,state,reason}))}};
 }
 function elapsed(us){
  if(us<1000)return '不足 1 毫秒';
  if(us<1000000)return Math.floor(us/1000)+' 毫秒';
  return (us/1000000).toLocaleString('zh-CN',{maximumFractionDigits:1})+' 秒';
 }
 function decorate(f,status,summary){
  const content=document.createElement('template');
  content.innerHTML=window.RunDetails.render(status)+window.SeatView.render(summary);
  const root=content.content;
  const d=f.development.integration,a=f.autonomy;
  const delivery=db.events.find(e=>e.id===a.delivery&&e.kind==='goal.delivered'&&e.task_id===f.task_id&&
    e.project_id===f.project_id&&e.evidence?.workflow===f.id&&e.evidence.sha256===d?.sha256);
  const delivered=f.phase==='accepted'&&a.state==='delivered'&&d?.verified&&delivery&&
    task(f.project_id,f.task_id)?.status==='completed';
  const steps=root.querySelectorAll('.run-step'),seats=root.querySelectorAll('.seat-entry');
  if(steps.length!==status.steps.length||seats.length!==summary.entries.length)throw Error('缺少逐步记录');
  steps.forEach((el,i)=>{
   const step=status.steps[i],parts=el.querySelectorAll('span');
   const row=db.queue.find(r=>r.workflow===f.id&&r.seq===step.seq);
   const job=db.jobs.find(j=>j.flow_id===f.id&&j.request_id===row?.request_id);
   if(!step.review_reason&&step.status==='completed'&&delivered)parts[1].textContent='回合已结束';
   const head=document.createElement('div'),tokens=document.createElement('div');
   head.className='step-head';tokens.className='step-tokens';
   head.append(el.querySelector('strong'),parts[1]);
   if(step.state!=='admitted'||step.review_reason)head.insertBefore(parts[0],parts[1]);
   if(row?.admitted_at)head.title='放行于 '+date(row.admitted_at);
   for(const [field,index,prefix] of [['used',2,'非缓存 '],['cached',3,'缓存 ']]){
    if(Number.isInteger(step[field]))parts[index].textContent=prefix+num(step[field])+' token';
    tokens.append(parts[index]);
   }
   el.replaceChildren(head,tokens);
   if(job&&!step.review_reason){
    const a=document.createElement('a');
    a.href=target('agent',jobPath(job));a.textContent='回执';
    a.setAttribute('aria-label','队号 '+step.seq+' 的 '+model(job.model)+' 回执');
    head.append(a);
   }
  });
  seats.forEach((el,i)=>{
   const info=summary.entries[i],decision=info.admission;
   if(!decision)return;
   const details=document.createElement('details'),title=document.createElement('summary');
   details.dataset.log='seat-'+f.id+'-'+info.seq;
   title.append(el.querySelector('strong'));
   const time=document.createElement('span');
   time.textContent='等待 '+elapsed(decision.waitUs);title.append(time);
   const note=document.createElement('small');
   note.textContent=(decision.firstSeatPriority?'同级首位分配 · ':'')+
     '放行前占用 '+decision.occupied+' / '+decision.seatLimit+' · '+ProjectConsole.name(decision.level)+
     (decision.promoted?' → '+ProjectConsole.name(decision.effective):'')+'优先级';
   if(decision.firstSeatPriority)el.classList.add('first-slot');
   title.append(note);details.append(title,...el.childNodes);el.append(details);
   const reasons=[...new Set(db.queue_history.filter(r=>r.seq===info.seq&&r.state==='waiting'&&r.reason).map(r=>r.reason))];
   if(reasons.length){
    const trail=document.createElement('small');
    trail.className='seat-reasons';trail.textContent='排队经过　'+reasons.join(' → ');
    details.append(trail);
   }
   const row=db.queue.find(r=>r.seq===info.seq&&r.workflow===f.id);
   if(row?.admitted_at){
    const when=document.createElement('small');
    when.className='seat-times';when.textContent='入队 '+date(row.queued_at)+' · 放行 '+date(row.admitted_at);
    details.append(when);
   }
  });
  return {timeline:root.querySelector('.run-timeline').outerHTML,seats:root.querySelector('.seat-log').outerHTML,delivered};
 }
 function history(f){
  if(!f.continuation)return '';
  let timeline,seats,delivered,summary;
  try{
   const r=records(f);
   const steps=window.RunSteps.build(r.activity),past=window.RunHistory.build(r.history);
   const status=window.RunStatus.combine(steps,past);
   ({timeline,seats,delivered}=decorate(f,status,window.SeatSummary.build(r.ledger)));
   summary=status.resumptions.length!==f.continuation.restored||status.resumptions.some(x=>!x.verified)?
    '接续待核对':status.resumptions.length?'已接续 '+status.resumptions.length+' 次':
    f.continuation.ready?'已存检查点 #'+f.continuation.checkpoint:'暂无接续记录';
  }catch{
   return '<p class="run-unavailable">续跑与放行明细暂时无法核对。'+link('schedule','查看原始调度记录',{qp:f.project_id})+'</p>';
  }
  return '<details id="run-record" class="run-history" data-log="run-history-'+esc(f.id)+'" data-workflow="'+esc(f.id)+'">'+
   '<summary>续跑与排队 <span>'+esc(summary)+'</span></summary>'+
   '<div class="run-heading"><h3>'+esc(shortTitle(f))+'</h3>'+small(f.task_id+' · '+(delivered?'已回读交付 #'+f.autonomy.delivery:'回合与交付分别核对')+' · '+usageLine(f.usage))+'</div>'+
   '<div class="run-columns"><section><h4>从哪一步继续</h4>'+timeline+'</section>'+
   '<section><h4>为什么获准执行</h4>'+seats+'</section></div>'+
   '<div class="run-foot">'+link('usage','查看分支用量',{p:f.project_id,t:f.task_id,family:1,group:'task'},'button','usage')+
    detail(f)+'</div></details>';
 }
 return {panel,history,spare};
})();
