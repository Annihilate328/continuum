'use strict';
const PlanEditor=(()=>{
 const meta=plan=>events(plan.p).findLast(e=>e.kind==='roadmap.saved'&&e.evidence.series===plan.series);
 const views={list:'步骤',table:'表格',board:'看板',timeline:'时间轴'};
 function bar(plan){
  return '<nav class="plan-switch tabs" aria-label="计划视图">'+Object.entries(views).map(([key,v])=>
   link('plan',v,{...q,p:plan.p,series:plan.series,view:key},(q.view||'list')===key?'selected':'')).join('')+'</nav>';
 }
 const role=row=>row.role||'主控与分支';
 const badge=row=>pill(row.status,row.ready?'可开始':row.status==='open'&&row.waiting.length?'待前置验收':'');
 function board(plan){
  const groups=[['等待前置',r=>r.status==='open'&&!r.ready],['可开始',r=>r.ready],
    ['执行与待处理',r=>['running','paused','blocked'].includes(r.status)],['已结束',r=>closed(r.t)]];
  return '<div class="milestone-board">'+groups.map(([label,test])=>{
   const list=plan.rows.filter(test);
   return '<section><h3>'+label+' · '+list.length+'</h3>'+list.map(r=>
    '<div class="milestone-tile">'+small(r.priority+'　'+r.id)+link('task',r.t.title,loc(r.t),'strong')+
     small(role(r))+badge(r)+(r.waiting.length?small('等待 '+r.waiting.join('、')):'')+'</div>').join('')+'</section>';
  }).join('')+'</div>';
 }
 const calendar=(date,days)=>{
  if(!date)return '第 '+(days+1)+' 天';
  const start=new Date(date+'T00:00:00Z');
  start.setUTCDate(start.getUTCDate()+days);
  return start.toISOString().slice(0,10);
 };
 function timeline(rows,start){
  const actual=rows.every(r=>!r.days);
  const data=TimelineLayout.build(rows.map(r=>({id:r.id,depends:r.depends,days:r.days||1})));
  const duration=data.duration;
  return '<div class="milestone-time">'+
   small((actual?'未设工期，按依赖层级等宽显示。':'参考工期 '+duration+' 个自然日，不含排队和返工。')+' 深蓝标出最长依赖路径。')+
   data.rows.map(v=>{
    const r=rows.find(a=>a.id===v.id),highlight=data.critical.includes(v.id);
    const name=r.t?link('task',r.t.title,loc(r.t),'strong'):esc(r.title);
    return '<div class="mile-time-row"><div>'+name+small((actual?'第 '+(v.start+1)+' 层':calendar(start,v.start)+(v.end-v.start===1?'':' 至 '+calendar(start,v.end-1)))+
     (r.t?' · '+labels[r.status]:''))+'</div>'+
     '<div class="mile-bar" aria-hidden="true"><i class="'+(highlight?'critical':'')+'" data-start="'+v.start+'" data-end="'+v.end+'" data-duration="'+duration+'"></i></div></div>';
   }).join('')+(data.unresolved.length?'<p>前置待核对　'+esc(data.unresolved.join('、'))+'</p>':'')+'</div>';
 }
 function bars(){
  for(const el of document.querySelectorAll('.mile-bar i')){
   const {start,end,duration}=el.dataset;
   el.style.marginLeft=100*start/duration+'%';el.style.width=100*(end-start)/duration+'%';
  }
 }
 function view(plan,list){
  if(q.view==='board')return board(plan);
  if(q.view==='timeline')return timeline(plan.rows,meta(plan)?.evidence.start);
  if(q.view==='table')return table(['里程碑','负责人或角色','优先级','前置','参考工期','实际状态'],plan.rows.map(r=>[
   link('task',r.t.title,loc(r.t),'strong')+small(r.id),esc(role(r)),esc(r.priority),esc(r.depends.join('、')||'无'),r.days?r.days+' 天':'未指定',badge(r)]));
  return list;
 }
 function entry(plan){
  const v=meta(plan);
  return v&&plan.rows.every(r=>r.status==='open'&&r.t.version===1)?
   b('plan.edit','调整计划','edit','',{p:plan.p,series:plan.series}):'';
 }
 function create(p,goal='',bind=''){
  const pid=project(p)?.id||project(db.execution)?.id||db.projects[0].id;
  PlanDrafts.create(pid,goal,bind,compose);
 }
 function edit(p,series){
  const plan=Roadmap.plans(p).find(g=>g.series===series);
  const event=plan&&meta(plan);
  if(!event||!entry(plan))return;
  const keys=new Map(plan.rows.map(r=>[r.id,r.key]));
  compose(p,{name:event.evidence.name,start:event.evidence.start,series,revision:event.id,
   rows:plan.rows.map(r=>({key:r.key,title:r.t.title,role:r.role,priority:r.priority,days:r.days,depends:r.depends.map(d=>keys.get(d))}))});
 }
 function compose(p,draft,recovered='',stale=false){
  const locked=!!draft.revision,rows=draft.rows;
  let sequence=Math.max(...rows.map(r=>Number(r.key.slice(1)))),drag=null,saved=null,request=crypto.randomUUID();
  let draftRaw=recovered,previous=PlanDrafts.stored(p);
  const original=new Map(rows.map(row=>[row.key,row.title]));
  const intro='<div class="milestone-compose"><p>'+esc(project(p).name)+' · 仅登记任务。计划排序不改变调度优先级和执行位。'+
    (locked?'已登记的标题固定。启动后保留原计划。':'参考工期初始为 1 天，请按实际情况调整。')+'</p>'+
   (locked?'':'<div class="mile-source-copy"><b>原始目标</b><p>'+esc(draft.goal)+'</p><span id="mile-delta"></span></div>'+
    '<div class="draft-tools"><button type="button" data-mile="save">保存本机草稿</button><span role="status" id="draft-note">'+
    (stale?'有任务已不可关联，请重新选择，确认前未建单。':recovered?'已恢复草稿，请重新核对。未恢复任何执行授权。':
     previous?'已有本机草稿。可返回重新拆解页恢复或放弃。':'仅保存在此浏览器，包含目标与分工，无执行权限。')+'</span></div>')+
   '<div class="milestone-title">'+input('name','计划名称',draft.name,'text','required maxlength="80"')+
   input('start','开始日期（可选）',draft.start,'date','min="1900-01-01" max="9900-12-31"')+'</div>'+
   '<div id="mile-items"></div><div class="actions">'+(!locked?'<button type="button" data-mile="add">添加一步</button><button type="button" data-mile="source">重新拆解</button>':'')+
   '<button type="button" data-mile="preview">预览时间轴</button></div><div id="mile-preview"></div></div>';
  openForm(locked?'调整尚未启动的计划':'核对项目计划',intro,async v=>{
   const payload={project_id:p,action:'save',name:v.name.trim(),start:v.start,series:draft.series||'',revision:draft.revision||0,steps:rows};
   if(rows.some(r=>!r.title.trim()||r.title.trim().length>80||!r.role.trim()))throw Error('请将每一步的标题控制在 80 字以内并填写角色');
   if(saved&&saved!==JSON.stringify(payload))request=crypto.randomUUID();
   saved=JSON.stringify(payload);
   if(rows.some(r=>r.existing&&(!PlanDrafts.eligible(task(p,r.existing))||task(p,r.existing).title!==r.title)))throw Error('有任务已不可关联，请重新核对。');
   const record=await post('plan',{...payload,request_id:request});
   if(draftRaw)PlanDrafts.clear(p,draftRaw);
   await refresh(true);
   const hash=target('plan',{p,series:record.evidence.series,view:'table'});
   if(location.hash===hash)render();else Navigation.go(hash);
  },locked?'保存调整':'登记计划与任务');
  const root=$('.milestone-compose'),container=$('#mile-items');
  const error=text=>{$('#hint').textContent=text};
  const button=(k,label,disabled=false)=>'<button type="button" data-mile="'+k+'"'+(disabled?' disabled':'')+'>'+label+'</button>';
  function counts(){
   if(locked)return;
   const linked=rows.filter(r=>r.existing).length;
   const stale=rows.some(r=>r.existing&&(!PlanDrafts.eligible(task(p,r.existing))||task(p,r.existing).title!==r.title));
   $('dialog .primary').disabled=stale;
   $('#mile-delta').textContent=rows.length+' 步 · 关联 '+linked+' 个已有任务 · 新增 '+(rows.length-linked)+' 个任务 · 未派发';
  }
  function redraw(focus){
   counts();
   $('#mile-preview').textContent='';
   container.innerHTML=rows.map((r,i)=>'<fieldset data-key="'+r.key+'"><legend>第 '+(i+1)+' 步</legend>'+
    '<div class="mile-actions"><span draggable="true" class="mile-grip" title="拖动调整顺序">⠿ 拖动</span>'+
    button('up','上移',!i)+button('down','下移',i===rows.length-1)+(!locked?(i?button('merge','合并到上一步',false):'')+button('remove','移除',rows.length===1):'')+'</div>'+
    '<div class="mile-edit">'+input('title','里程碑',r.title,'text','required maxlength="80"'+(locked||r.existing?' readonly':''))+
    PlanDrafts.roles(r)+
    field('priority','计划排序',dropdown('priority',['P0','P1','P2'].map(k=>[k,k]),r.priority))+
    input('days','天数',r.days,'number','required min="1" max="90"')+'</div>'+
    (!locked?PlanDrafts.binding(p,r,rows,i):'')+
    (i?'<details class="mile-deps"><summary>等待前置　'+esc(r.depends.map(k=>rows.findIndex(d=>d.key===k)+1).join('、')||'无，可并行')+'</summary>'+
     rows.slice(0,i).map((d,j)=>'<label><input type="checkbox" data-before="'+d.key+'"'+(r.depends.includes(d.key)?' checked':'')+'>'+esc(j+1+' · '+d.title)+'</label>').join('')+'</details>':'')+'</fieldset>').join('');
   if(focus)container.querySelector('[data-key="'+focus+'"] input')?.focus();
  }
  function move(key,index){
   const next=[...rows],i=rows.findIndex(r=>r.key===key);
   if(i<0||index<0||index>=rows.length||i===index)return;
   next.splice(index,0,...next.splice(i,1));
   if(next.some((row,k)=>row.depends.some(id=>next.findIndex(r=>r.key===id)>=k)))return error('前置任务必须排在上游。请先在“等待前置”中调整依赖。');
   rows.splice(0,rows.length,...next);
   for(const row of rows)row.depends.sort((a,b)=>rows.findIndex(x=>x.key===a)-rows.findIndex(x=>x.key===b));
   redraw(key);
  }
  const item=el=>rows.find(r=>r.key===el.closest('fieldset')?.dataset.key);
  container.oninput=e=>{
   const el=e.target,r=item(el);
   if(!r)return;
   $('#mile-preview').textContent='';
   if(el.name==='reuse'&&!locked){
    const selected=task(p,el.value);
    if(!el.value){delete r.existing;r.title=original.get(r.key)||r.title;}
    else if(!PlanDrafts.eligible(selected)||rows.some(other=>other!==r&&other.existing===el.value))return error('不能重复关联或任务状态已变化。');
    else{if(!r.existing)original.set(r.key,r.title);r.existing=selected.id;r.title=selected.title;}
    redraw(r.key);return;
   }
   if(el.dataset.before){
    r.depends=[...el.closest('fieldset').querySelectorAll('input:checked')].map(n=>n.dataset.before);
    el.closest('details').querySelector('summary').textContent='等待前置　'+(r.depends.map(k=>rows.findIndex(d=>d.key===k)+1).join('、')||'无，可并行');
   }else if(['role','days','title','priority'].includes(el.name)){
    r[el.name]=el.name==='days'?Number(el.value):el.value;
    if(el.name==='title')for(const tick of container.querySelectorAll('[data-before="'+r.key+'"]'))
     tick.nextSibling.textContent=(rows.indexOf(r)+1)+' · '+el.value;
   }
  };
  root.oninput=()=>{$('#mile-preview').textContent=''};
  container.ondragstart=e=>{if(e.target.matches('.mile-grip')){drag=item(e.target).key;e.dataTransfer.setData('text/plain',drag)}};
  container.ondragover=e=>{if(drag)e.preventDefault()};
  container.ondrop=e=>{if(!drag)return;e.preventDefault();move(drag,rows.indexOf(item(e.target)));drag=null};
  container.ondragend=()=>{drag=null};
  root.onclick=e=>{
   const action=e.target.dataset.mile;
   if(!action)return;
   error('');
   const r=item(e.target),i=rows.indexOf(r);
   if(action==='source')return create(p,draft.goal);
   if(action==='save'&&!locked){
    if(!$('dialog form').reportValidity())return;
    if(previous&&!draftRaw)return error('请先回到重新拆解页，恢复或放弃已有草稿。');
    const msg=PlanDrafts.save(p,{version:1,goal:draft.goal,name:root.querySelector('[name=name]').value,start:root.querySelector('[name=start]').value,rows},draftRaw);
    if(msg)return error(msg);
    draftRaw=PlanDrafts.stored(p).raw;
    $('#draft-note').textContent='已保存在本机。重新打开此项目的新建计划即可恢复。';
    return;
   }
   if(action==='merge'&&!locked){
    const message=PlanDrafts.merge(rows,i);
    if(message)return error(message);
    return redraw(rows[i-1].key);
   }
   if(action==='preview'){
    if(!$('dialog form').reportValidity())return;
    const panel=$('#mile-preview');
    panel.innerHTML=timeline(rows.map(r=>({...r,id:r.key})),$('dialog [name=start]').value);
    bars();panel.scrollIntoView({block:'nearest'});return;
   }
   if(action==='add'){
    if(rows.length>=12||sequence>=99)return error('每份计划最多 12 步');
    const key='s'+(++sequence);rows.push({key,title:'',role:'待分配',days:1,priority:'P1',depends:[rows.at(-1).key]});redraw(key);
   }else if(action==='remove'&&r&&rows.length>1){
    if(rows.some(x=>x.depends.includes(r.key)))return error('请先解除下游依赖，再移除此步');
    rows.splice(i,1);redraw(rows[Math.min(i,rows.length-1)].key);
   }else if(r)move(r.key,i+(action==='up'?-1:1));
  };
  redraw();
 }
 return {meta,create,edit,view,entry,bar,bars};
})();
