'use strict';
// The local ledger binds receipts to a project, a task and an exact integration.
// Text in a review never grants filesystem access or supplies a URL.
window.DeliveryShelf=(()=>{
 const hex=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
 const same=(f,e)=>e.project_id===f.project_id&&e.task_id===f.task_id;
 const one=rows=>rows.length===1?rows[0]:null;
 const origin=e=>['本机管理台 · 协作决定','Continuum · 单次自动执行'].includes(e.source);
 function ownerOf(f){
  const assigned=one(db.events.filter(v=>v.kind==='roadmap.link'&&v.source===v.task_id+' · 主控核实'&&
    v.project_id===f.project_id&&v.evidence?.type==='roadmap.link.v1'&&v.evidence.workflow===f.id&&v.evidence.task===f.task_id));
  return assigned&&task(assigned.project_id,assigned.task_id);
 }
 function entries(){
  const integrated=db.events.filter(e=>e.kind==='flow.integrated'&&origin(e)&&e.evidence?.phase==='accepted');
  const auto=ReceiptDesk.receipts();
  const items=[];
  for(const f of db.flows){
   const h=f.development?.integration;
   if(f.phase!=='accepted'||!h?.verified||!hex(h.sha256)||!h.files?.length||
      !h.files.every(r=>r.path&&hex(r.after))||!Object.keys(f.branches).length||
      !Object.keys(f.branches).every(k=>f.review?.[k]?.verdict==='pass'))continue;
   const e=one(integrated.filter(r=>same(f,r)&&r.evidence.workflow===f.id));
   if(!e||e.evidence.revision>f.revision||!Number.isSafeInteger(e.evidence.revision))continue;
   const a=f.autonomy;
   const receipt=a?one(auto.filter(v=>v.id===a.delivery&&same(f,v)&&origin(v)&&
    v.evidence.workflow===f.id&&v.evidence.sha256===h.sha256)):e;
   if(!receipt||a&&!DeliveryDesk.collect(f).gate.delivered)continue;
   const t=task(f.project_id,f.task_id);
   if(!t)continue;
   const owner=ownerOf(f);
   items.push({f,h,t,e,owner,receipt,source:a?'自动':'人工',joint:[]});
  }
  for(const r of db.events){
   if(r.kind!=='delivery.verified'||r.source!=='控制台 · 交付并回读')continue;
   const v=r.evidence;
   const from=items.find(x=>x.f.id===v.sender&&x.h.sha256===v.source_sha);
   const to=items.find(x=>x.f.id===v.receiver&&x.h.sha256===v.checker_sha);
   if(!from||!to||from===to||!hex(v.sha256))continue;
   for(const x of [from,to])if(same(x.f,r))x.joint.push({event:r,other:x===from?to:from});
  }
  return items;
 }
 function rows(projectId=''){
  const items=entries(),input=[];
  for(const x of items){
   const common={p:x.e.project_id,t:x.e.task_id,version:x.e.id};
   input.push({...common,source:x.source,event:x.receipt.id});
   for(const j of x.joint)input.push({...common,source:'联合',event:j.event.id});
  }
  return DeliveryIndex.group(input,projectId).map(group=>({...group,...items.find(x=>x.e.id===group.version)}));
 }
 function list(p=''){
  const all=rows(p);
  const filter=['自动','人工','联合'].includes(q.via)?q.via:'';
  const picked=all.filter(r=>!filter||r.sources.includes(filter));
  const index=route==='home'&&q.section==='delivery'&&!filter?
   picked.findIndex(r=>r.f.id===q.flow||(!q.flow&&String(r.receipt.id)===q.result)):-1;
  const pageSize=12;
  const filters=['','自动','人工','联合'].map(k=>{
   const count=all.filter(r=>!k||r.sources.includes(k)).length;
   return link(route,(k||'全部')+' '+count,{...q,via:k,list:null,listPage:null},'button'+(filter===k?' primary':''));
  }).join('');
  const links=p?link('quality','质量与版本',{p},'button','shield')+link('home','全部项目交付',{section:'delivery'},'button'):'';
  return box('任务交付记录','<nav class="plan-filter" aria-label="交付来源">'+filters+'</nav>'+
   small('按项目、任务和集成版本计数。联合核验记在原成果上。点开回执可看整版验收或待办。')+
   WorkHistory.page('delivery',picked,pageSize,part=>'<div class="delivery-shelf" data-count="'+picked.length+'">'+(part.length?part.map(r=>{
    const {t,f,e,receipt,h,owner}=r;
    const shown=owner||t;
    const phase=f.autonomy?ReceiptDesk.stage(f).label:t.status==='completed'?'已集成 · 任务已结案':'已集成 · 请核对结案条件';
    const located=index>=0&&r===picked[index];
    const delivered=located&&f.autonomy?.delivery===receipt.id&&ReceiptDesk.stage(f);
    const action=delivered&&(delivered.shipped||delivered.legacy)?
     ReceiptDesk.href(receipt,'查看交付 #'+receipt.id,'button primary'):ResultDesk.action(f,'button',receipt);
    return '<div class="entry" '+(located?'data-located tabindex="-1" ':'')+'data-integration="'+e.id+'" data-project="'+esc(e.project_id)+'">'+
     line('<strong>'+esc(shown.id+' · '+shown.title)+'</strong>'+small(project(e.project_id).name+' · '+(owner?t.id+' · ':'')+r.sources.join(' / ')+' · '+
       phase+' · '+h.files.length+' 个文件 · '+date(h.at)+ ' · '+usageLine(f.usage)),
       action)+'</div>';
   }).join(''):empty('此范围没有已核实的集成记录。'))+'</div>',index<0?null:String(Math.floor(index/pageSize)+1)),links);
 }
 function releases(){
  const items=entries();
  return db.events.filter(e=>e.kind==='release.verified'&&e.source==='Continuum · 发布核验'&&
   e.evidence?.type==='local.program.verified.v1'&&e.evidence.confirmed===true&&e.evidence.reproducible===true&&
   hex(e.evidence.sha256)&&e.evidence.file==='Continuum-Windows-'+e.evidence.sha256.slice(0,12)+'.zip').flatMap(e=>{
    const v=e.evidence;
    const tool=one(items.filter(x=>x.f.id===v.workflow&&x.e.task_id===v.checker&&x.h.sha256===v.reviewed_sha256));
    if(!tool)return [];
    const matches=ReceiptDesk.receipts().map(ReceiptDesk.chain).filter(x=>!x.ambiguous&&x.review&&x.version&&
      same(x.review,e)&&same(x.version,e)&&x.review.id>e.id&&x.review.evidence.limits?.includes('(live/'+v.file+')'));
    const row=one(matches);
    return row?[{e,tool,...row}]:[];
   });
 }
 function auditTrail(row){
  const valid=(e,kind)=>same(e,row.tool.e)&&e.source==='Continuum · 发布核验'&&e.kind==='release.'+kind&&
    e.evidence?.type==='local.checker.'+kind+'.v1'&&e.evidence.user_confirmed===true&&e.id<row.review.id;
  const commit=one(db.events.filter(e=>valid(e,'commit')&&e.id>row.e.id&&e.evidence.remote===false&&
    e.evidence.package_event===row.e.id&&e.evidence.package===row.e.evidence.sha256&&/^[0-9a-f]{40}$/.test(e.evidence.commit)));
  if(!commit)return [];
  const read=one(db.events.filter(e=>{
   if(!valid(e,'received')||e.id<=commit.id)return false;
   const {source_event,local,check,cleanup}=e.evidence;
   return source_event===commit.id&&local===true&&check?.fsck===true&&check.commit===commit.evidence.commit&&
    check.fingerprint===row.e.evidence.checker_fingerprint&&check.files>0&&cleanup?.commit===check.commit&&
    cleanup.files===check.files&&cleanup.readback_removed===true&&cleanup.retired===true;
  }));
  return [commit,read].filter(Boolean);
 }
 function resolve(e){
  if(!e)return;
  if(e.kind==='flow.integrated')return entries().find(x=>x.e===e);
  if(e.kind==='release.verified')return releases().find(x=>x.e===e);
  if(['release.commit','release.received'].includes(e.kind)){
   const release=one(releases().filter(r=>auditTrail(r).includes(e)));
   if(release)return {e,release};
  }
 }
 function joint(x){
  return x.joint.map(({event,other})=>box('联合回读 #'+event.id,
   '<p>'+esc(project(other.e.project_id).name+' · '+other.t.id)+'　'+ReceiptDesk.href(other.receipt,'关联集成 #'+other.e.id)+'</p>'+
   small('双方集成摘要均与联合凭据一致。联合报告 SHA-256')+'<code>'+esc(event.evidence.sha256)+'</code>')).join('');
 }
 function page(x,back){
  const {e}=x;
  if(x.release){
   const trail=auditTrail(x.release),isPush=e.kind==='release.received';
   const name=isPush?'本机推送回读':'本机提交凭据';
   return title(name+' #'+e.id,e.task_id+' · '+project(e.project_id).name,back)+
    '<section class="receipt-view" data-receipt="'+e.id+'">'+
    box('历史确认 · 只读',small('用户确认于 '+date(e.evidence.confirmed_at)+' · 当次确认已使用，后续操作需另行确认。')+
      '<p>本机提交 <code>'+esc(trail[0].evidence.commit)+'</code></p>'+
      (isPush?'<p>接收端核对 '+num(e.evidence.check.files)+' 个文件。临时接收端与回读副本已回收。</p>':'')+
      '<p>'+ReceiptDesk.href(x.release.e,'发布核验 #'+x.release.e.id)+' '+
       trail.filter(v=>v!==e).map(v=>ReceiptDesk.href(v,(isPush?'本机提交 #':'推送回读 #')+v.id)).join(' ')+'</p>')+'</section>';
  }
  if(x.tool){
   return title('发布核验 #'+e.id,e.task_id+' · '+project(e.project_id).name,back)+
    '<section class="receipt-view" data-receipt="'+e.id+'">'+
     box('原始核验记录',small(date(e.observed_at)+' · '+e.evidence.files+' 份程序文件 · '+e.evidence.verified_web+' 项页面资源')+
       '<p>'+ReceiptDesk.href(x.review,'主控验收 #'+x.review.id)+' '+ReceiptDesk.href(x.tool.e,'核验工具集成 #'+x.tool.e.id)+'</p>')+
     mount(x.version,e)+'</section>';
  }
  const {f,t,h,receipt}=x;
  const related=releases().filter(row=>row.tool.e===e);
  return title(t.title,project(e.project_id).name+' · '+t.id+' · 本机集成 #'+e.id,
    back+link('task','查看任务',{p:e.project_id,t:t.id,flow:f.id},'button','tasks'))+
    '<section class="receipt-view" data-receipt="'+e.id+'">'+
    box(x.source+'集成 · '+h.files.length+' 个文件',small('本机成果 · Git 提交与推送单独核对。集成于 '+date(h.at)+' · '+usageLine(f.usage))+
     '<p>'+esc(e.evidence.reason)+'</p><code>'+esc(h.sha256)+'</code>'+
     h.files.map(r=>'<div class="sent-file"><strong>'+esc(r.path)+'</strong><code>'+esc(r.after)+'</code></div>').join('')+
     small('保留了当时的核对记录。查看凭据不需要执行授权，不会重新启动任务。')+
     (receipt!==e?ReceiptDesk.href(receipt):'')+
     related.map(r=>ReceiptDesk.href(r.e,'发布核验 #'+r.e.id)).join(''),
     link('task','独立验收',{p:e.project_id,t:t.id,flow:f.id,pick:'review',inspect:1},'button','agents'))+
    joint(x)+'</section>';
 }
 function references(review){
  const refs=new Map();
  for(const x of entries())if(x.e.project_id===review.project_id&&x.e.id<review.id){
   refs.set(x.e.id,x.e);
   if(x.receipt.id<review.id)refs.set(x.receipt.id,x.receipt);
  }
  for(const r of releases())if(r.review===review){
   refs.set(r.e.id,r.e);refs.set(r.tool.e.id,r.tool.e);
   for(const e of auditTrail(r))refs.set(e.id,e);
  }
  function spans(text){
   const parts=EvidenceSpans.read(text,[...refs.keys()]);
   let offset=0,out='';
   for(const {start,end,id} of parts){
    out+=esc(text.slice(offset,start))+ReceiptDesk.href(refs.get(id),'#'+id,'strong');
    offset=end;
   }
   return out+esc(text.slice(offset));
  }
  const v=review.evidence;
  // Historic labels remain readable. Discard their unverified destinations.
  const limits=String(v.limits||'').replace(/\[([^\]\n]+)\]\([^\n)]*\)/g,'$1（原记录）');
  return '<p class="evidence-refs">'+spans(v.summary||'')+'</p><small>范围与限制 · '+spans(limits)+'</small>';
 }
 function mount(version,record){
  if(!version)return '';
  const proof=record||releases().find(r=>r.version===version)?.e;
  return '<div class="package-link" data-version="'+version.id+'" data-proof="'+(proof?.id||'')+'" aria-live="polite">'+
    small('正在核对该版程序包…')+'</div>';
 }
 function display(node,result){
  const version=Number(node.dataset.version);
  const record=db.events.find(e=>e.id===version);
  const proof=node.dataset.proof&&releases().find(x=>x.e.id===Number(node.dataset.proof)&&x.version===record);
  const w=result?.workspace;
  if(!record||!result||result.event!==version||!result.reviewed||!result.verified||!result.backup||
     !w?.ready||!hex(w.program_sha256)||w.program!=='Continuum-Windows-'+w.program_sha256.slice(0,12)+'.zip'||
     node.dataset.proof&&(!proof||w.program!==proof.e.evidence.file||w.program_sha256!==proof.e.evidence.sha256)){
   node.innerHTML=small('无法核实该版程序包。请在原验收版本核对本机包和依赖。不会改用新版。');return;
  }
  const prop=(key,label,value)=>'<div class="package-value"><label>'+label+'<input aria-label="'+label+
   '" readonly value="'+esc(value)+'" data-field="'+key+'"></label><button type="button" data-copy-field="'+key+'">复制'+label+'</button></div>';
  const path='records/live/'+w.program;
  node.innerHTML=box('原版程序包 · 已核对',small('在本机管理目录下按路径定位。核对时间 '+date(result.captured))+
    prop('path','相对路径',path)+prop('digest','SHA-256',w.program_sha256)+
    '<small role="status"></small>',(proof&&Number(q.id)!==proof.e.id?ReceiptDesk.href(proof.e,'发布核验 #'+proof.e.id):'')+
      link('quality','查看版本 #'+version,{p:record.project_id,v:version},'button','shield'));
  for(const button of node.querySelectorAll('[data-copy-field]')){
   button.onclick=async()=>{
    const key=button.dataset.copyField,field=node.querySelector('[data-field="'+key+'"]');
    const original=key==='digest'?w.program_sha256:path;
    const status=node.querySelector('[role="status"]');
    field.value=original;
    try{
     await navigator.clipboard.writeText(original);status.textContent='已复制'+field.getAttribute('aria-label')+'。';
    }catch{
     field.focus();field.select();status.textContent='已选中内容，请手动复制。';
    }
   };
  }
 }
 async function sync(){
  const node=$('.package-link');
  if(!node||$('#receipt-version'))return;
  try{
   if(offline)throw Error();
   const r=await fetch('/api/quality?event='+Number(node.dataset.version),{headers:{'X-Continuum':db.nonce},signal:AbortSignal.timeout(15000)});
   const result=r.ok?await r.json():null;
   if(node.isConnected)display(node,result);
  }catch{if(node.isConnected)display(node,null)}
 }
 return {list,ownerOf,entries,rows,resolve,page,references,mount,display,sync};
})();
