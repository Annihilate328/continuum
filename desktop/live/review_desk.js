'use strict';
// No approver lives in the browser. This view can only ask the original host to present an item.
const ReviewDesk=(()=>{
 function gate(r){
  const v=db.host_actions?.find(a=>a.ref===r.id),end=Date.parse(r.evidence.expires);
  return ResponseGate.read({online:!offline,closed:!!r.reply,state:v?.status||'unknown',remaining:v?.remaining??null,
    expires:Number.isSafeInteger(end)&&end>=0?end:null,now:Date.now()});
 }
 function hint(r){
  const v=gate(r),raw=db.host_actions?.find(a=>a.ref===r.id);
  if(v.mode==='closed')return '原请求已有回执';
  if(v.mode==='expired')return '请求已过期，不予批准。请核对原回合回执。';
  if(v.mode==='unknown')return raw?.status==='sending'?'等待原通道回执，不重复答复。':'原通道状态未知，停止答复，不重发。';
  return (v.mode==='presenting'?'请在本机确认框中逐条选择':raw?.notice||r.evidence.reason)+' · 剩余 '+v.seconds+' 秒';
 }
 function explain(item){
  const t=task(item.pid,item.task),f=Board.tied(t);
  const info={
   permission:['仅本人可在本机答复一次，关闭或超时均不批准。','仅当前请求有效'],
   receipt:['仅记录已有回执，不会向宿主答复或重发。','以原请求和回执为准'],
   blocked:['先查看原记录。状态不明时不重发。','核清原因后再继续'],
   revision:['先核对意见。退回后可能重新派发，消耗 token。','仅当前修订范围'],
   plan:['先查看分工。确认后会派发并消耗 token。','限当前版本的计划'],
   review:[f?.development?'先核对成果。确认集成会写入当前项目。':'先核对成果。确认后记录验收决定。','仅当前成果版本'],
   close:['核对证据后结案，本次任务授权随之失效。','结案前可处理']
  };
  const [effect,valid]=info[item.kind];
  const when=item.ref?.evidence?.expires;
  return [effect,when?'截止 '+date(when):valid];
 }
 function sorted(items){
  items=InboxControl.unique(items);
  const byKey=new Map(items.map(v=>[v.key,v]));
  return ActionOrder.rank(items.map(v=>{
   const g=v.kind==='permission'?gate(v.ref):null;
   return {key:v.key,kind:v.kind,state:g?.mode||'',remaining:g?.seconds??null};
  })).map(k=>byKey.get(k));
 }
 function describe(item,button){
  const [effect,valid]=explain(item);
  InboxControl.annotate(item,button);
  if(item.caption)button.querySelector('.inbox-kind').textContent=item.caption;
  const desc=button.querySelector('.inbox-description');
  const span=document.createElement('span');
  span.className='decision-effect';
  span.textContent=effect+' · '+valid;
  desc.append(span);
  if(item.kind==='permission'&&!InboxControl.canOpen(item))span.textContent='请核对原请求状态，不能在此重复答复。';
 }
 function log(e){
  const v=e.evidence,p=project(e.project_id),t=task(e.project_id,e.task_id);
  const scope=t?link('task',p.name+' / '+t.id,pathOf(e),'strong'):p?link('project',p.name,{p:p.id},'strong'):'工作区';
  const files=Object.values(v?.scope?.targets||{}).flat().filter(v=>typeof v==='string');
  const related=t&&closed(t)?'任务已结束':t?'仅此任务的记录':'仅记录项目配置';
  const text=typeof v==='string'?v:v?.title||v?.reason||v?.scope?.goal||'本机授权依据';
  return '<div class="entry decision-log" data-ref="'+e.id+'">'+line(scope,small('#'+e.id+' · '+date(e.observed_at)))+
   '<p>'+esc(text)+'</p>'+small(related+' · '+e.source+(v?.automation?.max_turns?' · 上限 '+v.automation.max_turns+' 回合':''))+
   (files.length?small('可修改 '+files.join('、')):'')+'</div>';
 }
 function page(){
  const history=q.status==='recorded',done=approvals(q.p,q.t).filter(e=>e.reply&&matches(e.task_id,e.evidence.agent,e.evidence.reason,project(e.project_id).name));
  const records=db.events.filter(e=>e.kind==='permission'&&scoped(e,q.p,q.t)&&matches('#'+e.id,e.task_id,project(e.project_id)?.name,JSON.stringify(e.evidence))).reverse();
  const items=InboxControl.scopedItems(q.p,q.t).filter(i=>matches(i.project,i.task,i.title,i.detail,i.ref?.evidence?.agent,i.action,...TaskTree.matchesOwner(i.pid,i.task)));
  const where=[project(q.p)?.name||'全部项目',q.t||'',q.text?'含“'+q.text+'”':''].filter(Boolean).join(' · ');
  const current=items.length?HomeDesk.inbox(items):'<div class="decisions-clear">'+icon(offline?'info':'checked',20)+'<div><b>'+(offline?'离线 · 暂无可操作事项':'当前范围没有待办')+'</b>'+
   small(offline?'这里只保留上次读取的记录。重连后重新核对，不会自动答复或重发。':'未发现等待你处理的权限、分工、恢复或验收。仅包含已接入的任务。')+'</div></div>';
  const head=title('待办','权限请求由你本人逐条决定。需确认的分工、受阻和验收也在这里。')+
    '<div class="inbox-meta"><span>'+esc(where)+'</span><span>上次读取 <time data-read-clock>'+clock(db.read_at)+'</time></span>'+
    b('source.info','查看数据来源','database','plain')+'</div>';
  if(db.landing)return head+current+'<p class="measurement-note" data-last-inbox>仅显示上次读取的待处理事项。重新连接后核对最新状态和历史记录。</p>'+
    b('refresh','重新读取','restart')+' '+link('home','回到总览',{p:q.p},'button');
  const past='<details data-log="answered-requests" class="decision-history"><summary>处理记录 · '+done.length+'</summary>'+approvalList(done)+'</details>';
  const search=filters([['waiting','待核对'],['recorded','已有回执']]).replace('名称、ID 或模型','任务、原因或授权编号');
  const register=offline?'':b('ask','登记实际请求','plus','plain',{p:q.p,t:q.t});
  return head+(history?'':current)+search+(history?box('处理记录',approvalList(done)):q.status==='waiting'?'':past)+
    '<details class="decision-history" data-log="permission-history"><summary>审批中心 · 历史授权依据 · '+records.length+'</summary>'+
    '<p>这里保留当时的适用项目、任务和范围。历史记录不能再次授权。Git 提交和推送需要分别确认。</p>'+
    (records.map(log).join('')||empty('当前范围没有授权记录'))+'</details>'+register;
 }
 return {gate,hint,sorted,describe,page};
})();
