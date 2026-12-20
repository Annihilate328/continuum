'use strict';
// Text is kept in this tab unless the user explicitly chooses to persist it.
// Neither a saved record nor a storage event is a command to run or restore.
window.GoalDrafts=(()=>{
 const find=id=>document.getElementById(id);
 let pending=null,notice='',lastKey=null,checkExpiry;
 function lookup(w,p){
  const key=window.DraftText?.key(w,p);
  if(!key)return {error:true};
  try{
   const raw=localStorage.getItem(key);
   if(raw===null)return {key,raw:null};
   const saved=DraftText.read(w,p,raw,Date.now());
   if(!saved&&localStorage.getItem(key)===raw)localStorage.removeItem(key);
   return {key,saved,raw:saved?raw:null};
  }catch{return {key,error:true}}
 }
 function clear(key,raw){
  if(raw==null)return;
  if(localStorage.getItem(key)!==raw)throw Error();
  localStorage.removeItem(key);
  if(localStorage.getItem(key)!=null)throw Error();
 }
 function write(w,p,value,expected){
  const {key,error,raw}=lookup(w,p);
  const data=DraftText.pack(w,p,value,Date.now());
  if(!data||error||raw!==expected||localStorage.getItem(key)!==expected)throw Error();
  localStorage.setItem(key,data);
  if(localStorage.getItem(key)!==data)throw Error();
 }
 function submitted(workspace,project,goal){
  const {key,raw,saved}=lookup(workspace,project);
  if(saved?.text.trim()===goal)try{clear(key,raw)}
  catch{notice='目标已提交，本机草稿未清除，请手动放弃。'}
  pending=null;
 }
 function mount(get,replace){
  const el=find('goal-draft-tools');
  pending=null;notice='';
  el.innerHTML='<span id="goal-draft-state" role="status"></span>'+
   '<button type="button" id="goal-draft-save">保存草稿</button>'+
   '<button type="button" id="goal-draft-restore" hidden>恢复草稿</button>'+
   '<button type="button" id="goal-draft-discard" hidden>放弃</button>'+
   '<div id="goal-draft-confirm" role="group" aria-labelledby="goal-draft-prompt" hidden><span id="goal-draft-prompt"></span>'+
   '<button type="button" id="goal-draft-yes">确认</button><button type="button" id="goal-draft-no">取消</button></div>'+
   '<details id="goal-draft-help"><summary>保存说明</summary>'+
   '<p>未保存的输入仅在当前页面保留，刷新后会丢失。每个项目可保存一份目标文字，存放在本机当前浏览器，7 天内可恢复。到期后再次查看该项目时清除。</p>'+
   '<p>保存不含授权、分工或续跑选项。恢复后重新核对权限，不会自动下达。点「放弃」并确认可清除。请勿保存密钥，公用电脑请谨慎使用。</p></details>';
  const button=(id,visible,disabled=false)=>{
   const b=find('goal-draft-'+id);
   b.hidden=!visible;b.disabled=!!disabled;
  };
  function refresh(edited=false){
   if(!el.isConnected)return;
   const {w,p,value,locked}=get(),{key,saved,raw,error}=lookup(w,p);
   const has=!!value.trim(),same=!!saved&&saved.text===value;
   if(lastKey!==key||edited){notice='';pending=null;find('goal-draft-help').open=false}
   lastKey=key;
   if(pending&&(pending.key!==key||raw!==pending.raw||value!==pending.value||locked)){
    pending=null;notice='内容已变化，请重新核对。';
   }
   const until=saved&&saved.at+7*86400000;
   clearTimeout(checkExpiry);
   if(until)checkExpiry=setTimeout(()=>refresh(),Math.max(1,until-Date.now()+1));
   const stamp=saved?new Date(until).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'})+' 到期':'';
   const label=error?'浏览器存储不可用，刷新会丢失输入':notice||
    (same?'已保存 7 天内可恢复 · '+stamp:saved?(has?'修改未保存 · ':'')+'本机有草稿 · '+stamp:
     has?'未保存，刷新会丢失':'手动保存可保留 7 天');
   if(find('goal-draft-state').textContent!==label)find('goal-draft-state').textContent=label;
   button('save',!pending&&!same&&(!saved||has),!has||locked||error);
   button('restore',!pending&&saved&&!same,locked);
   button('discard',!pending&&(saved||value.length>0),locked);
   find('goal-draft-confirm').hidden=!pending;
   if(pending)find('goal-draft-prompt').textContent=pending.prompt;
  }
  el.onclick=e=>{
   const id=e.target.closest('button')?.id;
   if(!id||!e.isTrusted)return;
   const {w,p,value,locked}=get();
   if(locked)return;
   if(id==='goal-draft-no'){
    const origin=pending?.id;
    pending=null;refresh();find(origin)?.focus();return;
   }
   const {key,saved,raw,error}=lookup(w,p);
   if(key!==lastKey){refresh();return}
   let op=id;
   if(id==='goal-draft-yes'){
    if(!pending||key!==pending.key||raw!==pending.raw||value!==pending.value){refresh();return}
    op=pending.id;
   }else{
    const prompt=id==='goal-draft-discard'?(saved?'清除该项目的本机草稿和当前输入？':'清除当前输入？'):
     id==='goal-draft-save'&&saved?'覆盖该项目已保存的草稿？':
     id==='goal-draft-restore'&&value?'用已保存的目标替换当前输入？':'';
    if(prompt){
     pending={key,raw,value,id,prompt};refresh();find('goal-draft-no').focus();return;
    }
   }
   pending=null;notice='';
   try{
    if(op==='goal-draft-save'){
     write(w,p,value,raw);
    }else if(op==='goal-draft-restore'&&saved){
     replace(saved.text);
    }else if(op==='goal-draft-discard'){
     if(!error)clear(key,raw);
     replace('');
    }
   }catch{notice='未能操作本机草稿，已保留输入，请重新核对。'}
   refresh();
   find('goal-input')?.focus({preventScroll:true});
  };
  el.refreshDraft=refresh;
  refresh();
 }
 const refresh=edited=>find('goal-draft-tools')?.refreshDraft?.(edited);
 window.addEventListener('storage',e=>{if(e.key===null||e.key===lastKey)refresh()});
 return {mount,refresh,submitted,lookup,write};
})();
