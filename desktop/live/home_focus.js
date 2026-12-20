'use strict';
// Distinguish the project a draft belongs to from the scope of the work being observed.
const HomeFocus=(()=>{
 function choose(list,pinned){
  if(!window.HomeDirection)return list.find(f=>f.id===pinned)||list[0];
  const pending=waiting();
  const id=HomeDirection.pick(list.map(f=>({
   id:f.id,ended:['accepted','stopped'].includes(f.phase),
   permission:pending.some(r=>r.project_id===f.project_id&&
    (r.task_id===f.task_id||Object.values(f.nodes).some(n=>n.task_id===r.task_id))),
   blocked:!!(f.restart||f.paused||f.phase==='blocked'||f.phase==='integrating'),
   decision:['confirm','decision'].includes(f.phase),
   running:['planning','working','reviewing'].includes(f.phase)
  })),pinned||'');
  return list.find(f=>f.id===id);
 }
 function head(items){
  return '<div class="home-inbox">'+b('desk.inbox','待我处理 '+items.length,'inbox','primary')+'</div>';
 }
 function goGoal(){
  const el=$('#goal-input:not(:disabled)')||$('#goal-project');
  if(!el)return;
  $('#goal-panel').scrollIntoView({block:'center'});
  el.focus({preventScroll:true});
 }
 document.addEventListener('click',e=>{
  if(e.target.closest('#compose-now'))goGoal();
 });
 document.addEventListener('keydown',e=>{
  if(e.defaultPrevented||e.isComposing||e.altKey||e.ctrlKey||e.shiftKey||e.metaKey||!window.BranchKeys)return;
  const button=e.target.closest('#collaboration button[data-node]');
  if(!button||!['ArrowDown','ArrowUp','ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
  const graph=button.closest('.team-graph');
  if(!graph)return;
  const grid=graph.querySelector('.team-graph__layers');
  const mode=!grid?'list':getComputedStyle(grid).getPropertyValue('--across').trim()==='1'?'horizontal':'vertical';
  if(mode==='list'&&['ArrowLeft','ArrowRight'].includes(e.key))return;
  const keys=el=>[...el.querySelectorAll('button[data-node]')].map(v=>v.dataset.node);
  const layers=grid?[...grid.children].map(keys):[keys(graph)];
  // At phone width entire levels may stack, e.g. two independent authors.
  const narrow=grid&&mode==='vertical'&&[...grid.children].every(l=>getComputedStyle(l).flexDirection==='column');
  const key=BranchKeys.move(layers,button.dataset.node,e.key,narrow?'list':mode);
  const next=[...graph.querySelectorAll('button[data-node]')].find(el=>el.dataset.node===key);
  if(!next)return;
  e.preventDefault();
  next.focus({preventScroll:true});next.scrollIntoView({block:'nearest',inline:'nearest'});
 });
 return {choose,head,goGoal};
})();
