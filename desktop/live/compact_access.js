'use strict';
const CompactAccess=(()=>{
 const tiny=matchMedia('(max-width:1120px)');
 const narrow=matchMedia('(max-width:960px)');
 const expanded=id=>$(id)?.getAttribute('aria-expanded')==='true';
 function toggle(el,on){
  el?.setAttribute('aria-expanded',String(!!on));
 }
 function stage(f,k,rule,modelName,meta){
  const levels=RoleGuide.levels(f),i=levels.findIndex(row=>row.includes(k));
  const value=i>=0&&StageCopy.text(i+1,levels[i].length,f.nodes[k].depends.map(d=>RoleGuide.label(f,d)));
  if(!value)return '<span class="stage-compact">依赖关系待核对</span>';
  const title=RoleGuide.caption(f,k),role=RoleGuide.label(f,k);
  return '<span class="stage-compact"><span class="stage-heading"><b>'+esc(role)+'</b><span>'+esc(value.stage)+'</span>'+
   '<span class="node-state">'+esc(labels[rule]||rule)+'</span></span>'+
   '<span class="stage-meta"><span class="stage-needs">'+esc(value.needs)+'</span><span title="'+esc(meta)+'">'+esc(modelName)+'</span></span>'+
   (k==='review'||k==='plan'||role===title?'':'<span class="stage-title">'+esc(title)+'</span>')+'</span>';
 }
 function sections(pid,jumps,tab,f){
  const current=jumps.find(v=>v[0]===tab)?.[1]||'总览';
  const owner=f&&ResultDesk.owner(f);
  const context=owner?.id||f?.task_id||current;
  const action=f?(ResultDesk.action(f,'pin-action')||b('branch',f.phase==='confirm'?'检查计划':f.phase==='decision'?'核对结果':'查看进度','','pin-action',{k:f.phase==='confirm'||!f.nodes.review?'plan':f.blocked_key||'review'})):
   link('approvals','待办',{p:pid},'pin-action','inbox');
  const nav=jumps.map(([key,label,ic])=>'<a class="overview-jump" href="'+esc(target('home',{section:key,p:pid,wp:key==='network'?pid:null,flow:q.flow,layout:q.layout}))+'"'+
   (tab===key?' aria-current="page"':'')+'>'+icon(ic,17)+esc(label)+'</a>').join('');
  return '<nav class="overview-nav" aria-label="总览台分区">'+
   '<span class="pinned-work" title="'+esc(owner?.title||current)+'">'+esc(context)+'</span>'+action+
   '<button id="overview-more" type="button" aria-controls="workspace-sections" aria-expanded="false">更多分区'+icon('chevron',14)+'</button>'+
   '<div id="workspace-sections">'+nav+(GoalDesk.available()?'<button type="button" id="compose-now">'+icon('edit',15)+'写目标</button>':'')+'</div></nav>';
 }
 function menus(){
  return [['#overview-more','#workspace-sections',tiny],['#menu-toggle','#nav',narrow]];
 }
 function remember(){
  return {primary:expanded('#menu-toggle'),sections:expanded('#overview-more')};
 }
 function restore(s){
  toggle($('#menu-toggle'),narrow.matches&&s?.primary);
  toggle($('#overview-more'),tiny.matches&&s?.sections);
 }
 function fold(target){
  for(const [selector,panel] of menus()){
   const el=$(selector);
   if(!el||el.contains(target)||$(panel)?.contains(target))continue;
   toggle(el,false);
  }
 }
 function health(){
  const el=$('#health');
  if(!el?.classList.contains('online'))return;
  const text=el.textContent;
  if(!text.startsWith('服务在线 · '))return;
  el.setAttribute('aria-label',text+'，查看数据来源与时间');
  const stamp=document.createElement('span');stamp.className='bar-time';
  stamp.textContent=text.slice(4);el.replaceChildren('服务在线',stamp);
 }
 function keepVisible(el){
  if(!el?.isConnected||el.closest('dialog,aside,header,.overview-nav,.team.big')||!el.matches(':focus-visible'))return;
  const sticky=$('.workspace>header').getBoundingClientRect().bottom;
  const area=$('.overview-nav')?.getBoundingClientRect();
  const top=area&&area.top<=sticky+5?area.bottom:sticky;
  const r=el.getBoundingClientRect();
  if(r.top<top+3&&r.height<innerHeight-top-8)scrollBy(0,Math.floor(r.top-top-7));
 }
 document.addEventListener('focusin',e=>{
  if(!e.target.closest('dialog'))fold(e.target);
  requestAnimationFrame(()=>keepVisible(e.target));
 });
 document.addEventListener('click',e=>{
  const el=e.target.closest('#overview-more');
  if(el){toggle(el,!expanded('#overview-more'));return}
  if(!e.target.closest('a,dialog'))fold(e.target);
  if(e.target.closest('#compose-now'))toggle($('#overview-more'),false);
 });
 document.addEventListener('keydown',e=>{
  if(e.defaultPrevented||e.isComposing||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey||$('dialog[open]'))return;
  for(const [selector,panel,media] of menus()){
   const el=$(selector),group=$(panel);
   if(!media.matches||!el||!group||!el.contains(e.target)&&!group.contains(e.target))continue;
   if(!expanded(selector)&&!['ArrowDown','ArrowUp','Home','End'].includes(e.key))return;
   if(!expanded(selector))toggle(el,true);
   const items=[...group.querySelectorAll('a[href],summary,button:not(:disabled)')].filter(n=>n.getClientRects().length&&n.checkVisibility()&&!n.closest('details:not([open]) .nav-group'));
   const where=MenuStep.index(items.length,items.indexOf(e.target),e.key);
   if(where===null)return;
   e.preventDefault();e.stopImmediatePropagation();
   if(where<0){toggle(el,false);el.focus()}
   else items[where].focus();
   return;
  }
 },true);
 for(const [, ,media] of menus())media.addEventListener('change',()=>{
  const focus=document.activeElement;
  const sections=focus.closest('#overview-more,#workspace-sections');
  const primary=focus.closest('#menu-toggle,#nav');
  restore(null);
  if(sections)(tiny.matches?$('#overview-more'):$('#workspace-sections [aria-current]'))?.focus({preventScroll:true});
  if(primary)(narrow.matches?$('#menu-toggle'):$('#nav .selected')||$('#nav a'))?.focus({preventScroll:true});
 });
 // With large type, the list of permitted writes may be below the first screen.
 // The shortcut moves focus to that list. It never submits a form.
 const fields=document.querySelector('dialog #fields');
 const scope=document.createElement('button');
 scope.type='button';scope.id='jump-files';scope.hidden=true;
 scope.textContent='文件范围 ↓';
 scope.setAttribute('aria-label','查看本次允许修改的文件范围');
 scope.addEventListener('click',()=>{
  const writes=fields.querySelector('#goal-check>section');
  if(!writes)return;
  writes.tabIndex=-1;
  writes.focus({preventScroll:true});
  writes.scrollIntoView({block:'start',inline:'nearest'});
 });
 fields.closest('form').querySelector('footer').prepend(scope);
 const update=()=>{scope.hidden=!fields.querySelector('#goal-check')||fields.scrollHeight<=fields.clientHeight+1};
 new ResizeObserver(update).observe(fields);
 new MutationObserver(update).observe(fields,{childList:true});
 return {stage,sections,remember,restore,health};
})();
