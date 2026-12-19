'use strict';
// Suggestions only. Mutating an assignment still requires the one-shot pre-dispatch form.
const Crew=(()=>{
 const names=keys=>keys.map(v=>v.toUpperCase()).join('、')||'无';
 const consumers=(rows,key)=>rows.filter(r=>r.depends.includes(key)).map(r=>r.key);
 const same=(a,b)=>a.length===b.length&&a.every(k=>b.includes(k));
 const joined=(a,b)=>a===b?a:a+'\n'+b;
 function merge(rows){
  const work=structuredClone(rows);
  for(const [i,left] of work.entries()){
   for(let j=i+1;j<work.length;j++){
    const right=work[j];
    if(left.model!==right.model||left.files.length+right.files.length>4||
       !same(left.depends,right.depends)||!same(consumers(work,left.key),consumers(work,right.key)))continue;
    const objective=joined(left.objective,right.objective),criterion=joined(left.criterion,right.criterion);
    if(objective.length>900||criterion.length>900)continue;
    left.files.push(...right.files);left.objective=objective;left.criterion=criterion;
    left.title=(left.title+' 与 '+right.title).slice(0,60).trim();
    work.splice(j,1);
    const keys=new Map(work.map((r,n)=>[r.key,'abcd'[n]]));
    keys.set(right.key,keys.get(left.key));
    return work.map(r=>({...r,key:keys.get(r.key),depends:[...new Set(r.depends.map(k=>keys.get(k)))]}));
   }
  }
  return null;
 }
 function split(rows,max){
  if(rows.length>=max)return null;
  const work=structuredClone(rows);
  const row=[...work].sort((a,b)=>b.files.length-a.files.length)[0];
  if(!row||row.files.length<2)return null;
  const key='abcd'[work.length];
  const files=row.files.splice(Math.ceil(row.files.length/2));
  const extra={...row,key,files,depends:[...row.depends],title:('分工 '+key.toUpperCase()+' · '+row.title).slice(0,60).trim()};
  for(const child of work)if(child.depends.includes(row.key))child.depends.push(key);
  return [...work,extra];
 }
 function impact(f,key){
  const rows=f?.team?.rows;
  if(!rows)return '';
  const targets=key==='both'?rows.map(r=>r.key):rows.some(r=>r.key===key)?[key]:[];
  const {redo,keep,files,handoffs}=ReworkMap.trace(rows,targets);
  return '<div class="crew-impact"><strong>返工范围预览</strong>'+
   '<p>重新执行 '+names(redo)+'　保留 '+names(keep)+'　独立重验 1 次</p>'+
   (files.length?small('涉及 '+files.length+' 个文件 · '+files.join('、')):'')+
   handoffs.map(h=>small('复用 '+names([h.from])+' → '+names([h.to])+' · '+h.files.join('、'))).join('')+
   small('仅显示依赖影响。授权、回合数和已交回成果仍须在派发前核对。')+'</div>';
 }
 function update(f){
  const choice=$('dialog select[name=key]'),panel=$('#crew-impact');
  if(panel&&choice&&f.team?.rows){
   const draw=()=>{panel.innerHTML=impact(f,choice.value)};
   choice.onchange=draw;draw();
  }
 }
 function loadInfo(f){
  const v=f.team?.workload;
  if(!v)return '';
  const batches=events(f.project_id,f.task_id).filter(e=>e.kind==='flow.ready_order'&&e.evidence.workflow===f.id);
  const title='规划时可用 '+v.available+' / '+v.limit+' 位 · '+v.waiting+' 项排队';
  return '<details class="crew-info" data-log="load-'+esc(f.id)+'"><summary>'+esc(title)+'</summary>'+
   '<p>登记 #'+v.receipt+' · '+date(v.checked)+' · 实际占用 '+v.occupied+' 位。本组上限 '+v.configured+' 位。进入队列前优先安排下游路径较长的分支。实际放行仍取决于项目、优先级和可用执行位。</p>'+
   batches.map(e=>small('#'+e.id+' · 新入队 '+names(e.evidence.order)+' · 当时最多可并行 '+e.evidence.front.length+' 支 · '+e.evidence.order.map(k=>k.toUpperCase()+' 可解锁 '+e.evidence.unlock[k]+' 支').join('，'))).join('')+'</details>';
 }
 function options(max){
  return '<div class="crew-fit"><p>有相同上下游和模型的职责可合并。多文件职责可拆开，下游将等待两支。变更仅写入草稿，请复核职责和验收标准。</p>'+
   '<button type="button" id="team-merge">合并同组职责</button><button type="button" id="team-split">拆分多文件职责</button>'+
   '<small id="crew-advice"></small></div>';
 }
 function check(list,max,invalid,parallel){
  const busy=db.jobs.filter(active).length,cap=Math.min(Math.max(0,db.capacity.limit-busy),parallel);
  const ready=list.filter(r=>!r.depends.length).length;
  const mergeable=!invalid&&merge(list),splittable=!invalid&&split(list,max);
  $('#team-merge').disabled=!mergeable;
  $('#team-split').disabled=!splittable;
  $('#crew-advice').textContent='可用 '+cap+' 位 · 首批 '+ready+' 人。'+
    (invalid?'先补齐现有分工。':cap<ready&&mergeable?'当前位少，可核对能否合并职责。':
     cap>ready&&splittable?'有空位，可核对能否拆开独立文件。':'按实际依赖推进，空位不足的分支排队。');
 }
 return {merge,split,impact,update,loadInfo,options,check};
})();
