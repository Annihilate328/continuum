'use strict';
// Display the six checks against this build. Never infer delivery from a subset.
const JourneyView=(()=>{
 const first=['portable','intake','entry','incremental','results','journey'];
 const captions={
  advice:'范围预览',recovery:'还原检查',navigation:'跳转与返回',delivery:'交付清单',usage:'用量核算',
  polling:'刷新与恢复',draft:'项目草稿',landing:'首页首屏',roles:'分工与依赖',inbox:'待办',
  intention:'目标建议',routes:'单窗口导航',access:'小屏与键盘',history:'分工历史',startup:'首屏载入'
 };
 const caption=key=>JourneyNames.label(key)||(Object.hasOwn(captions,key)?captions[key]:key);
 function role(f,id,expected,key,title,detail){
  const job=db.jobs.find(j=>j.request_id===id&&j.project_id===f.project_id&&j.flow_id===f.id&&
    j.model===expected&&j.status==='completed'&&f.nodes[j.node]?.jobs.at(-1)===id);
  if(!job||((job.node==='review')!==(key==='reviewer')))return small(title+'的回执待核对');
  return '<div data-journey-role="'+key+'">'+link('agent',title+' · '+detail,jobPath(job),'strong','right')+
    small(model(job.model)+' · High')+small('非缓存 '+money(job.used)+' · 缓存 '+num(job.cached))+'</div>';
 }
 function panel(f,result,stale,names){
  const passed=result.required.filter(k=>result.states[k]==='passed');
  const state=JourneyGate.classify(result.required,passed);
  if(state==='invalid')throw Error('首次使用的检查范围有误，请重新核对。');
  if(state==='incomplete')return '<p data-journey="incomplete">这份清单未覆盖全部首次使用步骤。仅展示原检查。</p>';
  const ready=state==='passed'&&result.program_verified&&!stale;
  const status=stale?'stale':ready?'passed':'pending';
  const items=first.map(key=>{
   const verdict=stale?'stale':result.states[key];
   const word=verdict==='missing'?'待测':names[verdict]||'待核对';
   return '<li data-step-check="'+key+'"><span>'+esc(caption(key))+'</span>'+
     '<b class="'+(verdict==='passed'?'ok':'wait')+'">'+esc(word)+'</b></li>';
  }).join('');
  const unfinished=first.find(key=>result.states[key]!=='passed');
  const heading=stale?'此版本需复验':ready?'6 项通过':unfinished?'待核对 · '+caption(unfinished):'待核对程序包';
  const roles=role(f,result.tester,result.tester_model,'tester','测试 Agent','编写检查')+
   role(f,result.reviewer,result.reviewer_model,'reviewer','独立验收','复核分支');
  return '<section class="journey" data-journey="'+status+'" aria-label="首次使用">'+
   '<h3>首次使用<span>'+esc(heading)+'</span></h3><ol>'+items+'</ol>'+
   '<div class="journey-roles">'+roles+'</div></section>';
 }
 return {panel,caption};
})();
