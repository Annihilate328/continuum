'use strict';
const AccessSteps=(()=>{
 function rows(p){
  return ProjectCapabilities.describe({
   active:p.status==='active',read:p.id===db.execution,
   development:db.templates.some(v=>v.project_id===p.id&&!!v.value),held:!!db.global_hold.paused
  });
 }
 function panel(p){
  const caps=rows(p);
  const cards='<div class="access-cards">'+caps.map(c=>
   '<div data-access="'+c.id+'">'+line('<b>'+esc(c.name)+'</b>',pill(c.status==='待开通'?'limited':c.status==='已暂停'?'paused':'accepted',c.status))+
   '<p>'+esc(c.detail)+'</p></div>').join('')+'</div>';
  const request='请帮我核对 Continuum 项目 '+JSON.stringify(p.id)+' 的执行条件。我希望先了解只读检查、隔离开发各需要哪些文件和权限。请先列出建议范围、检查方式和写回影响，等我逐项确认。这条消息不授权读取项目文件、派发或修改。';
  const need=caps.some(c=>c.status==='待开通');
  const help='<details class="access-help" data-log="access-'+esc(p.id)+'"><summary>'+(need?'怎样开通执行？':'权限与授权说明')+'</summary>'+
   '<ol><li>把下方说明复制到主控对话，选择只读检查或隔离开发。</li><li>核对本机目录和允许访问的文件。开发还要确认可写文件和检查方式。</li>'+
   '<li>确认后回到这里点“重新核对”。每次下达前仍要确认任务和范围。</li></ol>'+
   '<label>申请说明<textarea rows="3" readonly>'+esc(request)+'</textarea></label>'+
   '<div class="actions"><button type="button" data-access-copy>复制申请说明</button><span role="status"></span></div></details>';
  return '<section class="access-panel">'+line('<h2>项目能力</h2>','<button type="button" data-access-reload>'+icon('pulse',16)+'重新核对</button>')+
   cards+help+'</section>';
 }
 document.addEventListener('click',async e=>{
  const control=e.target.closest('[data-access-copy],[data-access-reload]');
  if(!control||!e.isTrusted||route!=='project')return;
  if(control.hasAttribute('data-access-reload')){
   await refresh(true);
   $('#alert').textContent=offline?'服务未连接，保留上次状态。':'已回读本机项目设置，未更改授权。';
   $('#alert').className=offline?'':'confirmed';
   return;
  }
  const area=control.closest('details').querySelector('textarea'),note=control.nextElementSibling;
  try{
   await navigator.clipboard.writeText(area.value);
   note.textContent='已复制，尚未发送。';
  }catch{
   area.focus();area.select();note.textContent='请按 Ctrl+C 复制所选说明。';
  }
 });
 function error(issue){
  const hint=$('#hint'),field=$('dialog input[name=root]');
  if(!field||!issue)return false;
  hint.textContent=issue.message;
  if(issue.isFile){
   $('#intake-result').textContent='请选择文件夹后再添加。';
   field.setCustomValidity(issue.message);
  }
  field.setAttribute('aria-describedby','intake-path-help hint');field.setAttribute('aria-invalid',String(issue.focus));
  if(issue.parent){
   const parent=document.createElement('button');
   parent.type='button';parent.id='intake-parent';parent.textContent='改用上级目录';
   parent.onclick=()=>{
    field.value=issue.parent;
    field.dispatchEvent(new Event('input',{bubbles:true}));
    field.focus();
   };
   hint.append(' ',parent);
  }
  if(issue.focus)field.focus();
  return true;
 }
 return {panel,error};
})();
