'use strict';
const ChangeDesk=(()=>{
 const captions={matched:'与交付一致',other:'其他程序文件',changed:'交付后改过',staged:'保留已有暂存',conflict:'冲突待解决',excluded:'不在提交范围'};
 const status={M:'修改',A:'新增',D:'删除',T:'类型变更',R:'重命名',C:'复制',U:'冲突','?':'未跟踪','!':'已忽略',m:'子模块'};
 const mode=row=>row.conflict?'冲突':row.x==='?'?'未跟踪':(row.staged?'已暂存 · '+status[row.x]:'')+
    (row.y!==' '?(row.staged?' / ':'')+(status[row.y]||row.y):'');
 const scope=(p,id)=>({p,id,view:'changes'});
 let data=null,last='',choice=new Set(),group='task',search='',kind='',message='',branch='';
 async function get(name,params){
  const res=await fetch('/api/git/'+name+'?'+new URLSearchParams(params),{headers:{'X-Continuum':db.nonce},signal:AbortSignal.timeout(25000)});
  const value=await res.json();
  if(!res.ok)throw Error(value.error||'当前记录无法回读。');
  return value;
 }
 function page(p,e){
  const list=ReceiptDesk.receipts().reverse().filter(r=>r.project_id===p.id);
  const current=e||list[0];
  return title('审查变更',p.name+' · '+p.root,link('git','仓库概况',{p:p.id,id:e?.id},'button','folder')+
   (current?ReceiptDesk.href(current):'')+b('git.inventory','重新读取','restart',''))+
   '<section id="git-review" data-owner="'+esc(p.id)+'" data-receipt="'+(current?.id||'')+'"><div class="git-bar">'+
   '<label>关联交付<select id="git-receipt" aria-label="关联交付">'+(list.map(r=>{
    const v=ReceiptDesk.chain(r).review;const t=task(p.id,v?.task_id)||TaskTree.root(p.id,r.task_id)||task(p.id,r.task_id);
    return opt(r.id,'#'+r.id+' · '+t.id+' · '+t.title,current.id);
   }).join('')||'<option value="">无关联交付</option>')+'</select></label></div>'+
   '<div id="git-current" aria-live="polite">'+empty('正在读取变更与交付依据…')+'</div></section>';
 }
 function history(p){
  const list=db.events.filter(e=>e.project_id===p&&e.kind==='git.committed'&&e.source==='本机管理台 · Git 确认').reverse();
  const waiting=db.events.filter(e=>e.project_id===p&&e.kind==='git.commit.intent'&&!list.some(v=>v.evidence.intent===e.id));
  if(!list.length&&!waiting.length)return '';
  return box('本机提交记录',waiting.map(e=>'<p role="alert">#'+e.id+' · '+esc(e.evidence.branch)+'　分支结果待核对，请勿重复提交。</p>').join('')+
   list.map(e=>'<div class="git-log" data-commit="'+esc(e.evidence.commit)+'"><b>#'+e.id+' · '+esc(e.evidence.branch)+'</b>'+
    small(e.evidence.message+' · '+e.evidence.files.length+' 个文件 · '+date(e.recorded_at))+
    '<code>'+esc(e.evidence.commit)+'</code>'+PublishDesk.linkTo(p,e.id,e.evidence.receipt?.id)+'</div>').join(''));
 }
 function visible(row){
  return (group==='all'||row.delivered)&&(!kind||kind==='untracked'&&row.x==='?'||kind==='staged'&&row.staged||
   kind==='pick'&&choice.has(row.path)||kind==='other'&&!row.delivered||kind==='eligible'&&row.selectable||
   kind==='locked'&&!row.selectable)&&(!search||row.path.toLowerCase().includes(search.toLowerCase()));
 }
 function summary(){
  const n=$('#git-count'),btn=$('#git-preview');
  if(!n||!btn||!data)return;
  const outside=data.rows.filter(r=>choice.has(r.path)&&!r.delivered).length;
  const hidden=data.rows.filter(r=>choice.has(r.path)&&!visible(r)).length;
  n.textContent='已选 '+choice.size+' 个文件'+(outside?' · 含 '+outside+' 个交付外文件':'')+(hidden?' · 其中 '+hidden+' 个当前未显示':'');
  btn.disabled=offline||!choice.size||!!data.conflicts||!message.trim()||!branch.trim();
  const pick=$('#source-pick'),reset=$('#source-clear');
  if(pick)pick.disabled=offline||choice.size>0||pick.dataset.ready!=='yes';
  if(reset)reset.hidden=choice.size===0;
 }
 function sourceCard(d){
  if(!d.source)return '<p class="git-policy">未能核对完整源码清单。请检查程序文件、忽略规则和当前版本。仍可逐个审查已识别的变更。</p>';
  const {ready,blocked,unchanged,outside}=SourceSelection.plan(d.source.paths,d.rows);
  const safe=!blocked.length&&ready.length>0&&!d.conflicts;
  const issue=blocked.length?'<p role="alert">'+blocked.length+' 项暂不可选。请逐项查看 '+esc(blocked.slice(0,3).join('、'))+(blocked.length>3?' 等。':'。')+'</p>':'';
  return '<section class="git-source" aria-labelledby="git-source-title"><div><h3 id="git-source-title">控制台源码清单</h3>'+
   '<p>共 '+d.source.paths.length+' 个文件 · 可选变更 '+ready.length+' · 已在当前版本 '+unchanged.length+' · 范围外 '+outside+' 项</p>'+
   '<details><summary>查看范围和指纹</summary><p>包括启动入口、界面、服务、说明、核对工具和运行数据忽略规则。排除本机任务、对话、配置和历史验收材料。换行按 LF 核对。</p>'+
   '<code>SHA-256 '+esc(d.source.sha256)+'</code></details>'+issue+'</div>'+
   '<div class="git-source-buttons"><button type="button" id="source-pick" data-ready="'+(safe?'yes':'no')+'">选择源码变更'+(ready.length?' ('+ready.length+')':'')+'</button>'+
   '<button type="button" id="source-clear" class="plain" hidden>清空选择</button><small>选择后仍需预览与确认</small></div></section>';
 }
 function list(){
  const el=$('#git-list');
  if(!el||!data)return;
  const rows=data.rows.map((v,i)=>({...v,i})).filter(visible);
  el.innerHTML=rows.map(r=>'<div class="git-file" data-category="'+r.category+'">'+
   '<label><input type="checkbox" data-choice="'+r.i+'"'+(r.selectable?'':' disabled')+(choice.has(r.path)?' checked':'')+
   '><span>'+esc((r.original?r.original+' → ':'')+r.path)+'</span></label>'+
   '<span>'+esc(mode(r))+'</span><span>'+esc(captions[r.category])+'</span>'+
   (r.allowed?'<button type="button" class="plain" data-show-diff="'+r.i+'">查看差异</button>':'')+'</div>').join('')||
   empty('当前筛选没有变更。请核对交付编号或查看整个项目。');
  $('#git-visible').textContent=rows.length+' 项';
  for(const button of document.querySelectorAll('[data-git-group]'))button.setAttribute('aria-pressed',String(button.dataset.gitGroup===group));
  summary();
 }
 function render(){
  const node=$('#git-current');
  if(!node||!data)return;
  const d=data,taskCount=d.rows.filter(r=>r.delivered).length;
  const counts=['desktop/live 未跟踪 '+d.untracked,'已有暂存 '+d.staged,'冲突 '+d.conflicts];
  const filters=[['','全部状态'],['untracked','未跟踪'],['other','其他工作'],['staged','已有暂存'],['locked','不可提交'],['eligible','可选择'],['pick','已选择']];
  node.innerHTML='<p class="git-info">当前 '+esc(d.branch||'分离状态')+' · '+esc(d.head?.slice(0,12)||'无提交')+
   '　'+counts.join(' · ')+'　'+esc(clock(d.captured))+'</p>'+
   sourceCard(d)+'<div class="git-filters"><div><button type="button" data-git-group="task">本次交付 '+taskCount+'</button>'+
   '<button type="button" data-git-group="all">整个项目 '+d.rows.length+'</button></div>'+
   '<input type="search" id="git-filter" aria-label="搜索变更路径" placeholder="搜索变更路径" value="'+esc(search)+'">'+
   '<select id="git-state" aria-label="变更状态">'+filters.map(([v,n])=>opt(v,n,kind)).join('')+'</select><b id="git-visible"></b></div>'+
   '<p class="git-policy">仅可选核对过的程序文件和单独的运行数据忽略规则。已有暂存、冲突、交付后改动和本机资料不会加入。'+
   (d.suppressed?'另隐藏 '+d.suppressed+' 项敏感路径。':'')+'</p>'+
   '<div id="git-list"></div><div class="git-compose"><label>新分支<input id="git-branch" autocomplete="off" placeholder="codex/" value="'+esc(branch)+'"></label>'+
   '<label>提交说明<input id="git-message" maxlength="140" placeholder="简要说明本次修改" value="'+esc(message)+'"></label>'+
   '<button type="button" id="git-preview" class="primary" disabled>预览提交</button>'+
   '<b id="git-count"></b><span>使用独立索引，保留当前分支与暂存内容。提交后不自动推送。</span></div>'+
   history(d.project);
  list();
 }
 async function sync(force=false){
  const el=$('#git-review');
  if(!el)return;
  const p=el.dataset.owner,id=el.dataset.receipt;
  const k=JSON.stringify([db.workspace_tag,p,id]);
  if(k!==last){
   data=null;last=k;kind=search=message='';branch='codex/';group=id?'task':'all';choice.clear();
  }
  if(offline){$('#git-current').innerHTML=empty('连接中断。重连后请重新核对变更。');return}
  if(data&&!force&&Date.now()-Date.parse(data.captured)<60000){render();return}
  if(force||data){choice.clear();data=null;$('#git-current').innerHTML=empty('正在重新读取…')}
  try{
   const response=await get('changes',{project:p,...(id?{receipt:id}:{})});
   if(!el.isConnected||last!==k)return;
   data=response;render();
  }catch(err){
   if(el.isConnected)$('#git-current').innerHTML=empty(err.message);
  }
 }
 async function showDiff(i){
  const row=data?.rows[i];
  if(!row?.allowed||offline)return;
  const s=data;
  try{
   const res=await get('diff',{project:s.project,path:row.path,sha:row.current});
   if(s!==data||!$('#git-review')||$('dialog').open)return;
   openForm('文件差异 · +'+res.added+' / −'+res.deleted,'<b>'+esc(row.path)+'</b>'+
    small('相对当前分支提交 · '+res.sha)+(res.normalized?small('写入 Git 时换行规范为 LF。'):'')+
    '<pre class="git-diff">'+esc(res.content||'没有内容变化')+'</pre>',null);
  }catch(err){$('#alert').textContent=err.message}
 }
 async function discard(result){
  try{
   await post('git/commit',{action:'discard',ticket:result.ticket,signature:result.signature},AbortSignal.timeout(8000));
  }catch{
   if($('#git-review'))$('#alert').textContent='已关闭预览。服务未确认作废，预览到时自动失效。未发送提交。';
  }
 }
 function confirmPreview(result,selected){
  const s=result.preview;
  const receipt=s.receipt,tests=receipt?.tests||[],unknown=s.files.filter(v=>v.category!=='matched').length;
  const end=Date.now()+result.ttl*1000,source=location.hash;
  let sent=false,closed=false;
  const body='<section id="commit-confirm"><h3>'+esc(project(s.project).name)+' · 新建 '+esc(s.branch)+'</h3>'+
    '<p>'+esc(s.message)+'</p>'+small('从 '+s.source+' · '+s.parent+' 创建，不切换分支，不推送。')+
    '<p>逐项确认以下 '+s.files.length+' 个文件。保留 '+s.staged+' 个已有暂存文件。'+(unknown?unknown+' 个文件没有本次交付依据，需单独核对。':'')+'</p>'+
    small(receipt?'关联交付 #'+receipt.id+' · '+receipt.task+' · 分支检查 '+receipt.checked+' 项 · '+
      (tests.length?'原回归通过 '+tests.filter(t=>t.exit===0).length+' / '+tests.length:'未关联整版检查'):'无关联交付')+
    '<div class="git-confirm-files">'+s.files.map(v=>'<div><b>'+esc(v.path)+'</b> · '+esc(captions[v.category])+
      (v.normalized?' · 换行规范为 LF':'')+'<code>'+esc(v.blob)+'</code></div>').join('')+'</div>'+
    small('以上为写入内容的 SHA-256。预览指纹 '+result.signature)+
    '<p>确认后使用现有 Git 身份写入本机。此预览只可使用一次，'+date(end)+' 前有效。后续推送另行确认。</p>'+
    '<label>输入完整新分支名确认<input name="branch_check" autocomplete="off" required></label></section>';
  const commit=async v=>{
   if(closed||offline||location.hash!==source||data!==selected||v.branch_check!==s.branch||Date.now()>=end)throw Error('范围或分支名不符，或预览已过期。请重新核对。');
   if(sent)throw Error('这次预览已经用过。请先核对本机记录。');
   sent=true;
   let out;
   try{
    out=await post('git/commit',{action:'commit',ticket:result.ticket,signature:result.signature,confirm:v.branch_check});
   }catch(error){
    data=null;
    openForm('请先核对本机记录','<p>'+esc(error.message||'提交结果未确认')+'</p>'+small('本次确认已停止。先核对分支和本机提交记录，不能原样重发。'),null);
    return;
   }
   choice.clear();data=null;branch='codex/';message='';
   openForm('已提交到本机','<div class="git-result"><strong>'+esc(out.branch)+'</strong><code>'+esc(out.commit)+'</code>'+
     '<p>核对通过 · '+out.files+' 个文件 · 记录 #'+out.event+'。原分支和暂存区保留，尚未推送。</p></div>',null);
  };
  commit.git=true;
  openForm('确认本地提交',body,commit,'确认本地提交');
  const btn=$('dialog .primary'),input=$('#commit-confirm input');
  btn.disabled=true;
  const editor=$('dialog');
  const expiry=setTimeout(()=>{
   if(!sent&&pending===commit&&input.isConnected){
    btn.disabled=true;$('#hint').textContent='预览已过期。请关闭后重新核对。';
   }
  },Math.max(0,end-Date.now()));
  function leave(){
   if(closed)return;
   closed=true;clearTimeout(expiry);
   window.removeEventListener('hashchange',move);
   if(!sent){if(pending===commit)pending=null;discard(result)}
  }
  function move(){
   if(location.hash!==source&&!sent){leave();if(input.isConnected&&editor.open)editor.close()}
  }
  editor.addEventListener('close',leave,{once:true});
  window.addEventListener('hashchange',move);
  input.oninput=()=>{btn.disabled=sent||closed||input.value!==s.branch||Date.now()>=end};
 }
 async function preview(btn){
  const selected=data,source=location.hash;
  if(!selected||offline||btn.disabled)return;
  const files=Object.fromEntries(selected.rows.filter(r=>choice.has(r.path)&&r.selectable).map(v=>[v.path,v.current]));
  btn.disabled=true;
  try{
   const r=await post('git/commit',{action:'preview',project:selected.project,receipt:selected.receipt?.id||null,files,
     branch:branch.trim(),message:message.trim(),workspace:selected.workspace});
   const current=selected.rows.filter(v=>choice.has(v.path)&&v.selectable).map(v=>v.path).sort();
   if(selected===data&&btn.isConnected&&!$('dialog').open&&location.hash===source&&
     branch.trim()===r.preview.branch&&message.trim()===r.preview.message&&
     JSON.stringify(current)===JSON.stringify(r.preview.files.map(v=>v.path)))confirmPreview(r,selected);
   else{
    discard(r);
    if(btn.isConnected)$('#alert').textContent='核对期间选择或内容已变，请按当前范围重新预览。';
   }
  }catch(err){if(btn.isConnected){$('#alert').textContent=err.message;$('#alert').scrollIntoView()}}
  finally{if(btn.isConnected)summary()}
 }
 document.addEventListener('click',evt=>{
  if(!evt.isTrusted||!evt.target.closest('#git-review'))return;
  const el=evt.target.closest('button');if(!el)return;
  if(el.id==='source-pick'&&data?.source&&!offline&&!data.conflicts&&!choice.size){
   const {ready,blocked}=SourceSelection.plan(data.source.paths,data.rows);
   if(blocked.length||!ready.length)return;
   choice=new Set(ready);group='all';search='';kind='pick';
   $('#git-filter').value='';$('#git-state').value=kind;list();
   $('#git-list').scrollTop=0;$('#source-clear').focus({preventScroll:true});return;
  }
  if(el.id==='source-clear'&&data){
   choice.clear();if(kind==='pick'){kind='';$('#git-state').value=''}
   list();($('#source-pick:not(:disabled)')||$('#git-filter')).focus({preventScroll:true});return;
  }
  if(el.dataset.gitGroup){group=el.dataset.gitGroup;list()}
  if(el.dataset.showDiff!=null)showDiff(Number(el.dataset.showDiff));
  if(el.id==='git-preview')preview(el);
 });
 document.addEventListener('change',evt=>{
  if(!evt.target.closest('#git-review'))return;
  const el=evt.target;
  if(el.id==='git-receipt')Navigation.go(target('git',scope(q.p,el.value)),el);
  else if(el.id==='git-state'){kind=el.value;list()}
  else if(el.dataset.choice!=null){
   const row=data?.rows[Number(el.dataset.choice)];
   if(!row?.selectable)return;
   if(el.checked)choice.add(row.path);else choice.delete(row.path);
   if(kind==='pick')list();else summary();
  }
 });
 document.addEventListener('input',evt=>{
  const el=evt.target;
  if(el.id==='git-filter'){search=el.value;list()}
  if(el.id==='git-message'){message=el.value;summary()}
  if(el.id==='git-branch'){branch=el.value;summary()}
 });
 return {page,sync,scope,history};
})();
