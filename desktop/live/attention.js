'use strict';
// One row per active branch and one per waiting workflow. Never infer a failed turn from elapsed time.
const Attention=(()=>{
 const open=j=>['starting','queued','running','unknown'].includes(j.status);
 const warning=x=>x.level==='warn'||x.level==='danger';
 const key=x=>[x.p,x.t,x.f?.id,x.j?.request_id,x.kind,x.receipt].join('|');
 function read(s,disconnected=false){
  if(disconnected)return [WatchHealth.inspect({offline:true,job:null,now:s.read_at})];
  const output=[],pending=s.approvals.filter(r=>!r.reply),mapped=new Set();
  const byId=new Map(s.tasks.map(t=>[JSON.stringify([t.project_id,t.id]),t]));
  function add(p,t,f,j,approval,waiting){
   const subject=byId.get(JSON.stringify([p,t]));
   if(!subject)return;
   const owner=byId.get(JSON.stringify([p,f?.task_id]))||subject;
   const held=!!(f?.continuation?.refusal||f&&!f.restart&&!['planning','working','reviewing'].includes(f.phase)||
      owner.status==='blocked'||j?.status==='completed'&&['blocked','pending','rejected'].includes(j.stage)&&!f);
   const result=WatchHealth.inspect({now:s.read_at,job:j?{status:j.status,updated_at:j.updated_at}:null,
    offline:false,ended:false,approval:!!approval,restart:!!f?.restart,held,waiting:!!waiting,
    paused:!!(s.global_hold.paused||s.projects.find(v=>v.id===p)?.status==='paused'||owner.status==='paused'||
     subject.status==='paused'||f?.paused||j&&subject.holds?.[j.model]?.paused),
    standby:!!f?.continuation?.standby,ready:!!f?.continuation?.ready});
   const row={...result,p,t,f,j,owner,receipt:approval?.id};
   if(approval&&result.kind==='approval')mapped.add(approval);
   output.push(row);
  }
  const ask=(p,t)=>pending.find(r=>r.project_id===p&&r.task_id===t);
  for(const f of s.flows.filter(x=>!Board.ended(x))){
   const p=f.project_id,live=s.jobs.filter(j=>j.flow_id===f.id&&open(j));
   for(const j of live)add(p,j.task_id,f,j,ask(p,j.task_id));
   if(!live.length){
    const ids=new Set([f.task_id,...Object.values(f.nodes).map(n=>n.task_id)]);
    const request=pending.find(r=>r.project_id===p&&ids.has(r.task_id));
    const row=s.queue.find(r=>r.workflow===f.id&&r.state==='waiting');
    add(p,request?.task_id||f.task_id,f,null,request,row);
   }
  }
  const seen=new Set();
  for(let i=s.jobs.length-1;i>=0;i--){
   const j=s.jobs[i],p=j.project_id,t=j.task_id,subject=byId.get(JSON.stringify([p,t]));
   if(j.flow_id||!subject||closed(subject)||j.resolved||seen.has(subject))continue;
   seen.add(subject);
   if(open(j)||j.status==='failed'||['blocked','pending','rejected'].includes(j.stage))add(p,t,null,j,ask(p,t));
  }
  for(const r of pending)if(!mapped.has(r))add(r.project_id,r.task_id,null,null,r);
  const rank={danger:0,warn:1,info:2,quiet:3};
  return output.sort((a,b)=>rank[a.level]-rank[b.level]);
 }
 function detail(row){
  const {kind,title,age,owner,p,t,f,j}=row;
  if(!owner)return '<div class="watch-row warn">'+esc(row.detail)+' '+b('refresh','重新连接','restart')+'</div>';
  const subject=project(p).name+' · '+owner.title+(j?' · '+Board.label(j):'');
  const actions=(kind==='approval'?link('approvals','本人处理',{p,t,status:'waiting'},'button primary'):'')+
   (j?link('agent','核对回执',jobPath(j),'button'):'')+
   (f?link('home','查看分工',{p,flow:f.id,section:'collaboration'},'button'):'')+
   link('task','任务详情',{p,t:owner.id},'button');
  const next=f?.continuation?.refusal||f?.reason;
  return '<div class="watch-row '+esc(row.level)+'">'+line('<b>'+esc(title)+'</b>　'+esc(subject)+
    '<p>'+esc(row.detail)+(age==null?'':' · 上次回执 '+date(j.updated_at))+'</p>'+
    (next&&warning(row)?small(next):''),actions)+'</div>';
 }
 let previous=null,closedIds=new Set(),message='';
 function sync(){
  const alerts=read(db,offline).filter(warning);
  const keys=new Set(alerts.map(key));
  const newAlerts=alerts.filter(x=>previous&&!previous.has(key(x)));
  const complete=db.flows.filter(f=>f.autonomy?.state==='delivered'&&!closedIds.has(f.id));
  const counter=$('#watch-count');
  counter.hidden=!alerts.length;
  counter.textContent=offline?'离线快照':alerts.length+' 项需关注';
  const toast=$('#watch-notice');
  const text=newAlerts.length?newAlerts[0].title+(newAlerts[0].t?' · '+newAlerts[0].t:''):
   previous&&complete.length?ResultDesk.label(complete.at(-1))+' · '+ResultDesk.owner(complete.at(-1)).id:'';
  if(text&&text!==message){
   message=text;toast.textContent=text;toast.hidden=false;
   clearTimeout(sync.timer);sync.timer=setTimeout(()=>{message='';toast.textContent='';toast.hidden=true},9000);
  }
  previous=keys;closedIds=new Set(db.landing?.delivered||db.flows.filter(f=>f.autonomy?.state==='delivered').map(f=>f.id));
 }
 function page(){
  const rows=read(db,offline);
  return title('运行提醒','根据本机回执判断，审批只由你逐条处理。',link('home','回到总览台',{},'button'))+
   box('需要关注 · '+rows.filter(warning).length,rows.filter(warning).map(detail).join('')||
    empty('当前没有待处理的异常或审批'))+
   box('在途与等待',rows.filter(r=>!warning(r)).map(detail).join('')||empty(offline?'重新连接后核对进度':'没有正在执行或排队的回合'))+
   box('恢复规则','<p>回执超过 5 分钟没有更新时会在这里提醒。原回合结果未知时，先核对宿主回执，不会自动重发。</p>'+
    '<p>已勾选安全续跑的任务在本机服务重启时复核授权、检查点、版本与在途状态，只续发尚未发送的步骤。未通过核对的任务留给你处理。</p>'+
    small('提醒只在此控制台打开时更新。当前连接状态见右上角。'));
 }
 // Do not repaint every 2 seconds. Only update a watch when its state actually changes.
 const signature=s=>s.jobs.filter(open).map(j=>WatchHealth.inspect({now:s.read_at,job:j}).kind).join(',');
 return {page,read,signature,sync};
})();
