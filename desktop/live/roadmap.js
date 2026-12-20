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
 function sorted(p,series=''){
  const all=plans(p).map(plan=>({...plan,active:plan.rows.some(r=>['running','paused','blocked'].includes(r.status)),
   unfinished:plan.rows.some(r=>!closed(r.t))}));
  return window.PlanFocus?PlanFocus.order(all,p||'',series):all.reverse();
 }
 function name(plan){
  return PlanEditor.meta(plan)?.evidence.name||(plan.rows.length>1?plan.series+' 至 '+plan.rows.at(-1).id:plan.series);
 }
 const view=()=>['table','board','timeline','list'].includes(q.view)?q.view:'list';
 const destination=plan=>({p:plan.p,series:plan.series,view:view()});
 function strip(p){
  const groups=sorted(p,q.series);
  if(!groups.length)return '';
  const plan=groups[0],row=current(plan);
  const choices=groups.length<2?'':'<details class="plan-choices" data-log="choose-series-'+esc(p||'global')+'"><summary>其他批次 · '+(groups.length-1)+'</summary>'+
   groups.slice(1).map(v=>link('plan',name(v)+'　'+summary(v),destination(v),'strong')).join('')+'</details>';
  return '<div class="plan-strip" data-series="'+esc(plan.series)+'">'+icon('checked',18)+'<b>'+esc(name(plan))+'</b><progress value="'+plan.completed+'" max="'+plan.total+'" aria-label="已验收占比"></progress>'+
   '<span>'+esc(summary(plan))+'</span><span class="plan-now">'+(row?esc((row.ready?'可开始':labels[row.status])+' · '+row.id+'　'+row.t.title):'全部验收完成')+'</span>'+
   (p||GoalDesk.available()?'':b('plan.draft','将目标拆成计划','tasks','plain'))+link('plan','查看计划',destination(plan),'strong','right')+choices+'</div>';
 }
 function related(t){
  return runs(t).map(f=>{
   const work=db.jobs.filter(j=>j.flow_id===f.id);
   return '<div class="plan-run"><span>'+esc(ResultDesk.label(f))+' · '+work.filter(j=>j.turn_id).length+' 回合</span>'+
    link('home','分支进度',{p:f.project_id,section:'collaboration',flow:f.id},'strong')+
    link('usage',usageLine(f.usage),{p:t.project_id,t:f.task_id,group:'task',family:1},'strong')+
    (ResultDesk.action(f,'strong')||link('task','执行记录',{p:t.project_id,t:f.task_id,section:'history'},'strong'))+'</div>';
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
  return '<article class="plan-group" data-series="'+esc(plan.series)+'">'+line('<h2>'+esc(project(plan.p).name)+' · '+esc(meta?.evidence.name||(plan.rows.length>1?plan.series+' 至 '+plan.rows.at(-1).id:plan.series))+'</h2>'+
   small(summary(plan)+'　'+plan.percent+'%　'+status),PlanEditor.entry(plan)+link('project','项目控制台',{p:plan.p},'button'))+
   '<progress value="'+plan.completed+'" max="'+plan.total+'" aria-label="计划完成度"></progress>'+
   PlanEditor.view(plan,'<ol>'+plan.rows.map(item).join('')+'</ol>')+'</article>';
 }
 function page(){
  const all=sorted(q.p,q.series),selected=all[0];
  const missed=q.series&&(!selected||selected.series!==q.series||!q.p&&all.filter(v=>v.series===q.series).length>1);
  const top=title(names.plan,'选择一个批次查看进度。登记计划不会派发 Agent。',link('watch','运行提醒',{},'button','pulse')+
    (db.projects.length?b('plan.new','新建计划','plus','primary',{p:q.p}):''))+
   '<nav class="plan-filter" aria-label="按项目查看">'+[['','全部项目'],...db.projects.map(p=>[p.id,p.name])].map(([v,label])=>
    link('plan',label,{p:v,view:view()},(q.p||'')===v?'button primary':'button')).join('')+'</nav>';
  if(missed)return top+box('未找到唯一的计划批次',empty('项目或批次已变化，请重新选择。'),link('plan','查看可用计划',{p:q.p,view:view()},'button'));
  if(!selected)return top+box('计划',empty('所选范围还没有登记计划。'));
  const choices=all.map((plan,i)=>'<a href="'+esc(target('plan',destination(plan)))+'" '+(i?'':'aria-current="true"')+
   ' data-series="'+esc(plan.series)+'">'+esc((q.p?'':project(plan.p).name+' · ')+name(plan))+'<small>'+esc(summary(plan))+'</small></a>');
  const others=all.slice(1).map((plan,i)=>({plan,html:choices[i+1]}));
  const active=others.filter(x=>x.plan.unfinished).map(x=>x.html).join('');
  const done=others.filter(x=>!x.plan.unfinished);
  return top+'<nav class="batch-picker" aria-label="计划批次">'+choices[0]+active+
   (done.length?'<details data-log="done-plans-'+esc(q.p||'all')+'"><summary>已结束的其他批次 · '+done.length+'</summary>'+
      done.map(d=>d.html).join('')+'</details>':'')+'</nav>'+
   PlanEditor.bar(selected)+group(selected);
 }
 return {plans,page,strip,related,assigned,runs};
})();
