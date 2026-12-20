'use strict';
const LocalDesk=(()=>{
 const status={ready:'运行环境检查通过',limited:'基础功能可用，部分能力待配置',unknown:'暂无检查结果',blocked:'需要先处理必需项'};
 let serial=0,last;
 function page(){
  return title('本机维护','检查当前运行环境、迁移文件模板或备份管理记录。这里不会登录或调用 Codex。',
    link('quality','源码版本',{p:db.execution},'button','shield')+b('local.refresh','重新体检','restart'))+
   '<section id="local-panel" aria-live="polite">'+empty('正在核对本机服务与管理库…')+'</section>';
 }
 const digest=(v)=>'<code class="local-digest">'+esc(v)+'</code>';
 function advice(item){
  return window.SetupAdvice?SetupAdvice.describe(item.id,item.status):item.text;
 }
 function start(data){
  const result=data.startup;
  if(!result)return empty('请重新打开本机维护核对启动条件。');
  const lookup=new Map(data.items.map(item=>[item.id,item]));
  const head=result.ready?'可以添加第一个项目':'请先核对启动条件';
  const essential=result.ready?'Python、SQLite、界面与本机记录已通过检查。':
   result.required.map(k=>lookup.get(k)?.label||k).join('、')+' 需要核对。';
  const tools=['git','node','codex','host'].map((k,i)=>{
   const item=lookup.get(k),ok=result.found.includes(k);
   return '<div class="startup-item" data-tool="'+k+'"><div><b>'+['Git','Node.js','Codex 程序','项目执行入口'][i]+'</b>'+
    '<span class="'+(ok?'startup-ok':'startup-muted')+'">'+(ok?(i===3?'已配置':'已找到'):(i===3?'待配置':'未确认'))+'</span></div>'+
    small(advice(item||{id:k,status:'unknown',text:'请打开本机维护核对。'}))+'</div>';
  }).join('');
  const fixes=result.required.map(k=>'<p>'+esc(advice(lookup.get(k)||{id:k,status:'unknown'}))+'</p>').join('');
  return '<div class="startup-heading"><div><strong>'+esc(head)+'</strong>'+small(essential)+'</div>'+
    link('local','本机维护',{},'button','sliders')+'</div>'+fixes+
    '<div class="startup-options">'+tools+'</div>'+small('这四项均为选配。检查过程不会调用 Codex，也不会检查登录状态。');
 }
 function health(data){
  const v=data.coverage;
  if(!v||!window.RepairAdvice)return '';
  const op=RepairAdvice.pick(v);
  const colors={current:'accepted',behind:'pending',absent:'pending',invalid:'failed',diverged:'failed'};
  const title={current:'请求记录已覆盖',behind:'有新增请求',diverged:'记录有差异',absent:'尚无维护页备份',invalid:'备份待核实',unavailable:'管理库待核实'};
  const vtext={current:'最新备份已通过摘要、完整性和外键检查。',behind:'已有请求记录一致，可另建备份覆盖后续执行。',absent:'可以创建第一份本机管理库备份。',diverged:'两份记录中存在状态变化或额外请求，请先核实来源。',invalid:'无法核对备份清单、摘要或完整性。保留原件，检查文件和空间。',unavailable:'当前管理记录不能安全读取。请先核对数据库和服务目录。'};
  const more=op==='backup'?b('local.protect','补齐并复验','database','primary'):
   op==='reconcile'?link('watch','核对未知回合',{},'button','shield'):
   op==='wait'?link('home','查看队列',{section:'queue'},'button','timer'):
   op==='inspect'?b('local.refresh','重新检查','restart','plain'):'';
  const note={reconcile:'有 '+num(v.unknown)+' 条请求的结果尚未确认，先在运行提醒核实原始回执。',wait:'有在途协作、审批或本机操作。结束后再备份。',manual:'此工作区仅支持查阅。'};
  const latest=data.backups.find(r=>r.id===v.id);
  const factual=latest?'<p>'+esc(date(v.at))+' 的备份 · '+num(v.same)+' / '+num(v.total)+' 条请求记录一致　'+
    (v.missing?'未收录 '+num(v.missing)+' 个　':'')+(v.changed?'有变化 '+num(v.changed)+' 个　':'')+(v.extra?'仅备份有 '+num(v.extra)+' 个':'')+'</p>':'';
  const details=latest?'<details data-log="coverage-proof"><summary>核对依据与范围</summary>'+
   '<p>按请求统计，含未建立回合的记录。按请求编号逐项比对任务、模型、状态、宿主标识、时间和 token。另有事件记录 '+num(latest.counts.events)+' / '+num(data.counts.events)+' 条，数量只作参考。</p>'+
   small('最新备份 SHA-256')+digest(v.sha256)+'</details>':'';
  return '<div id="coverage" data-status="'+esc(v.state)+'" data-remedy="'+esc(op)+'">'+
   box('执行记录保护',line(pill(colors[v.state]||'pending',title[v.state]||'待核对'),more)+factual+
     '<p>'+esc(vtext[v.state]||'请核对本机原始记录。')+'</p>'+(note[op]?small(note[op]):'')+
     details+small('仅核对维护页登记的备份。补齐会另建副本，保留原库与旧备份，不恢复权限或重发任务。'))+'</div>';
 }
 let release=null;
 const releaseStates={ready:'可生成本机包',conflict:'同名文件不一致',built:'已生成 · 待独立核验',verified:'独立核验通过',stale:'新版待独立核验',unavailable:'尚未核对'};
 function releaseInfo(v){
  const stage=v&&window.ReleaseState?.describe(v);
  if(!v||!releaseStates[stage]||stage==='unavailable')return empty('先核对本机程序和清单。不会连接 Git、上传文件或包含项目运行数据。');
  return '<div class="local-summary" data-release="'+esc(stage)+'">'+small('核对于 '+date(v.at))+
   line(pill(stage==='verified'?'accepted':stage==='conflict'?'failed':'pending',releaseStates[stage]),
    small(num(v.files)+' 个程序文件和一份清单 · '+num(v.package_size)+' 字节'))+
   digest('records/live/'+v.file)+'<p>重建 SHA-256</p>'+digest(v.preview)+
   (stage==='conflict'?'<p>保留原件。请核对同名文件的来源和实际内容。</p>'+digest(v.saved):'')+
   (stage==='verified'?small('核验记录 #'+v.event+' 与本次重建和文件回读一致。'):
    stage==='stale'?small('上次独立核验对应其他版本。请用本次摘要重新核验。'):
    stage==='ready'?small('核对通过后可新建程序包，同名文件不会覆盖。'):'')+'</div>';
 }
 function packageCard(){
  if(!window.ReleaseState)return '';
  return '<div id="local-release">'+box('本机程序包','<div id="package-proof" aria-live="polite">'+releaseInfo(release)+'</div>'+
   small('仅包含运行程序、启动入口和说明。管理库和备份单独保留在本机。'),
   b('local.package','核对发布包','shield','plain')+
    (release&&ReleaseState.describe(release)==='ready'?b('local.build','生成本机包','database','primary'):'')
  )+'</div>';
 }
 async function previewPackage(){
  const area=$('#local-release');
  if(!area)return;
  const button=area.querySelector('[data-op="local.package"]');
  button.disabled=true;
  const old=serial;
  try{
   const v=await post('local',{action:'release.check'});
   if(!area.isConnected||old!==serial)return;
   release=v;
   area.outerHTML=packageCard();
   $('#local-release button')?.focus({preventScroll:true});
  }catch(err){
   if(!area.isConnected)return;
   release=null;
   area.outerHTML=packageCard();
   $('#package-proof').textContent=err.message+' 请检查本机程序文件是否齐全。';
  }
 }
 function card(data){
  const result=RuntimeHealth.summarize(data.items);
  const rows=data.items.map(r=>'<div class="local-item">'+line('<b>'+esc(r.label)+'</b>',
   pill(r.status==='ok'?'accepted':r.required?'failed':'pending',r.status==='ok'?(r.id==='host'?'已配置':r.id==='node'?'已找到':'可用'):r.status==='unknown'?'待配置':'需检查'))+
   small(r.text)+(r.status!=='ok'&&window.SetupAdvice?'<p class="startup-action">'+esc(advice(r))+'</p>':'')+'</div>').join('');
  const support=box(status[result.status],'<div class="local-items">'+rows+'</div>',
   small(date(data.at)+' · '+result.passed+' / '+data.items.length+' 项可用'));
  const prior=data.backups.map(v=>'<details class="local-snapshot" data-log="backup-'+v.id+'"><summary>'+
   esc(date(v.at))+'　'+num(v.counts.projects)+' 项目 · '+num(v.counts.jobs)+' 条请求记录 · '+(v.size/1048576).toFixed(2)+' MiB</summary>'+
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
  return box('打开与停止','<p>双击工作区根目录的 <code>start.cmd</code>。关闭网页后服务仍在本机运行，再次双击可返回。</p>'+
    small('遇到启动问题可运行 start.cmd --check。停止前会核对所有项目的执行、排队和待处理请求。'),
    b('local.stop','停止本机服务','stop'))+
   health(data)+packageCard()+support+'<div class="local-tools">'+backups+profile+'</div>';
 }
 async function sync(){
  const target=$('#local-panel')||$('#startup-panel'),stamp=++serial;
  if(!target||target.closest('.first-checks:not([open])')){release=null;return}
  if(offline){target.innerHTML=empty('请连接本机服务后再核对。');return}
  const opened=[...target.querySelectorAll('details[open]')].map(v=>v.dataset.log);
  try{
   if(target.id==='local-panel')last=null;
   const response=await fetch('/api/local',{headers:{'X-Continuum':db.nonce},signal:AbortSignal.timeout(12000)});
   const data=await response.json();
   if(!response.ok)throw Error(data.error||'体检未完成');
   if(stamp!==serial||!target.isConnected)return;
   if(target.id==='startup-panel'){target.innerHTML=start(data);return}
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
  openForm(title,'<div class="local-summary"><p>完整性和外键检查通过。'+num(v.counts.projects)+' 个项目，'+num(v.counts.events)+' 条事件，'+num(v.counts.jobs)+' 条宿主请求记录，含未启动的请求。</p>'+
   digest(where)+'<p>SHA-256</p>'+digest(v.sha256)+'</div>',()=>{},'完成');
 }
 function action(op,x,id){
  if(op==='local.stop'){
   const stop=async()=>{
    const reply=await post('local',{action:'stop',confirm:'idle-only'});
    if(!reply.stopping)throw Error('尚未收到停止回执。');
    serviceStopped=true;offline=true;ticket++;clearTimeout(timerId);
    $('#health').textContent='已请求停止';$('#health').className='offline';
    $('#health').removeAttribute('aria-label');
    openForm('本机服务正在停止','<p>现在可以关闭这个页面。下次双击工作区根目录的 <code>start.cmd</code> 重新打开。</p>'+
     small('已登记的任务和本机记录保留。'),null);
    $('#alert').textContent='已确认停止本机服务。双击 start.cmd 后可刷新此页。';
   };
   stop.human=true;
   return openForm('停止本机服务？','<p>所有项目的页面都会断开。只想离开时，直接关闭浏览器标签即可。</p>'+
    '<p>请先保存想保留的草稿。仍有执行、待核实回合、协作、排队或审批时，服务会拒绝停止。</p>',stop,'确认停止');
  }
  if(op==='local.refresh'){release=null;return sync()}
  if(!last||route!=='local')return;
  const data=last;
  if(op==='local.package')return previewPackage();
  if(op==='local.build'&&release&&ReleaseState.describe(release)==='ready'){
   const selected=release;
   return openForm('生成本机程序包',releaseInfo(selected)+'<p>仅在本机写入上方文件。内容变化时停止。不会提交、推送或更改运行数据。</p>',
    async()=>{
     const proof=await post('local',{action:'release.create',sha256:selected.preview});
     if(proof.saved!==selected.preview||proof.preview!==selected.preview)throw Error('生成后回读有差异。请重新核对。');
     release=proof;
     if($('#local-release'))$('#local-release').outerHTML=packageCard();
     openForm('本机程序包已回读',releaseInfo(proof),null);
    },'确认生成');
  }
  if(op==='local.protect'&&data.coverage&&window.RepairAdvice?.pick(data.coverage)==='backup'){
   const v=data.coverage;
   return openForm('创建新备份并复验','<p>本机管理库有 '+num(v.total)+' 条请求记录。'+
    (v.missing?'最近备份还缺 '+num(v.missing)+' 个。':'')+'将在 records/live/backups 下另建完整副本，包含本机任务内容，请勿外发。</p>'+
    '<p>写入前重新核对情况，完成后检查数据库、文件摘要和每条请求的状态与用量。不改当前管理库，不调用 Codex。</p>',
    async()=>{
     const result=await post('local',{action:'protect',id,stamp:v.stamp});
     await sync();
     const x=last?.coverage;
     if(x?.state!=='current'||x.id!==result.backup.id||x.same!==v.total||x.sha256!==result.backup.sha256)
      throw Error('已创建副本，页面回读尚未确认，请重新体检。');
     summary('新备份已复验 · '+num(x.same)+' 条请求记录一致',result.backup,'records/live/backups/'+x.id+'/control.db');
    },'确认新建并复验');
  }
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
