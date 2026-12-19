'use strict';
const Roadmap=(()=>{
 function plans(p){
  const grouped=new Map();
  for(const e of db.events){
   if(e.kind!=='roadmap.step'||p&&e.project_id!==p)continue;
   const item=e.evidence,t=task(e.project_id,e.task_id);
   if(item?.type!=='roadmap.step.v1'||!t)continue;
   const key=JSON.stringify([e.project_id,item.series]);
   if(!grouped.has(key))grouped.set(key,new Map());
   grouped.get(key).set(t.id,{...item,t,status:t.status,id:t.id});
  }
  return Array.from(grouped.values(),group=>{
   const digest=PlanDigest.build([...group.values()]);
   const rows=digest.rows.map(row=>({...group.get(row.id),...row}));
   return {...digest,p:rows[0].t.project_id,series:rows[0].series,rows};
  });
 }
 function runs(t){
  const ids=new Set(events(t.project_id,t.id).filter(e=>e.kind==='roadmap.link'&&e.evidence?.type==='roadmap.link.v1')
   .map(e=>JSON.stringify([e.evidence.workflow,e.evidence.task,e.evidence.permission])));
  return db.flows.filter(f=>f.project_id===t.project_id&&ids.has(JSON.stringify([f.id,f.task_id,f.development?.event])));
 }
 const assigned=t=>events(t.project_id,t.id).some(e=>e.kind==='roadmap.step'&&e.evidence.mode!=='manual');
 const summary=plan=>plan.completed+' / '+plan.total+' 已完成';
 const current=plan=>plan.rows.find(row=>['running','paused','blocked'].includes(row.status))||
   plan.rows.find(row=>row.ready)||plan.rows.find(row=>row.status!=='completed');
 function strip(p){
  const groups=plans(p);
  if(!groups.length)return '';
  const plan=groups.find(v=>current(v))||groups.at(-1),row=current(plan);
  return '<div class="plan-strip">'+icon('checked',18)+'<b>项目计划</b><progress value="'+plan.completed+'" max="'+plan.total+'" aria-label="已验收占比"></progress>'+
   '<span>'+esc(summary(plan))+'</span><span class="plan-now">'+(row?esc((row.ready?'可开始':labels[row.status])+' · '+row.id+'　'+row.t.title):'全部验收完成')+'</span>'+
   (p||GoalDesk.available()?'':b('plan.draft','将目标拆成计划','tasks','plain'))+link('plan','查看计划',{p:p||''},'strong','right')+'</div>';
 }
 function related(t){
  return runs(t).map(f=>{
   const work=db.jobs.filter(j=>j.flow_id===f.id);
   return '<div class="plan-run"><span>'+esc(Board.phase(f))+' · '+work.length+' 回合</span>'+
    link('home','分支进度',{section:'collaboration',flow:f.id},'strong')+
    link('usage',usageLine(f.usage),{p:t.project_id,t:f.task_id,group:'task',family:1},'strong')+
    link('task','交付记录',{p:t.project_id,t:f.task_id,section:'history'},'strong')+'</div>';
  }).join('');
 }
 function item(row){
  const t=row.t,wait=row.waiting.length?'等待 '+row.waiting.join('、'):'';
  const approved=events(t.project_id,t.id).findLast(e=>e.kind==='roadmap.verified');
  return '<li class="plan-row '+esc(t.status)+'" data-step="'+esc(t.id)+'">'+
   '<div class="plan-number">'+(t.status==='completed'?icon('check',17):esc(row.order))+'</div><div class="plan-meta">'+
   '<div class="plan-head"><span>'+esc(row.priority)+'</span><small>'+esc(t.id)+'</small>'+
   link('task',t.title,loc(t),'strong')+pill(t.status,row.ready?'可开始':wait&&t.status==='open'?'待前置验收':'')+'</div>'+
   '<p>'+esc(row.goal)+'</p>'+
   (wait?small(wait):'')+related(t)+(approved?small('主控实测 #'+approved.id+' · '+date(approved.recorded_at)):'')+'</div></li>';
 }
 function group(plan){
  const next=current(plan),meta=PlanEditor.meta(plan);
  const status=next?next.ready?'下一项 '+next.id:labels[next.status]+' · '+next.id:'全部已验收';
  return '<article class="plan-group">'+line('<h2>'+esc(project(plan.p).name)+' · '+esc(meta?.evidence.name||(plan.rows.length>1?plan.series+' 至 '+plan.rows.at(-1).id:plan.series))+'</h2>'+
   small(summary(plan)+'　'+plan.percent+'%　'+status),PlanEditor.entry(plan)+link('project','项目控制台',{p:plan.p},'button'))+
   '<progress value="'+plan.completed+'" max="'+plan.total+'" aria-label="计划完成度"></progress>'+
   PlanEditor.view(plan,'<ol>'+plan.rows.map(item).join('')+'</ol>')+'</article>';
 }
 function page(){
  const all=plans(q.p).sort((a,z)=>Number(z.series===q.series)-Number(a.series===q.series));
  return title(names.plan,'用目标生成草稿，核对后登记。实际进度取自任务记录，登记计划不会派发 Agent。',
   link('watch','运行提醒',{},'button','pulse')+(db.projects.length?b('plan.new','新建计划','plus','primary',{p:q.p}):''))+
   '<nav class="plan-filter" aria-label="按项目查看">'+[['','全部项目'],...db.projects.map(p=>[p.id,p.name])].map(([v,label])=>
    link('plan',label,{p:v,view:q.view},(q.p||'')===v?'button primary':'button')).join('')+'</nav>'+
   PlanEditor.bar()+(all.map(group).join('')||box('计划',empty('所选范围还没有登记计划。')));
 }
 return {plans,page,strip,related,assigned,runs};
})();
