'use strict';
// Keep the operator's task separate from the execution job. Only verified links open a result.
const ResultDesk=(()=>{
 const owner=f=>DeliveryShelf.ownerOf(f)||task(f.project_id,f.task_id);
 function receipt(f){
  if(f.phase!=='accepted'||!f.development?.integration?.verified)return;
  if(f.autonomy?.delivery)return ReceiptDesk.find(String(f.autonomy.delivery),f.project_id);
  const item=DeliveryShelf.entries().find(row=>row.f===f);
  return item?.receipt;
 }
 function status(f){
  if(f.phase!=='accepted')return null;
  if(f.autonomy?.delivery)return ReceiptDesk.stage(f);
  return f.development?.integration?.verified?{label:'本机已集成',integrated:true}:null;
 }
 function label(f){return status(f)?.label||Board.phase(f)}
 function action(f,style='button',record){
  const e=record||receipt(f);
  if(!e)return '';
  const state=status(f);
  return ReceiptDesk.href(e,state?.shipped||state?.legacy||state?.integrated?'查看成果':'查看检查进度',style);
 }
 function forTask(t){
  const ids=TaskTree.ids(t);
  const f=db.flows.findLast(f=>f.project_id===t.project_id&&ids.includes(f.task_id)&&f.phase==='accepted'&&f.development?.integration?.verified);
  return f?action(f,'button primary'):'';
 }
 function intro(e,f,review,version,ambiguous,open){
  const status=ReceiptDesk.stage(f),r=review?.evidence;
  const numbers=status.shipped&&!ambiguous&&r?.checks_event===status.checkId&&
    review.id===status.acceptedId&&r.receipt===e.id&&r.sha256===e.evidence.sha256?
    ResultProof.trail(e.id,r.checks_event,review.id,status.release,version?.id):'';
  const delivered=!!numbers;
  const heading=delivered?'本机整版交付 · 核对当前版本中':status.legacy?'历史验收记录':status.shipped?'交付关联需核实':status.label;
  const launch=!!(delivered||status.legacy)&&r&&String(r.entry).split('?')[0]!=='local'&&
    !String(r.entry).startsWith('receipt?')?open(r):'';
  const detail=version&&!ambiguous?link('quality','核对版本 #'+version.id,{p:e.project_id,v:version.id},'button','shield'):'';
  const notes=delivered||status.legacy?r?.summary:status.shipped?'凭据顺序或关联有变化，请先核对原任务。':
   '分支成果已回读。整版交付仍需核对功能和主控验收。';
  // Lead with the first two sentences. Full review text and all limitations follow below.
  const brief=typeof notes==='string'&&notes.length>145?notes.split(/(?<=。)/u).slice(0,2).join(''):notes;
  const primary=launch||(!version&&delivered?'':detail);
  return '<article class="result-intro" data-verified="'+delivered+'" data-result="'+e.id+'">'+
   '<div class="result-lead"><h2>'+esc(heading)+'</h2><span>Git 提交和推送单独核对</span></div>'+
   (brief?'<p>'+esc(brief)+'</p>':'')+
   (primary?'<div class="actions">'+primary+(launch?detail:'')+'</div>':'')+
   '<details class="result-proof" data-log="proof-'+e.id+'"><summary>查看交付凭据</summary>'+
    '<div>执行单 '+esc(e.task_id)+'</div><div>'+esc(numbers||'分支集成 #'+e.id+' · 尚无完整整版交付链')+'</div>'+
    '<span>只代表交付时的版本，工作区变化见下方核对。</span> '+link('home','在首页定位这次成果',{p:e.project_id,result:e.id},'strong')+'</details></article>';
 }
 function search(pid){
  const p=project(pid);
  const records=DeliveryShelf.entries().filter(row=>!p||row.f.project_id===p.id)
   .sort((a,b)=>b.receipt.id-a.receipt.id).map(row=>{
    const t=row.owner||row.t,e=row.receipt;
    const {review,version}=e.kind==='goal.delivered'?ReceiptDesk.chain(e):{};
    const name=project(e.project_id).name;
    const numbers=[e.id,review?.id,version?.id].filter(Boolean).map(v=>'#'+v);
    const text=[t.id,t.title,name,e.task_id,...numbers].join(' ');
    return {t,e,name,text};
   });
  openForm('找回成果 · '+(p?.name||'全部项目'),
   '<label for="result-query">按任务编号、任务名或项目搜索</label>'+
   '<input id="result-query" type="search" autocomplete="off" maxlength="140" autofocus>'+
   '<div id="result-choices"></div>'+link('home','浏览全部交付记录',{p:pid,section:'delivery'},'button','list'),null);
  const input=$('#result-query'),output=$('#result-choices');
  function show(){
   const indices=ResultLookup.find(records.map(r=>r.text),input.value,8);
   output.innerHTML=indices.map(i=>{
    const {t,e,name}=records[i];
    return '<div data-result-task="'+esc(t.id)+'">'+ReceiptDesk.href(e,t.id+' · '+t.title,'strong')+small(name+' · '+date(e.observed_at))+'</div>';
   }).join('')||empty('没有匹配的本机成果。请核对项目范围或更换关键词。');
  }
  input.oninput=show;
  input.onkeydown=ev=>{
   if(ev.key==='Enter'&&!ev.isComposing){ev.preventDefault();output.querySelector('a')?.focus()}
  };
  show();input.focus();
 }
 return {owner,receipt,status,label,action,forTask,intro,search};
})();
