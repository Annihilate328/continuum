'use strict';
const ProjectScope=(()=>{
 const current=()=>route==='home'?project(q.p)?.id:undefined;
 const subset=()=>ViewScope.select(db,current()||'');
 function targetId(){
  return current()||project(GoalDesk.context({}).p)?.id||db.execution||db.projects[0]?.id;
 }
 function change(id){
  if(id&&!project(id))return;
  Navigation.replace(ViewRoutes.change(q,id,db.flows),'#goal-project');
 }
 function bar(data){
  const pid=current(),to=targetId();
  const scope=pid?project(pid).name:'全部项目';
  const global=pid?link('home','查看全部项目',ViewRoutes.change(q,'',db.flows),'strong'):'';
  const focus=pid?link('project','项目设置',{p:pid},'strong'):to?link('home','只看下达项目',ViewRoutes.change(q,to,db.flows),'strong'):'';
  return '<div class="project-scope" data-scope="'+esc(pid||'all')+'"><span>查看范围 <b>'+esc(scope)+'</b> · '+
   data.tasks.length+' 条记录 · '+data.flows.length+' 组协作 · '+data.jobs.filter(j=>j.turn_id).length+' 回合</span>'+
   '<span class="scope-links">'+(pid?GitDesk.anchor(project(pid),'home'):'')+focus+global+'</span></div>';
 }
 function plan(){
  const pid=current(),strip=Roadmap.strip(pid);
  const draft=GoalDesk.available()?'':b('plan.draft','将目标拆成计划','tasks','plain');
  if(!strip)return '<div class="plan-strip"><b>暂无计划</b>'+draft+link('plan','查看计划',{p:pid},'strong','right')+'</div>';
  return strip;
 }
 function scopedDelivery(id){
  const flows=db.flows.filter(f=>f.project_id===id&&Board.ended(f)&&f.development?.integration?.verified&&f.autonomy?.state!=='delivered');
  return GoalDesk.deliveries(id)+box('其他本机交付',flows.length?flows.slice().reverse().map(f=>{
   const t=task(id,f.task_id);
   return line('<b>'+esc(t.title)+'</b>'+small(t.id+' · '+date(f.updated_at)),
     link('task','核对交付',{p:id,t:t.id,flow:f.id},'button'));
  }).join(''):empty('当前项目没有其他已核对的交付。'),link('quality','质量与版本',{p:id},'button'));
 }
 function activity(p){
  if(!p)return budgetInfo();
  const rows=ledger(p);
  return box('项目用量 · '+project(p).name,scopedCost(rows)+small('缓存 '+num(counted(rows,'cached'))),
    link('usage','项目用量明细',{p},'button'));
 }
 function gate(p,reason=p?.gate){
  if(reason!=='此项目未授权 Codex 执行')return reason;
  return '此项目未接入直接只读执行。'+(db.templates.some(t=>t.project_id===p.id&&t.value)?
    '隔离开发有独立模板，须逐次确认。':'可先记录任务或申请执行范围。');
 }
 return {gate,current,subset,bar,change,plan,scopedDelivery,activity};
})();
