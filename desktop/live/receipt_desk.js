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
  if(window.DeliveryShelf&&DeliveryShelf.resolve(e))return e;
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
 function stage(f){
  const items=db.events.filter(e=>e.project_id===f.project_id&&e.evidence?.workflow===f.id);
  const one=kind=>items.findLast(e=>e.kind==='quality.'+kind&&e.evidence.type==='quality.'+kind+'.v1'&&
   e.source===(kind==='plan'?e.task_id+' · 主控核实':'本机质量核对 · 整版功能'));
  const plan=one('plan'),test=one('testing'),result=one('checked'),release=one('released');
  const approval=items.findLast(reviewed),version=items.findLast(catalogued);
  if(!plan)return {label:approval&&version?'历史交付 · 沿用原检查':'分支已集成 · 整版待测',legacy:!!(approval&&version)};
  const owner=DeliveryShelf.ownerOf(f),branch=f.development?.integration?.sha256;
  const belongs=e=>!!e&&owner?.id===plan.task_id&&e.task_id===plan.task_id&&e.evidence.plan===plan.id&&
    e.evidence.receipt===f.autonomy.delivery&&e.evidence.branch===branch&&e.evidence.sha256===test?.evidence.sha256;
  const current=belongs(test)&&belongs(result)&&result.evidence.start===test.id&&test.id<result.id;
  const checked=!!(current&&result.evidence.passed===true&&result.evidence.observed===test.evidence.sha256);
  const accepted=!!(checked&&approval?.task_id===plan.task_id&&approval.evidence.checks_event===result.id&&
    approval.evidence.sha256===branch&&approval.evidence.receipt===f.autonomy.delivery&&approval.evidence.build_sha256===test.evidence.sha256);
  const shipped=!!(accepted&&belongs(release)&&release.evidence.accepted===approval.id&&release.evidence.checked===result.id&&
    ResultProof.trail(f.autonomy.delivery,result.id,approval.id,release.id));
  return {plan,shipped,checked,accepted,release:shipped?release.id:null,checkId:checked?result.id:null,acceptedId:accepted?approval.id:null,
   label:shipped?'整版已交付':accepted?'整版已验收 · 待交付':checked?'功能通过 · 等主控验收':
   current?'整版检查未通过 · 需复验':test?'分支已集成 · 整版核验中':'分支已集成 · 整版待测'};
 }
 function panel(f){
  const a=stage(f);
  if(!a.plan){
   return box(a.label,a.legacy?small('该版只保留原验收与检查记录。请查看整版变更和原检查，不能据此认定当前工作区已通过。'):
     small('本回执只证明分支集成。请主控登记项目功能检查并核实当前版本，无需重新派发开发。'));
  }
  return '<div id="build-check" data-flow="'+esc(f.id)+'" aria-live="polite">'+
   box(a.label,small('正在核对整版指纹和实际检查记录…'))+'</div>';
 }
 async function compare(){
  const node=$('#build-check');
  if(!node)return;
  const f=Board.get(node.dataset.flow),status=stage(f);
  const original=history.state?.snapshot,previous=node.dataset.stage;
  const logs=previous?[...node.querySelectorAll('details[open]')].map(t=>t.dataset.log):original?.logs;
  const refresh='<button type="button" id="build-refresh">重新核对版本</button>';
  try{
   if(offline)throw Error('已离线，请连接后重试。');
   const response=await fetch('/api/checks?flow='+encodeURIComponent(f.id),
    {headers:{'X-Continuum':db.nonce},signal:AbortSignal.timeout(14000)});
   const result=await response.json();
   if(!node.isConnected)return;
   if(!response.ok||result.plan!==status.plan.id||result.receipt!==f.autonomy.delivery||
      result.revision!==f.revision||result.branch!==f.development.integration.sha256||
      !result.required.every(key=>Object.hasOwn(result.states,key)))throw Error(result.error||'记录已变化，请重新核对。');
   const stale=result.tested&&result.current!==result.tested;
   const running=!!result.start&&(!result.checked||result.checked<result.start);
   const label=stale?'当前版本有变化 · 需复验':result.delivered&&status.shipped?'整版已交付 #'+status.release:
    result.checked===status.checkId&&status.shipped?'历史交付 · 当前待核实':
    result.passed?(status.accepted?'整版已验收 · 待交付':'功能通过 · 等主控验收'):
    running?'正在核验整版':result.checked?'未通过整版检查 · 需复验':'分支已集成 · 整版待测';
   const headline=$('.result-intro[data-verified="true"] .result-lead h2');
   if(headline)headline.textContent=stale?'历史交付 · 当前版本需复验':
    result.delivered&&result.release===status.release?'本机交付 · 当前版本一致':'历史交付 · 当前待核实';
   const names={passed:'通过',missing:'缺少结果',stale:'版本不符',unknown:'退出状态未知',failed:'未通过'};
   const caption=JourneyView.caption;
   const journey=JourneyView.panel(f,result,stale,names);
   const checks=result.required.map(key=>pill(result.states[key]==='passed'?'accepted':'pending',
    caption(key)+' · '+(names[result.states[key]]||'结果待核对'))).join('');
   const records=db.events.filter(e=>e.kind==='quality.checked'&&e.project_id===f.project_id&&e.evidence?.workflow===f.id&&
    e.evidence.plan===result.plan&&e.source==='本机质量核对 · 整版功能').reverse();
   const historyRows=records.map(e=>{
    const row=e.evidence;
    return '<li>'+esc('#'+e.id+' · '+date(e.recorded_at)+' · '+(row.passed?'通过':'未通过')+' · 版本 '+row.sha256.slice(0,12))+
     small(row.required.map(key=>caption(key)+' '+(row.results.find(r=>r.name===key)?.exit??'未报')).join(' · '))+'</li>';
   }).join('');
   const note=result.delivered?'已核对本机版本与交付记录。':result.passed?'所有必测项已通过，主控核实后方可交付。':
     running&&!stale?'以下整版待测项将在本轮结束后一起更新。':
     '请主控在当前版本复跑必测项。只复验整版，已完成的开发分支不重派。';
   node.dataset.stage=result.delivered?'released':stale?'stale':result.passed?'checked':'pending';
   node.innerHTML=box(label,'<p>'+esc(note)+'</p>'+
    small('计划 #'+result.plan+' · '+result.required.length+' 项必测 · 当前源码及测试 '+result.count+' 份'+
     (result.checked?' · 结果 #'+result.checked:'')+(status.release?' · 原交付 #'+status.release:''))+
    journey+
    '<details data-log="release-matrix-'+esc(f.id)+'"><summary>版本指纹与独立验收</summary>'+
    small('当前整版 SHA-256')+'<code>'+esc(result.current)+'</code>'+small('检查时的整版 SHA-256')+
    '<code>'+esc(result.tested||'尚未开始')+'</code>'+
    (result.program_sha256?small('检查时的程序包 SHA-256')+'<code data-package-sha>'+esc(result.program_sha256)+'</code>':'')+
    small('测试 Agent · '+result.tester_model+' · '+result.tester)+
    small('独立验收 · '+result.reviewer_model+' · '+result.reviewer)+'</details>'+
    '<details data-log="all-required-'+esc(f.id)+'"><summary>查看全部必测项 · '+result.required.length+
     ' 项</summary><div class="quality-checks">'+checks+'</div></details>'+
    (historyRows?'<details data-log="quality-history-'+esc(f.id)+'"><summary>历次检查与退出码 · '+records.length+
     ' 次</summary><ol>'+historyRows+'</ol></details>':'')+
    small('重新核对只读取版本与结果，不会运行代码或启动 Agent。'),refresh);
  }catch(error){
   if(!node.isConnected)return;
   const headline=$('.result-intro[data-verified="true"] .result-lead h2');
   if(headline)headline.textContent='历史交付 · 当前待核实';
   node.innerHTML=box('整版待核实',small(error.message),refresh);
  }
  for(const item of node.querySelectorAll('details[data-log]'))item.open=!!logs?.includes(item.dataset.log);
  const again=node.querySelector('#build-refresh');
  if(document.activeElement===document.body){
   const marker=!previous&&original?.point;
   const anchor=marker&&Navigation.locate(marker);
   if(anchor&&node.contains(anchor)&&anchor.getClientRects().length){
    window.scrollBy(0,anchor.getBoundingClientRect().top-marker.top);
    anchor.focus({preventScroll:true});
   }else if(previous)again?.focus({preventScroll:true});
  }
  if(again)again.onclick=()=>{again.disabled=true;compare()};
 }
 function page(){
  const e=find(q.id,q.p);
  const back=link('home','交付列表',{p:q.p,section:'delivery'},'button','list');
  if(!e)return title('未找到对应交付','请核对项目范围、交付编号或验收编号。',back);
  const external=window.DeliveryShelf&&DeliveryShelf.resolve(e);
  if(external)return DeliveryShelf.page(external,back);
  const v=e.evidence,p=e.project_id,{review,version,ambiguous}=chain(e),proof=evidence(e);
  const t=task(p,review?.task_id)||(!ambiguous&&proof&&window.DeliveryShelf?.ownerOf(proof.f))||task(p,e.task_id);
  const head=title(t.title,project(p).name+' · '+t.id+' · 本机成果',back+link('task','查看任务',loc(t),'button','tasks'));
  if(!proof)return head+box('当前证据不足',empty('分支验收、文件清单或集成摘要无法相互核对。请打开原任务，不会切换到其他版本。'));
  const {rows,f}=proof;
  const tests=version?.evidence.tests||[],prior=review?.evidence.tests||[];
  const matched=!!version&&tests.length===prior.length&&tests.every((v,i)=>v.name===prior[i]);
  const success=tests.filter(t=>t.exit===0).length;
  const quality=version?link('quality','核对版本 #'+version.id,{p,v:version.id},'button','shield'):'';
  const verify=review?box('主控验收 #'+review.id,(window.DeliveryShelf?DeliveryShelf.references(review):'<p>'+esc(review.evidence.summary)+'</p>'+small('范围与限制 · '+review.evidence.limits))+small('验收于 '+date(review.recorded_at))+
    (version?matched?'<details data-log="checks-'+e.id+'"><summary>原检查 · '+success+' / '+tests.length+' 通过</summary>'+
      '<div class="quality-checks">'+tests.map(test=>pill(test.exit===0?'accepted':'unknown',JourneyView.caption(test.name)+' · '+(test.exit===0?'通过':'待核对'))).join('')+'</div></details>':
      '<p role="alert">版本检查清单与原验收不符，请核对版本。</p>':''),quality):'';
  return head+'<section class="receipt-view" data-receipt="'+e.id+'">'+
   ResultDesk.intro(e,f,review,version,ambiguous,open)+panel(f)+
   '<div class="receipt-facts"><div>分支成果<b>'+rows.length+' 个文件</b></div>'+
   '<div>整版变更<b id="receipt-count">'+(version?'核对中':'未登记')+'</b></div>'+
   '<div>原检查<b>'+(matched?tests.length+' 项':'未核实')+'</b></div><div>主控验收<b>'+(review?'#'+review.id:'未登记')+'</b></div></div>'+
   (ambiguous?'<p role="alert">存在重复关联，已停在最后一条可核实的记录。</p>':'')+
   verify+(window.DeliveryShelf&&!ambiguous?DeliveryShelf.mount(version):'')+
   box('分支交付与独立验收','<p>'+esc(v.summary)+'</p>'+files(e,rows)+
    '<details data-log="integration-'+e.id+'"><summary>集成指纹与用量</summary>'+
    '<p>'+esc(e.task_id+' · 交付于 '+date(e.observed_at)+' · '+usageLine(v.usage))+'</p><code>'+esc(v.sha256)+'</code></details>',
    link('task','执行单',pathOf(e),'button','tasks')+branch(e,'review','独立验收')+link('home','分支图',{p,flow:f.id,section:'collaboration'},'button','agents'))+
   (version?'<div id="receipt-version" data-version="'+version.id+'" aria-live="polite">'+empty('正在核对版本…')+'</div>':
    empty('此记录没有关联的完整验收版本，可查看执行任务和分支成果。'))+
   '<p class="receipt-local">此处记录本机交付。Git 提交和推送分别确认，各自核对。　'+link('git','查看项目仓库',{p,id:e.id},'button','right')+(p===db.execution?' '+link('git','查看本次变更',ChangeDesk.scope(p,e.id),'button','list'):'')+'</p></section>';
 }
 async function sync(){
  compare();
  window.DeliveryShelf?.sync();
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
   if($('.package-link'))DeliveryShelf.display($('.package-link'),result);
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
   if(node.isConnected&&$('.package-link'))DeliveryShelf.display($('.package-link'),null);
   count.textContent='待核实';
   node.innerHTML=box('无法核对当前版本',empty(err.message+' 请重新读取后核对。'));
  }
 }
 function forTask(t){
  return ResultDesk.forTask(t);
 }
 function browse(){
  if(!window.DeliveryShelf)return receipts();
  return DeliveryShelf.entries().map(x=>x.receipt).sort((a,b)=>a.id-b.id);
 }
 return {page,sync,find,receipts,browse,href,chain,forTask,stage};
})();
