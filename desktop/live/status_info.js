'use strict';
// A service heartbeat is neither a Codex acknowledgement nor a new reading of past chats.
const StatusInfo=(()=>{
 function latest(times){
  return times.reduce((best,v)=>typeof v==='string'&&Number.isFinite(Date.parse(v))&&
    (!best||Date.parse(v)>Date.parse(best))?v:best,null);
 }
 function report(){
  const marks=db.activity_times||{};
  const host=marks.host||latest(db.jobs.flatMap(j=>['thread','started','finished'].map(k=>j.receipts?.[k]).filter(r=>r&&!r.reconciled).map(r=>r.at)));
  const meter=marks.meter||latest(db.jobs.map(j=>j.context?.at));
  const row=(title,value,smallText)=>'<section><strong>'+esc(title)+'</strong><span>'+esc(value)+'</span>'+small(smallText)+'</section>';
  return row('本机管理服务',offline?'连接中断':'服务在线','上次成功读取 '+date(db.read_at)+'。仅代表管理台连接。')+
    row('所有项目 · 宿主回执',host?date(host):'尚未收到','最近一次已记录的 Codex 回执。各分支的状态和用量分别更新。')+
    row('宿主用量回执',meter?date(meter):'尚无带时间的用量记录','非缓存 token 与缓存分开计算。缺少数据时只列已知小计。')+
    row('原线程监测',db.metering?'监测开启':'监测关闭',db.usage?'历史快照 '+date(db.usage.checked)+'。刷新页面不会更新该快照。':'没有原线程快照。')+
    '<p>只读核对，不启动监测、重发任务或批准权限。</p>';
 }
 function open(){
  if(db)openForm('数据来源与时间','<div id="signal-sources">'+report()+'</div>'+
   '<p>关闭网页后服务仍在运行。双击 <code>start.cmd</code> 可返回。</p>'+
   (offline?'':b('local.stop','停止本机服务','stop')),null);
 }
 function sync(){
  const info=$('#signal-sources');
  if(info&&info.closest('dialog')?.open)info.innerHTML=report();
  for(const el of document.querySelectorAll('[data-read-clock]'))el.textContent=clock(db.read_at);
 }
 return {open,sync};
})();
