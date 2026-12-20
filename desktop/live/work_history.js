'use strict';
const WorkHistory=(()=>{
 const captions={roles:'分工',queue:'排队记录',decisions:'放行依据',delivery:'交付'};
 const request=kind=>q.list===kind?q.listPage:null;
 function params(kind,n){return {...q,list:kind,listPage:n}}
 function panel(kind,total,page,pages,content){
  const part=captions[kind];
  const step=(n,title,side)=>'<a class="button" data-step="'+side+'" href="'+esc(target(route,params(kind,n)))+'">'+title+'</a>';
  const opts=()=>Array.from({length:pages},(_,i)=>opt(i+1,'第 '+(i+1)+' / '+pages+' 页',page)).join('');
  const bar=where=>pages<=1?'':'<nav class="history-pages" aria-label="'+part+where+'翻页">'+
   (page>1?step(page-1,'上一页','prev'):'')+
   '<select data-history-page="'+kind+'" aria-label="'+part+where+'页码">'+opts()+'</select>'+
   (page<pages?step(page+1,'下一页','next'):'')+'</nav>';
  const digits='<span>共 '+num(total)+' 条'+part+'</span>';
  return '<section data-history="'+kind+'" data-total="'+total+'" data-page="'+page+'" data-pages="'+pages+'" tabindex="-1">'+
   '<div class="history-head">'+digits+bar('上方')+'</div>'+content+bar('下方')+'</section>';
 }
 function page(kind,all,size,render,initial=null){
  const data=HistorySlice.page(all,request(kind)??initial,size);
  return panel(kind,data.total,data.page,data.pages,render(data.keys));
 }
 function focus(){
  if(!Object.hasOwn(captions,q.list)||!q.listPage)return false;
  const el=document.querySelector('[data-history="'+q.list+'"]');
  if(!el)return false;
  const collapsed=el.closest('details');
  if(collapsed)collapsed.open=true;
  el.scrollIntoView({block:'start'});el.focus({preventScroll:true});
  return true;
 }
 document.addEventListener('change',e=>{
  const kind=e.target.dataset.historyPage;
  if(kind&&Object.hasOwn(captions,kind))Navigation.go(target(route,params(kind,e.target.value)),e.target);
 });
 function groups(rows){
  const roots=new Map();
  for(const a of rows){
   const p=a.project_id,t=TaskTree.root(p,a.task_id)||task(p,a.task_id);
   const key=JSON.stringify([p,t.id]);
   let group=roots.get(key);
   if(!group){group={p,t,key,items:[],rank:2,recent:''};roots.set(key,group)}
   group.items.push(a);
   group.rank=Math.min(group.rank,WorkRank.of(a.stage));
   if(a.updated_at>group.recent)group.recent=a.updated_at;
  }
  return [...roots.values()].sort((a,b)=>a.rank-b.rank||b.recent.localeCompare(a.recent)||a.key.localeCompare(b.key));
 }
 function matches(a){
  if(!q.text)return true;
  const p=a.project_id,t=task(p,a.task_id),f=a.flow_id&&Board.get(a.flow_id);
  return WorkSearch.matches(q.text,[...TaskTree.matchesOwner(p,t.id),t.title,t.id,p,project(p).name,
   agentName(a),a.key,a.thread_id,a.turn_id,a.flow_id,a.model,model(a.model),a.heading,a.reasoning,
   f&&a.node&&f.nodes[a.node]?RoleGuide.label(f,a.node):'',f?.nodes?.[a.node]?.title,labels[a.stage],sources[a.src]]);
 }
 function none(){
  const t=task(q.p,q.t);
  if(t){
   const root=TaskTree.root(q.p,t.id)||t;
   const ids=new Set(TaskTree.ids(root));
   const related=agents().filter(a=>a.project_id===q.p&&ids.has(a.task_id));
   const direct=related.filter(a=>a.task_id===q.t);
   const title=q.family==='0'&&!direct.length?'仅本单 · 0 条直接分工':'当前筛选没有匹配分工';
   const note=related.length?(!direct.length?'分工登记在关联的执行单或分支上。':'当前筛选未包含这些记录。')+
    '主任务 '+root.id+' 共有 '+related.length+' 条分工。':'主任务 '+root.id+' 尚未收到分工登记或宿主请求。';
   const next=related.length?link('agents','查看全部关联分工',{...loc(root),family:1},'button primary','agents'):link('task','查看任务记录',loc(root),'button');
   return '<div class="role-empty"><b>'+esc(title)+'</b><p>'+esc(note)+'</p>'+next+'</div>';
  }
  return '<div class="role-empty"><b>当前范围没有匹配分工</b><p>可用主任务编号、标题、职责或模型查找，多个词用空格分开。</p>'+
   link('agents','清除筛选',{p:project(q.p)?.id},'button')+'</div>';
 }
 function roles(rows){
  if(!rows.length)return none();
  const batches=[],limit=15;
  // Keep a task on one page unless its own history exceeds a whole page.
  for(const group of groups(rows)){
   const {items}=group;
   items.sort((a,b)=>WorkRank.of(a.stage)-WorkRank.of(b.stage)||b.updated_at.localeCompare(a.updated_at)||a.key.localeCompare(b.key));
   for(let start=0;start<items.length;start+=limit){
    const part=items.slice(start,start+limit);
    if(!batches.length||batches.at(-1).count+part.length>limit)batches.push({count:0,sections:[]});
    const batch=batches.at(-1);batch.count+=part.length;
    batch.sections.push({group,start,part});
   }
  }
  const selected=HistorySlice.page(batches,request('roles'),1);
  const body=selected.keys[0].sections.map(({group:g,part,start})=>{
   const parent=loc(g.t);
   const source=link('task',g.t.id+' · '+g.t.title,parent,'strong');
   const count=part.length===g.items.length?part.length+' 条分工':(start+1)+'–'+(start+part.length)+' / '+g.items.length+' 条分工';
   const info=small(project(g.p).name+' · '+count+(g.rank===0?' · 有任务在执行或排队':g.rank===1?' · 需要处理':''));
   return '<section class="role-family" data-root="'+esc(g.t.id)+'" data-project="'+esc(g.p)+'">'+line(source+info,
     link('agents','只看此任务',{...parent,family:1},'button')+link('usage','用量',{...parent,group:'agent'},'button'))+agentTable(part)+'</section>';
  }).join('');
  return panel('roles',rows.length,selected.page,selected.pages,body);
 }
 return {roles,matches,focus,page};
})();
