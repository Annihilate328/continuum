'use strict';
// History entries own their filters, scroll anchor and keyboard focus. No session storage.
const Navigation=(()=>{
 let last='',restoring=false;
 const state=()=>history.state?.continuum===1?history.state:{continuum:1};
 const key=el=>{
  if(!el)return '';
  if(el.id)return '#'+el.id;
  if(el.dataset.historyPage)return 'page:'+el.dataset.historyPage;
  if(el.dataset.node)return 'node:'+el.closest('#collaboration')?.querySelector('select[name=flow]')?.value+':'+el.dataset.node;
  if(el.dataset.intent)return 'intent:'+el.dataset.intent;
  if(el.dataset.homeKey)return 'home:'+el.dataset.homeKey;
  if(el.localName==='summary'&&el.parentElement?.dataset.log)return 'summary:'+el.parentElement.dataset.log;
  if(el.matches('a[href]'))return el.getAttribute('href');
  if(el.dataset.op)return el.dataset.op+':'+(el.dataset.args||el.dataset.p||'');
  if(el.name)return el.localName+':'+el.name;
  return '';
 };
 const controls=()=>[...document.querySelectorAll('a[href],button,select,input,textarea,summary')];
 function point(el){
  const id=key(el);
  if(!id)return null;
  return {id,ordinal:controls().filter(v=>key(v)===id).indexOf(el),
          top:el.getBoundingClientRect().top};
 }
 function locate(marker){
  if(!marker)return null;
  const options=controls().filter(v=>key(v)===marker.id);
  return options[marker.ordinal]||options[0];
 }
 function snapshot(el){
  return {y:scrollY,menus:CompactAccess.remember(),point:point(el),logs:[...document.querySelectorAll('details[open][data-log]')].map(d=>d.dataset.log),
   report:document.querySelector('#report[open]')?.dataset.claim,
   reportY:document.querySelector('#report-body')?.scrollTop||0,
   table:[...document.querySelectorAll('.table')].map(t=>t.scrollLeft),
   panel:document.querySelector('#inspector .inspect-body')?.scrollTop||0,
   tabs:document.querySelector('.overview-nav')?.scrollLeft||0,
   board:document.querySelector('.team')?.scrollTop||0};
 }
 function save(el){
  history.replaceState({...state(),snapshot:snapshot(el)},'',location.href);
 }
 function restore(snap){
  if(!snap)return;
  CompactAccess.restore(snap.menus);
  for(const d of document.querySelectorAll('details[data-log]'))d.open=snap.logs?.includes(d.dataset.log);
  document.querySelectorAll('.table').forEach((v,i)=>{v.scrollLeft=snap.table?.[i]||0});
  const panel=document.querySelector('#inspector .inspect-body');
  if(panel)panel.scrollTop=snap.panel||0;
  const nav=document.querySelector('.overview-nav');
  if(nav)nav.scrollLeft=snap.tabs||0;
  const board=document.querySelector('.team');
  if(board)board.scrollTop=snap.board||0;
  const anchor=locate(snap.point);
  const adjust=anchor&&!anchor.closest('dialog,aside,header,.team.big')&&anchor.getClientRects().length;
  const y=adjust?scrollY+anchor.getBoundingClientRect().top-snap.point.top:snap.y;
  window.scrollTo(0,Math.max(0,y));
  anchor?.focus({preventScroll:true});
  if(snap.report&&['home','task'].includes(route)){
   showReport(Number(snap.report)).then(()=>{
    if(!$('#report').open||$('#report').dataset.claim!==snap.report)return;
    $('#report-body').scrollTop=snap.reportY;
    locate(snap.point)?.focus({preventScroll:true});
   });
  }
 }
 function parse(){
  const hash=location.hash.slice(1),i=hash.indexOf('?');
  if(/^[1-9]\d{0,14}$/.test(hash)){
   route='receipt';q={id:hash};const e=db&&ReceiptDesk.find(hash);
   if(e)q.p=e.project_id;
   history.replaceState(state(),'',target(route,q));last=location.hash;return;
  }
  route=(i===-1?hash:hash.slice(0,i))||'home';
  const params=new URLSearchParams(i===-1?'':hash.slice(i+1));
  q=Object.fromEntries(params);
  if(params.has('')||params.getAll('text').length>1){
   delete q[''];history.replaceState(state(),'',target(route,q));
  }
  if(route==='schedule'){
   route='home';q.section=q.qp?'queue':'dispatch';
   history.replaceState(state(),'',target('home',q));
  }
  last=location.hash;
 }
 function section(){
  if(q.inspect||q.big)return;
  if(WorkHistory.focus())return;
  if(route==='task'&&q.section)document.querySelector('#task-details')?.scrollIntoView();
  if(route==='home'&&['collaboration','network','dispatch','delivery','queue','activity','run-record','run-watch'].includes(q.section)){
   const block=document.getElementById(q.section);
   if(block){
    if(block.id==='run-record'){
     if(block.dataset.workflow!==q.flow)return;
     block.open=true;
    }
    document.querySelector('.overview-nav [aria-current]')?.scrollIntoView({block:'nearest',inline:'nearest'});
    document.documentElement.style.setProperty('--tool-height',document.querySelector('.workspace>header').offsetHeight+'px');
    const located=block.id==='delivery'&&block.querySelector('[data-located]');
    if(located){
     located.scrollIntoView({block:'center'});located.focus({preventScroll:true});return;
    }
    block.tabIndex=-1;block.scrollIntoView({block:'start'});
    (block.id==='run-record'?block.querySelector('summary'):block).focus({preventScroll:true});
   }
  }
 }
 function load(back=false){
  if($('dialog').open)$('dialog').close();
  if($('#report')?.open)$('#report').close();
  $('#alert').textContent='';
  $('#alert').className='';
  parse();
  const snap=back?state().snapshot:null;
  restoring=!!snap;
  render(true);
  if(!snap){
   window.scrollTo(0,0);
   section();
  }
  else if(db)restore(snap);
  restoring=false;
 }
 function pageName(){
  if(route==='git'&&q.view==='push')return '核对推送';
  if(route==='git'&&q.view==='changes')return '审查变更';
  if(route==='home'&&q.section){
   const sections={collaboration:'谁在做什么',activity:'最近分工',delivery:'交付与验收',network:'跨任务对比','run-watch':'长任务','run-record':'任务记录',dispatch:'项目调度',queue:'排队与放行'};
   if(Object.hasOwn(sections,q.section))return sections[q.section];
  }
  return names[route];
 }
 function go(hash,el=document.activeElement){
  if(typeof hash!=='string'||!/^#[a-z]+(\?|$)/.test(hash))return;
  if(location.hash===hash){
   if(route==='home'){if(q.section)section();else window.scrollTo(0,0)}
   return;
  }
  const from={page:route,label:pageName()||'上一页',hash:location.hash};
  if(q.inspect==='1')from.label='分支详情';
  else if(route==='agent')from.label='分工记录';
  else if(route==='plan')from.label=q.view==='board'?'看板':'计划';
  else if(route==='task'&&hash.startsWith('#task?'))from.label=q.t||'原任务';
  else if(route==='usage'&&hash.startsWith('#usage?'))from.label=q.view==='analysis'?'趋势与效率':'用量明细';
  else if(route==='quality'&&hash.startsWith('#quality?'))from.label=document.querySelector('.quality-picker [aria-current] strong')?.textContent||'上个项目';
  const prev=state();
  save(el);
  const next={continuum:1,from};
  if((route==='receipt'||route==='home')&&hash.startsWith('#home?')&&new URLSearchParams(hash.split('?')[1]).get('inspect')==='1')next.layer='branch';
  if(route==='agents'&&hash.startsWith('#agent?'))next.listSteps=1;
  if(route==='agent'&&hash.startsWith('#task?')&&prev.listSteps===1)next.listSteps=2;
  history.pushState(next,'',hash);
  load();
 }
 function replace(params,focus){
  const snap=snapshot(document.activeElement);
  history.replaceState({...state(),snapshot:snap},'',target(route,params));
  parse();
  render();
  if(focus)document.querySelector(focus)?.focus({preventScroll:true});
 }
 function showFlow(flow){
  const {id:flowId,project_id:p,task_id:t}=flow;
  if(route==='home'){
   replace({p,flow:flowId,layout:q.layout,section:'collaboration'});
   section();
  }else if(route==='task'&&q.p===p&&q.t===t)replace({p,t,flow:flowId});
  else go(target('task',{p,t,flow:flowId}));
 }
 function branch(f,k){
  const params={...q,flow:f.id,pick:k,inspect:'1',versions:null};
  // A model receipt can open the same branch from home, project or task.
  // Save the exact opener and expanded evidence before entering the modal.
  const receipt=document.activeElement?.matches('.team-switch');
  if(q.inspect==='1'||(route!=='home'&&!receipt))return replace(params);
  save(document.activeElement);
  history.pushState({continuum:1,layer:'branch',from:state().from},'',target(route,params));
  parse();render();
 }
 function leaveBranch(flow){
  if(q.inspect==='1'&&state().layer==='branch')return history.back();
  replace({...q,flow,inspect:null},'[data-node="'+(q.pick||'plan')+'"]');
 }
 function crumbs(){
  const p=project(q.p),t=task(q.p,q.t);
  const previous=state().from;
  const back=previous?b('nav.back','返回'+previous.label,'arrow','backlink'):'';
  const parts=[];
  if(route!=='home')parts.push(link('home','总览台',{p:p?.id}));
  if(route==='agents'||route==='home'&&RouteOwner.of(route,q.section)==='tasks')parts.push(link('tasks','任务列表',{p:p?.id}));
  if(['project','agent','task','receipt','git'].includes(route)&&p){
   parts.push(link('projects','项目中心'));
   if(route!=='project')parts.push(link('project',p.name,{p:p.id}));
   if(route==='agent'&&t)parts.push(link('task',t.id,loc(t)));
  }
  parts.push('<span aria-current="page">'+esc(route==='project'&&p?p.name:route==='task'&&t?t.id:pageName()||'未找到')+'</span>');
  return back+'<span class="path">'+parts.join(icon('right',13))+'</span>';
 }
 function start(){
  history.scrollRestoration='manual';
  window.addEventListener('popstate',()=>load(true));
  window.addEventListener('hashchange',()=>{if(last!==location.hash)load(true)});
  window.addEventListener('pagehide',()=>{if(!restoring&&db)save(document.activeElement)});
  document.addEventListener('click',e=>{
   if(e.defaultPrevented||e.button||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;
   const anchor=e.target.closest('a[href^="#"]');
   if(!anchor||anchor.target||anchor.hasAttribute('download'))return;
   e.preventDefault();
   if(route==='usage'&&q.view==='analysis'&&anchor.closest('.insights,.insight-scope')&&anchor.hash.startsWith('#usage?')){
    const next=Object.fromEntries(new URLSearchParams(anchor.hash.split('?')[1]));
    if(next.view==='analysis'){
     const area=document.querySelector('.trend-bars'),left=area?.scrollLeft||0;
     const index=anchor.classList.contains('trend-bar')?[...area.children].indexOf(anchor):-1;
     const group=anchor.closest('article');
     const nth=[...document.querySelectorAll('.insights article')].indexOf(group);
     const key=point(anchor),scope=!!anchor.closest('.insight-scope');
     replace(next);
     const bars=document.querySelector('.trend-bars');
     if(bars&&!scope)bars.scrollLeft=left;
     const dest=(index>=0&&bars?bars.children[index]:locate(key))||document.querySelectorAll('.insights article')[nth]?.querySelector('a.primary');
     dest?.focus({preventScroll:true});
     if(index>=0)dest?.scrollIntoView({block:'nearest',inline:'nearest'});
     return;
    }
   }
   if(anchor.closest('.tabs')){
    const isTask=!!anchor.closest('.task-tabs');
    replace(Object.fromEntries(new URLSearchParams(anchor.hash.split('?')[1])));
    const selected=document.querySelector(isTask?'.task-tabs .selected':'.tabs:not(.task-tabs) .selected');
    if(isTask)document.querySelector('#task-details').scrollIntoView({block:'start'});
    (locate(point(anchor))||selected)?.focus({preventScroll:true});
    return;
   }
   go(anchor.getAttribute('href'),anchor);
  });
  load(true);
 }
 function ready(){
  if(state().snapshot)restore(state().snapshot);
  else section();
 }
 function origin(){
  return state().listSteps===2?b('nav.origin','返回原分工','agents','primary'):'';
 }
 function modalReturn(){
  return state().from?.page==='agent'?'<div class="modal-return">'+
   b('nav.back','返回分工记录','arrow','backlink')+origin()+'</div>':'';
 }
 return {start,go,replace,crumbs,origin,modalReturn,ready,point,locate,showFlow,branch,leaveBranch,
         back:()=>{if(state().from)history.back()},
         original:()=>{if(state().listSteps===2)history.go(-2)}};
})();
