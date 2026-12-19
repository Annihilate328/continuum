'use strict';
const PlanDrafts=(()=>{
 const eligible=t=>t&&['open','running'].includes(t.status)&&!t.parent&&!t.flow_id&&
  !t.assignments.length&&!executions(t).length&&t.title.length<=80&&
  !events(t.project_id,t.id).some(e=>e.kind.startsWith('flow.')||['roadmap.step','roadmap.link','task.supervision'].includes(e.kind));
 const options=p=>db.tasks.filter(t=>t.project_id===p&&eligible(t));
 const source=t=>events(t.project_id,t.id).find(e=>e.kind==='task.create'&&typeof e.evidence==='string')?.evidence||t.title;
 const roleOptions=['待分配','规划','开发','界面','测试','验收','交付','主控'];
 const storageKey=p=>{
  const tag=db.workspace_tag,proj=project(p);
  if(!tag||!proj?.created_at)throw Error('未取得工作区标识');
  return 'continuum.plan.v1.'+tag+'.'+JSON.stringify([p,proj.created_at]);
 };
 function stored(p){
  try{
   const raw=localStorage.getItem(storageKey(p));
   if(!raw)return null;
   if(raw.length>50000)throw Error();
   const draft=DraftShape.read(JSON.parse(raw));
   return {raw,draft};
  }catch{return {raw:'',draft:null}}
 }
 function save(p,data,expected){
  try{
   const copy=DraftShape.read(data);
   if(!copy)return '请先核对名称、完整目标、职责、天数和前置关系。';
   const key=storageKey(p),current=localStorage.getItem(key);
   if((current||'')!==(expected||''))return '另一份草稿已保存。请先重新打开核对。';
   localStorage.setItem(key,JSON.stringify(copy));
   return '';
  }catch{return '浏览器未能保存草稿，请保留当前窗口。'}
 }
 function clear(p,raw){
  try{
   const key=storageKey(p);
   if(localStorage.getItem(key)!==raw)return false;
   localStorage.removeItem(key);
   return true;
  }catch{return false}
 }
 function recovery(p){
  const local=stored(p);
  if(!local)return '';
  return '<div class="draft-recovery">'+(local.draft?
   small('本机草稿 · '+local.draft.name+' · '+local.draft.rows.length+' 步')+'<button type="button" data-draft="load">恢复草稿</button>':
   small('草稿不可用，未恢复。'))+
   (local.raw?'<button type="button" data-draft="clear">放弃本机草稿</button>':'')+'</div>';
 }
 function create(p,goal,bind,compose){
  const base=task(p,bind),assigned=eligible(base)?base:null;
  const make=(text,commas)=>{
   const parsed=GoalOutline.parse(commas?text.replace(/[,，]/g,'\n'):text);
   if(parsed.overflow||!parsed.steps.length)throw Error('请保留 1 至 12 个明确步骤');
   return parsed.steps.map((r,i)=>({key:'s'+(i+1),title:r.title,role:r.role==='开发'?'待分配':r.role,priority:'P1',days:1,depends:r.depends.map(d=>'s'+(d+1))}));
  };
  const choices=id=>field('reuse','关联已有任务（可选）',dropdown('reuse',[['','每步可单独关联'],...options(id).map(t=>[t.id,t.id+' · '+t.title])],assigned?.id));
  const initial=assigned?source(assigned):goal;
  const form='<div class="milestone-source">'+field('project','项目',dropdown('project',db.projects.map(p=>[p.id,p.name]),p))+
   '<div id="draft-recover">'+recovery(p)+'</div><div id="draft-options">'+choices(p)+'</div>'+
   field('goal','原始目标','<textarea name="goal" rows="5" required maxlength="3200" placeholder="每行一步。也可以用先、同时、然后、最后说明顺序。">'+esc(initial)+'</textarea>')+
   '<label class="draft-comma"><input type="checkbox" name="commas">也按逗号拆分</label>'+
   '<p>按本机规则拆分。关联任务将沿用原任务标题作为第一步，后续可逐步改选。</p>'+small(IntentBar.effect('plan'))+'</div>';
  openForm('写下项目目标',form,v=>{
   const rows=make(v.goal,v.commas);
   if(v.reuse){
    const t=task(v.project,v.reuse);
    if(!eligible(t))throw Error('原任务状态变化，请核对关联。');
    rows[0].existing=t.id;rows[0].title=t.title;
   }
   compose(v.project,{name:rows[0].title.slice(0,35),start:'',rows,goal:v.goal});
  },'生成计划草稿');
  const root=$('.milestone-source'),pid=root.querySelector('[name=project]'),input=root.querySelector('[name=goal]');
  const local=new Map([[p,initial]]);
  let previous=p,expected=stored(p);
  const recoveryBox=()=>{expected=stored(pid.value);$('#draft-recover').innerHTML=recovery(pid.value)};
  pid.onchange=()=>{
   local.set(previous,input.value);previous=pid.value;input.value=local.get(previous)||'';
   $('#draft-options').innerHTML=choices(pid.value);root.querySelector('[name=reuse]').value='';
   recoveryBox();$('#hint').textContent='';
  };
  root.onchange=e=>{
   if(e.target.name!=='reuse')return;
   const t=task(pid.value,e.target.value);
   if(!input.value.trim()&&t)input.value=source(t);
  };
  root.onclick=e=>{
   const key=e.target.dataset.draft;if(!key)return;
   if(key==='clear'){
    if(!clear(pid.value,expected?.raw))$('#hint').textContent='草稿已变化，请核对。';
    recoveryBox();return;
   }
   if(key!=='load')return;
   const found=stored(pid.value);
   if(!found?.draft||found.raw!==expected?.raw){recoveryBox();$('#hint').textContent='请重新核对本机草稿。';return}
   const invalid=found.draft.rows.filter(r=>r.existing&&(!eligible(task(pid.value,r.existing))||task(pid.value,r.existing).title!==r.title));
   compose(pid.value,found.draft,found.raw,invalid.length>0);
  };
  input.focus();
 }
 function binding(p,row,rows,i){
  const list=options(p).filter(t=>!rows.some(r=>r!==row&&r.existing===t.id)&&(!row.depends.length||t.status==='open'||t.id===row.existing));
  if(!list.length&&!row.existing)return '';
  const good=list.filter(t=>t.id!==row.existing||t.title===row.title);
  const expired=row.existing&&!good.some(t=>t.id===row.existing);
  return field('reuse','第 '+(i+1)+' 步关联到',dropdown('reuse',[
   ...(expired?[[row.existing,'原关联不可用，请改选 · '+row.existing]]:[]),
   ['','登记为新任务'],...good.map(t=>[t.id,t.id+' · '+t.title])],row.existing));
 }
 function roles(row){
  const roles=[...new Set([...roleOptions,row.role])];
  return field('role','职责',dropdown('role',roles.map(value=>[value,value]),row.role));
 }
 function merge(rows,index){
  const a=rows[index-1],b=rows[index];
  if(!a||!b||a.existing||b.existing)return '已关联任务请先取消关联，再合并。';
  const title=a.title+'，'+b.title;
  if(title.length>80)return '合并后超过 80 字，请先缩短标题。';
  a.title=title;a.days=Math.min(90,a.days+b.days);
  if(a.role!==b.role)a.role='待分配';
  a.priority=[a.priority,b.priority].sort()[0];
  a.depends=[...new Set([...a.depends,...b.depends.filter(key=>key!==a.key)])];
  rows.splice(index,1);
  for(const row of rows)row.depends=[...new Set(row.depends.map(d=>d===b.key?a.key:d))];
  return '';
 }
 return {eligible,create,stored,save,clear,binding,roles,merge};
})();
