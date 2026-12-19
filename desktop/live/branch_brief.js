'use strict';
// Read one workflow at a time. Keep the host's accounting gaps intact.
const BranchBrief=(()=>{
 const order=['plan','a','b','c','d','review'];
 const label=k=>k==='plan'?'规划':k==='review'?'验收':'分支 '+k.toUpperCase();
 const names=ks=>ks.map(label).join('、')||'无';
 function rows(f){
  return order.filter(k=>f.nodes[k]).map(key=>{
   const node=f.nodes[key],u=node.usage?.known||node.usage;
   return {key,stage:Board.stage(f,key),depends:node.depends,used:u?.used??null,cached:u?.cached??null,missing:node.usage?.missing||0};
  });
 }
 function detail(f,key){
  const r=BranchSummary.build(rows(f)).find(v=>v.key===key);
  return '<div class="branch-route"><strong>第 '+(r.depth+1)+' 层 · '+label(key)+'</strong><span>上游 '+names(r.before)+'　下游 '+names(r.after)+'</span>'+
   (f.nodes[key].jobs.length?'<span>分支累计 · '+esc(r.tokens)+'</span>':'<span>尚未派发</span>')+'</div>';
 }
 function mode(f){
  const levels=BranchSummary.build(rows(f)).map(r=>r.depth);
  return Math.max(...levels)===2?' team-parallel':'';
 }
 function pulse(f){
  if(!f)return '';
  const r=BranchFocus.pick(rows(f)),k=r.first;
  const prompt=k&&waiting(f.project_id,f.nodes[k].task_id).some(r=>r.kind==='host.prompt');
  const explain=({approval:prompt?'待本人核对':'待登记回执',blocked:'需核对',decision:'待处理'})[r.group];
  const issue=r.attention.length||['blocked','confirm','decision','integrating'].includes(f.phase)||f.restart;
  const targetKey=r.attention.length?k:f.blocked_key||(f.phase==='confirm'?'plan':'review');
  const active=!Board.ended(f);
  const reason=active&&(f.reason||f.restart&&'服务中断，先核对已发回合');
  const key=f.nodes[targetKey]?targetKey:'plan';
  return '<div class="branch-pulse'+(issue?' needs':'')+'"><span class="branch-phase">'+esc(Board.phase(f))+'</span>'+
   (issue?b('branch',label(key)+' · '+(explain||'查看情况')+(r.attention.length>1?'（共 '+r.attention.length+' 项）':''),'right','plain',{k:key}):
    '<span>'+(active?r.running+' 进行中 · '+r.queued+' 等待':'无待处理分支')+'</span>')+
   (reason?'<span class="branch-reason">'+esc(reason)+'</span>':'')+'</div>';
 }
 return {mode,pulse,detail};
})();
