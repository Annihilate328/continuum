'use strict';
const PublishDesk=(()=>{
 const linkTo=(p,event,id)=>link('git','核对推送',{p,id,view:'push',event},'button','right');
 const id=v=>'<code>'+esc(v)+'</code>';
 const note=value=>'<p class="pub-note">'+esc(value)+'</p>';
 const labels={
  gap:'提交链不连续或包含合并记录，请先核实完整历史。',
  unrelated:'存在未关联或与本机确认不一致的提交。请单独核对来源和差异，不能一并推送。',
  same:'目标分支已指向这次提交，无需推送。',
  included:'目标分支已包含这次提交，请保留目标的后续工作。',
  unresolved:'此目标有未核实的推送记录，先读取原回执，不能重发。',
  identity:'当前只做公开读取。需要推送时请先选择本次使用已有 Git 身份，重新预览。'
 };
 function page(p,e){
  return title('核对推送',p.name+' · '+p.root,
   link('git','仓库概况',{p:p.id,id:e?.id},'button','folder')+
   link('git','审查变更',ChangeDesk.scope(p.id,e?.id),'button','list'))+
   PushHistory.panel(p.id,q.event,e?.id)+
   '<section id="publish" data-owner="'+esc(p.id)+'" data-event="'+esc(q.event||'')+'">'+
    empty('读取本机提交和仓库配置…')+'</section>';
 }
 function details(s,show=false){
  const many=s.files.length>12;
  const paths=s.files.length?'<ul>'+s.files.map(f=>'<li>'+esc(f)+'</li>').join('')+'</ul>':'';
  const changes=s.commits.map(r=>'<div class="pub-commit">'+
   (r.receipt?'<b>#'+r.receipt+' · '+esc(r.message)+'</b>':'')+id(r.sha)+
   (r.files||[]).map(f=>'<div>'+esc(f.path)+id(f.blob)+'</div>').join('')+'</div>').join('');
  return '<div class="pub-summary"><strong>'+s.commits.length+' 个提交'+
   (s.files.length?' · 合计 '+s.files.length+' 个变更文件':'')+'</strong>'+
   (many?'<details class="pub-paths"><summary>查看全部 '+s.files.length+' 个文件</summary>'+paths+'</details>':paths)+
   '</div>'+(changes?'<details class="pub-details"'+(show&&!many?' open':'')+'><summary>提交与内容指纹</summary>'+changes+'</details>':'');
 }
 async function read(params){
  const r=await fetch('/api/git/publish?'+new URLSearchParams(params),{headers:{'X-Continuum':db.nonce},signal:AbortSignal.timeout(24000)});
  const result=await r.json();
  if(!r.ok)throw Error(result.error||'请重新打开仓库。');
  return result;
 }
 function form(d,current){
  const targets=d.targets.map((r,i)=>'<label class="pub-target"><input type="radio" name="publish-to" value="'+i+'">'+
   '<span><b>'+esc(r.name)+'</b>'+small(r.address)+'</span><em>'+(r.local?'本机':'GitHub')+'</em></label>').join('');
  const one=box('1　选择本机提交',
   '<label>来源分支与提交记录<select id="pub-event">'+d.sources.map(v=>opt(v.id,'#'+v.id+' · '+v.branch+' · '+v.sha.slice(0,8),current.id)).join('')+
   '</select></label><div class="pub-source"></div><div id="pub-scope" aria-live="polite"></div>');
  const two=box('2　选择一个目标',
   '<fieldset class="pub-targets"><legend>接收仓库</legend>'+(targets||empty('没有支持的接收端，请在仓库概况核对地址。'))+'</fieldset>'+
   '<label for="pub-branch">目标分支</label><input type="text" id="pub-branch" autocomplete="off" spellcheck="false" maxlength="96">'+
   '<div id="pub-target-state" role="status"></div>'+
   '<label class="pub-auth" hidden><input type="checkbox" id="pub-auth"><span>仅本次使用已有的 Git 凭据'+small('不会主动登录。未勾选时只能读取公开分支。')+'</span></label>'+
   '<p id="pub-next" aria-live="polite"></p>'+
   '<button type="button" class="primary" id="pub-preview" disabled>读取目标并预览</button>');
  return '<div class="pub-banner">'+pill('accepted','本机核对')+'<span>只发送确认过的提交。工作区和暂存区的其他改动不会带入。</span></div>'+
   '<div class="pub-grid">'+one+two+'</div><div id="pub-feedback" role="status"></div>';
 }
 async function sync(){
  const node=$('#publish');
  if(!node)return;
  const {owner:project,event}=node.dataset;
  if(offline){node.innerHTML=empty('连接中断，未读取目标。请先核对原记录。');return}
  try{
   const d=await read({project});
   if(!node.isConnected)return;
   if(q.id)d.sources=d.sources.filter(v=>String(v.delivery)===String(q.id));
   const initial=event?d.sources.find(x=>x.id===Number(event)):d.sources[0];
   if(!initial){
    node.innerHTML=empty(event||q.id?'当前交付或所选记录没有匹配的本机提交。请核对交付编号或审查变更。':'尚无可核对的本机提交。请先审查变更并确认提交。')+
     (q.id||event?link('git','查看项目全部提交',{p:project,view:'push'},'button'):'');return;
   }
   node.innerHTML=form(d,initial);
   const from=$('#pub-event'),branch=$('#pub-branch'),auth=$('#pub-auth'),btn=$('#pub-preview'),help=$('#pub-next'),feedback=$('#pub-feedback');
   const origin=location.hash;
   const target=()=>d.targets[node.querySelector('[name=publish-to]:checked')?.value];
   let local=null,working=false,revision=0;
   function paint(){
    const to=target(),name=branch.value;
    const source=d.sources.find(v=>v.id===Number(from.value));
    const labels={verified:'已核验',included:'已包含',pending:'待核验',sending:'发送中',failed:'需处理',changed:'需复核',unchecked:'无回执'};
    if(source){
     const coverage=ReleaseTargets.summarize(d.targets,PushHistory.list(project),source.sha,'refs/heads/'+name);
     const byPin=new Map(coverage.items.map(v=>[v.pin,v]));
     node.querySelectorAll('.pub-target').forEach((el,i)=>{
      const row=byPin.get(d.targets[i].pin);
      if(!row)return;
      const mark=el.querySelector('em');
      mark.textContent=labels[row.status];mark.dataset.state=row.status;
      mark.title=row.id===null?'尚无匹配的本机回执':'操作 #'+row.id;
     });
     $('#pub-target-state').textContent=coverage.total?
      '本提交在该分支的 GitHub 核验回执 '+coverage.verified+' / '+coverage.total+' · 选择目标前不会联网。':'';
    }
    const allowed=/^codex\/[a-z0-9][a-z0-9._/-]{1,90}$/.test(name)&&!name.includes('..')&&!name.includes('//')&&!name.endsWith('/');
    auth.closest('label').hidden=!to||to.local;
    if(!to||to.local)auth.checked=false;
    help.textContent=!allowed?'只允许核对 codex/ 分支。main 等分支可能触发部署，不提供直接推送。':
     !to?'尚未选择接收仓库。当前只读取本机记录。':
     (to.local?'只读核对本机接收端。':auth.checked?'将使用已有 Git 身份只读核对目标。':'公开读取无法核对私有仓库。需要时请勾选本次使用已有凭据。')+'核对后仍需确认才会发送。';
    const reason=PushHistory.guard(project,local,to,name);
    if(reason)help.textContent=reason;
    btn.disabled=working||!local||local.code!=='ready'||!to||!allowed||offline||!!reason;
    btn.textContent=working?'正在核对…':'读取目标并预览';
   }
   async function changeSource(){
    const at=++revision;
    local=null;
    node.querySelectorAll('[name=publish-to]').forEach(i=>i.checked=false);
    const source=d.sources.find(v=>v.id===Number(from.value));
    branch.value=source.branch;
    feedback.textContent='';
    node.querySelector('.pub-source').innerHTML='<b>'+esc(source.message)+'</b>'+id(source.sha);
    $('#pub-scope').innerHTML=empty('正在核对本机内容…');
    paint();
    try{
     const s=await read({project,event:from.value});
     if(!node.isConnected||revision!==at)return;
     local=s;
     $('#pub-scope').innerHTML=note('相对本机父提交。待推范围以目标预览为准。')+
       (labels[s.code]?note(labels[s.code]):'')+details(s);
    }catch(error){if(node.isConnected&&revision===at)$('#pub-scope').innerHTML=empty(error.message)}
    if(node.isConnected)paint();
   }
   from.onchange=()=>Navigation.replace({...q,event:from.value},'#pub-event');
   node.querySelectorAll('[name=publish-to]').forEach(input=>input.onchange=()=>{auth.checked=false;paint()});
   branch.oninput=auth.onchange=paint;
   const selection=()=>{
    const to=target();
    if(!to)return;
    return {action:'preview',project,event:Number(from.value),workspace:d.workspace,target:to.key,
            pin:to.pin,branch:branch.value,auth:auth.checked&&!to.local};
   };
   btn.onclick=async event=>{
    if(!event.isTrusted||working||btn.disabled||!local||offline)return;
    const request=selection();
    if(!request)return;
    working=true;feedback.textContent='';paint();
    try{
     const answer=await post('git/publish',request,AbortSignal.timeout(60000));
     if(!node.isConnected||origin!==location.hash||JSON.stringify(request)!==JSON.stringify(selection())||$('dialog').open){
      discard(answer);
      if(node.isConnected)feedback.textContent='选择已经改变，请重新读取目标。';
      return;
     }
     confirmTarget(answer,origin);
    }catch(error){if(node.isConnected)feedback.textContent=(error.message||'无法取得目标回执')+' 本次未推送。'}
    finally{working=false;if(node.isConnected)paint()}
   };
   await changeSource();
   if(node.isConnected&&q.again){
    const row=PushHistory.list(project).find(v=>v.id===Number(q.again)&&v.event===initial.id&&v.retry&&!v.retired);
    const index=d.targets.findIndex(v=>v.pin===row?.target.pin&&v.key===row?.target.key);
    if(row&&index>=0){
     const radio=node.querySelector('[name=publish-to][value="'+index+'"]');
     radio.checked=true;branch.value=row.ref.slice('refs/heads/'.length);auth.checked=false;
     paint();feedback.textContent='已选中刚才核验的目标，请核对来源与分支，再次读取后才能确认。';
     radio.focus();radio.scrollIntoView({block:'center'});
    }else feedback.textContent='原记录或接收端状态已经变化，未恢复旧选择。';
   }
  }catch(error){if(node.isConnected)node.innerHTML=empty(error.message||'无法读取本机提交。')}
 }

 async function discard(result){
  if(!result.ticket)return;
  try{
   await post('git/publish',{action:'discard',ticket:result.ticket,signature:result.signature},AbortSignal.timeout(8000));
  }catch{
   if($('#publish'))$('#alert').textContent='预览已关闭。服务未确认作废，到时会自动失效。未发送推送。';
  }
 }
 function confirmTarget(result,origin){
  const s=result.preview,t=s.target,ready=s.code==='ready'&&!!result.ticket;
  const end=Date.now()+(result.ttl||0)*1000;
  const body='<section id="pub-confirm"><div class="pub-route">'+
    '<span>'+small('来源 · '+s.source)+id(s.sha)+'</span>'+
    '<span>'+small('目标 · '+t.name+' · '+t.address)+id(s.ref)+'</span></div>'+
    note((s.previous?'更新目标分支。':'新建目标分支。')+'基准 '+s.base_ref)+id(s.base)+
    small('读取目标 · '+date(result.checked))+
    (ready?'<p class="pub-alarm">'+esc(t.local?'只写入这一个本机接收端。':'将上传到所选 GitHub 仓库，可能触发自动检查或部署。')+
         '发送后会回读目标一次，不会自动重试。</p>':note(labels[s.code]||'当前不能推送，请核对来源。'))+
    details(s,true)+(ready?small('预览指纹 '+result.signature)+small('本次有效至 '+date(end)+'，发送前再次核对目标。')+
       '<label>输入 <b>'+esc(s.confirm)+'</b> 确认<input name="push_check" required autocomplete="off" spellcheck="false"></label>':'')+'</section>';
  if(!ready){openForm(s.code==='same'||s.code==='included'?'无需推送':'推送已停止',body,null);return}
  let sent=false,closed=false;
  const send=async v=>{
   if(sent||closed||offline||Date.now()>=end||location.hash!==origin||v.push_check!==s.confirm)throw Error('本次预览已失效或确认内容不一致。请重新核对。');
   sent=true;
   try{
    const out=await post('git/publish',{action:'push',ticket:result.ticket,signature:result.signature,confirm:v.push_check},AbortSignal.timeout(135000));
    const status=out.state==='stopped'?'发送前已停止':out.check?'目标核验 · '+PushHistory.outcomes[out.check.code]:'发送结果待核对';
    if(!editor.open||pending!==send){$('#alert').textContent=status+'，请核对记录 #'+out.event;return}
    openForm(status,'<section class="pub-result"><b>'+esc(t.address)+'</b>'+id(out.ref)+id(out.sha)+
      note(out.reason||out.check?.note||'请先核对原记录。')+
      small(out.state==='stopped'?'拦截记录 #'+out.event:'推送记录 #'+out.intent+' · 响应 #'+out.event+(out.check?' · 核验 #'+out.check.event:''))+
      '</section>',null);
    await refresh(true);
   }catch(error){
    const wording=error.definite?'已停止，请核对记录':'响应中断，请先核对目标';
    if(!editor.open||pending!==send){$('#alert').textContent=wording;return}
    openForm(wording,note(error.message||'未取得结果。')+note('本次确认已失效，不会自动重试。'),null);
   }
  };
  send.git=true;
  openForm('3　确认一次推送',body,send,'只推送到 '+t.name);
  const editor=$('dialog'),btn=$('dialog .primary'),input=$('#pub-confirm input');
  btn.disabled=true;
  const timer=setTimeout(()=>{
   if(!sent&&pending===send&&input.isConnected){
    btn.disabled=true;$('#hint').textContent='预览已过期。请取消后重新读取目标。';
   }
  },Math.max(0,end-Date.now()));
  function leave(){
   if(closed)return;
   closed=true;clearTimeout(timer);
   window.removeEventListener('hashchange',move);
   if(!sent){if(pending===send)pending=null;discard(result)}
  }
  function move(){
   if(location.hash!==origin&&!sent){leave();if(input.isConnected&&editor.open)editor.close()}
  }
  editor.addEventListener('close',leave,{once:true});
  window.addEventListener('hashchange',move);
  input.oninput=()=>{btn.disabled=sent||closed||input.value!==s.confirm||Date.now()>=end};
 }
 return {linkTo,page,sync};
})();
