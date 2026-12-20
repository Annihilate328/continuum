'use strict';
// One change of scope per page lifetime. Never apply an index delta from the
// dashboard to a detailed state, or leave an old view live behind a new URL.
const HomeRead=(()=>{
 let expanded=false,inflight=null;
 function eligible(){
  const hash=location.hash.slice(1),i=hash.indexOf('?');
  const page=(i<0?hash:hash.slice(0,i))||'home';
  return HomeScope.compact(page,[...new URLSearchParams(i<0?'':hash.slice(i+1)).keys()]);
 }
 function compact(){return !expanded&&(!db||!!db.landing)&&eligible()}
 function more(){
  if(db&&!db.landing)return Promise.resolve(!offline);
  if(inflight)return inflight;
  expanded=true;
  const operation=refresh(true).then(()=>!!db&&!offline&&!db.landing);
  inflight=operation;
  const finish=()=>{if(inflight===operation)inflight=null};
  operation.then(finish,finish);
  return operation;
 }
 async function after(fn,unchanged=()=>true){
  const source=location.hash,original=db.workspace_tag,nonce=db.nonce;
  if(!await more()||source!==location.hash||$('dialog[open]')||!unchanged())return;
  if(db.workspace_tag!==original||db.nonce!==nonce){
   $('#alert').textContent='服务已重新连接，请再次核对项目和操作。';return;
  }
  fn();
 }
 function defer(){
  if(!db?.landing||eligible()||(offline&&route==='approvals'))return false;
  const panel=$('#view'),labelPage=Object.hasOwn(names,route)?names[route]:'详情';
  const p=project(q.p);
  $('#nav').innerHTML=WorkspaceNav.navigation();
  WorkspaceNav.sync();
  $('#dispatch-stop').disabled=true;
  $('#crumb').innerHTML=Navigation.crumbs();
  $('#scope-label').textContent=p?.name||'全部项目';
  document.title=labelPage+' · Continuum';
  const label=offline?'暂时无法读取详情。已保留首页记录，连接恢复后会重新核对。':'正在读取完整记录…';
  panel.innerHTML='<section id="detail-read" role="status" tabindex="-1"><h1>'+esc(labelPage)+'</h1><p>'+label+'</p>'+
   (offline?b('refresh','重新读取','restart')+' '+link('home','回到总览',{p:project(q.p)?.id},'button'):'')+'</section>';
  $('#detail-read').focus({preventScroll:true});
  if(!offline){
   $('#health').className='loading';
   $('#health').textContent='正在读取详情';
   more();
  }
  return true;
 }
 function totals(p){
  const row=db.landing.stats[p||''];
  if(!row)return '';
  const gap=row.complete!==row.turns;
  const hint=!row.complete?'暂无最终计量':(gap?'已知小计 ':'')+money(row.used)+' · 缓存 '+num(row.cached);
  return '<p data-home-meter>'+link('usage','宿主累计 · '+hint,{p,origin:'host'},'strong')+
   small(num(row.requests)+' 次请求 · 最终计量 '+num(row.complete)+' / '+num(row.turns)+' 回合')+'</p>'+
   '<small role="status">'+(offline?'离线，暂时无法读取历史详情。':'正在核对计划与统计…')+'</small>';
 }
 document.addEventListener('toggle',e=>{
  const el=e.target;
  if(el.matches?.('.landing-more[open]')&&el.isConnected&&db?.landing&&!offline)more();
 },true);
 return {compact,defer,after,totals,more};
})();
