'use strict';
const ProjectProfile=(()=>{
 const config=p=>db.templates.find(t=>t.project_id===p.id);
 const canRead=p=>p.id===db.execution&&config(p)?.policy?.prefix==='desktop/live/';
 function card(p){
  const read=canRead(p);
  return '<article class="profile-card">'+line('<div><h2>识别项目</h2><p>'+
   (read?'只看 '+esc(config(p).policy.prefix)+' 和 tests 下的源码文件名，建议技术栈、检查及模板范围。':
   '尚未授权读取目录。可粘贴相对文件名，在页面内分析技术栈和预设检查。')+'</p></div>',
   (read?b('profile.read','识别文件与检查','folder','',{p:p.id}):'')+
   b('profile.manual','粘贴文件名','','plain',{p:p.id}))+'</article>';
 }
 function valid(value){
  const paths=value.replaceAll('\\','/').split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
  if(!paths.length||paths.length>600||paths.some(s=>s.length>180||s.split('/').some(v=>!v||
    /[<>:"|?*\x00-\x1F]/.test(v)||v.startsWith('.')||v.endsWith('.')||v.toLowerCase().includes('.private'))))
   throw Error('每行一个相对文件名，最多 600 行。请去掉盘符、隐藏项和无效路径');
  return [...new Set(paths)];
 }
 function manual(p){
  openForm('从文件名识别 · '+p.name,
   '<p>仅在页面内处理，不会发送文件名。请勿粘贴文件正文、密钥或个人信息。</p>'+
   field('names','相对文件名，每行一个','<textarea name="names" rows="8" maxlength="48000" required autocomplete="off" spellcheck="false"></textarea>'),
   v=>preview(p,{paths:valid(v.names)}),'识别技术栈');
 }
 async function inspect(p){
  if(!canRead(p)||offline)return;
  const rev=config(p).revision;
  const key=crypto.randomUUID();
  openForm('正在识别 · '+p.name,'<p id="inventory-running" data-check="'+key+'">仅核对授权范围内的源码文件名…</p>',()=>{},'正在核对');
  $('dialog .primary').disabled=true;
  const current=()=>$('dialog').open&&$('#inventory-running')?.dataset.check===key;
  try{
   const result=await post('inventory',{action:'inspect',project_id:p.id,revision:rev},AbortSignal.timeout(8000));
   if(!current())return;
   if(result.project_id!==p.id||result.revision!==config(p)?.revision||result.prefix!==config(p).policy.prefix)
    throw Error('项目范围刚刚更新，请重新识别');
   preview(p,result);
  }catch(error){
   if(current())openForm('没有读取文件名','<p>'+esc(error.message)+'</p><p>可重新核对项目范围，或只粘贴相对文件名。</p>',()=>manual(p),'手动提供名称');
  }
 }
 function preview(p,result){
  const {paths,at,partial}=result;
  const g=config(p),live=!!at&&canRead(p),editable=live&&!g.bound;
  const snapshot=StackProfile.describe(paths);
  const value=live?g.value:null;
  const inputs=value?.inputs||[],targets=Object.values(value?.targets||{}).flat();
  const groups=new Map();
  if(editable){
   for(const name of [...inputs,g.policy.probe])groups.set(name,'input');
   for(const key of ['a','b'])for(const name of value?.targets[key]||[])groups.set(name,key);
  }
  const choices=()=>Object.fromEntries(['input','a','b'].map(key=>[key,
   [...groups.entries()].filter(row=>row[1]===key).map(row=>row[0])]));
  const parts=snapshot.stacks.map(v=>'<span>'+esc(v.name)+' <b>'+v.count+'</b></span>').join('');
  const label=live?'名称快照 · '+date(at):'仅依据你粘贴的名称';
  openForm('文件与检查 · '+p.name,'<div class="profile-view">'+
   small(label+' · '+(partial?'仅前 ':'共 ')+snapshot.total+' 个文件')+
   '<div class="profile-tags">'+(parts||'没有识别到支持的类型')+'</div>'+
   '<p>可选检查　'+esc(snapshot.checks.join('、')||'暂无适配的预设检查')+'</p>'+
   small('仅依据文件名推荐，未运行检查。'+(editable?'选好文件后核对模板，保存时另行确认。':live?'当前模板正在使用，只能查看。':'不会读取目录或获得执行权限。'))+
   '<label class="profile-search">筛选相关文件<input type="search" id="profile-query" autocomplete="off" placeholder="输入文件名或关键词"></label>'+
   '<div id="profile-group" role="status"></div><div id="profile-results"></div></div>',
   ()=>{
    if(!editable)return;
    const {input,a,b}=choices();
    if(config(p)?.revision!==g.revision||config(p).bound||!canRead(p))throw Error('模板或授权状态已变化，请重新识别');
    if(input.length>8||!a.length||a.length>4||b.length>4)throw Error('最多 8 个只读输入，A 组 1 至 4 个，B 组最多 4 个');
    ProjectConsole.action('setup.edit',p);
    for(const [key,files] of Object.entries({inputs:input,a,b}))$('dialog form').elements[key].value=files.join('\n');
    $('#fields .setup-form').insertAdjacentHTML('afterbegin','<p class="profile-warning">当前是未保存的草稿。请检查全部范围，保存会替换模板，不会派发任务。</p>');
   },editable?'核对模板草稿':'返回项目');
  function counts(){
   const {input,a,b}=choices();
   $('#profile-group').textContent=editable?'草稿　只读 '+input.length+' / 8　A '+a.length+' / 4　B '+b.length+' / 4':'';
  }
  function render(){
   const {items,matches}=FileAdvice.suggest(paths,{inputs,targets,query:$('#profile-query').value});
   $('#profile-results').innerHTML=small('匹配 '+matches+' 个文件'+(matches>20?' · 显示前 20 个，请缩小范围':''))+
    items.map(item=>{
     const path=item.path;
     const state={target:'模板目标',input:'只读输入',candidate:'候选文件',reference:'仅供参考'}[item.group];
     const choice=editable&&path!==g.policy.probe?'<select data-path="'+esc(path)+'" aria-label="'+esc(path)+' 的拟议用途">'+
      [['','不加入'],['input','只读输入'],['a','拟修改 A'],['b','拟修改 B']].map(([k,v])=>opt(k,v,groups.get(path))).join('')+'</select>':'';
     return '<div class="profile-file"><div><code>'+esc(path)+'</code>'+small((live?state+' · ':'')+(item.check||'没有预设检查'))+'</div>'+choice+'</div>';
    }).join('');
   counts();
  }
  $('#profile-query').oninput=render;
  $('#profile-query').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();render()}};
  $('#profile-results').onchange=e=>{
   const name=e.target.dataset.path;
   if(!editable||!paths.includes(name)||name===g.policy.probe)return;
   if(e.target.value)groups.set(name,e.target.value);
   else groups.delete(name);
   counts();
  };
  render();
 }
 return {card,inspect,manual};
})();
