'use strict';
// Only the original, still-current server preview may be sent. The explanation carries no authority.
const GoalCheck=(()=>{
 function note(mode,signal){
  if(mode==='dev')return '会修改项目文件。先核对范围，通过检查和独立验收后写回本机。';
  if(mode==='one')return '只查阅并返回报告。确认后使用 1 个回合，不修改项目文件。';
  if(mode==='plan')return '先拆成计划，保存前可修改。不会派发或修改项目文件。';
  if(signal==='write')return '尚未确认可修改的范围。建议先记录目标，不启动 Agent。';
  if(signal==='read')return '当前无法执行只读检查。可以先记录目标，不启动 Agent。';
  return '只保存到本机任务列表，不启动 Agent 或修改项目文件。';
 }
 function open(cmd,detail,valid,run){
  if(!valid()||document.querySelector('dialog[open]'))return;
  const p=project(cmd.project_id),t=detail.template,team=cmd.team,confirm=team.confirm;
  const files=items=>items.map(path=>'<code>'+esc(path)+'</code>').join('')||small('无');
  const writes=Object.values(t.targets).flat();
  const notNamed=writes.filter(f=>!cmd.goal.toLowerCase().includes(f.split('/').at(-1).toLowerCase()));
  const adjust=$('#goal-scope')&&!$('#goal-scope').hidden?
    '<button type="button" id="goal-adjust" class="plain">调整本次文件</button>':'';
  const extra=notNamed.length?'<div class="check-extra">目标原文未点名，确认后也可修改'+files(notNamed)+'</div>':'';
  const effect=confirm?'仅派发规划。确认分工后才会进入隔离开发。':'确认后自动规划和隔离开发。独立验收和预设检查通过后写回本机。';
  const controls=[team.continuation?'符合条件时安全续跑':'重启后手动核对',team.memory?.length?'引用项目记忆 '+team.memory.length+' 条':''].filter(Boolean).join(' · ');
  const roles='规划 '+model(team.planner)+' High · 开发默认 GPT-6.2 Sol High · 独立验收 GPT-6.3 Astra High';
  const html='<section id="goal-check" data-project="'+esc(p.id)+'">'+
   '<strong>'+esc(p.name)+'</strong>'+small(p.root)+'<p class="check-goal">'+esc(cmd.goal)+'</p>'+
   '<div class="check-effect">'+esc(effect)+' 仅对本次任务有效，遇到权限请求由你处理。</div>'+
   '<section><b>确认后允许修改 '+writes.length+' 个文件</b>'+files(writes)+extra+adjust+'</section>'+
   '<section><b>只读依据 '+t.inputs.length+' 个文件</b>'+files(t.inputs)+'</section>'+
   '<p>'+esc(roles)+'</p>'+small('最多 '+detail.max_turns+' 回合 · 返工上限 '+t.rounds+' 次 · '+controls)+
   small('本机检查 '+[...new Set(Object.values(detail.checks))].join('、')+' · 仅现有套餐 · 不自动提交或推送')+
   '<button id="goal-return" type="button" class="plain">返回修改目标</button></section>';
  const act=async()=>{
   if(!valid())throw Error('范围、项目或预览已变化。请返回目标重新核对。');
   $('dialog').close();
   await run();
  };
  act.human=true;
  openForm('核对开发任务',html,act,confirm?'确认生成分工方案':'确认并自动执行');
  const adjustButton=$('#goal-adjust');
  if(adjustButton)adjustButton.onclick=()=>{
   $('dialog').close();
   const pane=$('#goal-scope');
   if(!pane||pane.hidden||$('#goal-options').hidden)return $('#goal-input')?.focus();
   $('#goal-options').open=true;pane.open=true;
   const first=[...pane.querySelectorAll('input:checked:not(:disabled)')].find(el=>notNamed.includes(el.value));
   (first||pane.querySelector('summary')).focus();
   pane.scrollIntoView({block:'nearest'});
  };
  $('#goal-return').onclick=()=>{
   $('dialog').close();
   const el=$('#goal-input');
   if(el){el.focus();el.setSelectionRange(el.value.length,el.value.length)}
  };
 }
 return {note,open};
})();
