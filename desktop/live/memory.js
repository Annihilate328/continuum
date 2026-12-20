'use strict';
const ProjectMemory=(()=>{
 const accepted=p=>(db.memory||[]).filter(v=>v.project_id===p);
 const unresolved=p=>{
  const entries=Attention.read(db,offline).filter(row=>row.p===p&&['danger','warn'].includes(row.level));
  const notes=new Map();
  for(const row of entries){
   const event=events(p,row.t).at(-1);
   if(!event)continue;
   notes.set(event.id,{event:event.id,task:row.t,project_id:p,title:row.owner.title,summary:row.title,
     limits:row.detail,files:[],pending:true,accepted_at:null,workflow:row.f?.id});
  }
  for(const t of db.tasks.filter(t=>t.project_id===p&&!closed(t)&&['blocked','unknown','pending'].includes(t.stage))){
   if([...notes.values()].some(v=>v.task===t.id))continue;
   const e=events(p,t.id).at(-1);
   if(e)notes.set(e.id,{event:e.id,task:t.id,project_id:p,title:t.title,summary:labels[t.stage],
    limits:'等待核对，当前不可引用。',pending:true,accepted_at:null,files:[]});
  }
  return [...notes.values()];
 };
 function compact(p,ids){
  const records=accepted(p);
  return ids.map(id=>records.find(r=>r.event===id)).filter(Boolean);
 }
 function matches(p,ids,notes){
  if(!ids?.length)return !(notes?.length);
  const items=compact(p,ids);
  return Array.isArray(notes)&&notes.length===ids.length&&items.length===ids.length&&items.every((item,i)=>
    ['event','task','summary','limits'].every(k=>notes[i][k]===item[k]));
 }
 function textBlock(item){
  return '<div class="memory-note"><div class="memory-line"><b>'+esc(item.task)+' · '+esc(item.title)+'</b>'+
   '<span>#'+item.event+'</span></div><p>'+esc(item.summary)+'</p>'+
   (item.limits?small('边界 · '+item.limits):'')+'</div>';
 }
 function record(item){
  const args={p:item.project_id,t:item.task};
  return '<div class="memory-source">'+textBlock(item)+
   (item.files.length?'<details data-log="mem-'+item.event+'"><summary>'+item.files.length+' 个交付文件</summary>'+
    item.files.map(path=>'<code>'+esc(path)+'</code>').join('')+'</details>':'')+
   '<div class="memory-line">'+small(item.pending?'待处理 · 不能作为已验收依据':'验收摘录 · '+date(item.accepted_at))+
    '<div class="actions">'+link('task','来源记录',{...args,section:'history'},'strong')+
    (item.workflow?link('home','分支与验收',{section:'collaboration',p:item.project_id,flow:item.workflow},'strong'):'')+'</div></div></div>';
 }
 function page(){
  const p=project(q.p)||project(db.execution)||db.projects[0];
  if(!p)return title('项目记忆','添加项目并验收任务后在这里查看。',link('projects','项目中心',{},'button'));
  const acceptedRows=accepted(p.id),pending=unresolved(p.id),records=[...pending,...acceptedRows];
  const show=flag=>items.filter(item=>item.pending===flag).map(record).join('');
  const items=MemoryIndex.rank(records,q.lookup||'').map(id=>records.find(v=>v.event===id));
  const held=show(true),complete=show(false);
  return title('项目记忆','从当前项目已验收的交付中摘录。未解决事项只显示在这里，不带入新任务。',
    link('project','回到项目',{p:p.id},'button','folder')+b('goal.focus','去首页下达','send','',{p:p.id}))+
   '<nav class="memory-projects">'+db.projects.map(r=>link('memory',r.name,{p:r.id},r.id===p.id?'button primary':'button')).join('')+'</nav>'+
   '<form id="mem-query"><label>搜索结果、任务或文件<input type="search" name="lookup" maxlength="128" value="'+esc(q.lookup||'')+'"></label>'+
    '<button class="primary">搜索</button>'+link('memory','清除',{p:p.id},'button')+'</form>'+
   box('未解决 · '+items.filter(v=>v.pending).length,held||empty(offline?'离线，暂时不能核对待处理事项':'没有匹配的待处理事项'))+
   box('已验收 · '+items.filter(v=>!v.pending).length,complete||empty('当前项目没有匹配的验收摘录'));
 }
 function sync(){
  const form=$('#mem-query');
  if(!form)return;
  form.onsubmit=e=>{
   e.preventDefault();
   const p=project(q.p)||project(db.execution)||db.projects[0];
   Navigation.go(target('memory',{p:p.id,lookup:form.elements.lookup.value.trim()}));
  };
 }
 function choose(p,selected,apply){
  const rows=accepted(p),chosen=new Set(selected);
  openForm('选择项目记忆 · '+project(p).name,'<div class="memory-choice">'+
   '<p>最多 3 条。只把勾选的编号、任务号、摘要和边界带给本次规划 Agent，不附带源码或对话。下达前可以清空。</p>'+
   '<label>筛选本项目<input type="search" id="mem-search" maxlength="120" autocomplete="off"></label>'+
   '<div class="memory-line"><strong id="mem-count" role="status"></strong><button type="button" id="mem-remove">全部清空</button></div>'+
   '<div class="mem-checks"><button id="mem-check" type="button">复核已选文件</button><div id="mem-facts" role="status"></div></div>'+
   '<div id="mem-options"></div></div>',()=>{
    if(checking||unusable)throw Error('请选择已核对的来源，或取消引用。');
    const ids=[...chosen];
    if(compact(p,ids).length!==ids.length||ids.length>3)throw Error('来源已变化，请重新选择');
    apply(ids);
   },'应用到本次草稿');
  const inspect=$('#mem-check'),summary=$('#mem-facts'),confirm=$('dialog:has(.memory-choice) .primary');
  let revision=0,checking=false,unusable=false;
  const controls=()=>{
   inspect.disabled=!chosen.size||checking||offline;
   confirm.disabled=checking||unusable;
  };
  function clearCheck(){
   revision++;checking=false;unusable=false;
   summary.textContent=chosen.size?'下达前和规划前都会重新复核。':'';
   controls();
  }
  inspect.onclick=async()=>{
   if(!chosen.size||checking||offline)return;
   const seq=++revision,ids=[...chosen];
   checking=true;controls();summary.textContent='正在核对选中的分支交付文件…';
   try{
    const reply=await post('memory',{project_id:p,events:ids});
    if(seq!==revision||!summary.isConnected)return;
    if(reply.project_id!==p||JSON.stringify(reply.checks?.map(x=>x.event))!==JSON.stringify(ids))
     throw Error('所选来源不一致，请重新核对。');
    unusable=reply.checks.some(r=>r.state!=='current');
    summary.innerHTML=reply.checks.map(r=>{
     const view=window.MemoryBadge.describe(r.state);
     const source=rows.find(m=>m.event===r.event);
     return '<div class="mem-state" data-state="'+esc(r.state)+'"><strong>'+esc(source.task)+' · '+
      esc(view.label)+' · '+r.files+' 个文件</strong> '+link('receipt','原回执 #'+source.delivery,
      {p,id:source.delivery},'strong')+small(view.tip)+r.paths.map(path=>'<code>'+esc(path)+'</code>').join('')+'</div>';
    }).join('')+small('检查时间 '+date(reply.checked)+'。仅核对这些分支文件，不包含后续的整版变化。');
   }catch(e){if(seq===revision){unusable=true;summary.textContent=e.message}}
   finally{if(seq===revision&&summary.isConnected){checking=false;controls();summary.scrollIntoView({block:'nearest'})}}
  };
  function count(){
   controls();
   $('#mem-count').textContent='已选 '+chosen.size+' / 3';
   for(const el of document.querySelectorAll('#mem-options input'))el.disabled=!el.checked&&chosen.size>=3;
  }
  function renderOptions(){
   const hits=MemoryIndex.rank(rows,$('#mem-search').value);
   $('#mem-options').innerHTML=hits.map(id=>{
    const v=rows.find(r=>r.event===id);
    return '<label><input type="checkbox" value="'+id+'"'+(chosen.has(id)?' checked':'')+'>'+textBlock(v)+'</label>';
   }).join('')||empty('未匹配到已验收的任务');count();
  }
  $('#mem-search').oninput=renderOptions;
  $('#mem-search').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();renderOptions()}};
  $('#mem-options').onchange=e=>{const id=Number(e.target.value);if(e.target.checked)chosen.add(id);else chosen.delete(id);clearCheck();count()};
  $('#mem-remove').onclick=()=>{chosen.clear();clearCheck();renderOptions()};
  clearCheck();renderOptions();
 }
 function attached(f){
  const list=f.team?.context;
  if(!list?.length)return '';
  return '<details class="crew-info" data-log="prior-'+esc(f.id)+'"><summary>规划参考 · '+list.length+' 条项目记忆</summary>'+
    list.map(item=>'<p>'+link('task',item.task+' · #'+item.event,{p:f.project_id,t:item.task,section:'history'},'strong')+
     '　'+esc(item.summary)+small(item.limits)+'</p>').join('')+'</details>';
 }
 return {page,choose,accepted,compact,matches,sync,attached};
})();
