'use strict';
// Only explicit workflow records produce branches. Clock overlap is shown separately.
const Board=(()=>{
 const order=['plan','a','b','c','d','review'];
 const workerKeys=f=>Object.keys(f.branches||{}).sort();
 const planned=f=>f.team?.rows||f.team?.proposed||[];
 const names=keys=>keys.map(k=>roles[k]||k).join('、');
 function wires(root){
  // CSS decides whether there is room for a left-to-right graph. Every edge
  // comes from the ledger, including a review of an intermediate artifact.
  const layers=root.querySelector('.team-graph__layers');
  if(getComputedStyle(layers).getPropertyValue('--across').trim()!=='1'){
   TeamGraph.sync(root);return;
  }
  const svg=root.querySelector('.team-graph__wires'),origin=svg.getBoundingClientRect();
  const edges=[...svg.children],rects=new Map();
  [...layers.children].forEach((level,col)=>{
   Array.from(level.children).forEach((el,index)=>{
    const r=el.getBoundingClientRect();
    rects.set(el.dataset.teamGraphNode,{col,index,left:r.left-origin.left-1,right:r.right-origin.left+1,
     y:(r.top+r.bottom)/2-origin.top});
   });
  });
  const point=(same,path)=>{
   const direction=p=>{
    const a=rects.get(p.dataset.from),b=rects.get(p.dataset.to);
    if(b.col>a.col+1)return a.index===0?-Infinity:Infinity;
    return p.dataset.from===path.dataset.from?b.y:a.y;
   };
   same.sort((a,b)=>direction(a)-direction(b));
   return (same.indexOf(path)-(same.length-1)/2)*13;
  };
  const detours=edges.filter(p=>rects.get(p.dataset.to).col>rects.get(p.dataset.from).col+1);
  for(const path of edges){
   const {from,to}=path.dataset,a=rects.get(from),b=rects.get(to);
   const y1=a.y+point(edges.filter(p=>p.dataset.from===from),path);
   const y2=b.y+point(edges.filter(p=>p.dataset.to===to),path);
   let line='M'+a.right+' '+y1;
   if(b.col===a.col+1){
    if(Math.abs(y1-y2)>0.5)line+=' H'+((a.right+b.left)/2+(a.index-b.index)*4)+' V'+y2;
   }else{
    // Bypass the consumer column for a direct edge to independent review.
    const above=a.index===0;
    const lanes=detours.filter(p=>(rects.get(p.dataset.from).index===0)===above);
    const lane=lanes.indexOf(path),offset=6+lane*Math.min(6,12/Math.max(1,lanes.length-1));
    const track=above?offset:origin.height-offset;
    line+=' H'+(a.right+7)+' V'+track+' H'+(b.left-8-lane*4)+' V'+y2;
   }
   path.setAttribute('d',line+' H'+b.left+' m-5 -3 l5 3 -5 3');
  }
 }
 const layout=new ResizeObserver(entries=>{for(const v of entries)wires(v.target)});
 const steps={planning:'正在拆解',confirm:'待确认分工',working:'分支执行',reviewing:'独立验收',decision:'待裁决',
              integrating:'待核对集成',blocked:'协作受阻',accepted:'已采纳',stopped:'已停止'};
 const roles={plan:'主控 Agent',a:'分支 A',b:'分支 B',c:'分支 C',d:'分支 D',review:'验收 Agent'};
 const verbs={pass:'通过',revise:'需修订',blocked:'受阻'};
 const auto=f=>['planning','working','reviewing'].includes(f.phase);
 const ended=f=>['accepted','stopped'].includes(f?.phase);
 const all=()=>db.flows||[];
 const get=id=>all().find(v=>v.id===id);
 const job=rid=>db.jobs.find(j=>j.request_id===rid);
 const current=(f,k)=>job(f.nodes[k]?.jobs.at(-1));
 const member=f=>Object.values(f.nodes).map(n=>n.task_id);
 const tied=t=>t&&get(t.flow_id);
 const managing=t=>!!tied(t)&&!ended(tied(t));
 const group=f=>db.jobs.filter(j=>j.flow_id===f.id);
 const attempts=n=>n.jobs.map(job).filter(Boolean);
 const cost=(n,key)=>n.usage?(n.usage.known?.[key]??n.usage[key]):sum(attempts(n),key);
 const pair=f=>f.overlaps?.find(o=>[o.first,o.second].every(id=>[current(f,'a')?.request_id,current(f,'b')?.request_id].includes(id)));
 const openJobs=f=>group(f).some(active);
 const passed=f=>f.review&&workerKeys(f).length>0&&workerKeys(f).every(k=>f.review[k]?.verdict==='pass');
 const paused=f=>f.restart||f.paused||task(f.project_id,f.task_id)?.status==='paused'||
  db.global_hold.paused||project(f.project_id)?.status==='paused';
 const phase=f=>f.development?.integration?.verified?'已集成':ended(f)?steps[f.phase]:f.restart?'中断待恢复':f.paused?'已暂停派发':
  f.continuation?.standby?(f.continuation.ready?'已保存检查点':'准备重启中'):
  f.phase==='decision'&&!passed(f)?'待修订':auto(f)&&f.reason?'等待派发':steps[f.phase]||'待核对';
 const label=j=>{
  const f=get(j.flow_id),n=f?.nodes[j.node];
  return n?(j.node==='plan'?'主控规划':j.node==='review'?'独立验收':RoleGuide.label(f,j.node)+' · '+n.title)+
    (n.jobs.length>1?' #'+(n.jobs.indexOf(j.request_id)+1):''):'Codex · '+j.request_id.slice(0,8);
 };
 const bot=k=>'<span class="bot kind-'+({plan:0,a:1,b:2,c:4,d:5,review:3})[k]+'" aria-hidden="true"><span class="antenna"></span><span class="ears"></span><span class="shell"><span class="visor"><b></b><b></b></span></span></span>';
 const desc=(k,f)=>k==='plan'?'目标拆解':k==='review'?'依赖 '+names(f.nodes[k].depends):roles[k]+(f.development?' · 隔离开发':'');
 const iconButton=(op,title,key,on)=>'<button type="button" data-op="'+op+'" aria-label="'+esc(title)+'" title="'+esc(title)+'" aria-pressed="'+on+'">'+icon(key,18)+'</button>';
 function jobsStage(j){
  if(j.resolved)return 'superseded';
  const f=get(j.flow_id);
  if(!f||j.stage!=='pending')return j.stage;
  if(f.nodes[j.node]?.jobs.at(-1)!==j.request_id)return 'replaced';
  if(f.phase==='stopped')return 'stoppedFlow';
  if(f.phase==='blocked'&&f.blocked_key===j.node)return 'blocked';
  if(f.phase==='decision'&&j.node==='review')return passed(f)?'decision':'revise';
  if(f.phase==='decision'&&f.review?.[j.node]?.verdict)return f.review[j.node].verdict==='pass'?'verified':'revise';
  if(j.node==='plan'&&f.phase!=='planning')return f.phase==='confirm'?'confirm':'planned';
  if(f.reports[j.node])return 'reported';
  return j.stage;
 }
 function stage(f,k){
  const j=current(f,k),n=f.nodes[k];
  if(waiting(f.project_id,n.task_id).some(r=>!r.evidence.agent||r.evidence.agent===j?.request_id))return 'waiting';
  if(j)return jobsStage(j);
  if(ended(f))return 'cancelled';
  if(paused(f)||task(f.project_id,n.task_id)?.status==='paused')return 'paused';
  if(f.phase==='confirm'&&k!=='review')return 'confirm';
  if(f.blocked_key===k)return 'blocked';
  if(db.queue?.some(row=>row.request_id===n.jobs.at(-1)&&row.state==='waiting'))return 'inqueue';
  return n.depends.some(v=>v!=='plan'&&!f.reports[v])?'depends':'open';
 }
 function card(f,k){
  const j=current(f,k),n=f.nodes[k],state=stage(f,k);
  const title=workerKeys(f).includes(k)?n.title:RoleGuide.label(f,k);
  const host=j?.receipts?.thread;
  const meta=!host?'分工计划':host.model===n.model&&host.effort==='high'?'宿主核实':'与分工计划不符';
  const selected=(q.pick||(workerKeys(f).find(v=>q.t===f.nodes[v]?.task_id&&q.t)||'plan'))===k;
  return '<button type="button" data-op="branch" data-args="'+esc(JSON.stringify({k}))+'" data-node="'+k+
   '" class="node role-'+k+' s-'+esc(state)+'" aria-pressed="'+selected+'" aria-haspopup="dialog" aria-describedby="graph-help">'+
   CompactAccess.stage(f,k,state,(host?'':'计划 ')+model(host?host.model:n.model).replace(/^GPT-6\.[23] /,'')+' · '+(!host||host.effort==='high'?'High':host.effort||'未知'),meta)+'<span class="node-id">'+bot(k)+'<strong title="'+esc(title)+'">'+esc(title)+'</strong><span class="node-state">'+esc(labels[state]||state)+'</span></span>'+
   '<span class="nodemodel" title="'+meta+'">'+(workerKeys(f).includes(k)?'<span class="node-role">'+esc(RoleGuide.label(f,k))+'</span>':'')+
    esc(model(host?host.model:n.model))+' <span>·</span> '+esc(!host||host.effort==='high'?'High':host.effort||'未知')+'</span>'+
   HomeDesk.activity(n,attempts(n),j,state)+'</button>';
 }
 function graph(f,list){
  const ks=order.filter(k=>f.nodes[k]);
  if(window.TeamGraph){
   const view=f.team?.waiting&&f.phase==='confirm'?{...f,reason:'规划已返回，确认分工后才会创建开发分支。'}:f;
   const body=TeamGraph.render(view,k=>card(f,k),list,Object.fromEntries(ks.map(k=>[k,RoleGuide.label(f,k)])));
   return list?'<div class="roster team-roster">'+body+'</div>':body;
  }
  if(list)return '<div class="roster">'+ks.map(k=>card(f,k)).join('')+'</div>';
  return '<div class="graph"><div class="parent">'+card(f,'plan')+'</div>'+
   (ks.length>1?'<div class="branches">'+ks.slice(1).map(k=>'<div class="branch to-'+k+'"><span class="linkline"></span>'+card(f,k)+'</div>').join('')+'</div>':
    '<div class="planning">'+esc(f.reason||'主控读取目标后将生成真实分支')+'</div>')+'</div>';
 }
 function applicable(){
  if(!db)return [];
  const list=all().filter(f=>route==='task'?f.project_id===q.p&&member(f).includes(q.t):
          route==='project'?f.project_id===q.p:route==='home'&&(!ProjectScope.current()||f.project_id===q.p));
  return list.reverse().sort((a,b)=>Number(ended(a))-Number(ended(b)));
 }
 function chosen(){
  const list=applicable();
  return (route==='home'&&typeof HomeFocus!=='undefined')?HomeFocus.choose(list,q.flow):list.find(f=>f.id===q.flow)||list[0];
 }
 function startButton(p,t){
  if(!p||t&&(t.status!=='running'||managing(t)))return '';
  const g=db.development_permits?.find(v=>v.project_id===p.id&&v.task_id===t?.id);
  if(g&&t&&g.project_id===p.id&&g.task_id===t.id)return b('flow.develop','发起隔离开发','code','primary',{p:p.id,t:t.id});
  if(p.id!==db.execution)return '';
  return b('flow.new','发起协作','agents','primary',{p:p.id,t:t?.id});
 }
 function panel(){
  const f=chosen();
  if(!f)return '';
  const t=task(f.project_id,f.task_id);
  const list=q.layout==='list',big=q.big==='1',runs=group(f),pending=!ended(f);
  const rolesCount=Object.keys(f.nodes).length;
  const threads=runs.filter(j=>j.thread_id).length;
  const options=applicable().map(v=>{
   const subject=ResultDesk.owner(v);
   return [v.id,(subject?.id||v.task_id)+' · '+(subject?.title||v.task_id)+' · '+clock(v.created_at)];
  });
  const dropdownPart='<div class="team-select">'+icon('tasks',17)+
    '<select name="flow" aria-label="切换协作任务">'+options.map(([v,name])=>opt(v,name,f.id)).join('')+'</select>'+icon('chevron',15)+'</div>';
  const tip=pending&&f.reason?f.reason:f.restart?'服务曾中断，核对现有回合后再继续':
   f.phase==='decision'?'独立验收已返回，请查看逐项理由并裁决。':f.phase==='confirm'?'请核对人数、职责和验收条件，确认后才会派发。':'';
  const inspect=f.phase==='confirm'||!f.nodes.review?'plan':f.blocked_key||'review';
  const taskPage=route==='task'&&q.p===f.project_id&&q.t===f.task_id;
  const bar=auto(f)?b(f.paused||f.restart?'flow.resume':'flow.pause',f.paused||f.restart?'恢复协作':'暂停派发',
                            f.paused||f.restart?'play':'pause','dark',{id:f.id}):'';
  const timeline=f.development&&window.RevisionView&&Object.keys(f.development.attempts).length?
    b('versions','交付版本','list','dark',{id:f.id}):'';
  return '<section class="team'+(big?' big':'')+BranchBrief.mode(f)+(workerKeys(f).length===1?' team-solo':f.team?.levels?.length===2&&f.team.levels.every(level=>level.length<=2)?' team-staged':f.team?.levels?.length===3?' team-three-levels':'')+'" id="collaboration" aria-label="谁在做什么">'+
   '<div class="teamhead"><div class="team-title"><h2>谁在做什么</h2>'+dropdownPart+'</div>'+
   '<div class="chart-tools"><div class="switch">'+iconButton('tree','分支图','agents',!list)+iconButton('roster','分工列表','list',list)+
   '</div>'+iconButton('expand',big?'恢复布局':'展开协作区',big?'collapse':'expand',big)+'</div></div>'+
   '<span id="graph-help" class="graph-help">'+(list?'上下键切换分工':'方向键切换分支')+' · 回车查看 · Esc 返回</span>'+
   RoleGuide.guide(f)+graph(f,list)+(f.team?TeamEditor.summary(f)+Crew.loadInfo(f)+ProjectMemory.attached(f)+TeamEditor.execution(f):'')+'<div class="teamfoot"><div class="footfacts"><strong class="node-state '+(pending?'pending':'done')+'">'+esc(ResultDesk.label(f))+
   '</strong><span>'+rolesCount+' 个角色</span><span>'+(pending?'已接入 ':'共 ')+threads+' 个线程</span><span>'+esc(usageLine(f.usage))+'</span></div>'+
   '<div class="team-actions">'+bar+timeline+b('branch',f.phase==='confirm'?'检查计划':f.phase==='decision'?'查看并裁决':f.phase==='integrating'?'核对集成现场':
   ended(f)?(f.development?.integration?'验收与代码':'查看结论'):'查看进度','',pending?'dark loud':'dark',{k:inspect})+
   (taskPage?b('details','任务详情','right','dark jump'):link('task','任务详情',{...loc(ResultDesk.owner(f)||t),flow:f.id},'jump','right'))+'</div></div>'+
   (tip?'<div class="flowtip">'+icon('info',16)+esc(tip)+'</div>':'')+'</section>';
 }
 function cite(v){
  return v?.file?'<div class="source-line">'+icon('code',16)+' '+esc(v.file)+' · 第 '+num(v.line)+' 行<code>'+esc(v.anchor)+'</code></div>':'';
 }
 const section=(name,text)=>text?'<section class="note"><h3>'+esc(name)+'</h3><p>'+esc(text)+'</p></section>':'';
 function changeText(text,rid){
  // The durable evidence lives in the ledger. Never link to an expired working copy.
  if(!text||!rid)return text;
  return text.replace(/\[([^\]\n]+)\]\(([^)\n]+)\)/g,(whole,label,target)=>{
   const path=target.replaceAll('\\','/'),prefix='/'+rid+'/desktop/live/';
   if(!path.includes('/records/live/work/')||!path.includes(prefix))return whole;
   const name=path.split(prefix).at(-1),ref=/^((?:tests\/)?[\w.-]+)(?::(\d+))?$/.exec(name);
   if(!ref)return whole;
   const source='desktop/live/'+ref[1]+(ref[2]?' 第 '+ref[2]+' 行':'');
   return label===source?source:label+'（'+source+'）';
  });
 }
 // Format a small readable subset. Never render host HTML, links or embedded controls.
 function reading(text,raw){
  const lines=text.replaceAll('\r\n','\n').split('\n'),blocks=[];
  if(!lines.some(s=>/^#{1,4} |^\s*\|\s*:?-{3}/.test(s))||lines.some(s=>/^\s*(?:```|~~~)/.test(s)))return raw;
  const inline=s=>esc(s).replace(/`([^`\n]+)`|\*\*([^*\n]+)\*\*/g,(_,code,strong)=>
   code?'<code>'+code+'</code>':'<strong>'+strong+'</strong>');
  function cells(line){
   const row=line?.trim();
   if(!row?.startsWith('|')||!row.endsWith('|')||row.includes('\\|'))return [];
   return row.slice(1,-1).split('|').map(v=>v.trim());
  }
  const row=(columns,tag)=>'<tr>'+columns.map(c=>'<'+tag+'>'+inline(c)+'</'+tag+'>').join('')+'</tr>';
  for(let i=0;i<lines.length;i++){
   const line=lines[i];
   if(!line.trim())continue;
   const head=cells(line),rule=cells(lines[i+1]);
   if(head.length>=2&&head.length<=3&&rule.length===head.length&&rule.every(v=>/^:?-{3,}:?$/.test(v))&&
      cells(lines[i+2]).length===head.length){
    const records=[];i++;
    while(cells(lines[i+1]).length===head.length)records.push(row(cells(lines[++i]),'td'));
    blocks.push('<table class="host-grid"><thead>'+row(head,'th')+'</thead><tbody>'+records.join('')+'</tbody></table>');
   }else if(/^#{1,4} /.test(line)){
    blocks.push('<div class="host-section">'+inline(line.replace(/^#{1,4} /,''))+'</div>');
   }else blocks.push('<p>'+inline(line)+'</p>');
  }
  return '<div class="host-reading">'+blocks.join('')+'</div>'+
   '<details class="host-original" data-log="result"><summary>查看原始回执</summary>'+raw+'</details>';
 }
 function result(j){
  if(!j.result&&j.result_ref&&window.StateUpdates)return StateUpdates.placeholder(j);
  if(!j.result)return empty('未收到可核验的最终结果');
  const raw='<pre>'+esc(j.result)+'</pre>';
  if(!j.flow_id)return reading(j.result,raw);
  let data;
  try{data=JSON.parse(j.result)}catch{return raw}
  if(!data||typeof data!=='object')return raw;
  let out=section('结论',data.summary||data.finding);
  if(j.node==='review'||j.node==='plan'){
   for(const k of ['a','b','c','d']){
    const item=data[k]||(Array.isArray(data.rows)&&data.rows.find(r=>r?.key===k));
    if(!item)continue;
    out+=section(roles[k]+' · '+(item.title||verbs[item.verdict]||'未确认'),item.reason||item.objective)+
     section('验收标准',item.criterion)+cite(item);
   }
  }else out+=cite(data)+section(data.handoff?'交付代码':'改动建议',changeText(data.change,j.request_id))+section(data.handoff?'分支自检':'复验步骤',data.check);
  return out?out+'<details data-log="result"><summary>查看原始回执</summary>'+raw+'</details>':raw;
 }
 function display(f,k){
  const spec=f.branches[k],r=f.reports[k],review=f.review;
  if(k==='plan')return section('协作目标',f.goal)+section('主控拆解',f.summary)+
   (f.team?.waiting?TeamEditor.proposal(f):'')+
   workerKeys(f).map(id=>f.branches[id]?'<div class="plan-item">'+b('branch',roles[id]+' · '+f.branches[id].title,'right','plain',{k:id})+
    section('目标',f.branches[id].objective)+section('验收标准',f.branches[id].criterion)+'</div>':'').join('')+
   '<details data-log="manifest"><summary>核对文件 · '+Object.keys(f.files).length+'</summary>'+
    Object.entries(f.files).map(([path,hash])=>'<p>'+esc(path)+'</p><code>'+esc(hash)+'</code>').join('')+'</details>';
  if(k==='review'){
   return section('独立验收',review?.summary||'所有执行分支交回并通过核对后才会下达。')+
   workerKeys(f).map(id=>'<div class="plan-item">'+b('branch',roles[id]+' · '+f.nodes[id].title,'right','plain',{k:id})+
    (review?section(verbs[review[id].verdict],review[id].reason)+cite(review[id]):section('验收标准',f.branches[id].criterion))+'</div>').join('')+
    (ended(f)?section('最终决定',f.reason)+small(f.decided_by+' · '+date(f.updated_at)):'');
  }
  return section('分支目标',spec.objective)+section('验收标准',spec.criterion)+section('退回要求',f.nodes[k].feedback)+
   (r?section(f.development?'已交付':'发现',r.finding)+cite(r)+section(f.development?'代码改动':'改动建议',changeText(r.change,f.nodes[k].jobs.at(-1)))+section(f.development?'分支自检':'复验步骤',r.check):'')+
   (review?section('独立验收 · '+verbs[review[k].verdict],review[k].reason)+cite(review[k]):'');
 }
 function decisions(f,k){
  if(ended(f))return '';
  let out='';
  const args={id:f.id};
  if(f.phase==='confirm'){
   out+=f.team?.waiting?b('flow.coordinate','查看并调整分工','sliders','primary',args):k==='plan'?b('flow.approve','确认并派发两支','send','primary',args):b('branch','查看完整计划','agents','primary',{k:'plan'});
  }
  if(['decision','integrating'].includes(f.phase)&&k!=='review')out+=b('branch',f.phase==='integrating'?'核对集成现场':'查看验收并裁决','checked','primary',{k:'review'});
  if(['decision','integrating'].includes(f.phase)&&k==='review'&&passed(f)){
   out+=f.development?(f.phase==='integrating'?b('flow.recover','检查现场并恢复','restart','primary',args):
    f.autonomy?.state==='held'&&!f.development.correction?b('flow.recheck','重新核对并交付','checked','primary',args):
    b('flow.integrate','主控集成','check','primary',args)):
    b('flow.accept','采纳本组成果','check','primary',args);
  }
  if(['decision','blocked'].includes(f.phase)&&!openJobs(f)&&f.nodes.a&&(!f.development||f.development.used_rounds<f.development.rounds)){
   out+=b('flow.return',f.development?.correction?'定向修订并重验':'退回修订','restart','',{...args,k});
  }
  if(auto(f))out+=f.paused||f.restart?b('flow.resume','恢复后续派发','play','',args):b('flow.pause','暂停后续派发','pause','',args);
  const j=current(f,k);
  if(j?.status==='unknown'&&j.turn_id)out+=b('reconcile','只读核对宿主','pulse','',{request_id:j.request_id});
  if(!openJobs(f)&&f.phase!=='integrating')out+=b('flow.stop','停止协作','stop','danger',args);
  return out?'<div class="ins-actions">'+out+'</div>':'';
 }

 const stages={installed:'已落盘 · 保留',staged:'已暂存 · 待写入',parked:'原件已备份 · 待写入',pending:'待写入',conflict:'版本冲突 · 禁止写入'};
 function inventory(record){
  return '<ul class="install-files">'+record.files.map(row=>
   '<li class="install-'+esc(row.state)+'"><span>'+esc(stages[row.state])+'</span>'+
   '<code>'+esc(row.path)+'</code></li>').join('')+'</ul>';
 }
 async function readFlow(kind,f){
  const res=await fetch('/api/'+kind+'?flow='+encodeURIComponent(f.id),{
    headers:{'X-Continuum':db.nonce},signal:AbortSignal.timeout(8000)});
  const data=await res.json();
  if(!res.ok)throw Error(data.error||'未能核对协作记录');
  if(f.revision!==data.revision||get(f.id)?.revision!==f.revision)throw Error('版本已变化，请刷新后重新核对');
  return data;
 }
 async function recover(f,args){
  let result;
  try{
   result=await readFlow('recovery',f);
  }catch(error){
   if(chosen()?.id===f.id&&$('#inspector').open)openForm('暂时不能恢复',section('未执行写入',error.message),()=>{},'关闭');
   return;
  }
  if(chosen()?.id!==f.id||q.pick!=='review'||!$('#inspector').open)return;
  const verified=result.ready&&result.sha256===f.development.reviewed_sha256;
  const body='<p>'+esc(f.task_id)+' · '+esc(verified?'已写入的同版本文件将保留，只续写待处理项。不会重启任何 Agent。':
    '当前文件与验收记录不一致。请先核对原件，禁止强制覆盖。')+'</p>'+inventory(result)+
    '<details><summary>独立验收版本 · SHA-256</summary><code>'+esc(result.sha256)+'</code></details>';
  if(!verified)return openForm('集成受阻',body,()=>{},'关闭');
  openForm('恢复已核对的集成',body+field('reason','恢复依据',
    '<textarea name="reason" maxlength="900" required rows="3"></textarea>'),async value=>{
   const reply=await post('flow',{...args,reason:value.reason,stamp:result.stamp,sha256:result.sha256});
   await refresh(true);
   Navigation.replace({...q,flow:reply.id,inspect:null},'[data-node="review"]');
  },'确认恢复');
 }

 function delivery(f,k){
  const d=f.development;
  if(!d)return '';
  const wd=workerKeys(f).includes(k);
  const scope=f.team&&!f.team.rows?section('本次允许修改',Object.values(d.pool).flat().join('、')):(wd?[k]:Object.keys(d.targets)).map(key=>section(roles[key]+' · 隔离写入范围',d.targets[key].join('、'))).join('');
  const stamp=d.integration?.verified?'主工程已回读 · '+date(d.integration.at):'联合候选版本 · 未集成';
  const resume=d.resumes?.at(-1);
  const kept=d.integration?.files.filter(x=>x.operation==='kept').length;
  const version=d.reviewed_sha256?'<p>'+esc(stamp)+'</p><code>'+esc(d.reviewed_sha256)+'</code>'+
   (resume&&d.integration?.verified?'<p class="recovered">恢复完成 · 保留 '+kept+' 份 · 续写 '+(d.integration.files.length-kept)+' 份</p>':'')+
   (resume?'<details data-log="resume"><summary>恢复前的现场 · '+date(resume.at)+'</summary>'+
     inventory(resume)+section('恢复依据',resume.reason)+'</details>':''):'';
  const j=current(f,k);
  const proof=wd&&j?.receipts.sandbox?.own_write?section('写入边界','本支副本写入已核实。主工程和副本外的受保护文件均拒绝写入。'+
     (j.receipts.finished?.process_closed?'开发进程已退出。':'正在等待停写回执。')):'';
  const evidence=(wd?d.changes[k]||[]:Object.values(d.changes).flat()).map(v=>
    '<details data-log="diff-'+esc(v.path)+'"><summary>'+esc(v.action==='add'?'新增 ':'修改 ')+esc(v.path)+'</summary>'+
    '<p>原始</p><code>'+esc(v.before||'新文件')+'</code><p>交回 · '+num(v.size)+' 字节</p><code>'+esc(v.after)+'</code></details>').join('');
  const count=wd?d.changes[k]?.length:Object.values(d.changes).flat().length;
  const preview=(wd||k==='review')&&count&&window.ChangeView?b('changes','查看代码差异 · '+count,'code','preview',{k}):'';
  const history=(wd||k==='review')&&window.RevisionView&&Object.keys(d.attempts).length?
    b('versions','交付版本与验收','list','preview',{id:f.id}):'';
  return '<section class="delivery">'+preview+history+scope+proof+evidence+(k==='review'?version:'')+
    small('定向修订 '+d.used_rounds+' / '+d.rounds+' 轮 · '+(d.integration?.verified?'已按验收版本写入主工程':f.autonomy?.state==='active'?'通过检查和独立验收后自动集成':'主控确认后才写入主工程'))+
    (d.correction?small('本任务定向授权 #'+d.correction.event+' · 仅限 '+d.correction.branch.toUpperCase()+' 支一次修订及一次联合重验，原模板不变。'):'')+'</section>';
 }

 async function showChanges(f,k,entry=null,basis='original'){
  const region=$('#changes'),content=$('#change-content'),title=$('#change-heading');
  if(!region||!window.ChangeView||!f.development||![...workerKeys(f),'review'].includes(k))return;
  const keys=(k==='review'?workerKeys(f):[k]).filter(key=>f.development.changes[key]);
  if(entry&&(!f.nodes[k]?.jobs.includes(entry.id)||!['original','previous'].includes(basis)))return;
  const ids=entry?[entry.id]:keys.map(key=>f.nodes[key].jobs.at(-1));
  if(!ids.length)return;
  const stamp=ids.join(',')+basis;
  region.dataset.stamp=stamp;
  region.dataset.source=entry?'versions':'inspector';
  title.textContent=f.task_id+' · '+(entry?roles[k]+' · 第 '+entry.attempt+' 轮':k==='review'?'联合变更':roles[k]+' · '+f.nodes[k].title);
  $('#change-basis').textContent=(basis==='previous'?'对比本支上一交付版本':'对比本次协作起始版')+' · 展开文件查看行号';
  content.textContent='正在读取已交回的文件…';
  region.showModal();
  try{
   const output=await Promise.all(ids.map(async id=>{
    const res=await fetch('/api/changes?job='+encodeURIComponent(id)+(basis==='previous'?'&base=previous':''),{
     headers:{'X-Continuum':db.nonce},signal:AbortSignal.timeout(8000)});
    const result=await res.json();
    if(!res.ok)throw Error(result.error||'未能核对变更');
    if(basis==='previous'&&result.previous!==entry.previous)throw Error('上一交付标识不一致');
    return result.changes;
   }));
   if(region.open&&region.dataset.stamp===stamp){
    content.replaceChildren(window.ChangeView.render(output.flat()));
    content.scrollTop=0;
   }
  }catch(err){
   if(region.open&&region.dataset.stamp===stamp)content.textContent='读取失败，请关闭后重试。'+err.message;
  }
 }

 async function showVersions(f,k,stamp){
  const panel=$('#versions'),content=$('#version-content');
  if(panel.open&&panel.dataset.stamp===stamp)return;
  panel.dataset.stamp=stamp;
  $('#version-heading').textContent=f.task_id+' · '+(k==='review'?'交付版本':roles[k]+' 的交付版本');
  const subtitle=$('#version-subtitle');
  subtitle.textContent='正在核对封存文件和独立验收';
  content.replaceChildren();
  if(!panel.open)panel.showModal();
  try{
   const {entries}=await readFlow('revisions',f);
   if(!panel.open||panel.dataset.stamp!==stamp)return;
   const keys=k==='review'?workerKeys(f):[k];
   const rows=entries.filter(row=>keys.includes(row.branch));
   const reviews=new Set(rows.filter(row=>row.review).map(row=>row.review.id));
   subtitle.textContent=rows.length+' 份交付 · '+reviews.size+' 次独立验收 · 最新在前，文件增删以起始版为准';
   const layout=document.createElement('div');
   layout.className='version-columns'+(keys.length===1?' single':'');
   for(const key of keys){
    const column=document.createElement('section'),heading=document.createElement('h3');
    heading.textContent=roles[key]+' · '+f.nodes[key].title;
    const list=rows.filter(row=>row.branch===key);
    column.append(heading,window.RevisionView.render(list,(rid,mode)=>{
     const row=list.find(item=>item.id===rid);
     if(row&&panel.dataset.stamp===stamp)showChanges(f,key,row,mode);
    }));
    layout.append(column);
   }
   content.replaceChildren(layout);
   content.scrollTop=0;
  }catch(error){
   if(panel.dataset.stamp===stamp){
    subtitle.textContent='未能核对版本';
    content.textContent=error.message+'。请关闭后重试。';
   }
  }
 }
 function closeVersions(){
  Navigation.replace({...q,versions:null},q.inspect==='1'?'#inspector [data-op=versions]':'.team [data-op=versions]');
 }

 function inspector(f,k){
  const n=f.nodes[k],j=current(f,k),s=stage(f,k),o=pair(f);
  const t=task(f.project_id,n.task_id),c=j?.context,meta=j?.receipts.thread?'宿主回执':'计划参数';
  const evidence=waiting(f.project_id,t.id);
  const main=task(f.project_id,f.task_id);
  const linkTask=route==='task'&&q.t===n.task_id?b('details','当前任务详情','tasks',''):
    link('task',n.task_id===main.id?'主任务详情':'分支任务',loc(t),'button','tasks');
  const links=(j?link('agent','分工记录',jobPath(j),'button','bot'):'')+linkTask+
   (t.id!==main.id&&q.t!==main.id?link('task','主任务',loc(main),'button'):'')+
   (evidence.length?link('approvals','核对审批 · '+evidence.length,loc(t),'button','inbox'):'');
  const notes=f.restart?'重启后没有自动续发。请核对原回合后恢复。':f.reason;
  const versions=attempts(n);
  const history=versions.length>1?'<details class="attempts" data-log="attempts-'+k+'">'+
    '<summary>'+versions.length+' 次执行 · '+esc(usageLine(n.usage))+'</summary>'+
    versions.map((v,i)=>'<div>'+link('agent','第 '+(i+1)+' 次 · '+(v===j?'当前':'历史'),jobPath(v),'strong')+
      small(date(v.updated_at)+(incomplete(v)?' · 未结算，最后快照 ':' · ')+money(v.used)+' · 缓存 '+num(v.cached))+'</div>').join('')+'</details>':'';
  return '<div class="inspect-heading">'+bot(k)+'<div><h2 id="node-name">'+esc(n.title)+'</h2>'+
   small(t.id+' · '+model(n.model)+' High')+'</div>'+b('close-inspector','关闭','close','plain')+'</div>'+
   Navigation.modalReturn()+'<div class="inspect-body">'+line(pill(s)+'　'+esc(meta)+' · '+date(j?.updated_at||f.updated_at))+
   BranchBrief.detail(f,k)+'<p>'+esc(k==='plan'?'规划 → '+(workerKeys(f).length||planned(f).length||'待定')+' 个执行分支 → 独立验收':k==='review'?'独立核对 '+n.depends.map(p=>RoleGuide.label(f,p)).join('、')+' 的成果':RoleGuide.label(f,k)+' · 需要 '+n.depends.map(p=>RoleGuide.label(f,p)).join('、')+' 的成果')+'</p>'+
   (j?'<div class="facts">'+fact(incomplete(j)?'最后快照 · 未结算':'本次计入 token',num(j.used))+fact(incomplete(j)?'快照缓存输入':'本次缓存输入',num(j.cached))+
     fact('上下文估算',c?Math.round(100*c.last/c.window)+'%':'未知')+fact('宿主阶段',j.status==='completed'?'回合结束':labels[j.status])+'</div>'+
     small(j.progress)+(c?small('最近一次 '+num(c.last)+' / '+num(c.window)+' · '+date(c.at)):''):'')+
   (f.team?TeamEditor.evidence(f,k):o?small('A 与 B 并行 · 宿主 '+num(o.host_s)+' 秒 · 接收回执 '+o.observed_s.toFixed(2)+' 秒'):
     f.overlaps?.length?small('首轮 A 与 B 并行 '+num(f.overlaps.at(-1).host_s)+' 秒 · 单支修订另计'):'')+
   (notes&&!ended(f)?'<div class="gate">'+esc(notes)+'</div>':'')+
   history+'<div class="ins-links">'+links+'</div>'+delivery(f,k)+display(f,k)+
   ((j?.result||j?.result_ref)&&f.blocked_key===k?'<details data-log="affected"><summary>未通过的原始结果</summary>'+
     (j.result?'<pre>'+esc(j.result)+'</pre>':StateUpdates.placeholder(j,true))+'</details>':'')+
   (workerKeys(f).includes(k)&&!ended(f)&&!closed(t)?'<div class="ins-links">'+
     b('status',t.status==='paused'?'恢复分支':'暂停分支新派发',t.status==='paused'?'play':'pause','',
       {...loc(t),status:t.status==='paused'?'running':'paused'})+
     b('ask','登记审批请求','inbox','',{...loc(t),agent:j?.request_id||t.id})+'</div>':'')+
    '</div>'+decisions(f,k);
 }
 function sync(){
  layout.disconnect();
  const diagram=$('.team-graph--diagram');
  if(diagram&&window.TeamGraph){wires(diagram);layout.observe(diagram)}
  const f=chosen(),el=$('#inspector'),k=q.pick;
  const visible=f&&q.inspect==='1'&&(!q.flow||f.id===q.flow)&&order.includes(k)&&f.nodes[k];
  const preview=$('#changes'),versions=$('#versions');
  const versionsKey=visible&&workerKeys(f).includes(k)?k:'review';
  const versionStamp=versions&&q.versions==='1'&&window.RevisionView&&f?.development&&f.nodes.review&&Object.keys(f.development.attempts).length?
    f.id+'-'+f.revision+'-'+versionsKey:null;
  if(preview?.open&&(preview.dataset.source==='versions'?(!versionStamp||versions.dataset.stamp!==versionStamp):
     (!visible||el.dataset.key!==f.id+k)))preview.close();
  if(versions?.open&&!versionStamp){versions.close();delete versions.dataset.stamp;$('#version-content').replaceChildren()}
  const expanded=!!$('.team.big');
  document.body.classList.toggle('expanded',expanded);
  document.querySelectorAll('aside,header,main>div,#view>:not(.team)').forEach(item=>item.inert=expanded);
  if(!visible){
   if(el.open)el.close();
   el.innerHTML='';delete el.dataset.key;
   if(versionStamp)showVersions(f,versionsKey,versionStamp);
   return;
  }
  const id=f.id+k,same=id===el.dataset.key,top=same?el.querySelector('.inspect-body')?.scrollTop:0;
  const body=inspector(f,k);
  if(!same||el._html!==body){
   el.innerHTML=body;el._html=body;
   el.dataset.key=id;
  }
  if(!el.open)el.showModal();
  if(!same&&!$('dialog').open)el.querySelector('button')?.focus({preventScroll:true});
  el.querySelector('.inspect-body').scrollTop=top||0;
  if(versionStamp)showVersions(f,versionsKey,versionStamp);
 }
 function optionsFor(t){
  const prior=tied(t);
  return (prior?Object.keys(prior.files):[]).join('\n');
 }
 function develop(p,t,request_id){
  const g=db.development_permits?.find(v=>v.project_id===p.id&&v.task_id===t?.id);
  if(!g||!t||g.task_id!==t.id||g.project_id!==p.id)return;
  if(g.gate)return restriction(p,t,g.gate);
  openForm('发起隔离开发 · '+t.id,
   '<div class="sequence">只读规划 → 确认分工 → 双支开发 → 独立验收 → 主控集成</div>'+
   section('已登记的目标',g.goal)+
   ['a','b'].map(k=>section(roles[k]+' · Sol High',g.targets[k].join('、'))).join('')+
   section('共享只读输入',g.inputs.join('、'))+
   '<p>现有 ChatGPT 套餐。先下达一个 Astra High 规划回合。确认计划后，两支仅可在各自的工作副本编写指定文件。验收通过仍需单独确认集成。</p>',
   async()=>{
    const result=await post('flow',{request_id,action:'start',mode:'development',project_id:p.id,
     task_id:t.id,expected_version:t.version,goal:g.goal,files:g.inputs,confirm_plan:true});
    await refresh(true);
    Navigation.replace({p:p.id,t:t.id,flow:result.id});
   },'开始只读规划');
 }
 function start(p,t,request_id){
  const gate=t?db.models.every(m=>t.gates[m])&&t.gates['gpt-6.3-astra']:p.gate;
  if(gate)return restriction(p,t,gate);
  const tid=t?.id||'TEAM-'+request_id.slice(0,8),scope={project_id:p.id,task_id:tid};
  openForm('发起协作 · '+p.name,
   '<div class="sequence"><b>Astra</b> 规划 → <b>Sol × 2</b> 并行 → <b>Astra</b> 独立验收</div>'+
   (t?'<p>'+esc(t.title)+' · '+esc(t.id)+'</p>':input('title','任务名称','','text','maxlength="80" required'))+
   field('goal','要核对的目标与交付要求','<textarea name="goal" rows="3" required maxlength="1200">'+esc(IntentBar.latest(t))+'</textarea>')+
   field('files','依据文件 · 项目相对路径，每行一个','<textarea name="files" rows="3" required maxlength="1600">'+esc(optionsFor(t))+'</textarea>')+
   '<p>选 1 至 8 个 UTF-8 源文件或文档。只读分析，保留目标、路径、摘要和报告。</p>'+
   '<label class="checkline"><input type="checkbox" name="manual">派发前先让我确认分工</label>'+
   '<p>使用现有 ChatGPT 套餐，均为 High。确认后可创建 4 个独立只读回合。退回修订需再次确认。不会在宿主审批。</p>',
   async v=>{
    const goal=v.goal.trim(),files=v.files.split(/\r?\n/).map(p=>p.trim().replaceAll('\\','/')).filter(Boolean);
    if(!goal||!files.length||files.length>8||new Set(files.map(p=>p.toLowerCase())).size!==files.length)throw Error('请填写目标和 1 至 8 个不重复的文件');
    const result=await post('flow',{...scope,request_id,action:'start',expected_version:t?.version||0,
     ...(t?{}:{title:v.title}),goal,files,confirm_plan:!!v.manual});
    await refresh(true);
    Navigation.showFlow(result);
   },'确认发起协作');
 }
 function restriction(p,t,gate){
  const budget=/额度|用量|预留|快照/.test(gate);
  const approvals=/审批/.test(gate);
  const to=budget?'usage':approvals?'approvals':managing(t)?'task':'schedule';
  return openForm('当前无法下达','<p>'+esc(gate)+'</p><p>未创建任务或线程。</p>',
    ()=>Navigation.go(target(to,to==='schedule'?{}:t?loc(t):{p:p.id})),'打开'+names[to]);
 }
 function impactFor(paused){
  const text=DispatchImpact.describe('flow',paused);
  return [text.title,text.note+(paused?'仅继续未发送的步骤，未确认的回合不会重发。':'后续分支和验收等你恢复。')];
 }
 function decide(op,x,request_id){
  const f=get(x.id);
  if(!f||ended(f))return;
  const action=op.slice(5);
  const args={action,id:f.id,revision:f.revision,project_id:f.project_id,task_id:f.task_id,request_id};
  if(action==='recover')return recover(f,args);
  if(action==='coordinate')return TeamEditor.open(f,args);
  const correction=f.development?.correction;
  const choices=correction?[[correction.branch,correction.branch.toUpperCase()+' 支 · '+f.nodes[correction.branch].title]]:[
   ...workerKeys(f).map(k=>[k,k.toUpperCase()+' · '+f.nodes[k].title+TeamEditor.downstream(f,k)]),
   ...(f.development&&workerKeys(f).length>1?[['both','全部分支修订后联合重验']]:[]),
   ...(workerKeys(f).every(k=>f.reports[k])?[['review','仅重新独立验收']]:[])];
  const details={
    approve:['确认计划并派发',f.development?'两名 Sol High 分别在独立副本内写入指定文件。停写后交给新的 Astra High 线程只读验收。':'两支均用 Sol High，完成后由全新 Astra High 线程独立验收。不授予新权限。'],
    recheck:['重新核对并交付','仅处理已通过独立验收的原文件。重新核对权限、引用的项目记忆、文件版本和预设检查。全部通过后写回、回读并结案，不新增回合。'],
    integrate:['确认集成到主工程','将各分支独立验收通过的文件写入主工程并回读。遇到源文件变化将停止，主任务需另行结案。'],
    standby:['准备重启','只冻结这项任务的新派发。等在途回合自然结束后，检查文件并保留原队号。此操作不会重启服务。'],
    release:['取消重启等待','立即重新参与排队。已发出的回合不会重新发送。'],
    pause:impactFor(false),
    resume:impactFor(true),
    accept:['采纳这组成果','采纳规划、分支和独立验收结论，关闭分支任务。主任务仍需单独结案。'],
    stop:['停止这组协作','保留全部证据并取消未结案的分支任务，主任务继续保留。停止后不能恢复本组。'],
    return:correction?['定向修订并重验','仅修订 '+f.development.targets[correction.branch].join('、')+'，保留其余分支原件。Sol High 一次开发，Astra High 一次独立重验，原模板不变。']:
     ['退回修订',f.development?'选中分支及依赖它的所有下游会重新执行，再由新线程独立验收。仅重验保留开发成果。':'只重派选中的分支并重新独立验收，或仅重验。使用现有套餐，最多两个新只读回合。']
  }[action];
  if(!details)return;
  if(['integrate','recheck'].includes(action))args.sha256=f.development.reviewed_sha256;
  const reasonField=field('reason',action==='return'?'需补充的结论和依据':'决定与依据',
   '<textarea name="reason" maxlength="900" required rows="4"></textarea>');
  openForm(details[0],'<p>'+esc(f.task_id)+' · '+esc(details[1])+'</p>'+
    (action==='return'?field('key','修订范围',dropdown('key',choices,x.k==='review'?'a':x.k))+'<div id="crew-impact"></div>':'')+
    (['approve','integrate','recheck'].includes(action)?delivery(f,action==='approve'?'plan':'review'):'')+
    (['return','accept','integrate','stop'].includes(action)?reasonField:''),
    async v=>{
     const result=await post('flow',{...args,...v});
     await refresh(true);
    if(!x.watch)Navigation.leaveBranch(result.id);
    },details[0]);
  if(action==='return')Crew.update(f);
 }
 function close(){
  Navigation.leaveBranch(q.flow);
 }
 function events(op,x){
  const f=chosen();
  if(!f)return false;
  const view=(patch,focus)=>Navigation.replace({...q,flow:f.id,...patch},focus);
  if(op==='tree'||op==='roster')view({layout:op==='roster'?'list':null},'[data-op="'+op+'"]');
  else if(op==='versions'&&x.id===f.id)view({versions:'1'});
  else if(op==='close-versions')closeVersions();
  else if(op==='changes')showChanges(f,x.k);
  else if(op==='close-changes')$('#changes')?.close();
  else if(op==='expand')view({big:q.big==='1'?null:'1'},'[data-op=expand]');
  else if(op==='branch'&&order.includes(x.k)&&f.nodes[x.k])Navigation.branch(f,x.k);
  else if(op==='close-inspector')close();
  else if(op==='details'){
   view({big:null,inspect:null});
   $('#task-details')?.scrollIntoView({block:'start'});
   $('#task-details')?.focus({preventScroll:true});
  }else return false;
  return true;
 }
 document.addEventListener('change',e=>{
  if(!e.target.matches('.team-select select'))return;
  const f=get(e.target.value);
  if(f)Navigation.replace({...q,flow:f.id,pick:null,inspect:null},'.team-select select');
 });
 document.addEventListener('keydown',e=>{
  if(e.key!=='Escape'||$('dialog')?.open||$('#permission')?.open||$('#changes')?.open)return;
  if($('#versions')?.open){e.preventDefault();closeVersions();return}
  if($('#inspector')?.open){e.preventDefault();close()}
  else if(q.big==='1'){e.preventDefault();events('expand',{})}
 });
 document.addEventListener('DOMContentLoaded',()=>{
  $('#versions')?.addEventListener('cancel',e=>{e.preventDefault();closeVersions()});
  $('#changes')?.addEventListener('close',()=>{
   $('#change-content').replaceChildren();
   delete $('#changes').dataset.stamp;
  });
  const dialog=$('#inspector');
  dialog.addEventListener('cancel',e=>{e.preventDefault();close()});
  dialog.addEventListener('click',e=>{
   if(e.target===dialog&&e.clientX<dialog.getBoundingClientRect().left)close();
  });
 });
 return {get,chosen,ended,tied,impactFor,automatic:auto,managing,stage,jobsStage,label,phase,result,startButton,develop,start,decide,panel,sync,events,restriction};
})();
