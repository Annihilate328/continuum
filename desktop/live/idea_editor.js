'use strict';
// Text is tab-local. Only a deliberate click may call the isolated editor.
// AI suggestions never become routing, authority or execution parameters.
window.IdeaEditor=(()=>{
 const sessions=new Map();
 const btn=(id,label,kind='')=>'<button type="button" id="idea-'+id+'" class="'+kind+'">'+esc(label)+'</button>';
 const key=(p,t)=>JSON.stringify([db.workspace_tag,p,t||'']);
 const update=(el,value)=>{if(el.textContent!==value)el.textContent=value};
 function meter(receipt){
  const r=receipt?.tokens;
  if(!receipt)return '';
  return r?'本次非缓存 '+num(r.used)+' token（输入 '+num(r.input)+'，输出 '+num(r.output)+'） · 缓存 '+num(r.cached):
   receipt.outcome==='unsent'?'本次未发送文字':'本次 token 尚未核实';
 }
 function usage(){
  if(q.t||q.text)return '';
  const started=db.events.filter(e=>e.kind==='idea.start'&&(!q.p||e.project_id===q.p));
  if(!started.length)return '';
  const receipts=db.events.filter(e=>e.kind==='idea.finish'&&(!q.p||e.project_id===q.p));
  const measured=receipts.map(e=>e.evidence.tokens).filter(Boolean);
  const unsent=receipts.filter(e=>e.evidence.outcome==='unsent').length;
  const missing=started.length-measured.length-unsent;
  return box('需求助手 · 单独计量',line('<b>非缓存 '+(measured.length?num(sum(measured)):'待核实')+' token</b>　缓存 '+(measured.length?num(sum(measured,'cached')):'待核实'),
   small('已计量 '+measured.length+' 次'+(unsent?' · 未发送 '+unsent+' 次':'')+(missing?' · 待核实 '+missing+' 次':'')))+
   small('按项目统计整理文字的用量，未计入下方任务执行。仅记录时间、状态和 token。')+
   '<details><summary>最近的整理回执</summary>'+receipts.slice(-20).reverse().map(e=>
    '<p>'+esc(date(e.observed_at))+' · '+esc(project(e.project_id)?.name)+' · '+esc(meter(e.evidence))+'</p>').join('')+'</details>');
 }
 function reset(pid,tid){
  sessions.delete(key(pid,tid));
 }
 function launch(pid,initial,valid,apply,existing=null){
  const workspace=db.workspace_tag,nonce=db.nonce,identity=key(pid,existing?.id);
  let state=sessions.get(identity);
  if(!state||state.origin!==initial||state.version!==existing?.version){
   state={origin:initial,version:existing?.version,idea:initial,title:existing?.title||'',prompt:existing?initial:'',
    editing:!!existing,feedback:'',question:'',suggestion:'',receipt:null,note:'',busy:false};
   sessions.set(identity,state);
  }
  const p=project(pid);
  const live=()=>workspace===db.workspace_tag&&nonce===db.nonce&&valid()&&sessions.get(identity)===state;
  const available=()=>pid===db.execution&&project(pid)?.status==='active'&&!db.global_hold?.paused&&!offline;
  const dialog=$('dialog');
  const fork=!!existing?.fork;
  openForm(existing?(fork?'另拟任务':'调整任务 · '+existing.id):'整理想法','<section id="idea-editor"></section>',null);
  const el=$('#idea-editor'),bar=document.createElement('div');
  bar.id='idea-footer';
  dialog.querySelector('footer').append(bar);
  const get=id=>el.querySelector('#idea-'+id)||bar.querySelector('#idea-'+id);
  const mounted=()=>el.isConnected&&dialog.open;
  const raw=(name,label,value,rows,placeholder='')=>'<label for="idea-'+name+'">'+esc(label)+'</label>'+
   '<textarea spellcheck="false" id="idea-'+name+'" rows="'+rows+'" placeholder="'+esc(placeholder)+'">'+'\n'+esc(value)+'</textarea>';
  const notice=message=>{state.note=message;if(mounted())get('note').textContent=message};
  const error=()=>notice('项目、任务或原文已变化，请关闭后重新核对。未覆盖已有内容。');
  const remember=()=>({title:state.title,prompt:state.prompt,question:state.question,suggestion:state.suggestion,feedback:state.feedback});
  function paint(focus=''){
   if(!mounted())return;
   const full=state.editing;
   const canAI=available();
   el.innerHTML='<div class="idea-context"><b>'+esc(p.name)+'</b><span>'+(fork?'原任务保持不变':existing?'未派发 · 只改登记内容':'草稿 · 不会执行任务')+'</span></div>'+
    '<div class="idea-progress" role="status"><span id="idea-note"></span><small id="idea-meter"></small></div>'+
    (!full?'<div>'+raw('idea','先把想法说出来',state.idea,6,'可以写零散的想法、想解决的麻烦和希望保留的做法。')+
     '<div class="idea-sub"><small>不用先写 Prompt</small><small id="idea-count"></small></div></div>':
     '<div class="idea-fields"><label for="idea-title">任务名称</label><input id="idea-title" maxlength="80" value="'+esc(state.title)+'">'+
     raw('prompt','任务说明 · Prompt',state.prompt,state.prompt.length>165?6:4,'写下目标、限制和验收方法。可随时修改。')+
     '<div class="idea-sub"><small>可以直接修改上面的文字</small><small id="idea-count"></small></div></div>'+
     (state.question||state.suggestion?'<div class="idea-question">'+
      (state.question?'<strong>还需要你判断</strong><p>'+esc(state.question)+'</p>':'')+
      (state.suggestion?'<small>建议 · '+esc(state.suggestion.replace(/^建议[：: ]*/,''))+'</small>':'')+'</div>':'')+
     '<details id="idea-discussion"'+(state.question||state.feedback?' open':'')+'><summary>'+(canAI?'继续讨论或重新整理':'补充要求')+'</summary>'+
     raw('feedback','补充要求',state.feedback,2,'写下想保留、删掉或调整的地方')+
     '<div id="idea-add">'+btn('append','直接加到说明')+'<small>不调用 AI</small></div>'+
     '<details id="idea-source"><summary>'+(canAI?'查看一起发送的原想法':'查看原想法')+'</summary>'+
     raw('idea','原想法',state.idea,3)+'</details></details>')+
    '<div id="idea-ai-tools"><div class="idea-buttons">'+
    (canAI?btn('send',full?'重新整理':'AI 整理',full?'':'idea-cta'):'')+
    (!full?btn('manual','直接编辑',canAI?'':'idea-cta'):btn('copy','复制 Prompt')+
     (state.previous?btn('undo','还原上一稿'):'')+(existing&&!fork?'':btn('save','保存草稿')))+'</div>'+
    '<small>'+(canAI?'每点一次整理，'+(full?'原想法、标题、草稿和补充要求':'框内文字')+'会发给 Astra High，使用现有套餐 1 回合。只处理文字，不读项目文件。请勿输入密钥。':
    '当前项目暂不能调用 AI。你仍可直接编辑，不消耗 token。')+'</small></div>'+
    '<div id="idea-guard" hidden></div>';
   bar.hidden=!full;
   bar.innerHTML=full?'<small>'+(existing&&!fork?'修改记录可追溯，原目标保留。':'创建只登记，执行需另行确认。')+'</small>'+
    (existing?'':btn('apply','填回首页'))+btn('finish',existing&&!fork?'核对修改':'创建任务','idea-cta'):'';
   update(get('note'),state.busy?'正在整理，请稍候。可以先关闭，返回这里查看。':state.note);
   update(get('meter'),meter(state.receipt));
   if(full)get('discussion').ontoggle=sync;
   sync();
   if(focus){
    get(focus)?.focus({preventScroll:true});
    $('#fields').scrollTop=0;
   }
  }
  function sync(){
   if(!mounted())return;
   const full=state.editing;
   const length=(full?state.prompt:state.idea).length,max=full?1200:4000;
   const ready=state.prompt.trim()&&state.prompt.length<=1200&&state.title.trim()&&state.title.length<=80;
   update(get('count'),num(length)+' / '+num(max));
   get('count').classList.toggle('idea-over',length>max);
   for(const node of el.querySelectorAll('button,textarea,input'))node.disabled=state.busy;
   if(get('send')){
    const send=get('send');
    send.disabled=state.busy||!available()||(!state.idea.trim()&&!state.prompt.trim())||state.idea.length>4000||
      state.feedback.length>1200||state.prompt.length>1200||state.title.length>80;
    update(send,state.busy?'整理中…':state.feedback.trim()?'继续整理':state.receipt?.outcome==='completed'?'重新整理':'AI 整理');
   }
   if(get('manual'))get('manual').disabled=state.busy;
   if(full){
    const extra=!!state.feedback.trim();
    get('add').hidden=!extra;
    get('append').disabled=state.busy||(state.prompt.trim()+'\n'+state.feedback.trim()).trim().length>1200;
    get('finish').disabled=state.busy||!ready||offline||extra;
    for(const id of ['save','apply','copy'])if(get(id))get(id).disabled=state.busy||!state.prompt.trim()||(id!=='copy'&&(state.prompt.length>1200||extra));
   }
   if(!state.busy){
    const problem=length>max?'请缩短文字，原文已保留。':state.feedback.length>1200?'补充要求最多 1,200 字。':
     full&&state.idea.length>4000?'原想法超过 4,000 字，可展开修改后再整理。':
     full&&state.feedback.trim()?'补充尚未写入。可直接加到说明，或清空后再保存。':
     full&&state.title.length>80?'任务名称最多 80 字。':full&&!state.title.trim()?'记录任务前请填写名称。':'';
    update(get('note'),problem||state.note);
   }
  }
  function guard(question,label,done){
   const pane=get('guard');
   pane.hidden=false;
   pane.innerHTML='<p>'+esc(question)+'</p><div class="idea-buttons">'+btn('back','返回编辑')+btn('accept',label,'idea-cta')+'</div>';
   get('back').onclick=()=>{pane.hidden=true;get('prompt')?.focus()};
   get('accept').onclick=e=>{
    if(!e.isTrusted||state.busy||!live())return error();
    pane.hidden=true;done();
   };
   get('back').focus();
  }
  async function organize(){
   const request_id=crypto.randomUUID();
   const {idea,title,prompt,feedback}=state;
   state.busy=true;state.note='';state.receipt=null;get('guard').hidden=true;
   get('meter').textContent='';$('#fields').scrollTop=0;
   update(get('note'),'正在整理，请稍候。只发送这一次，不会自动重试。');sync();
   try{
    const result=await post('idea',{project_id:pid,action:'organize',request_id,idea,title,prompt,feedback});
    if(result.request_id!==request_id||result.project_id!==pid)throw Error('请求标识不一致，未采用结果。');
    state.receipt=result.receipt;
    if(!result.draft||result.error)state.note=result.error||'未收到完整草稿，原文已保留。';
    else{
     if(state.editing)state.previous=remember();
     Object.assign(state,result.draft,{feedback:'',editing:true,note:'已整理，请核对原意。'});
    }
   }catch(e){
    state.note=e.definite?e.message:'未能确认结果，请先查看用量记录。没有自动重试。';
   }finally{
    state.busy=false;
    if(mounted())paint(state.editing?'prompt':'idea');
    else state.resume?.();
   }
  }
  const resume=()=>{if(mounted())paint()};
  state.resume=resume;
  dialog.addEventListener('close',()=>{if(state.resume===resume)delete state.resume},{once:true});
  el.oninput=e=>{
   const name=e.target.id.slice(5);
   if(!['idea','title','prompt','feedback'].includes(name)||state.busy)return;
   state[name]=e.target.value;
   state.note='';get('guard').hidden=true;sync();
  };
  bar.onclick=el.onclick=async e=>{
   const button=e.target.closest('button');
   if(!button||!e.isTrusted||button.disabled||state.busy)return;
   if(!live())return error();
   const id=button.id.slice(5);
   if(id==='manual'){
    const first=state.idea.trim().split(/[。！？\n]|[.!?]\s/u,1)[0].trim();
    state.title=FirstGoal.prepare(first||state.idea)?.title||state.idea.trim().slice(0,56).replace(/[\uD800-\uDBFF]$/,'');
    state.prompt=state.idea;state.editing=true;state.note='手动编辑 · 没有调用 AI。';
    return paint('prompt');
   }
   if(id==='send'&&available()&&!document.hidden&&document.hasFocus()&&navigator.userActivation?.isActive)return organize();
   if(id==='append'){
    state.previous=remember();
    state.prompt=(state.prompt.trim()+'\n'+state.feedback.trim()).trim();
    state.feedback='';state.note='已加到任务说明，没有调用 AI。';
    return paint('prompt');
   }
   if(id==='undo'&&state.previous){
    const saved=remember();Object.assign(state,state.previous);state.previous=saved;
    state.note='已还原。再次点击可切回。';return paint('prompt');
   }
   if(id==='copy'){
    try{await navigator.clipboard.writeText(state.prompt);notice('已复制任务说明。')}
    catch{get('prompt').select();notice('已选中文字，请按 Ctrl+C 复制。')}
   }
   if(id==='save'){
    const before=GoalDrafts.lookup(workspace,pid);
    if(before.error)return notice('浏览器存储不可用，已保留当前输入。');
    const save=()=>{
     try{
      GoalDrafts.write(workspace,pid,state.prompt,before.raw);
      notice('已保存任务说明，7 天内可从首页恢复。标题、原想法和讨论不随草稿保存。');
      GoalDrafts.refresh();
     }catch{notice('保存失败或原草稿已变化。当前内容仍在，请重新核对。')}
    };
    if(before.saved&&before.saved.text!==state.prompt)return guard('用当前任务说明替换这个项目已保存的草稿？','确认保存',save);
    save();
   }
   if(id==='apply'){
    if(!apply(state.prompt))return error();
    state.origin=state.prompt;
    dialog.close();$('#goal-input')?.focus();
   }
   if(id==='finish'){
    const values={title:state.title.trim(),goal:state.prompt.trim(),valid:live,customId:state.customId,
     revise:(title,goal,customId)=>{
      if(state.title!==title||state.prompt!==goal)state.previous=remember();
      state.title=title;state.prompt=goal;state.note='';state.customId=customId;
      launch(pid,initial,valid,apply,existing);
     }};
    if(existing)return apply(values);
    return action('new',{...values,p:pid,fromIdea:true});
   }
  };
  paint(state.editing?'prompt':'idea');
 }
 return {launch,reset,usage};
})();
