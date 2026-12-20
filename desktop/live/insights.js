'use strict';
const Insights=(()=>{
 const unit=value=>value==null?'暂无':value<1000?num(value)+' 毫秒':
  value<60000?(value/1000).toFixed(1)+' 秒':Math.floor(value/60000)+' 分 '+Math.floor(value%60000/1000)+' 秒';
 const two=n=>String(n).padStart(2,'0');
 function bucket(timestamp,day){
  const d=new Date(timestamp);
  if(!Number.isFinite(+d))return '未记录';
  const period=d.getFullYear()+'-'+two(d.getMonth()+1)+'-'+two(d.getDate());
  if(day)return period;
  return period+' '+two(d.getHours())+':00 '+(d.getTimezoneOffset()<=0?'+':'−')+
    two(Math.floor(Math.abs(d.getTimezoneOffset())/60))+two(Math.abs(d.getTimezoneOffset())%60);
 }
 function cost(row,j){
  if(!row)return null;
  const v=row.partial||row;
  if(!['input','output','cached','used'].every(k=>Number.isSafeInteger(v[k])&&v[k]>=0)||v.used!==v.input+v.output)return null;
  return {input:v.input,output:v.output,cached:v.cached,partial:!!row.partial||active(j)};
 }
 const links=()=>new Map(db.events.filter(e=>e.kind==='roadmap.link'&&e.evidence?.type==='roadmap.link.v1'&&
  e.source===e.task_id+' · 主控核实').map(e=>[e.evidence.workflow,e]));
 function collect(p,only,day,series=''){
  const map=typeof EffortDesk==='undefined'?links():EffortDesk.links();
  const all=new Map(db.allocations.filter(r=>r.origin==='host').map(a=>[a.request_id,a]));
  const projects=new Set(db.projects.filter(v=>!p||v.id===p).map(v=>v.id));
  const flows=new Map(db.flows.filter(f=>projects.has(f.project_id)&&(!only||
   (map.get(f.id)?.project_id===f.project_id&&map.get(f.id)?.evidence.task===f.task_id&&(!series||map.get(f.id)?.series===series)))).map(f=>[f.id,f]));
  const rows=db.jobs.filter(j=>projects.has(j.project_id)&&(!only||flows.has(j.flow_id))).slice()
   .sort((a,b)=>Date.parse(a.created_at)-Date.parse(b.created_at)).map(j=>({
    j,bucket:bucket(j.created_at,day),project:j.project_id,model:j.receipts?.thread?.model||'未获模型回执',
    role:j.node==='plan'?'规划':j.node==='review'?'独立验收':j.node?'执行分支':'单独下达',
    cost:cost(all.get(j.request_id),j)}));
  const returned=new Set(),reviewed=new Set(),closed=new Map();
  for(const e of db.events){
   const key=e.evidence?.workflow,f=flows.get(key);
   if(!f||e.project_id!==f.project_id||e.task_id!==f.task_id)continue;
   if(e.kind==='flow.return')returned.add(key);
   if(e.kind==='flow.reviewed')reviewed.add(key);
   if(['flow.accept','flow.integrated'].includes(e.kind))closed.set(key,e.recorded_at);
  }
  const efforts=Array.from(flows.values(),f=>{
   const duration=Date.parse(closed.get(f.id))-Date.parse(f.created_at);
   const jobs=rows.filter(r=>r.j.flow_id===f.id);
   const extra=Object.keys(f.branches||{}).reduce((n,k)=>n+Math.max(0,jobs.filter(r=>r.j.node===k).length-1),0);
   const scope=map.get(f.id);
   return {f,scope,jobs,extra,rework:returned.has(f.id)&&extra>0,
    reviewed:reviewed.has(f.id),integrated:!!f.development?.integration?.verified,
    status:f.phase==='accepted'&&closed.has(f.id)?'accepted':f.phase==='stopped'?'stopped':'open',
    duration:Number.isFinite(duration)&&duration>=0?duration:null};
  });
  return {rows,efforts};
 }
 function finalGroups(rows,key){
  const counted=new Map(SpendRollup.group(rows.filter(r=>r.cost&&!r.cost.partial),key).map(g=>[g.key,g]));
  return SpendRollup.group(rows,key).map(g=>{
   const v=counted.get(g.key);
   return {...g,input:v?.input??null,output:v?.output??null,used:v?.used??null,cached:v?.cached??null};
  });
 }
 const total=(rows,snapshots=false)=>{
  const totals=(snapshots?SpendRollup.group:finalGroups)(rows,'project');
  const add=field=>totals.reduce((n,x)=>n+(x[field]||0),0);
  const count=add('complete')+(snapshots?add('partial'):0);
  return {known:count>0,used:count?add('used'):null,cached:count?add('cached'):null,complete:add('complete'),
   partial:add('partial'),missing:add('missing'),total:rows.length};
 };
 function costTable(rows,field,label){
  const list=finalGroups(rows,field);
  const display=k=>field==='model'?esc(model(k)):field==='project'?link('usage',project(k).name,{...q,p:k,at:null},'strong'):esc(k);
  return table([label,'回合','完整 / 部分 / 缺失','非缓存输入','输出','非缓存 token','缓存 token'],
   list.map(r=>[display(r.key),r.total,[r.complete,r.partial,r.missing].join(' / '),num(r.input),num(r.output),'<b>'+num(r.used)+'</b>',num(r.cached)]));
 }
 const sliceLink=(key,label)=>link('usage',label,{...q,at:key},'button');
 function role(row){return link('agent',row.j.task_id,jobPath(row.j),'strong')+small(row.role+' · '+model(row.model))}
 function breakdown(rows){
  const list=rows.map(r=>[role(r),date(r.j.created_at),pill(Board.jobsStage(r.j)),r.cost?(r.cost.partial?'部分':'完整'):'暂无',
    r.cost?num(r.cost.input+r.cost.output):'未知',num(r.cost?.cached)]);
  return table(['任务与 Agent','回合登记','当前阶段','计量','非缓存 token','缓存 token'],list);
 }
 function chart(rows,day){
  const list=finalGroups(rows,'bucket');
  const peak=Math.max(1,...list.map(v=>v.used||0));
  let dateKey='';
  const bars=list.map(v=>{
   const part=v.key.split(' '),known=v.used!=null,volume=known?v.used:0,h=104*volume/peak;
   const label=day?part[0].slice(5):part[1]||part[0];
   const stamp=part[0]!==dateKey&&!day?part[0].slice(5):'';
   dateKey=part[0];
   const desc=v.key+' · '+v.total+' 个回合 · 非缓存 '+num(v.used)+' · 缓存 '+num(v.cached)+' · 部分 '+v.partial+' · 缺失 '+v.missing;
   return '<a class="trend-bar" href="'+esc(target('usage',{...q,at:v.key===q.at?null:v.key}))+'" aria-label="'+esc(desc)+
     '" title="'+esc(desc)+'" '+(v.key===q.at?'aria-current="true"':'')+'><b>'+esc(num(v.used))+'</b>'+
     '<svg width="34" height="108" viewBox="0 0 34 108" aria-hidden="true">'+
     '<rect width="34" height="106" rx="4" fill="#f0f3fa"/>'+
     (known?'<rect width="34" y="'+(106-h)+'" height="'+h+'" rx="3" fill="currentColor"/>':'')+'</svg>'+
     '<span>'+esc(label)+'</span>'+small([stamp,v.partial||v.missing?'未齐':''].filter(Boolean).join(' ')||' ')+'</a>';
  }).join('');
  const selected=rows.filter(v=>v.bucket===q.at);
  return box('非缓存 token 趋势','<p>按本机回合登记时间归组，柱高仅汇总完整回合。选择柱形查看回合、缓存与最后快照。</p>'+
    '<div class="trend-bars" role="group" aria-label="回合时段">'+bars+'</div>'+
    (q.at?'<div class="insights-break">'+line('<b>'+esc(q.at)+' · '+selected.length+' 个回合</b>',sliceLink(null,'取消选择'))+
      breakdown(selected)+'</div>':''),
    link('usage','小时',{...q,step:null,at:null},day?'button':'button primary')+
    link('usage','按天',{...q,step:'day',at:null},day?'button primary':'button'));
 }
 function findings(efforts){
  const rows=efforts.filter(r=>r.status==='accepted');
  if(!rows.length)return '';
  const retries=rows.flatMap(r=>r.rework?r.jobs.filter(({j})=>r.f.branches[j.node]&&r.f.nodes[j.node]?.jobs.indexOf(j.request_id)>0):[]);
  const longest=rows.filter(r=>r.duration!=null).sort((a,b)=>b.duration-a.duration)[0];
  const path=(r,label)=>link('home',label+' · '+(r.scope?.task_id||r.f.task_id),{section:'collaboration',flow:r.f.id},'strong');
  const cost=total(retries);
  const reworked=rows.filter(r=>r.rework).sort((a,b)=>b.extra-a.extra)[0];
  return '<div class="insight-findings">'+(reworked?
    '<div><strong>追加执行 '+retries.length+' 回合</strong><p>已采纳项的返工分支已收到 '+num(cost.used)+' 非缓存 token，另有缓存 '+num(cost.cached)+'。不含独立重验。'+
     (cost.missing||cost.partial?'计量仍有缺口。':'')+'</p>'+path(reworked,'查看追加最多的协作（'+reworked.extra+' 次）')+'</div>':
    '<div><strong>本范围未记录执行分支返工</strong><p>仅检查已采纳且有退回凭据的协作。</p></div>')+
    (longest?'<div><strong>最长采纳耗时 '+unit(longest.duration)+'</strong><p>耗时包括排队、等待决定和执行。可从分支时间线核对耗时分布。</p>'+
     path(longest,'查看最长耗时协作')+'</div>':'')+'</div>';
 }
 function performance(efforts,stats){
  const ordered=[...efforts].reverse().sort((a,b)=>b.extra-a.extra);
  const list=ordered.filter(r=>!q.redo||r.rework).map(r=>{
   const f=r.f,c=total(r.jobs),entry=r.scope?.task_id||f.task_id;
   return [link('home',entry,{section:'collaboration',flow:f.id},'strong')+small(project(f.project_id).name),
      r.status==='accepted'?pill('accepted','已采纳'):r.status==='stopped'?pill('stopped'):pill('running',Board.phase(f)),
      r.reviewed?link('home','查看验收',{section:'collaboration',flow:f.id,pick:'review',inspect:'1'},'strong'):'未返回',
      r.integrated?'已回读':'无回读',r.rework?'返工 · +'+r.extra:'—',unit(r.duration),
      num(c.used)+(c.missing||c.partial?small('计量未齐'):''),num(c.cached)];
  });
  const badge=(value,label)=>'<div><b>'+esc(value)+'</b>'+small(label)+'</div>';
  return box('协作效率','<div class="insight-figures">'+badge(stats.accepted+' / '+stats.total,'采纳 / 已登记')+
    badge(stats.reviewed,'独立验收返回')+badge(stats.integrated,'有集成回读')+badge(stats.extra,'执行分支追加回合')+'</div>'+
    '<p>采纳时长从协作登记到采纳回执，含等待与返工。'+stats.timed+' 组有完整起止时间，P95 为 '+unit(stats.p95)+'。'+
    '返工须有退回记录及分支追加回合，单独重验不计。已采纳与完整版本验收分列。</p>'+
    findings(efforts)+line('<h3>'+ (q.redo?'发生返工的协作':'全部协作')+' · '+list.length+'</h3>',
    link('usage',q.redo?'显示全部':'只看返工',{...q,redo:q.redo?null:1},'button'))+
    (list.length?table(['协作','状态','独立验收','集成','追加分支','采纳耗时','非缓存 token','缓存 token'],list):
    empty(q.redo?'此范围内没有已登记的返工。':'当前没有协作记录。')),
    link('quality','质量与版本',{p:q.p},'button','shield'));
 }
 function page(){
  const only=q.scope==='roadmap',day=q.step==='day';
  const data=collect(q.p,only,day,q.series);
  const rows=data.rows.filter(r=>r.j.turn_id);
  const efforts=data.efforts.map(g=>({...g,jobs:g.jobs.filter(r=>r.j.turn_id)}));
  const accounting=window.UsageBook?.scoped(db.allocations,true);
  const pick={view:'analysis',step:q.step,p:q.p,scope:q.scope,series:only?q.series:null};
  const tools='<nav aria-label="统计范围" class="insight-scope">'+
   [[null,'全部项目'],...db.projects.map(p=>[p.id,p.name])].map(([p,name])=>link('usage',name,{...pick,p},(q.p||null)===p?'button primary':'button')).join('')+
   '<span></span>'+link('usage','全部记录',{...pick,scope:null,series:null},!only?'button primary':'button')+
   link('usage','计划表关联任务',{...pick,scope:'roadmap'},only?'button primary':'button')+'</nav>';
  const header=title('趋势与效率','仅统计管理台下达的宿主回合。主控和原生分工的历史快照保留在用量明细。',link('usage','用量明细',{p:q.p,origin:'host',scope:pick.scope,series:pick.series},'button','usage'))+tools+(typeof EffortDesk==='undefined'?'':EffortDesk.ranges(pick))+
   (accounting?UsageBook.panel(accounting,true):'');
  if(!rows.length)return header+box('用量趋势',empty('这个范围没有宿主回合。请选择其他项目或切换到全部记录。'));
  const totals=total(rows),complete=total(rows.filter(r=>r.cost&&!r.cost.partial)),partial=total(rows.filter(r=>r.cost?.partial),true);
  const gap=rows.filter(r=>!r.cost||r.cost.partial);
  const stats=FlowPerformance.compute(efforts);
  const card=(label,value,hint)=>'<div class="insight-card">'+small(label)+'<strong>'+esc(value)+'</strong>'+small(hint)+'</div>';
  const metrics='<div class="insight-cards">'+card('非缓存 token · 最终',num(totals.used),'已完整计量 '+num(complete.complete)+' 个回合')+
   card('缓存 token · 单列',num(totals.cached),'不计入非缓存合计')+
   card('采纳耗时中位数',unit(stats.median),stats.timed+' 组有时长记录')+
   card('已采纳协作返工率',stats.accepted?(100*stats.reworked/stats.accepted).toFixed(1)+'%':'暂无',stats.reworked+' 组返工 / '+stats.accepted+' 组采纳')+'</div>';
  const note='<article class="insight-coverage">'+line('<b>宿主计量覆盖　'+totals.total+' 个回合</b>',
   pill(gap.length?'pending':'accepted',totals.complete+' 完整　'+totals.partial+' 部分　'+totals.missing+' 缺失'))+
    (gap.length?'<details data-log="analytics-gap"><summary>查看未齐的回合'+(partial.known?' · 已收到非缓存 '+num(partial.used)+'、缓存 '+num(partial.cached):'')+'</summary>'+
      '<p>下列部分计量为最后收到的快照。总计、趋势、用量分布与追加回合统计均仅计入完整回合。</p>'+breakdown(gap)+'</details>':'')+'</article>';
  const focus=['model','role','project'].includes(q.by)?q.by:'model';
  const groups=[['model','模型'],['role','职责'],['project','项目']];
  const grouped=box('用量分布',costTable(rows,focus,groups.find(v=>v[0]===focus)[1])+
    '<p>按实际模型回执归类。未核实的模型单列。不同职责的工作量不同，用量合计不能直接比较模型效率。</p>',
    groups.map(([key,label])=>link('usage',label,{...q,by:key},key===focus?'button primary':'button')).join(''));
  return header+'<section class="insights">'+metrics+note+(typeof EffortDesk==='undefined'?'':EffortDesk.panel(rows,efforts))+chart(rows,day)+grouped+performance(efforts,stats)+'</section>';
 }
 return {page,collect,total};
})();
