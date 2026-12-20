'use strict';
window.StateUpdates=(()=>{
 const page=crypto.randomUUID();
 window.addEventListener('pagehide',()=>{
  if(!db?.nonce||offline)return;
  fetch('/api/local',{method:'POST',keepalive:true,headers:{'Content-Type':'application/json','X-Continuum':db.nonce},
   body:JSON.stringify({action:'leave',page})}).catch(()=>{});
 });
 const token=v=>typeof v==='string'&&/^[0-9a-f]{32}$/.test(v);
 function requireValue(ok){if(!ok)throw Error('同步依据不完整')}
 function replace(before,change){
  if(Object.hasOwn(change,'value'))return change.value;
  const rows=Array.isArray(before)?before:before?.rows;
  requireValue(Array.isArray(rows)&&rows.length===change.base_size&&Number.isSafeInteger(change.size)&&change.size>=0&&
    Array.isArray(change.items)&&change.size<=rows.length+change.items.length);
  const next=rows.slice(0,change.size);
  let prior=-1;
  for(const entry of change.items){
   requireValue(Array.isArray(entry)&&entry.length===2);
   const [i,value]=entry;
   requireValue(Number.isSafeInteger(i)&&i>prior&&i<=next.length&&i<change.size);
   next[i]=value;prior=i;
  }
  requireValue(next.length===change.size);
  if(Array.isArray(before))return next;
  requireValue(change.header&&typeof change.header==='object'&&!Array.isArray(change.header));
  return {...change.header,rows:next};
 }
 function apply(state,update){
  requireValue(FrameRule.accept(update.type,state?.sync_version,Object.hasOwn(update,'base')?update.base:null,update.version)&&
   Number.isFinite(Date.parse(update.read_at)));
  if(update.type==='same'){
   requireValue(state.sync_version===update.version);
   return {...state,read_at:update.read_at};
  }
  requireValue(update.type==='change'&&update.base===state.sync_version&&update.version!==update.base);
  const result={...state,sync_version:update.version,read_at:update.read_at};
  const keys=Object.values(update.channels).flat();
  requireValue(keys.length===Object.keys(update.fields).length&&new Set(keys).size===keys.length);
  for(const key of keys){
   requireValue(typeof key==='string'&&Object.hasOwn(state,key)&&Object.hasOwn(update.fields,key)&&
    !['nonce','workspace_tag','read_at','sync_version'].includes(key));
   result[key]=replace(state[key],update.fields[key]);
  }
  return result;
 }
 async function get(path,headers){
  const response=await fetch(path,{headers,signal:AbortSignal.timeout(8500)});
  if(!response.ok)throw Error('不可用');
  return response.json();
 }
 function validate(state,compact){
  requireValue(!!state.landing===compact&&typeof state.nonce==='string'&&!!state.nonce&&state.workspace_tag&&
   ['jobs','flows','tasks','projects','events','approvals','queue','allocations','templates'].every(k=>Array.isArray(state[k]))&&
   Number.isFinite(Date.parse(state.read_at)));
  if(compact)requireValue(state.landing?.format===1&&state.landing.stats?.['']&&Array.isArray(state.landing.delivered));
  return state;
 }
 async function read(current,compact=false){
  const view={'X-Continuum-Page':page,'X-Continuum-Hidden':document.hidden?'1':'0',...(compact?{'X-Continuum-View':'home'}:{})};
  if(token(current?.sync_version)&&!!current.landing===compact){
   try{
    const delta=await get('/api/pulse',{...view,'X-Continuum':current.nonce,'X-Continuum-Base':current.sync_version});
    if(delta.type!=='reset')return validate(apply(current,delta),compact);
   }catch{/* A partial response never modifies the UI. Rebuild from one full read. */}
  }
  const full=await get('/api/state',compact?view:{...view,'X-Continuum-View':'1'});
  if(!full.type&&!compact)return validate(full,false);
  requireValue(full.type==='full'&&FrameRule.accept(full.type,null,Object.hasOwn(full,'base')?full.base:null,full.version));
  return validate({...full.state,sync_version:full.version},compact);
 }
 function placeholder(j,raw=false){
  return '<div data-result-job="'+esc(j.request_id)+'" data-hash="'+esc(j.result_ref)+'" data-mode="'+(raw?'raw':'detail')+
   '" aria-live="polite">正在核对原始回执…</div>';
 }
 async function details(node){
  if(!node.isConnected||node.dataset.reading)return;
  node.dataset.reading='1';
  const key=node.dataset.resultJob,version=node.dataset.hash;
  const job=db.jobs.find(j=>j.request_id===key&&j.result_ref===version);
  const nonce=db.nonce;
  try{
   requireValue(!offline&&job);
   const data=await get('/api/job-result?'+new URLSearchParams({request:key,version}),{'X-Continuum':nonce});
   if(!node.isConnected)return;
   requireValue(data.request===key&&data.version===version&&nonce===db.nonce&&data.result);
   node.innerHTML=node.dataset.mode==='raw'?'<pre>'+esc(data.result)+'</pre>':Board.result({...job,result:data.result});
   node.dataset.reading='ready';
   for(const el of node.querySelectorAll('details[data-log]')){
    if(history.state?.snapshot?.logs?.includes(el.dataset.log))el.open=true;
   }
  }catch{
   if(!node.isConnected)return;
   node.innerHTML='<span>无法核对此回合的结果。</span> <button type="button">重新读取</button>';
   node.querySelector('button').onclick=()=>{delete node.dataset.reading;details(node)};
  }
 }
 function sync(){
  for(const node of document.querySelectorAll('[data-result-job]')){
   const parent=node.closest('details');
   if(parent&&!parent.open)parent.addEventListener('toggle',()=>{if(parent.open)details(node)},{once:true});
   else details(node);
  }
 }
 return {apply,read,placeholder,sync};
})();
