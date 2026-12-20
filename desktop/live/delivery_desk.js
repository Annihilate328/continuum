'use strict';
// Keep evidence tied to the same project, task and flow. No execution or approval here.
const DeliveryDesk=(()=>{
 const match=(f,e)=>e.project_id===f.project_id&&e.task_id===f.task_id&&e.evidence?.workflow===f.id;
 const total=v=>Number.isSafeInteger(v)&&v>=0?v:null;
 function collect(f,held=false){
  const keys=Object.keys(f.branches).sort();
  const jobs=db.jobs.filter(j=>j.project_id===f.project_id&&j.flow_id===f.id&&
   f.nodes[j.node]?.jobs.includes(j.request_id));
  const events=db.events.filter(e=>match(f,e)).sort((a,b)=>a.id-b.id);
  const a=f.autonomy,record=events.find(e=>e.kind==='goal.delivered'&&e.id===a.delivery);
  const verified=!!(a.state==='delivered'&&f.development.integration?.verified&&
    task(f.project_id,f.task_id)?.status==='completed'&&record?.evidence.sha256&&
    record.evidence.sha256===f.development.integration.sha256);
  const input=jobs.map(j=>({node:j.node,status:j.status,
    used:incomplete(j)?null:total(j.used),cached:incomplete(j)?null:total(j.cached)}));
  const route=window.DeliveryRoute.build(keys,input,{
    phase:f.phase,blocked:!!(held||f.phase==='stopped'||(a.state==='delivered'&&!verified)),
    verdicts:Object.fromEntries(keys.map(k=>[k,f.review?.[k]?.verdict])),
    events:events.map(({id,kind})=>({id,kind})),delivery:verified?a.delivery:null});
  return {...route,jobs,events};
 }
 const names={'flow.planned':'规划','flow.assignment_confirmed':'分工确认','flow.reviewed':'独立验收',
  'flow.return':'退回','flow.hold':'待决定','flow.correction':'定向修订','goal.delivered':'分支集成'};
 function next(f,route){
  if(route.gate.delivered)return '';
  const need=Object.values(f.nodes).find(n=>waiting(f.project_id,n.task_id).length);
  if(need)return link('approvals','逐条核对请求',{p:f.project_id,t:need.task_id},'button','inbox');
  if(f.phase==='confirm'&&f.team?.waiting)return b('flow.coordinate','核对分工','sliders','',{id:f.id});
  if(f.phase==='stopped')return small('已停止，不再派发新回合。请保留已有成果。');
  if(f.restart)return small('先核对已发回合与检查点。状态不明时请勿重复下达。');
  if(f.continuation?.standby)return small(f.continuation.ready?'检查点已保存，服务重启后核对原授权。':'等待当前回合收尾。');
  if(route.stage==='blocked'){
   const guidance=f.phase==='integrating'?'先比对写回结果与原件。':
    f.phase==='decision'?'请核对独立验收结论，再决定集成或修订。':
    f.paused||db.global_hold.paused||project(f.project_id)?.status==='paused'||task(f.project_id,f.task_id)?.status==='paused'?
     '先确认暂停范围，再恢复后续派发。':'核对失败分支、审批和授权范围，再决定如何继续。';
   return small(guidance);
  }
  return '';
 }
 function render(f,route){
  const {rows,jobs,gate,events}=route;
  const attempts=k=>jobs.filter(j=>j.node===k).map((j,i)=>
   link('agent','第 '+(i+1)+' 回合',{...jobPath(j)},'button plain','right')).join('');
  const cards=rows.map(({key,attempts:count,status,used,cached})=>{
   const n=f.nodes[key],depends=n.depends.filter(k=>k!=='plan');
   const verdict=f.review?.[key]?.verdict;
   const label=status==='completed'?(verdict==='pass'?'验收通过':verdict?'待修订':'已结束，待验收'):
     ({failed:'失败',pending:'待执行',running:'执行中',unknown:'状态待核实'})[status]||'待核实';
   return '<li data-branch="'+esc(key)+'"><div><b>'+esc(key.toUpperCase())+' 支 · '+esc(n.title)+'</b>'+
    '<span>'+esc(label)+'</span></div>'+small((depends.length?'依赖 '+depends.join('、').toUpperCase():'直接执行')+
     ' · '+count+' 回合 · 非缓存 '+num(used)+' token · 缓存 '+num(cached))+
     '<div class="dt-links">'+attempts(key)+'</div></li>';
  }).join('');
  const timeline=events.filter(e=>Object.hasOwn(names,e.kind)).map(e=>
   '<li data-evidence="'+e.id+'">'+esc(names[e.kind])+' #'+e.id+'</li>').join('');
  const linkTo=gate.delivered?link('receipt','集成回执 #'+gate.receipt,{p:f.project_id,id:gate.receipt},'button','checked'):'';
  return '<div class="dt-stage" data-stage="'+route.stage+'" data-flow="'+esc(f.id)+'">'+
    '<details data-log="trace-'+esc(f.id)+'"><summary>追溯执行 · '+rows.length+' 条分支 · '+
     gate.reviews+' 次验收 · '+gate.returns+' 次退回</summary>'+
    '<ol class="dt-moments" aria-label="关键回执">'+timeline+'</ol>'+
    '<ul class="dt-grid">'+cards+'</ul>'+
    '<div class="dt-links">规划 '+attempts('plan')+(gate.reviews||jobs.some(j=>j.node==='review')?'　独立验收 '+attempts('review'):'')+'</div>'+
    small('各支只计本支开发回合。规划与独立验收另计，缺少完整用量时显示未知。')+
    '</details>'+linkTo+next(f,route)+'</div>';
 }
 return {collect,render};
})();
