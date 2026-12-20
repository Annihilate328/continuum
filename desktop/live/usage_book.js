'use strict';
// Use the same final counts in the project list, ledger and trends. Preserve
// in-flight readings and interrupted last readings separately.
window.UsageBook=(()=>{
 const valid=v=>!!v&&['input','output','used','cached'].every(k=>Number.isSafeInteger(v[k])&&v[k]>=0)&&v.input+v.output===v.used;
 const source={host:'宿主回执',manual:'主控历史快照',native:'原生分工登记'};
 function normalize(records){
  const jobs=new Map(db.jobs.map(j=>[j.request_id,j]));
  return records.map(r=>{
   const j=r.origin==='host'&&jobs.get(r.request_id);
   if(j&&(active(j)||incomplete(j))&&valid(r))return {...r,input:null,output:null,used:null,cached:null,partial:r};
   return r;
  });
 }
 const snapshots=v=>v.partialCount?'最后快照 '+num(v.partial.used)+' · 缓存 '+num(v.partial.cached)+'，另列':'';
 function calculate(records,requests){
  const rows=normalize(records);
  const byId=new Map(rows.filter(r=>r.origin==='host').map(r=>[r.request_id,r]));
  const facts=requests.map(j=>({hasTurn:!!j.turn_id,failed:j.status==='failed',final:valid(byId.get(j.request_id))}));
  return {rows,sums:UsageSplit.sum(rows),counts:RequestCounts.count(facts)};
 }
 function scoped(rows,analysis){
  const series=q.scope==='roadmap',host=series||q.origin==='host'||analysis;
  const data=Insights.collect(q.p,series,q.step==='day',series?q.series:'');
  const ids=new Set(rows.filter(r=>r.origin==='host').map(r=>r.request_id));
  const jobs=data.rows.map(r=>r.j).filter(j=>analysis||inRange(j)&&(!q.text||ids.has(j.request_id)));
  const kept=new Set(jobs.filter(j=>j.turn_id).map(j=>j.request_id));
  const records=rows.filter(r=>r.origin==='host'?kept.has(r.request_id):!host);
  return {...calculate(records,jobs),jobs,host,series};
 }
 function projectCell(p){
  const {sums,counts}=calculate(ledger(p),db.jobs.filter(j=>j.project_id===p));
  const h=sums.host;
  return '<div data-project-cost="'+esc(p)+'">'+link('usage',h.count>h.missing?money(h.known.used):'待核对',{p,origin:'host'},'strong')+
   small(h.count>h.missing?'缓存 '+num(h.known.cached):'暂无最终计量')+
   small(counts.requests+' 次请求 · '+counts.turns+' 个回合'+(counts.missing?' · 缺 '+counts.missing:'')+
    (counts.notStarted?' · 未启动 '+counts.notStarted:'')+(counts.unconfirmed?' · 待确认 '+counts.unconfirmed:''))+'</div>';
 }
 function number(v,k){return v.count>v.missing?num(v.known[k]):'未知'}
 function panel(data,analysis=false){
  const {sums,counts:c,rows,jobs,host,series}=data;
  const v=sums.all;
  const history=rows.filter(r=>r.origin!=='host');
  const times=[...jobs.map(j=>j.created_at),...history.map(r=>r.at)].filter(t=>Number.isFinite(Date.parse(t))).sort((a,b)=>Date.parse(a)-Date.parse(b));
  const scope=series?(q.series?'计划批次 '+q.series+' 起':'计划关联任务'):'管理库累计';
  const area=[project(q.p)?.name||'全部项目',q.t,q.text?'当前关键词':'',scope,host?'仅宿主':'宿主及历史登记'].filter(Boolean).join(' · ');
  const countLabel=c.requests+' 次请求，'+c.turns+' 个已建回合，'+c.notStarted+' 次未启动'+(c.unconfirmed?'，'+c.unconfirmed+' 次待确认':'');
  const formula=x=>x.count>x.missing?'非缓存输入 '+number(x,'input')+' + 输出 '+number(x,'output')+' = '+number(x,'used'):'无完整计量';
  const lineItem=(k,g)=>[esc(source[k]),num(g.count),num(g.count-g.missing),number(g,'input'),number(g,'output'),number(g,'used'),number(g,'cached'),
   date(rows.filter(r=>r.origin===k).map(r=>r.at).filter(Boolean).sort((a,b)=>Date.parse(a)-Date.parse(b)).at(-1))];
  const fragments=['host','manual','native'].filter(k=>sums[k].count).map(k=>lineItem(k,sums[k]));
  const gaps=jobs.filter(j=>!j.turn_id).map(j=>link('agent',j.task_id+' · '+(j.status==='failed'?'未启动':'待确认'),jobPath(j),'strong')).join('　');
  const status=offline?'离线快照':'读取于';
  const interval=times.length?'请求与快照登记时段 '+date(times[0])+' 至 '+date(times.at(-1))+' · ':'';
  const detail={p:q.p,group:q.group,t:q.t,text:q.text,family:q.family};
  const buttons=!analysis?'<nav aria-label="计量范围" class="insight-scope">'+
   link('usage','含历史登记',detail,!host?'button primary':'button')+
   link('usage','仅宿主累计',{...detail,origin:'host'},host&&!series?'button primary':'button')+
   link('usage','按计划批次',{...detail,scope:'roadmap'},series?'button primary':'button')+'</nav>'+
   (series?EffortDesk.ranges({...detail,scope:'roadmap'}):''):'';
  const label=(c.missing||v.missing?'已知小计':'已核对')+' · 非缓存 '+number(v,'used')+' · 缓存 '+number(v,'cached');
  const gapsAt=rows.filter(r=>r.partial).sort((a,b)=>Date.parse(b.at)-Date.parse(a.at));
  const snapshotMessage=history.length?'含 '+sums.manual.count+' 份主控快照、'+sums.native.count+' 份分工登记，均非实时。':
    host?'不含主控或原生分工的历史快照。':'当前范围无历史快照。';
  const direct=!analysis&&q.p&&q.t&&q.family==='0'&&taskGroup(q.p,q.t).size>1;
  const absent=!rows.length?'<p class="usage-empty">当前范围没有计量记录。'+
   (direct?'仅本单不包括关联执行单和分支。'+link('usage','查看关联分工用量',{...q,family:1},'button'):'')+'</p>':'';
  return buttons+'<article class="usage-book" data-requests="'+c.requests+'" data-turns="'+c.turns+'" data-absent="'+c.notStarted+
   '" data-missing="'+c.missing+'" data-used="'+(v.count>v.missing?v.known.used:'')+'" data-cached="'+
   (v.count>v.missing?v.known.cached:'')+'" data-partial="'+v.partial.used+'">'+
   '<h2>'+esc(area)+'</h2>'+small(interval+status+' '+date(db.read_at))+
   (rows.length||c.requests?'<p>'+esc(countLabel)+'。宿主最终计量 '+num(c.complete)+' / '+num(c.turns)+'。'+esc(snapshotMessage)+'</p>':'')+
   (gaps?'<p>'+gaps+'</p>':'')+
   (v.partialCount?'<p class="measurement-note">'+esc(snapshots(v)+'，不计入最终小计。')+
     '<time data-partial-at="'+esc(gapsAt[0].at)+'">共 '+num(v.partialCount)+' 条，最近回执更新于 '+date(gapsAt[0].at)+'</time></p>':'')+
   (absent||'<details data-log="usage-arithmetic"><summary>'+esc(label)+'　查看加总</summary>'+
   '<p>'+esc(formula(v))+'。缓存输入单列。'+(c.missing||v.missing?'仍有缺数，完整合计未知。':'')+'</p>'+
   table(['来源','计量记录','已知','非缓存输入','输出','非缓存','缓存','最新一条'],fragments)+
   small('未启动的请求不计作回合。原生线程按登记点拆分，只计增量。快照日期与当前读取时间分别显示。')+
   '</details>')+'</article>';
 }
 function metricFor(p){
  const {sums,counts}=calculate(ledger(p),db.jobs.filter(j=>j.project_id===p||!p));
  const v=sums.host;
  return metric('宿主累计 · 非缓存 token',v.count>v.missing?number(v,'used'):'未计量',
    '缓存 '+number(v,'cached')+' · 计量 '+counts.complete+'/'+counts.turns+(counts.missing?' · 已知小计':''),'usage',{p,origin:'host'});
 }
 return {calculate,scoped,projectCell,panel,metricFor,normalize,source};
})();
