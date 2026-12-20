'use strict';
// First use only records a project and the user's words. No automatic Codex action lives here.
const FirstEntry=(()=>{
 const drafts=new Map(),owners=new WeakMap();
 const slot=p=>JSON.stringify([db.workspace_tag,p.id,p.root]);
 const enabled=p=>db.execution===p.id||db.templates.some(t=>t.project_id===p.id&&t.value);
 const justStarting=(p,list)=>!enabled(p)&&p.status==='active'&&!q.section&&list.length<=1&&
  list.every(t=>t.status==='open'&&!t.parent&&!t.assignments.length&&!t.flow_id&&!Roadmap.assigned(t)&&!executions(t).length);
 function welcome(){
  return '<div class="first-workspace"><article class="first-welcome">'+FirstSteps.render('empty','')+
   '<p>选择已有项目的文件夹。还没有文件夹？先在文件资源管理器中新建一个，再回到这里选择。</p>'+
   b('project','添加已有文件夹','folder','primary')+
   '<small>文件留在原处。下一步即可记录目标，无需开通 Codex。</small></article>'+
   '<details class="first-checks" data-log="startup"><summary>查看本机环境检查</summary>'+
   '<section id="startup-panel" aria-live="polite" aria-label="启动检查">'+empty('正在核对本机环境…')+'</section></details></div>';
 }
 function next(p,t){
  const body=t?'<article class="first-summary">'+small('已保存在本机 · 未派发')+
   '<h2>'+esc(t.title)+'</h2><div class="actions">'+link('task','查看任务',loc(t),'button primary','right')+
   b('new','再记一个目标','plus','',{p:p.id})+link('project','查看完整项目',{p:p.id,section:'overview'},'button plain')+'</div></article>':
   '<article id="first-entry" data-project="'+esc(p.id)+'">'+FirstSteps.render('goal',p.name)+
   '<label for="first-input">想完成什么？</label><textarea id="first-input" rows="4" aria-describedby="first-hint first-note" '+
   'placeholder="用自己的话写下想要的结果"></textarea>'+
   '<div class="first-feedback"><span id="first-hint" role="status"></span>'+
   '<details id="first-title" hidden><summary>查看自动标题</summary><p></p></details>'+
   '<span id="first-length"></span></div><p id="first-note">只保存在本机。不会运行 Codex、修改文件或消耗 token。</p>'+
   '<div class="actions"><button type="button" id="first-save" class="primary" disabled>记录第一个任务</button>'+
   '<button type="button" id="first-edit" class="plain">自定义标题或编号</button></div>'+
   '<small>未记录的文字仅留在此页面，刷新后丢失。</small></article>';
  return body+'<details data-log="access-first-'+esc(p.id)+'" class="first-access"><summary>怎样执行任务？查看权限与开通说明</summary>'+
   ProjectStart.help(p)+'</details>';
 }
 function panel(p,list,toggle){
  const minimal=justStarting(p,list);
  if(!minimal&&list.length)return null;
  const summary=minimal?next(p,list[0]):ProjectStart.guide(p)+ProjectStart.help(p);
  const extras=(minimal?toggle:'')+GitDesk.anchor(p,'card')+ProjectProfile.card(p)+ProjectConsole.card(p)+
   small('项目编号 · '+p.id)+controls(p)+log(p.id);
  return title(p.name,p.root,minimal||p.status!=='active'?'':toggle)+summary+
   '<details class="first-options" data-log="first-settings-'+esc(p.id)+'"><summary>Git、项目设置与操作记录</summary>'+extras+'</details>';
 }
 function reusable(el){
  const p=project(q.p);
  return !!p&&owners.get(el)===JSON.stringify([slot(p),p.version,p.name]);
 }
 function mount(){
  const block=$('#first-entry'),p=block&&project(block.dataset.project);
  if(!p)return;
  const key=slot(p),input=$('#first-input'),submit=$('#first-save'),edit=$('#first-edit'),hint=$('#first-hint');
  const preview=$('#first-title'),size=$('#first-length');
  const state=drafts.get(key)||{text:'',busy:false,notice:'',unconfirmed:null};
  drafts.set(key,state);
  owners.set(block,JSON.stringify([key,p.version,p.name]));
  if(input.value!==state.text)input.value=state.text;
  const active=()=>route==='project'&&q.p===p.id&&db.workspace_tag&&project(p.id)&&slot(project(p.id))===key;
  function show(){
   const v=FirstGoal.prepare(state.text);
   input.readOnly=state.busy;
   submit.disabled=state.busy||!v||offline||!!state.unconfirmed;
   edit.disabled=state.busy||offline||!!state.unconfirmed||(!v&&!!state.text.trim());
   input.setAttribute('aria-invalid',String(!v&&!!state.text.trim()));
   const length=state.text.trim().length;
   const note=state.notice||(offline?'已离线，重连后可记录。':v?'':
    length>1200?'请缩短目标，最多 1,200 个字符。':length?'目标包含不可用的空字符，请删除后重试。':
    '最多 1,200 个字符，标题自动生成。');
   // Avoid reading the user's text back through a live region on every keystroke.
   if(hint.textContent!==note)hint.textContent=note;
   preview.hidden=!!note||!v;
   if(preview.hidden)preview.open=false;
   preview.querySelector('p').textContent=v?.title||'';
   size.textContent=length&&!state.notice?num(length)+' / 1,200':'';
   submit.textContent=state.busy?'正在记录…':'记录第一个任务';
  }
  input.oninput=()=>{state.text=input.value;if(!state.unconfirmed)state.notice='';show()};
  edit.onclick=e=>{
   if(!e.isTrusted||!active()||edit.disabled||offline)return;
   const v=FirstGoal.prepare(state.text);
   action('new',{p:p.id,goal:v?.goal});
  };
  submit.onclick=async e=>{
   if(!e.isTrusted||!active()||offline||submit.disabled||state.busy||state.unconfirmed)return;
   const v=FirstGoal.prepare(input.value);
   if(!v||p.version!==project(p.id).version||db.tasks.some(t=>t.project_id===p.id))return;
   const request_id=crypto.randomUUID(),task_id='TASK-'+request_id.slice(0,10);
   state.busy=true;state.notice='';show();
   try{
    await post('command',{request_id,project_id:p.id,task_id,action:'task.create',title:v.title,evidence:v.goal});
    await refresh(true);
    if(!active()){drafts.delete(key);return}
    const t=task(p.id,task_id);
    if(!t||t.title!==v.title||!events(p.id,task_id).some(r=>r.kind==='task.create'&&r.evidence===v.goal))throw Error();
    drafts.delete(key);
    Navigation.go(target('task',loc(t)));
    $('#view h1')?.focus({preventScroll:true});
   }catch(err){
    if(!err.definite)state.unconfirmed=task_id;
    state.notice=err.definite?err.message:'请先从项目任务中核对 '+task_id+'，不会重复提交。';
   }finally{
    state.busy=false;
    if(block.isConnected)show();
    else if(active()&&$('#first-entry'))mount();
   }
  };
  show();
 }
 // Optional system checks and Git summary read only after the user asks to see them.
 document.addEventListener('toggle',e=>{
  if(!e.target.open||!e.target.isConnected)return;
  if(e.target.matches('.first-checks')&&!e.target.querySelector('.startup-item'))LocalDesk.sync();
  if(e.target.matches('.first-options')&&!e.target.querySelector('.git-card[data-state]'))GitDesk.sync();
 },true);
 return {panel,mount,welcome,reusable};
})();
