'use strict';
// Exact workflow links, including cross-project receipts. Never allocate the same turn twice.
const EffortDesk=(()=>{
 const eventMap=()=>new Map(db.events.map(e=>[e.id,e]));
 const stepKey=(p,t)=>JSON.stringify([p,t]);
 function seriesMap(){
  return new Map(db.events.filter(e=>e.kind==='roadmap.step'&&e.evidence?.type==='roadmap.step.v1'&&e.evidence.series)
   .map(e=>[stepKey(e.project_id,e.task_id),e.evidence.series]));
 }
 function links(){
  const map=new Map(),events=eventMap(),flows=new Map(db.flows.map(f=>[f.id,f])),steps=seriesMap();
  for(const e of db.events){
   const v=e.evidence;
   if(e.kind!=='roadmap.link'||v?.type!=='roadmap.link.v1'||e.source!==e.task_id+' · 主控核实')continue;
   const f=flows.get(v.workflow);
   if(!f||f.project_id!==e.project_id||f.task_id!==v.task)continue;
   map.set(f.id,{...e,series:steps.get(stepKey(e.project_id,e.task_id))});
  }
  for(const e of db.events){
   const v=e.evidence;
   if(e.kind!=='cross.bound'||v?.type!=='local.parallel.binding.v1'||e.source!==e.task_id+' · 主控核实'||map.has(v.receiver))continue;
   const parent=map.get(v.sender),child=flows.get(v.receiver),grant=events.get(v.grant),consent=events.get(v.approval);
   if(parent?.task_id!==e.task_id||parent?.project_id!==e.project_id||!child||child.task_id!==v.task||
      child.project_id===e.project_id||child.development?.event!==v.grant||grant?.project_id!==child.project_id||
      grant?.task_id!==child.task_id||grant?.kind!=='permission'||grant.evidence?.type!=='local.development.once.v1'||
      consent?.kind!=='permission'||consent.task_id!==e.task_id||consent.project_id!==e.project_id||
      consent.evidence?.type!=='local.scope.cross.v1'||!(v.approval<v.grant&&v.grant<e.id))continue;
   map.set(child.id,{...e,series:parent.series,owner:e.project_id,project_id:child.project_id});
  }
  return map;
 }
 function ranges(pick){
  if(pick.scope!=='roadmap')return '';
  const ids=[...new Set(seriesMap().values())].reverse();
  const choose=(key,label)=>link('usage',label,{...pick,series:key},(q.series||'')===(key||'')?'button primary':'button');
  return ids.length?'<nav class="insight-scope" aria-label="计划批次">'+choose(null,'所有批次')+
   ids.map(key=>choose(key,key+' 起')).join('')+'</nav>':'';
 }
 function analyse(rows,efforts){
  const flows=new Map(efforts.map(r=>[r.f.id,r]));
  const items=rows.map(r=>{
   const j=r.j,f=flows.get(j.flow_id),n=f?.f.nodes[j.node],index=n?.jobs.indexOf(j.request_id)??-1;
   const ordinal=index+1,category=!j.flow_id?'单次下达':index<0?'待核归属':index===0?'各节点首次':
    j.node==='review'?'独立重验':f?.f.branches[j.node]?'分支追加':'其他追加';
   const model=j.receipts?.thread?.model||'';
   return {...r,flow:j.flow_id||'',node:j.node||'',id:j.request_id,ordinal,category,model,
    complete:!!r.cost&&!r.cost.partial&&j.status==='completed'&&!!j.receipts?.finished?.process_closed};
  });
  const lookup=new Map(items.map(i=>[i.id,i]));
  const pairs=window.EffortMatch.pairs(items).map(g=>({first:lookup.get(g.first),more:g.more.map(k=>lookup.get(k))}));
  const extra=items.filter(i=>i.ordinal>1);
  return {items,extra,pairs,flows};
 }
 const sum=rows=>{
  const all=window.EffortSums.sum(rows),known=window.EffortSums.sum(rows.filter(i=>!i.cost?.partial));
  return {...all,input:known.input,output:known.output,used:known.used,cached:known.cached};
 };
 const cost=(v)=>[num(v.count),v.complete+' / '+v.partial+' / '+v.missing,num(v.input),num(v.output),'<b>'+num(v.used)+'</b>',num(v.cached)];
 const totals=(name,all)=>table([name,'回合','完整 / 部分 / 缺失','非缓存输入','输出','非缓存 token','缓存 token'],
  all.map(([label,rows])=>[label,...cost(sum(rows))]));
 function split(items,get){
  const groups=new Map();
  for(const item of items){const k=get(item);if(!groups.has(k))groups.set(k,[]);groups.get(k).push(item)}
  return [...groups];
 }
 const details=(id,title,body)=>'<details data-log="effort-'+esc(id)+'"><summary>'+esc(title)+'</summary>'+body+'</details>';
 const single=i=>link('agent',i.ordinal?'第 '+i.ordinal+' 次':'单次下达',jobPath(i.j),'strong')+small(date(i.j.created_at));
 function ledger(items){
  return table(['回合与凭据','节点 / 宿主模型','状态','计量','非缓存输入','输出','非缓存 token','缓存 token'],items.map(i=>{
   const v=window.EffortSums.sum([i]);return [single(i),esc(i.role+(i.node?' · '+i.node.toUpperCase():''))+small(model(i.model)),pill(Board.jobsStage(i.j)),
    v.complete?'完整':v.partial?'快照 · 另列':'缺失',...cost(v).slice(2)];
  }));
 }
 function panel(rows,efforts){
  if(!window.EffortMatch||!window.EffortSums)return '';
  const {items,extra,pairs,flows}=analyse(rows,efforts);
  const v=sum(items),more=sum(extra);
  const title=i=>{
   const flow=flows.get(i.flow),task=flow?.scope?.task_id||flow?.f.task_id||i.j.task_id;
   return task+' · '+(flow?.scope?.owner?i.project+' / '+flow.f.task_id:project(i.project)?.name||i.project);
  };
  const sections=split(items,i=>i.category).map(([k,list])=>[esc(k),list]);
  const breakdown=totals('回合归属',[...sections,['<b>合计</b>',items]]);
  const groups=split(items,i=>JSON.stringify([i.project,i.flow||i.j.task_id])).reverse()
   .sort((a,b)=>Number(b[1].some(i=>i.ordinal>1))-Number(a[1].some(i=>i.ordinal>1)));
  const audits=groups.map(([key,list])=>{
   const i=list[0],v=sum(list);
   const status=v.missing||v.partial?' · 待核实':'';
   return details('task-'+i.id,title(i)+' · '+list.length+' 回合 · 非缓存 '+num(v.used)+' · 缓存 '+num(v.cached)+status,
    (i.flow?link('home','查看协作和验收',{p:i.project,flow:i.flow,section:'collaboration'},'strong','agents'):'')+
    (flows.get(i.flow)?.scope?.owner?'　'+link('task','查看所属计划 · 关联 #'+flows.get(i.flow).scope.id,{p:flows.get(i.flow).scope.owner,t:flows.get(i.flow).scope.task_id},'strong'):'')+ledger(list));
  }).join('');
  const comparison=pairs.sort((a,b)=>sum(b.more).used-sum(a.more).used).map(g=>{
   const a=g.first,b=sum(g.more),first=sum([a]);
   return [link('home',title(a),{p:a.project,section:'collaboration',flow:a.flow,pick:a.node,inspect:1},'strong'),
    esc(a.node==='review'?'独立验收':'分支 '+a.node.toUpperCase())+small(model(a.model)),num(first.used),
    num(g.more.length),num(b.used),num(b.cached),[a,...g.more].map(i=>link('agent','第 '+i.ordinal+' 次',jobPath(i.j),'strong')).join('　')];
  });
  const ratio=v.used>0&&more.used!=null?' · 占完整非缓存的 '+(100*more.used/v.used).toFixed(1)+'%':'';
  const compare=comparison.length?table(['协作与分支','节点 / 模型','首次非缓存','追加回合','追加非缓存','追加缓存','回执'],comparison):
   empty('当前没有计量完整、同节点且模型一致的多轮记录。');
  const action=extra.length?details('compare','可对照的节点 · '+num(comparison.length)+' 组',
    '<p>按追加非缓存用量从高到低。只对照同一项目、协作、节点、宿主模型且回执和计量完整的组。中断和在途快照只在回合明细展示。</p>'+compare):'';
  const label=extra.length?'节点追加 '+num(extra.length)+' 回合 · 非缓存 '+num(more.used)+' · 缓存 '+num(more.cached)+ratio:'没有节点追加回合';
  return '<section id="repeat-cost">'+box('首轮与追加用量',
   '<div class="effort-note"><strong>'+esc(label)+'</strong>'+small('同一节点从第 2 次起算追加。不同并行分支分别从首次算起。追加包含修订、恢复和重验，不能直接折算成可节省的 token。仅完整计量进入下方合计。')+'</div>'+
   breakdown+action+details('tasks','逐任务核对 · '+groups.length+' 项，含分支、模型和原始回执',audits))+'</section>';
 }
 return {panel,analyse,links,ranges};
})();
