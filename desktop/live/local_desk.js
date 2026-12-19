'use strict';
const LocalDesk=(()=>{
 const status={ready:'本机检查通过',limited:'基础功能可用，部分能力待配置',unknown:'暂无检查结果',blocked:'需要先处理必需项'};
 let serial=0,last;
 function page(){
  return title('本机维护','检查当前运行环境、迁移文件模板或备份管理记录。这里不会登录或调用 Codex。',
    link('quality','源码版本',{p:db.execution},'button','shield')+b('local.refresh','重新体检','restart'))+
   '<section id="local-panel" aria-live="polite">'+empty('正在核对本机服务与管理库…')+'</section>';
 }
 const digest=(v)=>'<code class="local-digest">'+esc(v)+'</code>';
 function card(data){
  const result=RuntimeHealth.summarize(data.items);
  const rows=data.items.map(r=>'<div class="local-item">'+line('<b>'+esc(r.label)+'</b>',
   pill(r.status==='ok'?'accepted':r.required?'failed':'pending',r.status==='ok'?(r.id==='host'?'已配置':r.id==='node'?'已找到':'可用'):r.status==='unknown'?'待配置':'需检查'))+
   small(r.text)+'</div>').join('');
  const support=box(status[result.status],'<div class="local-items">'+rows+'</div>',
   small(date(data.at)+' · '+result.passed+' / '+data.items.length+' 项可用'));
  const prior=data.backups.map(v=>'<details class="local-snapshot" data-log="backup-'+v.id+'"><summary>'+
   esc(date(v.at))+'　'+num(v.counts.projects)+' 项目 · '+num(v.counts.jobs)+' 回合 · '+(v.size/1048576).toFixed(2)+' MiB</summary>'+
   '<p>备份目录</p>'+digest('records/live/backups/'+v.id)+'<p>数据库 SHA-256</p>'+digest(v.sha256)+
   '<p>恢复副本会重新检查原件摘要、数据库完整性、外键与条目数。</p>'+
   b('local.recover','恢复为独立副本','database','',{id:v.id})+'</details>').join('');
  const backups=box('管理库备份','<p>数据库包含本机项目、任务记录和执行回执。备份只保存在项目内，不能当作可分享的程序包。不会复制登录、执行入口配置或工作副本。</p>'+
   (data.unavailable?'<p role="alert">'+data.unavailable+' 份清单不完整，请保留本机备份并检查。</p>':'')+
   (prior||small(data.can_backup?'还没有通过本页创建的备份。':'首次登记项目后才可备份。')),
   data.can_backup?b('local.backup','创建本机备份','database','primary'):'');
  const profile=box('迁移文件模板','<p>只带相对文件名、执行位与返工次数。目标工作区需要独立项目授权。粘贴后先检查范围，再由你决定是否保存。</p>'+
   (data.revision==null?small('没有空闲且可配置的本机项目。请先核对项目权限和在途任务。'):
    '<p>当前模板 #'+esc(data.revision)+'</p><div class="actions">'+
     (data.profile?b('local.export','查看导出内容','code'):'')+b('local.import','预览导入','sliders')+'</div>'+
     (!data.profile?small('当前版本只导出包含 A、B 两组文件、最多一次返工的标准模板。'):'') ));
  return support+'<div class="local-tools">'+backups+profile+'</div>'+
   box('启动与恢复','<p>从工作区运行 <code>desktop/live/start.cmd</code>。如果已启动，请继续用原窗口。首次启动保持本机命令窗口运行。</p>'+
    '<p>只检查环境可运行 <code>desktop/live/start.cmd --check</code>。源码与管理库分开备份。恢复后不会自动替换当前工程，也不会派发回合。</p>');
 }
 async function sync(){
  const target=$('#local-panel'),stamp=++serial;
  if(!target)return;
  if(offline){target.innerHTML=empty('请连接本机服务后再核对。');return}
  const opened=[...target.querySelectorAll('details[open]')].map(v=>v.dataset.log);
  try{
   const response=await fetch('/api/local',{headers:{'X-Continuum':db.nonce},signal:AbortSignal.timeout(12000)});
   const data=await response.json();
   if(!response.ok)throw Error(data.error||'体检未完成');
   if(stamp!==serial||!target.isConnected)return;
   last=data;
   target.innerHTML=card(data);
   for(const item of target.querySelectorAll('details'))item.open=opened.includes(item.dataset.log);
   if(db.jobs.some(active)||db.flows.some(f=>!Board.ended(f))){
    for(const node of target.querySelectorAll('[data-op="local.backup"],[data-op="local.recover"]')){
     node.disabled=true;node.title='协作结束后可执行';
    }
    if($('[data-op="local.backup"]'))$('[data-op="local.backup"]').closest('article').insertAdjacentHTML('afterbegin',small('有回合或协作未结束，备份和恢复暂不可用。'));
   }
  }catch(err){if(stamp===serial&&target.isConnected)target.innerHTML=empty(err.message)}
 }
 function summary(title,v,where){
  openForm(title,'<div class="local-summary"><p>完整性和外键检查通过。'+num(v.counts.projects)+' 个项目，'+num(v.counts.events)+' 条事件，'+num(v.counts.jobs)+' 个回合。</p>'+
   digest(where)+'<p>SHA-256</p>'+digest(v.sha256)+'</div>',()=>{},'完成');
 }
 function action(op,x,id){
  if(op==='local.refresh')return sync();
  if(!last||route!=='local')return;
  const data=last;
  if(op==='local.backup'&&data.can_backup)return openForm('创建本机备份',
   '<p>在项目的 records/live/backups 目录中创建仅供本机恢复的管理库快照。备份中有项目内容，不能外发。回合和协作均须结束。</p>',
   async()=>{const v=await post('local',{action:'backup',id});
    await sync();summary('管理库已备份',v,'records/live/backups/'+v.id+'/control.db')},'创建备份');
  if(op==='local.recover'){
   const v=data.backups.find(b=>b.id===x.id);
   if(!v)return;
   return openForm('恢复为独立副本','<p>核对 '+esc(date(v.at))+' 的管理库备份并恢复到下方目录。当前管理库、登录和权限保持原样。已存在的副本只做核对。</p>'+
    digest('records/live/restored/'+v.id+'/control.db')+digest(v.sha256),
    async()=>{const result=await post('local',{action:'recover',id:x.id,sha256:v.sha256});
     summary('管理库副本已核对',result,result.target)},'确认恢复副本');
  }
  if(op==='local.export'&&data.profile){
   openForm('查看无授权模板','<p>只在你信任的本机工作区间迁移。选中下方文本自行复制。</p>'+
     field('export','模板内容','<textarea rows="12" readonly name="export" spellcheck="false">'+esc(JSON.stringify(data.profile,null,2))+'</textarea>'),
    ()=>{},'完成');return;
  }
  if(op==='local.import'&&data.revision!=null)return openForm('预览导入',
   field('profile','粘贴模板内容','<textarea name="profile" required maxlength="12000" rows="10" spellcheck="false"></textarea>')+
   '<p>本步仅核对格式、授权范围和本机文件。保存模板后仍需逐任务确认执行。</p>',
   async v=>{
    const r=await post('local',{action:'preview',profile:v.profile,revision:data.revision});
    const t=db.templates.find(a=>a.project_id===r.project_id);
    if(!t||t.bound||t.revision!==r.revision)throw Error('项目状态变化，请刷新');
    ProjectConsole.edit(project(r.project_id),{...t,value:r.value});
   },'核对并打开编辑器');
 }
 return {page,sync,action};
})();
