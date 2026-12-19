'use strict';
const ReceiptDesk=(()=>{
 const event=id=>db.events.find(e=>e.id===id);
 const reviewed=e=>e.kind==='roadmap.verified'&&e.evidence?.type==='roadmap.verified.v1'&&e.source===e.task_id+' · 主控核实';
 const catalogued=e=>e.kind==='quality.version'&&e.evidence?.type==='quality.version.v1'&&e.source==='本机质量核对 · 验收版本';
 const receipts=()=>db.events.filter(e=>e.kind==='goal.delivered'&&Board.get(e.evidence?.workflow)?.autonomy?.delivery===e.id);
 const href=(e,label='交付 #'+e.id,style='button')=>link('receipt',label,{p:e.project_id,id:e.id},style,'checked');
 function chain(e){
  const v=e.evidence;
  const links=db.events.filter(row=>reviewed(row)||catalogued(row)).map(row=>({
   id:row.id,project:row.project_id,workflow:row.evidence.workflow,task:row.task_id,kind:reviewed(row)?'review':'version',
   sha256:row.evidence.sha256||'',ref:row.evidence.receipt
  }));
  const connected=DeliveryLink.resolve({id:e.id,project:e.project_id,workflow:v.workflow,sha256:v.sha256},links);
  return {review:event(connected.review),version:event(connected.version),ambiguous:connected.ambiguous};
 }
 function find(id,p){
  if(!/^[1-9]\d{0,14}$/.test(id))return;
  const n=Number(id),e=event(n);
  if(!e||p&&e.project_id!==p)return;
  let goal=e;
  if(catalogued(goal))goal=event(goal.evidence.receipt);
  if(goal&&reviewed(goal))goal=event(goal.evidence.receipt);
  if(!goal||!receipts().includes(goal))return;
  const {review,version}=chain(goal);
  if([goal,review,version].includes(e))return goal;
 }
 function open(v){
  const [page,raw]=String(v.entry||'').split('?');
  if(!['home','plan','project','projects','memory','quality','usage','local','tasks','search','approvals','git','receipt'].includes(page))return '';
  const params=Object.fromEntries(new URLSearchParams(raw));
  return link(page,'打开使用入口',params,'button primary','right');
 }
 function branch(e,key,label){
  return link('home',label,{section:'collaboration',p:e.project_id,flow:e.evidence.workflow,pick:key,inspect:1},'button','agents');
 }
 function evidence(e){
  const f=Board.get(e.evidence.workflow),v=e.evidence,a=f?.autonomy;
  if(f?.project_id!==e.project_id||e.task_id!==f.task_id||a.state!=='delivered'||f.phase!=='accepted'||
     !f.development?.integration?.verified||f.development.integration.sha256!==v.sha256||
     f.nodes.review?.jobs.at(-1)!==v.review||!Object.keys(f.branches).every(k=>f.review?.[k]?.verdict==='pass')||
     JSON.stringify(v.files)!==JSON.stringify(f.development.integration.files)||JSON.stringify(v.checks)!==JSON.stringify(a.checks))return;
  const rows=DeliveryCoverage.inspect(v.files,v.checks);
  if(!rows.length||rows.some(r=>r.state!=='verified'||!Object.hasOwn(f.branches,r.branch)))return;
  return {rows,f};
 }
 const files=(e,rows)=>[...rows].sort((a,b)=>a.branch.localeCompare(b.branch)).map(r=>{
  const check=e.evidence.checks.find(c=>c.path===r.path);
  return '<div class="sent-file">'+branch(e,r.branch,'分支 '+r.branch.toUpperCase())+
   '<div><b>'+esc(r.path)+'</b>'+small(check.check+' · 交付摘要一致')+'</div>'+
   '<details data-log="sent-'+e.id+'-'+esc(r.path)+'"><summary>SHA-256</summary><code>'+esc(check.sha256)+'</code></details></div>';
 }).join('');
 function page(){
  const e=find(q.id,q.p);
  const back=link('home','交付列表',{p:q.p,section:'delivery'},'button','list');
  if(!e)return title('未找到对应交付','请核对项目范围、交付编号或验收编号。',back);
  const v=e.evidence,p=e.project_id,{review,version,ambiguous}=chain(e),proof=evidence(e);
  const t=task(p,review?.task_id)||task(p,e.task_id);
  const head=title('交付 #'+e.id,project(p).name+' · '+t.id+' · '+t.title,back+link('task','查看任务',loc(t),'button','tasks')+
   (proof&&review&&!ambiguous?open(review.evidence):''));
  if(!proof)return head+box('当前证据不足',empty('分支验收、文件清单或集成摘要无法相互核对。请打开原任务，不会切换到其他版本。'));
  const {rows,f}=proof;
  const tests=version?.evidence.tests||[],prior=review?.evidence.tests||[];
  const matched=!!version&&tests.length===prior.length&&tests.every((v,i)=>v.name===prior[i]);
  const success=tests.filter(t=>t.exit===0).length;
  const quality=version?link('quality','核对版本 #'+version.id,{p,v:version.id},'button','shield'):'';
  const verify=review?box('主控验收 #'+review.id,'<p>'+esc(review.evidence.summary)+'</p>'+
    small('范围与限制 · '+review.evidence.limits)+small('验收于 '+date(review.recorded_at))+
    (version?matched?'<details data-log="checks-'+e.id+'"><summary>原检查 · '+success+' / '+tests.length+' 通过</summary>'+
      '<div class="quality-checks">'+tests.map(test=>pill(test.exit===0?'accepted':'unknown',test.name+' · '+(test.exit===0?'通过':'待核对'))).join('')+'</div></details>':
      '<p role="alert">版本检查清单与原验收不符，请核对版本。</p>':''),quality):'';
  return head+'<section class="receipt-view" data-receipt="'+e.id+'">'+
   '<div class="receipt-facts"><div>分支成果<b>'+rows.length+' 个文件</b></div>'+
   '<div>整版变更<b id="receipt-count">'+(version?'核对中':'未登记')+'</b></div>'+
   '<div>原检查<b>'+(matched?tests.length+' 项':'未核实')+'</b></div><div>主控验收<b>'+(review?'#'+review.id:'未登记')+'</b></div></div>'+
   (ambiguous?'<p role="alert">存在重复关联，已停在最后一条可核实的记录。</p>':'')+
   verify+
   box('分支交付与独立验收','<p>'+esc(v.summary)+'</p>'+files(e,rows)+
    '<details data-log="integration-'+e.id+'"><summary>集成指纹与用量</summary>'+
    '<p>'+esc(e.task_id+' · 交付于 '+date(e.observed_at)+' · '+usageLine(v.usage))+'</p><code>'+esc(v.sha256)+'</code></details>',
    link('task','执行单',pathOf(e),'button','tasks')+branch(e,'review','独立验收')+link('home','分支图',{p,flow:f.id,section:'collaboration'},'button','agents'))+
   (version?'<div id="receipt-version" data-version="'+version.id+'" aria-live="polite">'+empty('正在核对版本…')+'</div>':
    empty('此记录没有关联的完整验收版本，可查看执行任务和分支成果。'))+
   '<p class="receipt-local">此处记录本机交付。Git 提交和推送分别确认，各自核对。　'+link('git','查看项目仓库',{p,id:e.id},'button','right')+(p===db.execution?' '+link('git','查看本次变更',ChangeDesk.scope(p,e.id),'button','list'):'')+'</p></section>';
 }
 async function sync(){
  const node=$('#receipt-version'),count=$('#receipt-count');
  if(!node||!count)return;
  const version=Number(node.dataset.version);
  const saved=node.closest('.receipt-view').dataset.receipt;
  const proof=event(Number(saved)),record=event(version);
  try{
   if(offline)throw Error('当前离线，保留原回执。');
   const res=await fetch('/api/quality?event='+version,{headers:{'X-Continuum':db.nonce},signal:AbortSignal.timeout(15000)});
   const result=await res.json();
   if(!node.isConnected)return;
   if(!res.ok||result.event!==version||!result.reviewed||!result.verified||!result.backup||!Array.isArray(result.files))throw Error('版本、备份或验收未通过回读。');
   const list=result.files,changed=list.filter(v=>v.after!==v.current);
   const ok=proof.evidence.files.every(f=>list.some(v=>'desktop/live/'+v.path===f.path&&f.after===v.after));
   if(!ok)throw Error('分支文件未全部对应版本摘要。');
   count.textContent=list.length+' 个文件';
   const current=document.createElement('small');
   current.textContent=changed.length?changed.length+' 个后续变化或待核对':'当前文件一致';
   current.className=changed.length?'receipt-change':'';
   count.after(current);
   const key='receipt-version-'+version;
   const opened=node.querySelector('details')?.open||history.state?.snapshot?.logs?.includes(key);
   node.innerHTML=box('验收版本 #'+version,'<p>本次整版共变更 '+list.length+' 个文件，包含上述分支成果。'+
    (changed.length?'其中 '+changed.length+' 个在交付后又有变化或无法回读。':'当前回读与该版一致。')+'</p>'+
    small('当前核对时间 '+date(result.captured)+' · 原检查保留当时结果，未重新运行。')+
    '<details data-log="receipt-version-'+version+'"><summary>查看整版文件清单</summary>'+
    '<ul>'+list.map(v=>'<li>'+esc(v.path)+' · '+(v.current===v.after?'一致':v.current?'已变化':'当前无法回读')+'</li>').join('')+'</ul></details>',
    link('quality','版本详情',{p:record.project_id,v:version},'button','right'));
   if(opened)node.querySelector('details').open=true;
  }catch(err){
   count.textContent='待核实';
   node.innerHTML=box('无法核对当前版本',empty(err.message+' 请重新读取后核对。'));
  }
 }
 function forTask(t){
  const ids=TaskTree.ids(t),match=receipts().findLast(e=>e.project_id===t.project_id&&ids.includes(e.task_id));
  return match?href(match):'';
 }
 return {page,sync,find,receipts,href,chain,forTask};
})();
