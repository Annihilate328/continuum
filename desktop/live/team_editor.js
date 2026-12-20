'use strict';
// A pending proposal is data only. Dispatch requires one revision-bound operator confirmation.
const TeamEditor=(()=>{
 const astra='gpt-6.3-astra',sol='gpt-6.2-sol';
 const modelOptions=[sol,astra].map(key=>[key,key===sol?'GPT-6.2 Sol · High':'GPT-6.3 Astra · High']);
 const upper=k=>k.toUpperCase();
 const id=k=>k==='plan'?'规划':k==='review'?'独立验收':upper(k);
 const after=deps=>deps.length?'依赖 '+deps.map(id).join('、'):'可直接开始';
 const pool=f=>Object.values(f.development.pool).flat();
 function kind(rows){
  if(!rows.length)return '正在规划';
  if(rows.length===1)return '单人执行';
  if(rows.every(row=>!row.depends.length))return '并行分工';
  const seen=new Set();
  let mixed=false;
  while(seen.size<rows.length){
   const next=rows.filter(r=>!seen.has(r.key)&&r.depends.every(k=>seen.has(k)));
   if(!next.length)return '依赖成环';
   if(next.length>1)mixed=true;
   for(const r of next)seen.add(r.key);
  }
  return mixed?'分阶段并行':'依次执行';
 }
 function confirmed(f){
  const id=f.team.decision;
  if(!id)return !f.team.settings.confirm;
  const event=db.events.find(e=>e.id===id&&e.kind==='flow.assignment_confirmed'&&
    e.project_id===f.project_id&&e.task_id===f.task_id);
  const choice=event?.evidence;
  return choice?.workflow===f.id&&choice.plan===f.nodes.plan.jobs.at(-1)&&
   choice.reviewer===f.team.reviewer&&choice.rows?.length===f.team.rows.length&&
   f.team.rows.every((r,i)=>r.key===choice.rows[i].key&&r.model===choice.rows[i].model);
 }
 function execution(f){
  if(f.phase!=='accepted'||f.autonomy?.state!=='delivered'||!f.development?.integration?.verified)return '';
  const log='execution-'+esc(f.id);
  try{
   if(!confirmed(f))throw Error('分工确认回执与协作不符');
   // Limit the inspection to this flow. No result text, prompts or operator credentials.
   const select=rows=>rows.map(({key,depends,model})=>({key,depends,model}));
   const {team,nodes,development}=f;
   const source={phase:f.phase,team:{rows:select(team.rows),proposed:select(team.proposed),
      handoffs:team.handoffs,...(team.decision?{decision:team.decision}:{})},
    nodes:Object.fromEntries(team.rows.map(({key})=>[key,{jobs:nodes[key].jobs}])),
    development:{parallel:development.parallel,changes:development.changes}};
   const jobs=db.jobs.filter(j=>j.flow_id===f.id).map(({request_id,node,model,status,used,cached,receipts})=>{
    const {started,finished,thread,sandbox}=receipts;
    return {request_id,node,model,status,used,cached,receipts:{started,finished,thread,sandbox}};
   });
   const trace=ExecutionTrace.build(source,jobs,db.queue.filter(r=>r.workflow===f.id));
   const order=ExecutionOrder.check(trace),boundary=ExecutionBoundary.check(trace);
   const ok=order.passed&&boundary.passed;
   const labels=order.pairs.map(p=>upper(p.left)+' 与 '+upper(p.right)+' 重合 '+num(p.hostSeconds)+' 秒');
   const when=labels.length?labels.join(' · '):'未见同时执行';
   const previous=team.rows.some(r=>nodes[r.key].jobs.length>1);
   const history=previous&&f.overlaps?.length?' · 全程共 '+num(f.overlaps.length)+' 对回合重合':'';
   const note='末次执行最多同时占用 '+num(order.peak)+' 席，上限 '+num(order.limit)+' 席 · '+when+history;
   return '<details class="execution-check '+(ok?'verified':'attention')+'" data-log="'+log+'">'+
    '<summary><strong>执行核对</strong><span class="execution-result">'+(ok?'两项通过':'需核对')+'</span>'+
    '<span class="execution-note">'+esc(note)+'</span></summary>'+
    ExecutionView.render(order,boundary)+'</details>';
  }catch{
   return '<div class="execution-unknown" role="alert">执行核对未完成。请打开分支详情，核对分工、模型和交接回执。</div>';
  }
 }
 function modelChange(f,k){
  if(!f.team?.decision)return null;
  const before=f.team.proposed.find(r=>r.key===k),selected=f.team.rows.find(r=>r.key===k);
  if(!before||!selected||before.model===selected.model)return null;
  const rid=f.nodes[k]?.jobs.at(-1),j=db.jobs.find(item=>item.flow_id===f.id&&item.request_id===rid);
  const host=j?.receipts?.thread,verified=host&&confirmed(f)&&host.model===selected.model&&host.effort==='high'&&
   host.workspace===rid&&j.node===k&&j.model===selected.model&&f.nodes[k].model===selected.model;
  const state=verified?'verified':host?'mismatch':'unverified';
  const text=verified?'宿主已核实':host?'与回执不符':'待宿主核实';
  return {state,text,from:model(before.model),to:model(selected.model)};
 }
 function switches(f,rows){
  return rows.map(r=>{
   const change=modelChange(f,r.key);
   if(!change)return '';
   const {state,text,from,to}=change;
   return b('branch',upper(r.key)+' 换模 · '+from+' → '+to+' High · '+text,'','team-switch '+state,{k:r.key});
  }).join('');
 }
 function summary(f){
  const t=f.team,rows=t.rows||t.proposed||[];
  const waiting=t.waiting&&f.phase==='confirm';
  const title=waiting?'待确认 · '+kind(rows):rows.length?kind(rows):f.phase==='planning'?'正在规划':'未生成分工';
  const details=rows.length?(waiting?'拟定 '+rows.length+' 支 · ':RoleGuide.breakdown(f)+' · ')+(t.decision?'人工确认 #'+t.decision:t.waiting?'尚未派发开发':'自动分工'):'按目标和文件依赖决定人数';
  return '<div class="team-caption"><div><strong>'+esc(title)+'</strong><span>'+esc(details)+'</span>'+switches(f,rows)+'</div>'+
   (waiting?b('flow.coordinate','查看并调整分工','sliders','primary',{id:f.id}):f.summary?
    '<details data-log="why-'+esc(f.id)+'"><summary>为什么这样分工</summary><p>'+esc(f.summary)+'</p>'+Crew.explain(f)+'</details>':'')+'</div>';
 }
 function proposal(f){
  return '<div class="team-proposed">'+f.team.proposed.map(r=>'<section><strong>'+esc(upper(r.key)+' · '+r.title)+
    '</strong>'+small(after(r.depends)+' · '+model(r.model)+' High')+'<p>'+esc(r.objective)+'</p>'+
    small('验收要求 · '+r.criterion)+'</section>').join('')+'</div>';
 }
 function downstream(f,k){
  const rows=f.team?.rows||[];
  const set=new Set([k]);
  for(let i=0;i<rows.length;i++)for(const r of rows)if(r.depends.some(p=>set.has(p)))set.add(r.key);
  return set.size>1?'（同时重做 '+[...set].slice(1).map(upper).join('、')+'）':'';
 }
 function evidence(f,k){
  const changes=k==='plan'&&f.team.decision?'<details data-log="team-adjustment-'+esc(f.id)+'"><summary>已确认的分工与原建议对照</summary>'+
   TeamDiff.render(f.team.proposed,f.team.rows,astra,f.team.reviewer)+'</details>':'';
  const change=modelChange(f,k);
  const source=change?'<p class="team-model-receipt '+change.state+'">'+
   esc('换模确认 #'+f.team.decision+' · '+change.from+' → '+change.to+' High · '+change.text)+'</p>':'';
  return source+changes+TeamTiming.render(f,k)+TeamTransfer.render(f,k)+
   (f.team.rows?.some(r=>r.key===k)?Crew.impact(f,k):'');
 }
 function open(f,args){
  if(!f.team?.waiting||f.phase!=='confirm')return;
  const files=pool(f);
  const max=Math.min(4,files.length,f.autonomy.policy.max_turns-2),min=Math.ceil(files.length/4);
  const options=Array.from({length:max-min+1},(_,i)=>[String(i+min),String(i+min)+' 人']);
  let count,rows,owners,reviewer,submitting=false;
  function reset(){
   rows=structuredClone(f.team.proposed);
   count=rows.length;reviewer=astra;
   owners=files.map(file=>rows.find(r=>r.files.includes(file)).key);
   while(rows.length<max)rows.push({key:'abcd'[rows.length],title:'',objective:'',criterion:'',model:sol,depends:[],files:[]});
  }
  reset();
  function decisions(){
   const present=rows.slice(0,count);
   return present.map((row,i)=>({...row,files:files.filter((_,at)=>owners[at]===row.key),
    depends:row.depends.filter(key=>present.some(p=>p.key===key)),
    title:row.title.trim(),objective:row.objective.trim(),criterion:row.criterion.trim()}));
  }
  function problem(list){
   if(list.flatMap(r=>r.files).length!==files.length)return '请给每个文件选择一名负责人。';
   for(const row of list){
    const name='分支 '+upper(row.key);
    if(!row.files.length)return name+' 还没有负责的文件。';
    if(row.files.length>4)return name+' 超过 4 个文件，请分给其他人。';
    if(!row.title||!row.objective||!row.criterion)return '请补全'+name+'的名称、职责和验收标准。';
   }
   if(kind(list)==='依赖成环')return '有分支互相等待，请去掉形成循环的依赖。';
   return '';
  }
  function check(){
   const list=decisions(),message=problem(list);
   $('#team-plan-status').textContent=message||kind(list)+' · '+count+' 名执行者，另有 1 名独立验收者';
   $('#team-plan-status').classList.toggle('invalid',!!message);
   Crew.check(list,max,!!message,f.development.parallel);
   const diff=$('#team-diff');
   diff.innerHTML=TeamDiff.render(f.team.proposed,list,astra,reviewer);
   diff.parentElement.hidden=!diff.querySelector('ul');
   $('dialog .primary').disabled=!!message||submitting;
   $('#hint').textContent='';
  }
  async function submit(){
   if(submitting)return;
   const list=decisions(),issue=problem(list);
   if(issue)throw Error(issue);
   const latest=Board.get(f.id);
   if(!latest?.team?.waiting||latest.revision!==f.revision)throw Error('计划版本已变化，请关闭后重新核对');
   submitting=true;check();
   const form=$('#team-editor');
   form.inert=true;
   try{
    const next=await post('flow',{...args,reviewer,rows:list});
    await refresh(true);
    if(q.inspect==='1')Navigation.leaveBranch(next.id);
    else if(route==='home')Navigation.showFlow(next);
   }finally{submitting=false;form.inert=false}
  }
  openForm('确认分工','<div class="desk-check" id="team-editor"></div>',submit,'确认分工并派发');
  const host=$('#team-editor');
  function draw(){
   const present=rows.slice(0,count),roles=present.map(r=>[r.key,'分支 '+upper(r.key)]);
   const ownersUI=files.map((p,i)=>'<label><code>'+esc(p)+'</code>'+
    dropdown('owner-'+i,[['','选择负责人'],...roles],roles.some(([key])=>key===owners[i])?owners[i]:'')+'</label>').join('');
   const rolesUI=present.map(r=>{
    const lead='分支 '+upper(r.key);
    return '<fieldset class="team-person"><legend>'+lead+'</legend><div class="team-pair">'+
     field('','名称','<input required maxlength="60" name="title-'+r.key+'" value="'+esc(r.title)+'">')+
     field('','执行模型',dropdown('model-'+r.key,modelOptions,r.model))+'</div>'+
     ['objective','criterion'].map((name,i)=>field('',i?'验收标准':'职责',
      '<textarea required maxlength="900" rows="3" name="'+name+'-'+r.key+'">'+esc(r[name])+'</textarea>')).join('')+
     (count===1?'':'<div class="team-links"><span>开始前需等</span>'+present.filter(v=>v!==r).map(p=>
      '<label class="checkline"><input type="checkbox" name="depends-'+r.key+'" value="'+p.key+'"'+
       (r.depends.includes(p.key)?' checked':'')+'>分支 '+upper(p.key)+'</label>').join('')+'</div>')+'</fieldset>';
   }).join('');
   host.innerHTML='<p class="team-goal">'+esc(f.goal)+'</p><details><summary>查看规划依据</summary><p>'+esc(f.summary)+'</p></details>'+
    '<div class="team-pair">'+field('','执行人数',dropdown('worker_count',options,String(count)))+
    field('','独立验收模型',dropdown('reviewer',modelOptions,reviewer))+'</div>'+
    '<p>每个文件由一人负责，每人最多 4 个文件。依赖的成果核对后只读交接。最多同时执行 '+f.development.parallel+' 人。</p>'+
    Crew.options(max)+'<div class="team-owners">'+ownersUI+'</div><div id="team-plan-status" role="status"></div>'+
    '<details hidden><summary>对照规划建议，查看本次调整</summary><div id="team-diff"></div></details>'+rolesUI+
    '<button type="button" id="team-reset">恢复规划建议</button><p>确认后按以上分工执行，检查和独立验收通过后自动写回本机。取消将保留原计划，开发不会开始。</p>';
   check();
  }
  host.oninput=e=>{
   const {name,value}=e.target;
   if(name==='worker_count'||!name)return;
   const [property,key]=name.split('-');
   if(name==='reviewer')reviewer=value;
   else if(property==='owner')owners[Number(key)]=value;
   else {
    const row=rows.find(v=>v.key===key);
    if(!row)return;
    if(property==='depends')row.depends=[...host.querySelectorAll('input[name="'+name+'"]:checked')].map(el=>el.value);
    else if(['title','model','objective','criterion'].includes(property))row[property]=value;
   }
   check();
  };
  host.onchange=e=>{
   if(e.target.name==='worker_count'){
    count=Number(e.target.value);draw();host.querySelector('[name=worker_count]').focus();
   }
  };
  host.onclick=e=>{
   if(submitting)return;
   if(e.target.id==='team-reset'){reset();draw();host.querySelector('[name=worker_count]').focus();return}
   const op=e.target.id==='team-merge'?Crew.merge:e.target.id==='team-split'?Crew.split:null;
   if(!op||problem(decisions()))return;
   const suggestion=op(decisions(),max);
   if(!suggestion)return;
   count=suggestion.length;rows=suggestion;
   owners=files.map(file=>rows.find(r=>r.files.includes(file)).key);
   while(rows.length<max)rows.push({key:'abcd'[rows.length],title:'',objective:'',criterion:'',model:sol,depends:[],files:[]});
   draw();host.querySelector('[name=worker_count]').focus();
  };
  draw();
  host.querySelector('[name=worker_count]').focus();
 }
 function delivered(f){
  if(!f.team)return null;
  try{
   // The host also returns a prose summary beside the per-branch judgments.
   // Drop only that text. Unexpected, missing or extra keys must still be audited.
   const {summary,...review}=f.review;
   const {changes,pool,integration,reviewed_sha256}=f.development;
   const manifest=TeamManifest.build({team:{rows:f.team.rows},review,
    development:{changes,pool,integration,reviewed_sha256},autonomy:{checks:f.autonomy.checks}});
   const outcome=TeamAudit.check(manifest);
   if(!outcome.passed)return {warning:'交付记录需核对 · '+outcome.issues.join('、')};
   const note=f.development.correction?' · 定向修订许可 #'+f.development.correction.event:'';
   return {html:'<div class="team-checked">授权范围、分工、独立验收和写回版本一致'+esc(note)+'</div>'+
    TeamReport.render(manifest)};
  }catch{
   return {warning:'未能完成分工核对，请查看原始交付记录。'};
  }
 }
 return {summary,proposal,evidence,downstream,open,kind,delivered,execution};
})();
