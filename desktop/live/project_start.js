'use strict';
// Registration records one directory. It does not enrol a project for Codex or approve any writes.
const ProjectStart=(()=>{
 // The built-in controls remain usable while optional presentation assets are being installed.
 function fields(){
  if(window.ProjectIntake)return ProjectIntake.render();
  return '<div class="project-intake"><button type="button" id="intake-pick">选择文件夹</button>'+
   input('root','或粘贴本机文件夹路径')+'<div id="intake-result" aria-live="polite"></div>'+
   '<details><summary>修改名称和编号（可选）</summary>'+
   input('name','项目名称','','text','maxlength="80"')+input('project_id','项目编号','','text','maxlength="80"')+
   '</details><p>只关联本机目录。不会修改文件或授予执行权限。</p></div>';
 }
 function summary(v){
  if(window.ProjectIntake)return ProjectIntake.summary(v);
  if(v.state==='duplicate')return '<p>已经添加 '+esc(v.name)+'。可直接打开。</p>'+small(v.root);
  if(v.state==='ready')return '<p>'+esc(v.name)+' · '+esc(v.projectId)+'</p>';
  return small(v.message);
 }
 const normalize=v=>v.trim().replace(/^"([^"]+)"$/,'$1').replaceAll('/','\\')
  .replace(/\\+/g,'\\').replace(/\\\.\\/g,'\\').replace(/\\+$/,'');
 const canonical=v=>normalize(v).toLowerCase();
 const duplicate=root=>db.projects.find(p=>canonical(p.root)===canonical(root));
 function suggestion(name){
  const base=name.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}_-]+/gu,'-')
   .replace(/^-+|-+$/g,'').slice(0,68)||'project';
  const taken=new Set(db.projects.map(p=>p.id.toLowerCase()));
  let id=base;
  for(let n=2;taken.has(id);n++)id=base+'-'+n;
  return id;
 }
 function guide(p){
  if(!window.ProjectGuide&&!p)return box('添加第一个项目','<p>选择已有的本机项目目录。添加项目不会修改文件。</p>',b('project','添加已有文件夹','plus','primary'));
  if(!p)return ProjectGuide.render({state:'empty',name:'',root:'',action:'project',label:'添加已有文件夹'});
  const cfg=db.templates.find(t=>t.project_id===p.id);
  const active=p.status==='active',read=p.id===db.execution;
  const auto=GoalDesk.available()&&read&&RunDesk.spare(cfg);
  const manual=read||cfg?.value;
  const state=!active?'paused':auto?'ready':manual?'manual':'registered';
  const [key,label]=({paused:['project.toggle','恢复项目'],ready:['goal.focus','输入目标'],
   manual:['desk.launch','选择任务方式'],registered:['new','记录第一个任务']})[state];
  if(!window.ProjectGuide)return box('下一步','<p>'+esc(
    state==='registered'?'项目已添加。可以先记录目标，执行任务需要单独授权。':
    state==='paused'?'项目已暂停。':'项目已添加，可以下达任务。')+'</p>',b(key,label,'','primary',{p:p.id}));
  // Give an instruction for the current page. The project is already open.
  const panel=document.createElement('template');
  panel.innerHTML=ProjectGuide.render({state,name:p.name,root:p.root,action:key,label});
  const intro=panel.content.querySelector('.project-guide > p');
  if(intro)intro.textContent={
   paused:'这个项目已暂停。恢复后可继续管理任务。',ready:'项目已就绪。写下目标，核对本次修改范围后即可执行。',
   manual:'项目已添加。选择任务方式，在下达前核对范围。',
   registered:'项目已添加。先记下要做的事，开通 Codex 后再执行。'
  }[state];
  return panel.innerHTML;
 }
 function help(p){
  return AccessSteps.panel(p);
 }
 function open(){
  const opener=Navigation.point(document.activeElement);
  let picking=null,saving=false,customName=false,customId=false,priorFolder='';
  const request_id=crypto.randomUUID();
  openForm('添加已有文件夹',FirstSteps.render('folder','')+fields(),async()=>{
   if(saving||picking)return;
   const v=values();
   if(v.state!=='ready'&&v.state!=='duplicate')throw Error(v.message||'请先选择文件夹');
   saving=true;update();
   let p=v.found;
   try{
    if(!p){
     try{
      const result=await post('command',{request_id,action:'project.create',name:v.name,root:v.root,project_id:v.projectId});
      p=result.entity;
     }catch(e){
      await refresh(true);
      p=duplicate(v.root);
      if(!p){
       if(!e.definite||e.code==='invalid'){
        const kind=e.issue==='file'?'file':e.definite?'invalid':'unknown';
        const issue=FolderRecovery.describe(kind,v.root);
        if(kind==='invalid'&&e.message)issue.message=e.message;
        throw Object.assign(e,{folder:{...issue,isFile:kind==='file'}});
       }
       throw e;
      }
     }
     if(!db.landing)await refresh(true);
    }
    // Complete the project read before focusing the first text box.
    if(db.landing&&!await HomeRead.more())throw Error('暂时无法核对项目，请重连后从项目中心打开');
    if(!alive())return;
    if(!project(p.id)||canonical(project(p.id).root)!==canonical(p.root))
     throw Error('项目路径未核实，请重连后从项目中心打开');
    if(location.hash===target('project',{p:p.id})){$('dialog').close();render();window.scrollTo(0,0)}
    else Navigation.go(target('project',{p:p.id}),Navigation.locate(opener));
    ($('#first-input')||document.querySelector('h1'))?.focus({preventScroll:true});
   }finally{saving=false;if(alive())update()}
  },'添加已有文件夹');
  const form=$('dialog form'),root=form.elements.root,name=form.elements.name,id=form.elements.project_id;
  const pick=$('#intake-pick'),submit=$('dialog .primary'),out=$('#intake-result');
  root.autocomplete='off';root.spellcheck=false;
  const alive=()=>out.isConnected&&$('dialog').open;
  const more=form.querySelector('.project-intake details');
  function values(){
   const v=normalize(root.value),found=duplicate(v);
   if(!v)return {state:'empty'};
   if(!/^[a-z]:\\[^\\]/i.test(v)||v.slice(2).match(/[:*?"<>|\u0000-\u001f]/)||
      v.toLowerCase().includes('.private')||v.split('\\').some(x=>x==='..'||/[. ]$/.test(x)))
    return {state:'invalid',message:'请选择已有文件夹，或粘贴包含盘符的完整本机路径。'};
   if(found)return {state:'duplicate',root:found.root,name:found.name,projectId:found.id,found};
   const fallback=v.split('\\').at(-1).slice(0,80);
   const key=customId?id.value.trim():suggestion(fallback);
   const caption=customName?name.value.trim():fallback;
   const data={root:v,projectId:key,name:caption};
   if(!caption||!key||/\s|[\u0000-\u001f]/.test(key)||caption.length>80||key.length>80)
    return {...data,state:'invalid',message:'展开名称和编号设置，填写项目名称和不含空格的编号。'};
   if(db.projects.some(p=>p.id.toLowerCase()===key.toLowerCase()))
    return {...data,state:'invalid',message:'这个编号已经使用，请展开设置换一个编号。'};
   return {...data,state:'ready'};
  }
  function update(){
   const here=canonical(root.value);
   if(priorFolder!==here)customName=customId=false;
   priorFolder=here;
   const v=values();
   if(!customName)name.value=v.name||'';
   if(!customId)id.value=v.projectId||'';
   const known=v.state==='duplicate';
   more.hidden=known;
   name.disabled=id.disabled=known||saving||!!picking;
   if(picking)out.textContent='请在系统窗口选择文件夹。也可以直接粘贴路径来取消选择。';
   else out.innerHTML=summary({state:v.state,root:v.root||'',name:v.name||'',projectId:v.projectId||'',message:v.message||''});
   submit.textContent=saving?'正在打开…':known?'打开已有项目':v.state==='ready'?'添加并写目标':'添加已有文件夹';
   submit.disabled=saving||!!picking||!['duplicate','ready'].includes(v.state);
   pick.disabled=saving;root.readOnly=saving;
   pick.innerHTML=icon('folder',17)+(picking?'取消选择':'选择文件夹');
  }
  function stopPicking(){
   const request=picking;
   picking=null;
   request?.abort();
  }
  $('dialog').addEventListener('close',stopPicking,{once:true});
  for(const el of [root,name,id])el.oninput=()=>{
   if(el===root){stopPicking();root.setCustomValidity('');root.removeAttribute('aria-invalid');root.setAttribute('aria-describedby','intake-path-help');}
   if(el===name)customName=!!name.value;
   if(el===id)customId=!!id.value;
   $('#hint').textContent='';update();
  };
  pick.onclick=async e=>{
   if(!e.isTrusted||saving)return;
   if(picking){stopPicking();update();root.focus();return}
   root.setCustomValidity('');root.removeAttribute('aria-invalid');root.setAttribute('aria-describedby','intake-path-help');
   if(offline){$('#hint').textContent='服务未连接。可先粘贴路径，连接恢复后再添加。';return}
   const request=picking=new AbortController();
   update();$('#hint').textContent='';
   try{
    const data=await post('folder',{action:'choose'},request.signal);
    if(alive()&&picking===request&&data.root){root.value=data.root;}
   }catch(e){if(alive()&&picking===request)$('#hint').textContent=e.message}
   finally{
    if(picking===request){
     picking=null;
     if(alive()){update();(submit.disabled?root:submit).focus()}
    }
   }
  };
  update();pick.focus();
 }
 document.addEventListener('click',e=>{
  const key=e.target.closest('[data-guide-action]')?.dataset.guideAction;
  if(!key||offline||!db)return;
  if(key==='project')return action('project',{});
  const p=project(q.p);
  if(!p||route!=='project')return;
  if(key==='goal.focus')return GoalDesk.choose(p.id);
  if(['desk.launch','new','project.toggle'].includes(key))action(key,{p:p.id});
 });
 return {open,guide,help};
})();
