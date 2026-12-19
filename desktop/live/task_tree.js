'use strict';
// UI association is read-only. Permissions, transitions and controls always use the exact task.
const TaskTree=(()=>{
 const index=new WeakMap();
 function tree(p){
  if(!index.has(db))index.set(db,new Map());
  const cache=index.get(db);
  if(!cache.has(p)){
   const tasks=db.tasks.filter(t=>t.project_id===p),links=[];
   const flows=new Map((db.flows||[]).filter(f=>f.project_id===p).map(f=>[f.id,f]));
   for(const e of db.events){
    if(e.project_id!==p||e.kind!=='roadmap.link'||e.evidence?.type!=='roadmap.link.v1')continue;
    const {workflow,task,permission}=e.evidence,f=flows.get(workflow);
    if(f&&Number.isSafeInteger(permission)&&permission===f.development?.event&&f.task_id===task)
     links.push({owner:e.task_id,execution:task});
   }
   cache.set(p,TaskLinks.build(tasks,links));
  }
  return cache.get(p);
 }
 const members=(p,t)=>tree(p).members.get(t)||[t];
 const root=(p,t)=>task(p,tree(p).owner.get(t)||t);
 const type=t=>tree(t.project_id).type.get(t.id);
 const ids=t=>members(t.project_id,t.id);
 const totals=t=>TaskCost.select(db.allocations,t.project_id,ids(t));
 const jobs=t=>db.jobs.filter(j=>j.project_id===t.project_id&&ids(t).includes(j.task_id));
 const label=t=>({root:'主任务',branch:'分支',execution:'执行单'})[type(t)];
 function description(list){
  const count=kind=>list.filter(t=>type(t)===kind).length;
  return count('root')+' 个主任务 · '+count('execution')+' 张执行单 · '+count('branch')+' 个分支';
 }
 function breadcrumb(t){
  const p=t.project_id,top=root(p,t.id);
  if(!top||top.id===t.id)return '';
  const parent=tree(p).parent.get(t.id);
  return '<div class="task-path">'+link('task',top.id+' · '+top.title,loc(top),'strong')+
   (parent&&parent!==top.id?' › '+link('task',parent,{p,t:parent},'strong'):'')+' › '+esc(label(t)+' '+t.id)+'</div>';
 }
 function related(t){
  if(ids(t).length===1)return '';
  const p=t.project_id;
  return '<div class="task-path">'+ids(t).slice(1).map(id=>link('task',label(task(p,id))+' '+id,{p,t:id},'strong')).join(' · ')+'</div>';
 }
 function matchesOwner(p,id){
  const t=root(p,id);
  return t?[t.id,t.title]:[];
 }
 function list(rows,detail){
  if(detail)return rows;
  return rows.map(t=>root(t.project_id,t.id)).filter((t,i,a)=>t&&a.indexOf(t)===i);
 }
 function amount(t){
  const a=totals(t);
  if(!a.rows.length)return small('暂无计量');
  return link('usage',num(a.used),{...loc(t),group:'agent'},'strong')+
    small((a.missing?'已知小计 · 缺 '+a.missing+' 项 · ':'')+'缓存 '+num(a.cached));
 }
 function overview(rows){
  if(!q.p&&!q.t&&!q.text)return budgetInfo();
  const key=q.t||project(q.p)?.name||'搜索结果';
  return box(key+' · '+(q.t?(q.family==='0'?'仅本单':'含关联执行'):'筛选范围'),
   '<div class="facts">'+fact('非缓存输入',num(counted(rows,'input')))+fact('输出',num(counted(rows,'output')))+
    fact(gap(rows)?'已知 token':'合计 token',num(counted(rows)))+fact('缓存输入 · 单列',num(counted(rows,'cached')))+'</div>'+
   '<p>'+(rows.length?rows.length+' 条计量记录'+(gap(rows)?'，有 '+gap(rows)+' 条未取得完整计量。':'。'):'当前范围没有计量记录。')+
   '主控跨任务用量单列。'+link('usage','查看全局用量',{},'strong')+'</p>',
   q.p&&q.t?link('task','回到任务',{p:q.p,t:q.t},'button'):'');
 }
 return {tree,root,members,ids,type,totals,jobs,label,description,breadcrumb,related,matchesOwner,list,amount,overview};
})();
