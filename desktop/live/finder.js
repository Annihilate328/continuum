'use strict';
const Finder=(()=>{
 const meta={home:'home',projects:'folder',plan:'checked',memory:'database',quality:'shield',tasks:'tasks',watch:'pulse',
  agents:'agents',approvals:'inbox',usage:'usage',local:'sliders'};
 function navigation(selected){
  return NavSections.build(Object.keys(meta),selected).map(group=>{
   const links=group.items.map(k=>{
    const n=k==='approvals'?waiting().length:0;
    return link(k,names[k]+(n?' · '+n:''),{},selected===k?'selected':'',meta[k]);
   }).join('');
   return '<div class="nav-group" role="group" aria-label="'+esc(group.title)+'"><strong>'+esc(group.title)+'</strong>'+links+'</div>';
  }).join('');
 }
 const roots=()=>TaskTree.list([...db.tasks].reverse(),false);
 function rows(){
  const list=[];
  function add(kind,p,item,aliases,title,extras,info){
   const key=String(list.length);
   list.push({key,kind,p,item,title,aliases:aliases.filter(Boolean),extra:extras.filter(Boolean),info});
  }
  for(const p of db.projects)add('project',p.id,p,[p.id],p.name,[p.root],p.root);
  for(const t of roots()){
   const p=t.project_id,ids=TaskTree.ids(t),flows=db.flows.filter(f=>f.project_id===p&&ids.includes(f.task_id));
   const runs=flows.map(f=>f.id);
   const children=ids.slice(1).map(id=>task(p,id).title);
   add('task',p,t,[...ids,...runs],t.title,[project(p).name,...children],
       [t.id,...ids.filter(id=>TaskTree.tree(p).type.get(id)==='execution')].join(' · '));
  }
  if(q.text||q.kind==='agent')for(const a of agents()){
   const t=task(a.project_id,a.task_id);
   if(!t)continue;
   add('agent',a.project_id,a,[a.key,a.turn_id,a.thread_id],agentName(a),
    [t.id,t.title,TaskTree.root(t.project_id,t.id)?.id,project(t.project_id).name,model(a.model),a.model,a.node,a.heading],
    [t.id,model(a.model),labels[a.stage]||a.stage].filter(Boolean).join(' · '));
  }
  if(q.text||q.kind==='receipt')for(const e of ReceiptDesk.receipts().reverse()){
   const {review,version}=ReceiptDesk.chain(e);
   const ids=[e.id,review?.id,version?.id].filter(Boolean).flatMap(id=>[String(id),'#'+id]);
   add('receipt',e.project_id,e,ids,'交付 #'+e.id,[e.task_id,review?.task_id,task(e.project_id,e.task_id)?.title],
    (review?review.task_id+' · 验收 #'+review.id+' · ':'')+e.task_id);
  }
  return list;
 }
 function card(row){
  const {kind,p,item:t}=row;
  if(kind==='receipt')return '<li data-hit="receipt"><div class="hit-copy"><span>交付 · '+esc(project(p).name)+'</span>'+ReceiptDesk.href(t,row.title,'strong')+small(row.info)+'</div><div class="actions">'+link('task','执行单',pathOf(t),'button','tasks')+'</div></li>';
  const id=kind==='task'?t.id:'';
  const args=kind==='task'?loc(t):kind==='agent'?agentPath(t):{p};
  const titleLink=link(kind,row.title,args,'strong');
  const tag={task:'任务',agent:'Agent',project:'项目'}[kind];
  let more='';
  if(kind==='task'){
   const ids=TaskTree.ids(t);
   const flow=db.flows.findLast(f=>f.project_id===p&&ids.includes(f.task_id));
   more=(flow?link('home','分支图',{p,flow:flow.id,section:'collaboration'},'button','agents'):
    link('task','分工',{...args,section:'team'},'button','agents'))+
    link('usage','用量',{...args,group:'agent'},'button','usage');
  }else if(kind==='agent'){
   const root=TaskTree.root(p,t.task_id);
   more=link('task',root.id,loc(root),'button','tasks');
  }else more=link('tasks','任务列表',{p},'button','tasks');
  return '<li data-hit="'+kind+'" data-main="'+esc(id)+'"><div class="hit-copy"><span>'+tag+(kind==='project'?'':' · '+esc(project(p).name))+
   '</span>'+titleLink+small(row.info)+'</div><div class="actions">'+more+'</div></li>';
 }
 function page(){
  const opts=[['','全部类型'],['task','任务与执行单'],['receipt','交付凭据'],['project','项目'],['agent','Agent']];
  const filter='<div class="filters finder-bar"><label>搜索内容<input id="find" type="search" autocomplete="off" placeholder="项目、任务号、交付编号或模型" maxlength="160" value="'+esc(q.text||'')+'"></label>'+
   '<label>项目范围'+dropdown('p',[['','全部项目'],...db.projects.map(p=>[p.id,p.name])],q.p)+'</label>'+
   '<label>记录类型'+dropdown('kind',opts,q.kind)+'</label>'+link('search','清除',{},'button')+'</div>';
  const list=rows().filter(r=>(!q.p||r.p===q.p)&&(!q.kind||r.kind===q.kind));
  const map=new Map(list.map(r=>[r.key,r]));
  const keys=FindRank.search(list,q.text||'');
  const size=12,last=Math.max(1,Math.ceil(keys.length/size));
  const pg=Math.max(1,Math.min(last,parseInt(q.pg,10)||1));
  const nav=last===1?'':'<div class="finder-pages">'+(pg>1?link('search','上一页',{...q,pg:pg-1},'button'):'')+
    '<span>'+pg+' / '+last+'</span>'+(pg<last?link('search','下一页',{...q,pg:pg+1},'button'):'')+'</div>';
  const results=keys.slice((pg-1)*size,pg*size).map(key=>card(map.get(key))).join('');
  return title('统一搜索','按编号、标题或模型查找。执行单和分支归到所属主任务。')+filter+
    box((!q.text&&!q.kind?'项目与近期任务':'搜索结果')+' · '+keys.length,
      results?'<ul class="finder-hits">'+results+'</ul>'+nav:empty('没有匹配项。可缩短关键词或清除筛选。'));
 }
 return {navigation,page};
})();
