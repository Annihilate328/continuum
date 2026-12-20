'use strict';
// A compact dependency chart per workflow. Absence of an edge between tasks is deliberate.
const Overview=(()=>{
 const role=k=>k==='plan'?'规划':k==='review'?'独立验收':'分支 '+k.toUpperCase();
 const address=(f,k)=>({section:'collaboration',p:ProjectScope.current(),flow:f.id,pick:k,inspect:k?'1':null});
 const caption=f=>window.DeliveryShelf?.ownerOf(f)?.id;
 function describe(f,attention){
  const p=f.project_id;
  const alias=caption(f),name=task(p,alias)?.title||task(p,f.task_id)?.title||f.task_id;
  const ids=new Set([f.task_id,...Object.values(f.nodes).map(n=>n.task_id)]);
  const agents=Object.entries(f.nodes).flatMap(([k,n])=>[role(k),n.title||'',model(n.model),n.model,n.task_id]);
  const stamp=Date.parse(f.updated_at);
  return {id:f.id,title:name,task:f.task_id,alias,project:p,agents:[...agents,alias||'',project(p).name],
   updated:Number.isFinite(stamp)?stamp:null,open:!Board.ended(f),
   attention:attention.some(a=>a.p===p&&ids.has(a.t)&&['danger','warn'].includes(a.level))};
 }
 function mini(f,k,links){
  const n=f.nodes[k],j=db.jobs.find(j=>j.request_id===n.jobs.at(-1)),stage=Board.stage(f,k);
  const amount=n.usage?.known||n.usage,host=j?.receipts?.thread;
  const caption=k==='plan'||k==='review'?role(k):k.toUpperCase()+' · '+n.title;
  const modelName=model(host?.model||n.model);
  const source=host?'宿主回执':'计划模型';
  const deps=links.filter(e=>e.to===k).map(e=>role(e.from)).join('、');
  return '<a href="'+esc(target('home',address(f,k)))+'" data-step-key="'+esc(k)+'" class="flow-mini state-'+esc(stage)+'" aria-haspopup="dialog">'+
   '<span class="mini-heading"><strong>'+esc(caption)+'</strong>'+pill(stage)+'</span>'+
   '<span>'+esc(modelName)+' · '+esc(host?.effort&&host.effort!=='high'?host.effort:'High')+' · '+source+'</span>'+
   '<span class="mini-meter"><b>'+money(amount?.used)+'</b>　缓存 '+num(amount?.cached)+(n.usage?.missing?' · 缺数':'')+'</span>'+
   '<span class="mini-deps">'+(deps?'依赖 '+esc(deps):'起点')+(j?' · '+clock(j.updated_at):'')+'</span></a>';
 }
 function lane(f,row){
  const graph=WorkflowEdges.build(Object.entries(f.nodes).map(([key,n])=>({key,depends:n.depends})));
  const args={p:f.project_id,t:row.alias||f.task_id};
  const title=(row.alias?row.alias+' · ':'')+row.title;
  const actions=ResultDesk.action(f)+link('home','协作详情',address(f),'button','agents')+
    link('usage','用量',{...args,group:'task',family:1},'button','usage')+
    (f.nodes.review?link('home',f.phase==='decision'?'处理验收':'验收记录',address(f,'review'),'button','checked'):'');
  const issues=Object.values(f.nodes).filter(n=>waiting(f.project_id,n.task_id).length);
  const pending=[...new Set(issues.map(n=>n.task_id))].map(t=>link('approvals','待审批 · '+t,{p:f.project_id,t,status:'waiting'},'button')).join('');
  const graphBody=graph.unresolved.length?'<p class="gate">依赖暂时无法核实 · '+esc(graph.unresolved.map(role).join('、'))+'</p>':
    '<div class="flow-steps depth-'+graph.layers.length+'"><svg aria-hidden="true" focusable="false">'+
      graph.edges.map(e=>'<path data-start="'+esc(e.from)+'" data-end="'+esc(e.to)+'"></path>').join('')+'</svg>'+
      graph.layers.map(layer=>'<div class="flow-layer">'+layer.map(k=>mini(f,k,graph.edges)).join('')+'</div>').join('')+'</div>';
  return '<article class="flow-lane" data-flow-id="'+esc(f.id)+'">'+line(
    link('task',title,{...args,flow:f.id},'strong')+' '+pill(row.open?'running':'ended',ResultDesk.label(f))+
     small(project(f.project_id).name+' · '+f.task_id+' · '+usageLine(f.usage)),pending+actions)+graphBody+'</article>';
 }
 function panel(){
  const pid=ProjectScope.current();
  const rows=db.flows.filter(f=>scoped(f,pid)).map(f=>describe(f,watch)),map=new Map(rows.map(r=>[r.id,r]));
  const scope=['open','attention','closed'].includes(q.ws)?q.ws:'any';
  const {ids,counts}=WorkflowIndex.select(rows,{project:pid||q.wp||'',query:q.wq||'',scope,picked:q.flow||''});
  const size=5,pages=Math.max(1,Math.ceil(ids.length/size));
  const page=Math.max(1,Math.min(pages,parseInt(q.pg,10)||1));
  const params={section:'network',p:pid,wp:q.wp||pid,wq:q.wq,ws:scope};
  const tabs=[['any','全部'],['open','进行中'],['attention','需关注'],['closed','已结束']].map(([k,name])=>
    link('home',name+' '+counts[k],{...params,ws:k},k===scope?'button primary':'button')).join('');
  const pager=pages>1?'<nav class="lane-pager" aria-label="协作列表翻页">'+(page>1?link('home','上一页',{...params,pg:page-1},'button'):'')+
   '<span>'+page+' / '+pages+'</span>'+(page<pages?link('home','下一页',{...params,pg:page+1},'button'):'')+'</nav>':'';
  const select=dropdown('wp',[['','全部项目'],...db.projects.map(p=>[p.id,p.name])],pid||q.wp);
  const tools='<form id="flow-filter"><label>项目'+select+'</label><label>搜任务、角色或模型<input type="search" name="wq" id="flow-search" maxlength="128" autocomplete="off" value="'+esc(q.wq||'')+'" placeholder="任务号、分支或模型"></label>'+
    '<button class="primary" type="submit">筛选</button>'+(q.wp||pid||q.wq||scope!=='any'?link('home','清除筛选',{section:'network'},'button'):'')+'</form>';
  const list=ids.slice((page-1)*size,page*size).map(id=>lane(Board.get(id),map.get(id))).join('');
  return '<section id="network" class="overview-region"><article>'+line('<h2>跨任务协作</h2>',link('agents','所有 Agent',{p:pid},'button','agents'))+
   tools+'<nav class="lane-tabs" aria-label="按协作状态筛选">'+tabs+'</nav></article>'+
   (list||box('没有匹配的协作','<p>已登记的任务可以在任务列表查看。发起协作后才能对比分支。</p>'+link('tasks','查看所有任务',{p:pid||q.wp},'button')))+pager+'</section>';
 }
 function focus(){
  const f=Board.chosen();
  if(!f)return RecordHelp.emptyBoard();
  const row=describe(f,watch),others=db.flows.filter(v=>scoped(v,ProjectScope.current())&&!Board.ended(v)&&v.id!==f.id);
  return '<div class="focus-lane brief-lane">'+BranchBrief.pulse(f)+
    '<div><b>'+esc((row.alias?row.alias+' · ':'')+row.title)+'</b>'+
     small(project(f.project_id).name+' · '+usageLine(f.usage))+'</div>'+
    '<div class="actions">'+(others.length?link('home','另有 '+others.length+' 项在进行',{p:ProjectScope.current(),wp:ProjectScope.current(),section:'network',ws:'open'},'strong'):'')+
    link('home','查看分支',{p:ProjectScope.current(),section:'collaboration',flow:f.id,layout:q.layout},'button see-branches','agents')+
    link('home','对比多项任务',{p:ProjectScope.current(),wp:ProjectScope.current(),section:'network'},'button','agents')+
    ResultDesk.action(f)+link('task','任务详情',{p:f.project_id,t:row.alias||f.task_id,flow:f.id},'button','right')+'</div></div>';
 }
 let watch=[];
 function section(){
  watch=Attention.read(db);
  return q.section==='network'?panel():focus();
 }
 function connect(){
  for(const graph of document.querySelectorAll('.flow-steps')){
   const box=graph.querySelector('svg').getBoundingClientRect();
   if(!box.width||!box.height)continue;
   const level=k=>[...graph.querySelectorAll('.flow-layer')].findIndex(v=>[...v.children].some(el=>el.dataset.stepKey===k));
   let upper=0,lower=0;
   for(const line of graph.querySelectorAll('path')){
    const nodes=[...graph.querySelectorAll('[data-step-key]')];
    const get=key=>nodes.find(n=>n.dataset.stepKey===key).getBoundingClientRect();
    const from=get(line.dataset.start),to=get(line.dataset.end);
    const x=from.right-box.left,y=from.top+from.height/2-box.top;
    const end=to.left-box.left,last=to.top+to.height/2-box.top;
    if(level(line.dataset.end)-level(line.dataset.start)>1){
     const up=y<=box.height/2,offset=up?upper++:lower++;
     const rail=up?7+offset*5:box.height-7-offset*5,corner=x+6+offset*4;
     const tx=to.left-box.left+to.width/2+(offset-1)*10,ty=(up?to.top:to.bottom)-box.top;
     line.setAttribute('class','long-edge');
     line.setAttribute('d','M'+x+','+y+' H'+corner+' V'+rail+' H'+tx+' V'+ty+(up?' m-4,-5 l4,5 4,-5':' m-4,5 l4,-5 4,5'));
     continue;
    }
    const mid=(x+end)/2;
    line.setAttribute('d','M'+x+','+y+' C'+mid+','+y+' '+mid+','+last+' '+end+','+last+' m-5,-4 l5,4 -5,4');
   }
  }
 }
 function sync(){
  const form=$('#flow-filter');
  if(!form)return;
  form.onsubmit=e=>{
   e.preventDefault();
   Navigation.go(target('home',{section:'network',p:form.elements.wp.value,wp:form.elements.wp.value,wq:form.elements.wq.value.trim(),ws:q.ws}));
  };
  form.elements.wp.onchange=()=>form.requestSubmit();
  connect();document.fonts.ready.then(connect);
 }
 window.addEventListener('resize',connect);
 return {section,sync,describe};
})();
