'use strict';
const RecordHelp=(()=>{
 function state(t){
  const p=t.project_id,ids=TaskTree.ids(t),jobs=TaskTree.jobs(t);
  const native=ids.reduce((n,id)=>n+task(p,id).assignments.length,0);
  const turns=jobs.filter(j=>j.turn_id).length;
  const capable=db.execution===p||db.templates?.some(g=>g.project_id===p&&g.value);
  const trouble=jobs.some(j=>!j.resolved&&['failed','unknown','blocked'].includes(Board.jobsStage(j)));
  const pending=jobs.some(j=>active(j)&&j.status!=='unknown');
  const status=RecordState.describe({enabled:!!capable,native,turns,requests:jobs.length,trouble,active:pending});
  const amount=TaskTree.totals(t);
  const meter=MeterMessage.describe({count:amount.rows.length,missing:amount.missing,attempted:!!(jobs.length||native),pending});
  return {status,meter,turns,native,amount};
 }
 function card(t,compact=false){
  const {status,meter,turns,native,amount}=state(t);
  const args=loc(t);
  let hint=status.hint;
  if(!native&&!turns&&closed(t)&&['offline','manual'].includes(status.code))hint='已保留任务记录，可在操作记录中核对依据。';
  if(!native&&!turns&&Roadmap.assigned(t)&&!closed(t))hint='请按计划顺序推进，关联后可在这里查看执行回执。';
  const button=compact?link('task','查看任务概况',args,'button'):
   ['turns','recorded','check','pending','request'].includes(status.code)?link('task','查看分工与执行',{...args,section:'team'},'button'):
   status.code==='offline'?link('project','查看项目设置',{p:t.project_id},'button'):'';
  return '<div class="record-help" data-dispatch="'+status.code+'">'+line(
     '<b>'+esc(status.label)+' · '+turns+' 回合</b><p>'+esc(hint)+'</p>',button)+
   (compact?'':'<div class="record-meter">'+(amount.rows.length&&amount.used!==null?TaskTree.amount(t):esc(meter.label)+' · '+esc(meter.hint))+'</div>')+'</div>';
 }
 function emptyMeter(){
  if(db.execution||db.templates?.some(g=>g.value)||db.jobs.length||db.allocations.length||db.usage)return '';
  return box('未接入执行 · 暂无用量记录','<p>手工登记不会启动 Agent。接入项目并执行后，宿主回执会在这里列出非缓存输入、输出和单列的缓存。</p>',
    link('projects','查看项目设置',{},'button'));
 }
 function emptyBoard(){
  const p=project(q.p)||(!q.p&&db.projects.length===1?db.projects[0]:null);
  const items=db.tasks.filter(t=>!p||t.project_id===p.id);
  return '<section id="collaboration" class="overview-region">'+box('暂无协作分支',
   '<p>记录任务和标记为进行中都不会启动 Agent。完成派发后，可在这里查看分支、进度和用量。</p>',
   (items.length?link('tasks','查看任务列表',{p:p?.id},'button primary','tasks'):'')+
    (p?link('project','查看项目',{p:p.id},'button'):link('projects','选择项目',{},'button')))+'</section>';
 }
 function status(t,x,summary,command){
  const start=x.status==='running'&&t.status==='open',end=['completed','cancelled'].includes(x.status);
  const impact=DispatchImpact.describe('task',t.status==='paused');
  const label=start?'标记为进行中':x.status==='completed'?'验收结案':['paused','running'].includes(x.status)?impact.title:labels[x.status];
  const explanation=start?'<p>只更新这条任务的登记状态。不会派发 Agent、修改项目文件或授予执行权限。</p>':
   end?ProjectConsole.completionHint(t):['paused','running'].includes(x.status)?'<p>'+esc(impact.note)+'</p>':'';
  const body=end?textArea('evidence',x.status==='completed'?'验收证据':'取消原因'):field('evidence','备注（可选）','<textarea rows="2" maxlength="3500" name="evidence"></textarea>');
  return openForm(label+' · '+x.t,summary+explanation+body,
   v=>command('task.transition',{...(v.evidence.trim()?{evidence:v.evidence.trim()}:{}),status:x.status,expected_version:t.version}),label);
 }
 return {card,state,emptyMeter,emptyBoard,status};
})();
