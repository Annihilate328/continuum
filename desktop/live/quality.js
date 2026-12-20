'use strict';
const Quality=(()=>{
 const labels={review:'独立验收未通过',readback:'缺少集成回读',failed:'回归有失败项',coverage:'缺少回归数据',missing:'存在无法核实的文件',changed:'后续已有改动',backup:'备份待核实'};
 const record=(id,p)=>db.events.find(e=>e.id===id&&e.project_id===p);
 const receipts=p=>db.events.filter(e=>e.project_id===p&&e.kind==='quality.version'&&
  e.evidence?.type==='quality.version.v1'&&e.source==='本机质量核对 · 验收版本').reverse();
 const restored=e=>db.events.find(r=>r.kind==='quality.restore'&&r.project_id===e.project_id&&
  r.evidence?.version===e.id&&r.evidence.sha256===e.evidence.after.sha256&&r.source==='本机管理台 · 恢复副本');
 const ver=e=>task(e.project_id,e.task_id);
 const sha=value=>value?'<code>'+esc(value)+'</code>':'未取得';
 const branch=(p,e,more={})=>({p,section:'collaboration',flow:e.evidence.workflow,...more});
 function page(){
  if(q.p&&!project(q.p))return title('质量与版本','项目不存在。请选择已登记的项目。',link('projects','项目中心',{},'button'));
  const p=project(q.p)||project(db.execution)||db.projects[0];
  if(!p)return title('质量与版本','登记项目并完成验收后，回到这里核对版本。',link('projects','项目中心',{},'button'));
  const list=receipts(p.id);
  const e=q.v?list.find(v=>String(v.id)===q.v):list[0];
  const top=title('质量与版本','先核对原验收与当前变化，再决定是否恢复一份独立副本。',
   link('home','交付与验收',{p:p.id,section:'delivery'},'button','checked')+link('project','回到项目',{p:p.id},'button','folder'))+
   '<nav aria-label="选择项目" class="memory-projects">'+db.projects.map(r=>link('quality',r.name,{p:r.id},r.id===p.id?'button primary':'button')).join('')+'</nav>';
  const others=db.flows.filter(f=>f.project_id===p.id&&f.development?.integration?.verified&&
   !list.some(e=>e.evidence.workflow===f.id)).reverse();
  const other=others.length?'<details class="review-record" data-log="quality-other"><summary>其他集成记录 · '+others.length+' 份未登记完整源码版本</summary>'+
   others.map(f=>'<div class="quality-row">'+line(link('task',f.task_id,{p:p.id,t:f.task_id},'strong')+
    small('本机集成回读 · '+date(f.development.integration.at)),link('home','分支验收',{p:p.id,section:'collaboration',flow:f.id,pick:'review',inspect:'1'},'button'))+'</div>').join('')+'</details>':'';
  if(!e)return top+box('已登记版本',empty(q.v?'该版本不属于当前项目或尚未登记。':'尚无同时具备回归清单和本机源码备份的版本。'),
    list.length?link('quality','查看最新',{p:p.id},'button'):'')+other;
  const rows=list.map(v=>'<a href="'+esc(target('quality',{p:p.id,v:v.id}))+'" '+(e.id===v.id?'aria-current="true"':'')+'><strong>'+esc(v.task_id)+' · #'+v.id+'</strong>'+
   '<span>'+esc(ver(v)?.title||'历史版本')+'</span>'+small(date(record(v.evidence.receipt,p.id)?.recorded_at))+'</a>').join('');
  const options=list.map(v=>'<option value="'+v.id+'" '+(v.id===e.id?'selected':'')+'>'+esc(v.task_id+' · #'+v.id+' · '+(ver(v)?.title||''))+'</option>').join('');
  const receipt=ReceiptDesk.find(e.id,p.id);
  return top+'<div class="quality-source" data-source-version="'+e.id+'">'+esc(e.task_id)+' · 版本 #'+e.id+
   (receipt?ReceiptDesk.href(receipt,'返回成果','strong'):'')+'</div><div class="quality-panel"><article class="quality-picker"><h2>已登记版本 · '+list.length+'</h2>'+
   '<select id="quality-select" data-owner="'+esc(p.id)+'" aria-label="选择验收版本">'+options+'</select>'+
   '<nav aria-label="选择验收版本">'+rows+'</nav></article><div class="quality-detail" id="quality-detail" data-event="'+e.id+
   '" aria-live="polite">'+empty('正在核对已登记的备份和文件…')+'</div></div>'+other;
 }
 const visible=new WeakMap();
 function workspace(e,w){
  if(!w?.ready)return '<article data-bootstrap="missing">'+line('<h2>仅源码</h2>',pill('pending','缺少启动依据'))+
   '<p>'+esc(w?.reason||'未核实可启动版本。')+'</p>'+small('完整工作区还需核实 desktop/icons.js、.gitignore 和原版程序包。不会借用其他版本的文件。')+'</article>';
  const g=w.git;
  const change=g?g.same?'与已确认文件清单相同':'与提交相比，新增 '+g.new.length+' 份，内容变化 '+g.changed.length+' 份，提交中另有 '+g.extra+' 份':'未取得对应的已确认提交';
  const paths=items=>items.map(p=>'<li>'+esc(p)+'</li>').join('');
  const copied=db.events.find(r=>r.kind==='quality.workspace'&&r.task_id===e.task_id&&r.project_id===e.project_id&&
    r.evidence?.version===e.id&&r.evidence.sha256===w.sha256&&r.source==='本机管理台 · 恢复副本');
  return '<article data-bootstrap="ready">'+line('<h2>可启动工作区</h2>',offline?'':b('quality.workspace','恢复可启动工作区','database','primary',{id:e.id}))+
   '<p>共 '+num(w.count)+' 份文件。源码与文档 '+num(w.sources)+' 份，测试 '+num(w.tests)+' 份，启动与核对依赖 '+w.dependencies.length+' 份。</p>'+
   small('另建目录，保留原件。不会加载历史运行数据、登录或任何执行授权。')+
   '<div class="quality-hash"><b>可运行包</b><code>'+esc(w.program)+'</code>'+sha(w.program_sha256)+
   '<b>已核验源码</b>'+sha(w.source_sha256)+
   '<b>数据库备份 · 单独保留，不随源码还原</b><code>'+esc(w.backup.name)+'</code>'+sha(w.backup.sha256)+
   '<b>Git · 已确认的本机提交</b>'+(g?'<code>'+esc(g.branch+' · '+g.commit+' · #'+g.event)+'</code>':'')+
   small(change+'。只比较历史提交清单，未查询远端。提交和推送须分别确认。')+'</div>'+
   (g&&!g.same?'<details data-log="git-delta-'+e.id+'"><summary>查看提交差异</summary><p>新增</p><ul>'+paths(g.new)+
     '</ul><p>内容变化</p><ul>'+paths(g.changed)+'</ul></details>':'')+
   '<details data-log="restore-parts-'+e.id+'"><summary>核对工作区指纹、外部依赖和测试清单</summary>'+sha(w.sha256)+
   '<ul>'+paths(w.dependencies)+paths(w.test_paths)+'</ul></details>'+
   (copied?small('上次恢复回执 #'+copied.id+' · '+copied.evidence.target+'。历史回执不代表副本仍在。'):'')+'</article>';
 }
 function prepareWorkspace(e,node){
  const w=visible.get(node);
  if(offline||!w?.ready||w.event!==e.id)return;
  const where='records/live/recovered/workspace-'+e.id+'-'+w.sha256.slice(0,12);
  openForm('恢复可启动工作区 · '+e.task_id,
   '<p>将源码、文档、测试、原版图标和运行数据隔离规则恢复到单独目录，共 '+num(w.count)+' 份文件。</p>'+
   '<p>不执行恢复出的代码，不复制管理库、登录、授权或 Git 历史。相同目录会逐项核对，内容不同就停止。</p>'+
   '<div class="quality-hash">目标目录<code>'+esc(where)+'</code>工作区 SHA-256'+sha(w.sha256)+'程序包 SHA-256'+sha(w.program_sha256)+'</div>',
   async()=>{
    const result=await post('quality',{event:e.id,mode:'workspace',sha256:w.sha256});
    if(result.mode!=='workspace'||result.target!==where||result.count!==w.count||result.sha256!==w.sha256||
       result.version!==e.id||result.program!==w.program_sha256||result.source!==w.source_sha256)
     throw Error('还原清单已变化，请保留当前目录核对');
    await refresh(true);
    openForm('已恢复并核对工作区','<p>'+num(result.count)+' 份文件与本版相同。回执 #'+result.receipt+
     '。在该目录下可运行 desktop/live/start.cmd，启动前先关闭其他本机管理服务。</p><div class="quality-hash"><code>'+
     esc(result.target)+'</code></div>',()=>{},'完成');
   },'确认恢复工作区');
 }
 function summary(e,result){
  const v=e.evidence,p=e.project_id,delivered=record(v.receipt,p),proof=restored(e);
  const files=result.files.map(file=>({...file,expected:file.after}));
  const risk=ReleaseRisk.assess({...result,files,tests:v.tests});
  const review=link('home','独立验收',branch(p,e,{pick:'review',inspect:'1'}),'button','checked');
  const checks=v.tests.map(test=>pill(test.exit===0?'accepted':test.exit==null?'unknown':'failed',
    test.name+' · '+(test.exit===0?'通过':test.exit==null?'未核实':'失败'))).join('');
  const title=esc(e.task_id)+' · 版本 #'+e.id+'　'+esc(ver(e)?.title||'');
  const changes=files.reduce((out,f)=>{out.add+=f.insertions||0;out.del+=f.deletions||0;return out},{add:0,del:0});
  const rows=files.map(f=>{
   const note=!f.current?'未取得':f.current===f.after?'一致':'已变化';
   return '<details class="quality-row" data-log="quality-'+e.id+'-'+esc(f.path)+'"><summary><span>'+esc(f.path)+'</span>'+
    '<span class="quality-tally">'+({added:'新增',changed:'修改',removed:'移除'}[f.kind])+
    (f.insertions===null?'　无行数':'　+'+num(f.insertions)+' / −'+num(f.deletions))+'</span>'+
    pill(note==='一致'?'accepted':'pending',note)+'</summary><div class="quality-hash">'+
    (f.before?'变更前'+sha(f.before):'新建文件')+'交付时'+sha(f.after)+'当前'+sha(f.current)+'</div></details>';
  }).join('');
  const touched=risk.drifted+risk.missing;
  return '<article>'+line('<h2>'+title+'</h2>'+small('验收 #'+v.receipt+' · '+date(delivered.recorded_at)),
   link('task','查看任务',{p,t:e.task_id},'button')+(ReceiptDesk.find(e.id,p)?ReceiptDesk.href(ReceiptDesk.find(e.id,p)):'')+review)+
   '<div class="quality-overview">'+
    '<div>原回归通过<b>'+risk.passed+' / '+v.tests.length+'</b></div>'+
    '<div>本次变更<b>'+num(files.length)+' 个文件</b></div>'+
    '<div>与交付相同<b>'+num(files.length-touched)+' / '+files.length+'</b></div></div>'+
   '<div class="quality-note '+risk.level+'"><strong>'+
    esc(risk.reasons.map(v=>labels[v]).join(' · ')||'验收、备份和本次交付文件均已核实')+'</strong>'+
    small('本机核对 '+date(result.captured)+'。'+(touched?'当前与交付不同的文件可展开核对，历史验收结论保留。':'此处仅复核本次交付文件。'))+'</div>'+
   '<details data-log="tests-'+e.id+'"><summary>回归清单与交付范围</summary><div class="quality-checks">'+checks+'</div>'+
    '<p>'+esc(delivered.evidence.summary)+'</p><p>'+esc(delivered.evidence.limits)+'</p></details></article>'+
   workspace(e,result.workspace)+
   '<article>'+line('<h2>源码备份 · '+v.after.count+' 个文件</h2>',b('quality.refresh','重新核对','restart','',{id:e.id})+
    (offline?'':b('quality.restore',proof?'核对已恢复副本':'仅恢复源码','database','',{id:e.id})))+
    '<p>完整恢复此版本的 desktop/live 源码、文档与测试。不覆盖当前工程，不加载数据库、登录或执行权限。</p>'+
    (proof?'<div class="quality-note verified" data-recovered="'+proof.id+'"><strong>恢复回读 #'+proof.id+' · '+proof.evidence.count+' 个文件</strong>'+
     '<code>'+esc(proof.evidence.target)+'</code></div>':'')+
    '<details data-log="hash-'+e.id+'"><summary>查看备份和 SHA-256</summary><div class="quality-hash">'+
     esc('records/live/'+v.after.name)+sha(v.after.sha256)+'</div></details></article>'+
   box('与上一版比较 · +'+num(changes.add)+' / −'+num(changes.del),'<p>展开文件可核对原版、交付与本机摘要。分支代码差异保留在原验收里。</p>'+rows,
    link('home','分支代码差异',branch(p,e,{versions:'1'}),'button','code'));
 }
 let serial=0;
 async function sync(){
  const stamp=++serial,node=$('#quality-detail');
  if(!node)return;
  const e=db.events.find(e=>e.id===Number(node.dataset.event));
  if(offline){node.innerHTML=empty('离线时不能核对本机文件。请恢复连接后再试。');return}
  const open=[...node.querySelectorAll('details[open]')].map(v=>v.dataset.log);
  try{
   const response=await fetch('/api/quality?event='+e.id,{headers:{'X-Continuum':db.nonce},signal:AbortSignal.timeout(12000)});
   const data=await response.json();
   if(!response.ok||data.event!==e.id)throw Error(data.error||'版本核对未通过');
   if(stamp!==serial||!node.isConnected)return;
   visible.set(node,{...data.workspace,event:e.id});
   node.innerHTML=summary(e,data);
   for(const el of node.querySelectorAll('details'))el.open=open.includes(el.dataset.log);
   const current=$('.quality-picker [aria-current]');
   if(current&&current.offsetHeight)current.parentElement.scrollTop=Math.max(0,current.offsetTop-current.parentElement.offsetTop-12);
  }catch(err){
   if(stamp!==serial||!node.isConnected)return;
   node.innerHTML=box('无法核对版本',empty(err.message)+'<p>未执行恢复，请检查文件和服务后重试。</p>',
    b('quality.refresh','重新核对','restart','',{id:e.id}));
  }
 }
 function action(op,x){
  const node=$('#quality-detail');
  if(!node||Number(node.dataset.event)!==x.id)return;
  if(op==='quality.refresh')return sync();
  if(op==='quality.workspace')return prepareWorkspace(db.events.find(e=>e.id===x.id),node);
  if(op!=='quality.restore')return;
  const e=db.events.find(v=>v.id===x.id),meta=e.evidence.after;
  const prior=restored(e);
  const where='records/live/recovered/version-'+e.id+'-'+meta.sha256.slice(0,12)+'/desktop/live';
  openForm(prior?'核对已恢复副本':'恢复为独立副本','<p>'+esc(e.task_id)+' · '+meta.count+' 个文件。'+
   (prior?'重新逐个核对副本。如原目录缺失，将从同一备份恢复。':'仅在服务空闲时创建。')+
   '如已有文件被更改，操作将停止。不会替换正在运行的版本或执行副本。</p><div class="quality-hash">目标目录<code>'+esc(where)+'</code>备份 SHA-256'+sha(meta.sha256)+'</div>',
   async()=>{const result=await post('quality',{event:e.id,sha256:meta.sha256});
     if(result.count!==meta.count||result.target!==where||result.sha256!==meta.sha256)throw Error('回读凭据有变化，请保留副本核对');
     await refresh(true);
     openForm('副本已核对','<p>共 '+num(result.count)+' 个文件，全部与备份一致。回执 #'+result.receipt+'</p><div class="quality-hash"><code>'+esc(result.target)+'</code></div>',()=>{},'完成');
   },prior?'核对副本':'确认恢复副本');
 }
 document.addEventListener('change',e=>{
  if(e.target.id==='quality-select')Navigation.go(target('quality',{p:e.target.dataset.owner,v:e.target.value}));
 });
 return {page,sync,action};
})();
