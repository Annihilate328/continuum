'use strict';
// A change in the view must never reassign a draft or reuse another project's preview.
const TargetPanel=(()=>{
 // Deep links open the chart below the composer. Show only one discrepancy notice in view.
 const visibility=new IntersectionObserver(entries=>{
  const first=$('#goal-destination');
  for(const e of entries)if(e.target===first)first.closest('#goal-panel').classList.toggle('has-target-message',e.isIntersecting);
 },{rootMargin:'-58px 0px 0px 0px'});
 const ids=()=>db.projects.map(p=>p.id);
 function viewed(){
  const scope=ProjectScope.current();
  if(scope)return project(scope);
  const work=$('.landing-card[data-work]')?.dataset.work;
  const f=work?Board.get(work):$('#collaboration')?Board.chosen():null;
  return f?project(f.project_id):null;
 }
 function mount(change){
  const host=$('#goal-panel');
  const note=document.createElement('div');
  note.id='goal-destination';
  note.innerHTML='<span id="goal-destination-text" role="status"></span>'+
   '<button type="button" id="goal-use-view" class="plain" hidden>为此项目写目标</button>';
  host.prepend(note);
  visibility.disconnect();
  host.classList.remove('has-target-message');
  visibility.observe(note);
  $('#goal-use-view').onclick=e=>{
   const to=viewed();
   if(e.isTrusted&&to&&to.id===note.dataset.view&&!e.currentTarget.disabled)change(to.id,true);
  };
  const entry=$('label[for="goal-input"]');
  entry.classList.add('goal-owner');
  $('#goal-input').setAttribute('aria-describedby','goal-destination-text');
 }
 function paint(pid,busy){
  const note=$('#goal-destination');
  if(!note)return;
  const to=project(pid),view=viewed(),different=!!(view&&to?.id!==view.id);
  const full=TargetWords.context(view?.name,to?.name,different);
  const button=$('#goal-use-view');
  note.dataset.project=pid;
  note.dataset.view=view?.id||'';
  note.hidden=!!to&&!different;
  const copy=$('#goal-destination-text');
  if(copy.textContent!==full)copy.textContent=full;
  button.hidden=!different;
  button.disabled=busy||!different;
  if(different){
   button.setAttribute('aria-label','为此项目写目标 · '+view.name);
   button.title='切换到 '+view.name+'，保留原项目草稿';
  }
  // Deep links scroll past the composer. Keep the discrepancy visible beside the chosen graph too.
  const guide=$('#collaboration .role-guide')||$('#collaboration .teamhead');
  let reminder=$('#role-destination');
  if(!different||!guide||!to)reminder?.remove();
  else{
   if(!reminder){
    reminder=document.createElement('div');
    reminder.id='role-destination';
    reminder.innerHTML='<span></span><button type="button" class="plain">核对下达项目</button>';
    guide.after(reminder);
    reminder.querySelector('button').onclick=()=>{
     if(q.big==='1')Navigation.replace({...q,big:null});
     const control=$('#goal-use-view');
     control?.scrollIntoView({block:'center'});control?.focus({preventScroll:true});
    };
   }
   const summary=reminder.querySelector('span');
   if(summary.textContent!==full)summary.textContent=full;
  }
  const owner=$('label[for="goal-input"]');
  const ownerText=to?'任务目标 · '+to.name:'任务目标';
  if(owner.textContent!==ownerText)owner.textContent=ownerText;
  const link=$('.project-scope[data-scope="all"] .scope-links a');
  if(link&&to){
   const title='只看 '+to.name;
   if(link.textContent!==title)link.textContent=title;
   link.setAttribute('href',target('home',ViewRoutes.change(q,pid,db.flows)));
  }
 }
 function allowed(pid,preview){
  const p=project(pid);
  return !!(p&&TargetWords.confirm(p.name,p.root)&&TargetGuard.matches(ids(),pid,$('#goal-project')?.value,preview));
 }
 return {mount,paint,allowed,ids};
})();
