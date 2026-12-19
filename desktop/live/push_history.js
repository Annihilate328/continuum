'use strict';
const PushHistory=(()=>{
 const labels={sending:'推送中',pending:'待核验',changed:'目标有变化',failed:'失败',verified:'已核验',included:'已包含'};
 const outcomes={unknown:'未能读回',verified:'已核验',included:'已包含',absent:'未送达',changed:'需核查'};
 const list=p=>(db.git_push||[]).filter(v=>v.project===p);
 const last=row=>row.checks.at(-1);
 const code=value=>'<code>'+esc(value||'分支不存在')+'</code>';
 function note(row){
  if(row.retired)return '接收端已回收，保留原始核验结果。';
  if(row.status==='sending')return '正在向该仓库发送或读回，请等待原回执。';
  if(last(row))return last(row).note;
  if(row.stopped)return row.reason;
  return row.response?.state==='sent'?'Git 已响应，仍需核对目标分支。':'尚未核实发送结果。请只读核验，勿重复发送。';
 }
 function badge(row){
  const title=row.stopped&&row.status==='failed'?'未发送 · 核对失败':labels[row.status];
  return '<span class="pr-badge pr-'+esc(row.status)+'">'+esc(title)+'</span>';
 }
 function audit(r){
  return '<div class="pr-audit"><strong>#'+r.id+' · '+(r.stopped?'发送前拦截':'确认推送')+'</strong>'+
   small(date(r.at)+' · '+r.operator+' · 来源 '+r.source+' · 本机提交 #'+r.event)+
   small('目标原记录')+code(r.before)+(r.stopped?small(r.reason):'')+
   (r.response?small('#'+r.response.id+' · '+date(r.response.at)+' · '+
     ({sent:'Git 接收了更新',same:'Git 报告无变更',unknown:'未确认响应'})[r.response.state]):'')+
   r.checks.map(c=>'<div><b>#'+c.id+' · '+esc(outcomes[c.code])+'</b>'+small(date(c.at)+' · '+c.operator)+
    (c.code==='unknown'?small('本次没有读到目标记录'):code(c.observed))+small(c.note)+'</div>').join('')+
   small('确认指纹')+code(r.signature)+'</div>';
 }
 function tools(row){
  if(row.retired||row.status==='sending')return '';
  const retry=row.retry?'<button type="button" data-review-again="'+row.id+'">重新预览</button>':'';
  return '<button type="button" data-check-target="'+row.id+'" '+(offline?'disabled':'')+'>'+
    (row.status==='verified'||row.status==='included'?'再次核验':'核验目标')+'</button>'+retry;
 }
 function card(row,all){
  const stamp=last(row),when=stamp?.at||row.response?.at||row.at;
  return '<div class="pr-card" data-push-id="'+row.id+'" data-status="'+row.status+'" data-target-name="'+esc(row.target.name)+'">'+
   '<div class="pr-title"><strong>'+esc(row.target.name)+'</strong>'+badge(row)+
   (row.retired?'<span class="pr-closed">已回收</span>':'')+'</div>'+
   small(row.target.address)+'<div class="pr-ref">'+code(row.ref)+code(row.sha)+'</div>'+
   '<p>'+esc(note(row))+'</p>'+
   (row.first&&row.first.id!==stamp?.id?small('首次通过 #'+row.first.id+' · '+date(row.first.at)):'')+
   '<div class="pr-actions"><details data-log="push-'+row.id+'"><summary>回执 #'+(stamp?.id||row.response?.id||row.id)+
   ' · '+esc(date(when))+'</summary>'+all.map(audit).join('')+'</details>'+tools(row)+'</div></div>';
 }
 function panel(p,event,delivery){
  const receipts=new Set(db.events.filter(e=>e.project_id===p&&e.kind==='git.committed'&&
    (!delivery||e.evidence.receipt?.id===Number(delivery))).map(e=>e.id));
  const rows=list(p).filter(v=>receipts.has(v.event)&&(!event||v.event===Number(event))),byId=new Map(rows.map(v=>[v.id,v]));
  const entries=PushBoard.group(rows);
  if(!entries.length)return '';
  const live=entries.filter(g=>!byId.get(g.head).retired);
  const past=entries.filter(g=>byId.get(g.head).retired);
  const render=groups=>'<div class="pr-list">'+groups.map(({head,ids})=>card(byId.get(head),ids.map(k=>byId.get(k)))).join('')+'</div>';
  const passed=live.filter(v=>['verified','included'].includes(byId.get(v.head).status)).length;
  const active=live.length?'<section class="pr-panel" aria-label="推送核验"><div class="pr-heading"><h2>推送核验</h2>'+
   small('已核验 '+passed+' / '+live.length+' · 按仓库、分支和提交分别记录')+'</div>'+render(live)+'</section>':'';
  const archive=past.length?'<details class="pr-panel pr-archive" data-log="git-archive-'+esc(p)+'-'+esc(event||'all')+'"'+
   (event&&!live.length?' open':'')+'><summary>本机测试回执 · '+past.length+' 个接收端已回收</summary>'+
   small('仅保留本机测试证据。GitHub 的发布状态需要单独核验。')+render(past)+'</details>':'';
  return active+archive;
 }
 function guard(project,entry,target,branch){
  if(!entry||!target)return '';
  const v=list(project).filter(r=>r.target.pin===target.pin&&r.ref==='refs/heads/'+branch).at(-1);
  if(!v||v.retired)return '';
  if((v.status==='verified'||v.status==='included')&&v.sha===entry.sha)
   return '该目标已经核验，无需重推。若要更新记录，请点“再次核验”。';
  if(!v.retry&&!['verified','included'].includes(v.status))
   return '请先在推送核验区核对这个目标，不能直接重发。';
  return '';
 }
 async function check(row,auth=false){
  const result=await post('git/publish',{action:'verify',project:row.project,intent:row.id,
                         signature:row.signature,auth},AbortSignal.timeout(40000));
  await refresh(true);
  return result;
 }
 function network(row){
  const form=async value=>{
   const out=await check(row,!!value.check_auth);
   openForm(outcomes[out.code],'<p>'+esc(out.note)+'</p>'+small('记录 #'+out.event+' · '+date(out.at)),null);
  };
  form.git=true;
  openForm('只读核验目标','<p>'+esc(row.target.address)+'</p>'+code(row.ref)+code(row.sha)+
    '<p>只读取分支引用，不推送或拉取文件。</p><label><input type="checkbox" name="check_auth"> 仅本次使用已有 Git 凭据</label>',form,'只读核验');
 }
 document.addEventListener('click',async event=>{
  const btn=event.target.closest('[data-check-target],[data-review-again]');
  if(!btn||!event.isTrusted||offline||btn.disabled||route!=='git')return;
  const row=list(q.p).find(r=>r.id===Number(btn.dataset.checkTarget||btn.dataset.reviewAgain));
  if(!row||row.retired||row.status==='sending')return;
  if(btn.dataset.reviewAgain&&row.retry){
   Navigation.go(target('git',{p:row.project,view:'push',event:row.event,again:row.id}),btn);
   return;
  }
  if(!row.target.local){network(row);return}
  btn.disabled=true;btn.textContent='核验中…';
  try{
   await check(row);
   const trigger=$('[data-check-target="'+row.id+'"]');
   if(trigger&&(!document.activeElement||document.activeElement===document.body))trigger.focus({preventScroll:true});
  }catch(error){
   $('#alert').textContent=(error.message||'未取得回执')+'。先核对原目标，不会自动重发。';
   if(btn.isConnected){btn.disabled=false;btn.textContent='核验目标'}
  }
 });
 return {panel,guard,labels,outcomes,list};
})();
