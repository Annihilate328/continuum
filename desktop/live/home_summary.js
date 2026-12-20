'use strict';
// The short landing page and the detailed workspace share the very same composer.
const HomeSummary=(()=>{
 const compact=()=>route==='home'&&!q.section&&!q.pick&&!q.inspect&&!q.flow&&!q.layout;
 function choose(pid,items){
  const all=db.flows.filter(f=>scoped(f,pid)).reverse();
  const pending=new Set(items.map(i=>JSON.stringify([i.pid,i.task])));
  const state=f=>{
   const match=id=>pending.has(JSON.stringify([f.project_id,id]));
   if(match(f.task_id)||Object.values(f.nodes).some(n=>match(n.task_id)))return 'attention';
   if(Board.ended(f))return 'closed';
   if(f.restart||f.paused||['blocked','decision','confirm','integrating'].includes(f.phase))return 'blocked';
   return f.phase==='reviewing'?'review':'active';
  };
  const states=all.map(state),index=HomePriority.pick(states);
  return {flow:all[index],state:states[index],count:all.filter(f=>!Board.ended(f)).length};
 }
 function summaryUsage(u){
  const value=u.known||u;
  if(value.used==null&&value.cached==null)return '等待用量回报';
  return (u.missing?'已知小计 · ':'')+'非缓存 '+money(value.used)+' · 缓存 '+num(value.cached)+
    (u.missing?' · 还有 '+u.missing+' 项计量待核对':'');
 }
 function summary(pid,items){
  const current=choose(pid,items);
  const requested=q.result&&ReceiptDesk.find(q.result,pid);
  const prior=requested&&Board.get(requested.evidence?.workflow);
  const selected=!!(prior&&scoped(prior,pid)&&ResultDesk.receipt(prior)?.id===requested.id);
  const f=selected?prior:current.flow,state=selected?'closed':current.state,count=current.count;
  if(q.result&&!selected)return '<article class="landing-card"><p>无法在此项目核对所选成果。</p>'+link('home','返回最新任务',{p:pid},'button')+'</article>';
  if(!f){
   const last=db.tasks.filter(t=>scoped(t,pid)).at(-1);
   if(!last)return '';
   return '<article class="landing-card">'+HomeBrief.summary(last.title,project(last.project_id).name,last.id)+
    link('task','查看任务',loc(last),'button','right')+'</article>';
  }
  const name=Overview.describe(f,[]),taskId=name.alias||f.task_id;
  const receipt=ResultDesk.receipt(f);
  const whole=receipt?ResultDesk.status(f):null;
  const available=whole?.shipped||whole?.legacy||whole?.integrated;
  const kind=available?'delivered':whole?'review':state;
  const label=selected&&f!==current.flow&&available?'历史交付 · 查看时核对当前版本':whole?.label||Board.phase(f);
  const note=RoleGuide.headline(f);
  const subject=esc(project(f.project_id).name)+' <span aria-hidden="true">/</span> '+esc(taskId);
  const main=receipt?ReceiptDesk.href(receipt,available?'查看成果':'查看检查进度','button primary'):
   link('task','查看任务',{p:f.project_id,t:taskId},'button primary','right');
  const stages=link('home','查看分工与依赖',{section:'collaboration',p:f.project_id,flow:f.id},'button plain','agents');
  const others=selected?link('home',count?'返回进行中 · '+count:'返回最新任务',{p:pid},'strong'):count>1?link('home','全部进行中 · '+count,{section:'network',p:pid,wp:pid,ws:'open'},'strong'):'';
  const links=(receipt?link('task','任务详情',{p:f.project_id,t:taskId},'button plain'):'')+stages;
  return '<article class="landing-card" data-work="'+esc(f.id)+'" data-state="'+kind+'">'+
   '<div class="landing-kicker"><h2>'+esc(selected?'指定成果':kind==='review'?(whole?'整版检查':'正在独立验收'):HomePriority.caption(kind))+'</h2><span>'+subject+'</span>'+others+'</div>'+
   '<div class="landing-primary">'+HomeBrief.summary(name.title,note,label)+main+'</div>'+
   '<div class="landing-bottom"><span>'+esc(summaryUsage(f.usage))+'</span><div class="actions">'+links+'</div></div></article>';
 }
 function page(pid,data,p,items,jumps){
  const scope=pid?p.name:'全部项目';
  const paused=db.global_hold.paused;
  const hasWork=data.live||data.waiting||paused;
  const status=offline?'离线 · 等待重新核对':paused?'全局已暂停新派发':items.length?'待你处理 '+items.length+' 项':'当前无待办';
  const info='<div class="landing-status">'+link('approvals',status,{p:pid},'status-text','inbox')+
   (hasWork?'<span>在途 '+data.live+'　排队 '+data.waiting+'</span>':'')+'</div>';
  const head='<div class="landing-head"'+(offline||paused||items.length?' data-caution':'')+'><h1 tabindex="-1">总览台</h1>'+info+'</div>';
  const links=jumps.filter(([key])=>!['delivery','collaboration'].includes(key)).map(([key,name,ic])=>link('home',name,{section:key,p:pid,wp:key==='network'?pid:null},'button',ic)).join('');
  const tools='<details class="landing-more" data-log="home-tools-'+esc(pid||'')+'"><summary>管理工具与统计</summary>'+
   '<nav aria-label="全部管理工具">'+links+'</nav><div class="actions">'+ProjectConsole.pool()+'</div>'+
   (db.landing?HomeRead.totals(pid):ProjectScope.bar(data)+ProjectScope.plan()+metrics(pid,items))+'</details>';
  const composer=GoalDesk.available()?'<div id="goal-panel"></div>':b('desk.launch',p?'分步下达':'记录任务',p?'send':'plus','',{p:(p||db.projects[0]).id});
  const nav='<nav class="landing-links" aria-label="继续查看">'+
   b('result.find','找回成果','search','plain',{p:pid})+link('home','交付与验收',{p:pid,section:'delivery',result:q.result},'','checked')+
   link('tasks',pid?'项目任务':'所有任务',{p:pid},'','list')+(pid?link('home','查看全部项目',{},'','folder'):'')+'</nav>';
  const gate=pid&&p?.gate?'<p class="gate">'+esc(p.name)+' · '+esc(ProjectScope.gate(p))+'　'+link('project','核对项目权限',{p:p.id})+'</p>':'';
  return head+HomeDesk.inbox(items)+composer+gate+HomeDesk.singleJobs()+summary(pid,items)+ProjectConsole.prepared()+
   (data.tasks.length?nav+tools:'')+'<small class="landing-sync">'+esc(scope)+' · '+(offline?'最后读取 ':'更新于 ')+'<time data-read-clock>'+clock(db.read_at)+'</time></small>';
 }
 return {compact,page};
})();
