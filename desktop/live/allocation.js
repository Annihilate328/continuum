'use strict';
const Allocation=(()=>{
 function wait(value){
  if(value==null)return '暂无数据';
  if(value===0)return '0 秒';
  if(value<1000)return '<1 毫秒';
  if(value<1000000)return num(Math.round(value/1000))+' 毫秒';
  if(value<60000000)return (value/1e6).toFixed(2)+' 秒';
  return Math.floor(value/6e7)+' 分 '+Math.floor(value%6e7/1e6)+' 秒';
 }
 function panel(){
  const input=db.resource_advice,cap=db.capacity;
  if(!input||!cap)return '';
  const result=SeatPressure.allocate(input.pressure,cap.limit);
  const busy=db.jobs.filter(active);
  const current=busy.some(j=>j.status==='unknown');
  const offer=offline?'离线记录，恢复连接后再查看建议。':db.global_hold.paused?'全局已暂停，保留队位。':
   current?'有宿主回合的状态未知。先核对回执，不要重复派发。':
   result.over?'已缩容，等待 '+result.over+' 个在途回合自然释放。':
   !result.free&&input.waiting&&cap.limit<cap.maximum?'有任务等待。确认项目和分工允许后，可考虑把上限调整到 '+cap.maximum+' 位。':
   !result.free?'执行位已满，等待在途回合结束。':
   result.picks.length?'有空位，建议在同等优先级下优先照顾尚未占位的项目。':
   input.waiting?'仍有空位，当前没有满足放行条件的队首。请检查暂停、审批和任务限制。':
   '当前没有排队任务。无需调整。';
  const steps=result.picks.map(v=>{
   const row=db.queue.find(r=>r.seq===v.seq&&r.project_id===v.id),f=Board.get(row.workflow);
   return '<div class="allocation-pick">'+line(
    '<b>#'+v.seq+'　'+esc(project(v.id).name)+'</b>　'+link('task',task(v.id,row.task_id).title,pathOf(row),'strong')+
     small(model(row.model)+' · '+queueReason(row)),link('home','查看分工',{section:'collaboration',flow:row.workflow},'button')+
     ProjectConsole.priorityButton(task(v.id,f.task_id)))+'</div>';
  }).join('');
  const peak=Math.max(0,...input.metrics.map(m=>m.p95_us||0));
  const blocks=db.projects.map(p=>{
   const m=input.metrics.find(m=>m.project_id===p.id);
   const actual=input.pressure.find(v=>v.id===p.id);
   const queued=db.queue.filter(v=>v.project_id===p.id&&v.state==='waiting');
   const policy=db.templates.find(t=>t.project_id===p.id)?.policy;
   const held=queued.find(q=>{
    const parent=Board.get(q.workflow)?.task_id;
    return [q.task_id,parent].some(id=>task(p.id,id)?.holds?.[q.model]?.paused);
   });
   const blocked=held||queued.find(q=>q.reason);
   const roleLine=(id,role)=>esc(model(id))+' · '+role+'　'+busy.filter(j=>j.project_id===p.id&&j.model===id).length+
    ' 在途 / '+queued.filter(q=>q.model===id).length+' 排队';
   const modelHint=held?model(held.model)+' 已暂停，先核对任务与上级限制。':
    p.policy?.model?'请先核对项目指定的 '+model(p.policy.model)+' 与分工是否一致。':
    queued.length?'保留已确认模型，优先核对执行位和依赖。切换模型需本人选择。':'建议沿用模板。只有你明确选择时才切换模型。';
   return '<section class="allocation-project" data-owner="'+esc(p.id)+'">'+line(
    link('project',p.name,{p:p.id},'strong'),pill(p.status,p.status==='active'?'项目启用':'项目暂停'))+
    '<p>'+actual.busy+' 位占用　'+queued.length+' 项排队　'+actual.ready.length+' 项可候选</p>'+
    (blocked?link('task','#'+blocked.seq+' · '+(held?'检查模型暂停':blocked.reason),pathOf(blocked),'strong'):'')+
    (m?'<div class="alloc-quantiles"><div>中位等待<b>'+esc(wait(m.median_us))+'</b></div><div>P95 等待<b>'+esc(wait(m.p95_us))+'</b></div>'+
     '<div>最长等待<b>'+esc(wait(m.max_us))+'</b></div></div>'+
     (m.p95_us==null||!peak?'':'<progress aria-label="P95 等待相对最长项目" value="'+m.p95_us+'" max="'+peak+'"></progress>')+
     small('从入队到实际占位 · '+m.measured+' / '+m.admitted+' 条可计量 · '+m.withdrawn+' 项已撤回'):
     small('暂无历史占位记录'))+
    (policy?'<div class="allocation-policy">'+small('项目分工建议 · '+(policy.effort==='high'?'High':policy.effort))+
     '<p>'+roleLine(policy.planner,'规划与独立验收')+'<br>'+roleLine(policy.writer,'开发')+'</p>'+
     small(modelHint)+'</div>':small('没有开发授权模板，不建议切换模型。'))+
    '<div class="actions">'+link('home','排队凭据',{section:'queue',qp:p.id},'strong')+
    link('usage','按模型核对',{p:p.id,group:'model'},'strong')+'</div></section>';
  }).join('');
  return '<article class="allocation" id="allocation">'+line('<h2>资源建议</h2>'+
    small('实际占用 '+result.used+' / '+cap.limit+' 位 · 空闲 '+result.free+' 位 · 上限 '+cap.maximum+' 位'),
    ProjectConsole.pool()+link('home','放行记录',{section:'queue'},'button','timer'))+
   '<div class="allocation-hint"><strong>'+esc(offer)+'</strong>'+
   (offline?'':steps)+(input.first!=null&&!offline?small('当前调度器首选 #'+input.first+'。建议不更改排队顺序，最终以事务内放行记录为准。'):'')+'</div>'+
   '<div class="allocation-items">'+blocks+'</div>'+
   '<details data-log="wait-method"><summary>怎样理解等待时间和建议</summary>'+
    '<p>按项目统计本机全部队列记录。等待包含暂停和权限核对，排除已撤回、仍在排队和缺少有效时间的项。P95 是排序后第 95 百分位的观测值。条形以各项目 P95 最大值为准。</p>'+
    '<p>先筛除不满足授权、暂停和项目并发条件的分支。建议仅比较可用队首，按有效优先级、项目占位和队号选择。未主动下达任务，也不会自动调容或切换模型。</p></details></article>';
 }
 return {panel};
})();
