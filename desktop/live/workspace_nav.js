'use strict';
const WorkspaceNav=(()=>{
 const pid=()=>project(q.p)?.id;
 const detail=()=>['dispatch','queue'].includes(q.section)&&route==='home'?q.section:route;
 function navigation(){
  const p=pid(),n=HomeDesk.actions(p).length;
  const owner=RouteOwner.of(route,q.section);
  const primary=[['home','总览','home',{p}],['projects','项目','folder',{}],['tasks','任务','tasks',{p}],['approvals','待办'+(n?' · '+n:''),'inbox',{p}]];
  const sections=[
   ['调度和用量',[['dispatch','项目调度','sliders'],['queue','排队与放行','timer'],['usage','用量统计','usage'],['watch','全局运行提醒','pulse']]],
   ['版本和维护',[['quality','质量与版本','shield'],['memory','项目记忆','database'],['local','本机维护','sliders']]]
  ];
  const tools=sections.map(([label,items])=>'<div class="nav-group" role="group" aria-label="'+label+'"><strong>'+label+'</strong>'+
   items.map(([key,title,ic])=>{
    const tab=['dispatch','queue'].includes(key),active=detail()===key;
    return link(tab?'home':key,title,tab?{section:key,p}:['watch','local'].includes(key)?{}:{p},active?'selected':'',ic);
   }).join('')+'</div>').join('');
  const inTools=sections.some(([,items])=>items.some(([key])=>key===detail()));
  const rail=primary.map(([key,label,ic,params])=>{
   const active=key===owner&&!inTools;
   return '<a data-space="'+key+'"'+(active?' class="selected" aria-current="page"':'')+' href="'+esc(target(key,params))+'">'+icon(ic,18)+esc(label)+'</a>';
  }).join('');
  return '<div class="nav-group nav-main" role="group" aria-label="常用">'+rail+'</div>'+
   '<details data-log="nav-tools"'+(inTools?' open':'')+'><summary>'+icon('sliders',17)+'更多工具'+icon('chevron',15)+'</summary>'+tools+'</details>';
 }
 function taskLinks(){
  const p=pid();
  return '<nav class="task-hub" aria-label="任务视图">'+
   [['tasks','任务列表','tasks'],['agents','分工记录','agents'],['home','交付与验收','checked']].map(([page,label,ic])=>
    link(page,label,page==='home'?{p,section:'delivery'}:{p},route===page?'selected':'',ic)).join('')+
   (p?link(route,'查看全部项目',{},'hub-all','folder'):'')+'</nav>';
 }
 function sync(){
  const el=$('#dispatch-stop');
  el.hidden=!db.projects.length||!(db.execution||db.jobs.length||db.global_hold.paused||db.templates?.some(t=>t.value));
  el.disabled=offline;
  el.title=offline?'连接中断，暂时无法控制派发':'选择范围，先查看影响再确认';
  el.innerHTML=icon(db.global_hold.paused?'play':'pause',16)+'<span>'+(db.global_hold.paused?'恢复派发':'暂停与恢复')+'</span>';
 }
 function controls(){
  const shown=$('.landing-card[data-work]')?.dataset.work||$('.team-select select')?.value;
  const item=task(q.p,q.t);
  const f=shown?Board.get(shown):item&&Board.tied(item);
  const p=project(pid()||(q.flow===f?.id?f?.project_id:null));
  const related=f&&p?.id===f.project_id&&(!item||item.flow_id===f.id||item.id===f.task_id||ResultDesk.owner(f)?.id===item.id);
  const t=item&&!Roadmap.assigned(item)?item:related?task(p.id,f.task_id):null;
  function row(kind,paused,subject,op,args){
   const impact=DispatchImpact.describe(kind,paused);
   args={...args,shownState:paused};
   return '<section data-impact="'+kind+'">'+line('<strong>'+esc(subject)+'</strong>'+small(paused?'此处已暂停':'此处未暂停'),
    b(op,impact.title,paused?'play':'pause','',args))+'<p>'+esc(impact.note)+'</p></section>';
  }
  const g=db.global_hold.paused;
  const root=row('global',g,'全部 '+db.projects.length+' 个项目','global',{});
  const single=p?row('project',p.status==='paused',p.name,'project.toggle',{p:p.id}):
   '<p>'+link('projects','选择项目',{},'strong')+' 后，可单独控制该项目。</p>';
  const scoped=t&&['paused','running'].includes(t.status)&&!Roadmap.assigned(t)?
   row('task',t.status==='paused',t.id,'status',{...loc(t),status:t.status==='paused'?'running':'paused'}):'';
  const paused=!!(f?.paused||f?.restart);
  const work=related&&Board.automatic(f)?row('flow',paused,'分工 · '+f.task_id,paused?'flow.resume':'flow.pause',{id:f.id,watch:true}):'';
  const next=related&&Board.ended(f)?'这组分工已结束，无需暂停。':item&&closed(item)?'当前任务已结案。':'打开进行中或已暂停的任务后，可单独控制该任务或分工。';
  const hint=!scoped&&!work?'<p>'+next+link('tasks','查看任务列表',{p:p?.id},'strong')+'</p>':'';
  openForm('暂停与恢复派发','<div class="dispatch-scope"><p>选择范围后还要确认。暂停不会中止在途回合或撤销授权。</p>'+root+single+scoped+work+hint+'</div>',null);
  const heading=$('dialog h2');
  heading.tabIndex=-1;heading.focus({preventScroll:true});
 }
 const bar=document.querySelector('.workspace>header');
 new ResizeObserver(()=>document.documentElement.style.setProperty('--tool-height',bar.offsetHeight+'px')).observe(bar);
 return {navigation,taskLinks,controls,sync};
})();
