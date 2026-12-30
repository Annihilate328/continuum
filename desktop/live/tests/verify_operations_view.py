"""Exercise the operations pages against a disposable viewer in real Edge."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from time import sleep
import json
import os
import subprocess
import tempfile

import ops_demo
import oversight
from verify_context_view import viewer, origin

BROWSER = r"""
const assert=require('node:assert/strict'), path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[process.cwd(),path.dirname(process.execPath)]}));
(async()=>{
  const browser=await chromium.launch({headless:true,channel:'msedge'});
  const page=await browser.newPage({viewport:{width:1290,height:840}});
  const failures=[];
  page.setDefaultTimeout(4500);
  page.on('pageerror',e=>failures.push(e.message));
  page.on('console',e=>{if (e.type()==='error') failures.push(e.text())});
  const $=s=>page.locator(s), room=$('#opsRoom'), shot=async id=>{
    if (process.env.CONTINUUM_SHOTS) await page.screenshot({path:path.join(process.env.CONTINUUM_SHOTS,id+'.png')});
  };
  const nav=async id=>{
    if (['agents','watch','meter','timeline'].includes(id)) {
      await nav('monitor');
      await room.locator('[data-page="'+id+'"]').first().click();
    } else await $('#opsNav [data-page="'+id+'"]').click();
    await $('#opsRoom[data-page="'+id+'"]:visible').waitFor();
    await page.waitForFunction(hash=>location.hash==='#'+hash,id);
  };
  const select=async (field,value)=>$('[data-op-field="'+field+'"]').selectOption(value);
  const check=async word=>assert.ok((await room.innerText()).includes(word),word);
  const widths=async id=>{
    const over=await page.evaluate(()=>Array.from(document.querySelectorAll('body, #opsRoom, #dashboard, .op-box, .op-kpi'))
      .filter(el=>el.scrollWidth>el.clientWidth+2).map(el=>[el.id||el.className,el.clientWidth,el.scrollWidth]));
    assert.deepEqual(over,[],id+': '+JSON.stringify(over));
  };
  try {
    const fresh=await browser.newPage();
    fresh.on('pageerror',e=>failures.push(e.message));
    await fresh.goto(process.argv[2]);
    await fresh.locator('#opsRoom[data-page=monitor]').waitFor({timeout:4500});
    assert.equal(await fresh.locator('#demoBadge').isVisible(),false);
    await fresh.locator('#add').click({timeout:3000});
    await fresh.locator('#setup [data-role]').first().waitFor({timeout:3000});
    await fresh.locator('#close').click();
    const button = fresh.locator('#refresh');
    const spinning = () => button.locator('svg').evaluate(el=>el.getAnimations().some(a=>a.animationName==='refresh-turn'));
    await fresh.emulateMedia({reducedMotion:'no-preference'});
    await button.press('Enter');
    assert.ok(await spinning());
    await fresh.waitForSelector('#refresh:not([aria-busy])');
    await fresh.emulateMedia({reducedMotion:'reduce'});
    await button.click();
    assert.equal(await spinning(),false);
    await fresh.waitForSelector('#refresh:not([aria-busy])');
    await fresh.close();
    await page.goto(process.argv[1]);
    await $('#opsRoom[data-page="monitor"] .op-kpi').first().waitFor();
    assert.deepEqual(await $('#opsNav button').evaluateAll(items=>items.map(b=>b.dataset.page)),['monitor','alerts']);
    assert.equal(await $('#opsNav [data-page=agents]').count(),0);
    assert.equal(await $('#demoBadge').isVisible(),true);
    assert.equal(await $('.op-project[data-op-project]').count(),3);
    await check('63.4%'); assert.doesNotMatch(await room.innerText(),/Token 分布|43,200|用量明细/); await shot('monitor');
    assert.equal(await $('.op-kpi[data-page=agents] strong').innerText(),'2');
    await select('project','DEMO-P-1');
    assert.equal(await $('.op-project[data-op-project]').count(),1);
    await nav('meter');
    await check('63.4%'); await check('80%'); await check('166 Token');
    for (const text of ['634 Token','366 Token','1,000 Token','演示数据']) await check(text);
    assert.doesNotMatch(await room.innerText(),/Codex 自动识别/);
    await select('project','');
    await check('78.1%'); await shot('meter');
    await nav('agents');
    assert.equal(await $('.op-node').count(),7);
    const cards=$('.op-node');
    assert.deepEqual(await cards.locator('.node-heading b').allTextContents(),['任务主控','历任主控','历任主控','执行','独立测试','独立测试','执行']);
    for (const card of await cards.all()) {
      assert.ok(await card.locator('.op-pill').isVisible());
      assert.match(await card.innerText(),/协作类型/);
      assert.ok(await card.locator('.node-model,.node-thread').innerText());
    }
    assert.match(await cards.first().innerText(),/原生协作 · 功能开发/);
    assert.match(await cards.last().innerText(),/独立线程/);
    assert.match(await cards.last().innerText(),/执行模型/);
    assert.equal(await cards.first().locator('.node-model').count(),0);
    assert.ok(await cards.first().locator('.node-thread').innerText());
    assert.deepEqual(await $('[data-op-view]').allTextContents(),['对话关系','分工依赖','执行时间线']);
    assert.equal(await $('.op-wires .op-handoff').count(),2);
    assert.equal(await $('.op-wires .op-rail').count(),1);
    assert.equal(await $('.op-wires .op-branch').count(),3);
    assert.equal(await $('.op-wires .op-delegate').count(),3);
    assert.equal(await $('.op-wires .op-dependency').count(),0);
    await cards.nth(4).click();
    assert.equal(await $('.op-wires .op-delegate.is-selected').count(),1);
    await check('委派'); await check('已退回');
    const view=async id=>{
      await $('[data-op-view='+id+']').click();
      await $('[data-op-view='+id+'][aria-pressed=true]').waitFor();
    };
    await view('assignments');
    assert.equal(await cards.count(),3);
    await check('未记录分工间的依赖');
    await check('前置分工');
    await view('events');
    await check('交回结果');
    assert.equal(await $('.op-log strong').filter({hasText:'接任主控'}).count(),2);
    await $('[data-op-lead]').click();
    assert.match(await $('button[data-op-node][aria-pressed=true]').innerText(),/任务主控/);
    await shot('agents');
    await select('task',{index:1});
    assert.ok(await $('.op-node').count()<5);
    await nav('timeline'); await check('86.3%'); await check('82.7%');
    assert.equal(await $('.op-event').count(),4); await shot('timeline');
    assert.equal(await $('[data-page=tokens],[data-op-by]').count(),0);
    await nav('alerts'); await check('执行失败');
    await select('severity','error'); assert.equal(await $('.op-item').count(),1);
    await select('severity',''); await select('kind','stalled'); await check('没有告警');
    // Advance the viewer clock only. Resetting the simulated clock removes the alert.
    await page.evaluate(()=>{window.realNow=Date.now; Date.now=()=>window.realNow()+2*3600*1000});
    await select('idle','15'); await check('疑似停滞');
    await page.evaluate(()=>{Date.now=window.realNow});
    await select('idle','60'); await check('没有告警');
    await select('kind',''); await shot('alerts');
    await nav('watch'); await check('本次运行'); await shot('watch');
    const follower=await browser.newPage();
    await follower.goto(process.argv[1]+'/#watch');
    await follower.locator('#opSwitch').waitFor({timeout:4000});
    for (const label of ['暂停全局派发','恢复全局派发']) {
      assert.ok((await $('#opSwitch').textContent()).includes(label));
      await $('#opSwitch').click(); await $('#opConfirm').click();
      await $('#error:visible').waitFor();
      await $('#opReason').fill('隔离复核 · '+label);
      await $('#opConfirm').click(); await $('#modal').waitFor({state:'hidden'});
      await room.getByText('隔离复核 · '+label,{exact:true}).waitFor();
      if (label==='暂停全局派发') {
        await follower.getByRole('button',{name:'恢复全局派发'}).waitFor({timeout:12000});
        await follower.close();
      }
    }
    await nav('meter');
    await $('[data-op-open="DEMO-T-1"]').click(); await $('#detail .contextReport').waitFor();
    assert.equal(await $('a[href^="codex:"]').count(),0);
    await $('#home').click(); await $('#landing:visible').waitFor();
    await $('#brand').click(); await $('#opsRoom[data-page="monitor"]:visible').waitFor();
    await $('[data-op-project="DEMO-P-1"]').click(); await $('#overview:visible').waitFor();
    await page.goBack(); await $('#opsRoom[data-page="monitor"]:visible').waitFor();
    const projectTab=async id=>{
      const b=$('.op-monitor [data-op-tab="'+id+'"]');
      await b.click();
      await $('.op-monitor [data-op-tab="'+id+'"][aria-pressed=true]').waitFor();
      assert.equal(await $('#opsToolbar').isVisible(),false);
      assert.equal(await $('#opSwitch').count(),0);
    };
    const setHold=async (button,reason)=>{
      await $(button).click();
      await $('#opReason').fill(reason);
      await $('#opConfirm').click();
      await $('#modal').waitFor({state:'hidden'});
    };
    await $('[data-op-project="DEMO-P-1"]').click();
    await $('.op-brief [data-op-tab=watch]').click();
    await $('#projectSwitch').click(); await $('#opConfirm').click();
    await $('#error:visible').waitFor();
    await $('#close').click();
    await setHold('#projectSwitch','隔离模拟暂停项目一');
    await room.getByText('隔离模拟暂停项目一',{exact:true}).waitFor();
    await check('执行中');
    await $('button[data-project=DEMO-P-2]').click();
    await $('#pages [data-page=run]').click();
    await projectTab('watch');
    await $('#projectSwitch').waitFor();
    assert.match(await $('#projectSwitch').innerText(),/暂停项目派发/);
    assert.doesNotMatch(await room.innerText(),/隔离模拟暂停项目一/);
    await nav('monitor');
    await setHold('#opSwitch','临时暂停全局');
    await $('button[data-project=DEMO-P-1]').click();
    await $('#pages [data-page=run]').click();
    await projectTab('watch');
    await $('#projectSwitch:disabled').waitFor();
    await check('全局和项目均已暂停');
    await nav('monitor');
    await setHold('#opSwitch','临时恢复全局');
    await $('button[data-project=DEMO-P-1]').click();
    await $('#pages [data-page=run]').click();
    await projectTab('watch');
    await $('#projectSwitch:enabled').waitFor();
    assert.match(await $('#projectSwitch').innerText(),/恢复项目派发/);
    await setHold('#projectSwitch','隔离模拟恢复项目一');
    await room.getByText('隔离模拟恢复项目一',{exact:true}).waitFor();
    await nav('monitor');
    for (const width of [1290,1081,940,780,390,320]) {
      await page.setViewportSize({width,height:800});
      for (const id of ['monitor','meter','agents','timeline','alerts','watch']) {
        await nav(id);
        if (id==='agents') {
          assert.ok(await cards.count());
          assert.equal(await cards.evaluateAll(items=>items.every(n=>
            n.scrollHeight<=n.clientHeight+1 && n.scrollWidth<=n.clientWidth+1)),true,'card overflow '+width);
        }
        if (id==='monitor' && width===390) await shot('mobile');
        await widths(id+'@'+width);
      }
    }
    const enterTeam=async pid=>{
      await $('#pages [data-page=run]').click();
      await $('#opsRoom[data-page=run] [data-op-tab=team][aria-pressed=true]').waitFor();
      await page.waitForFunction(pid=>location.hash.startsWith('#run?p='+pid+'&tab=team'),pid);
      assert.deepEqual(await $('.op-monitor [data-op-tab]').evaluateAll(items=>items.map(b=>b.dataset.opTab)),
          ['team','watch','meter','timeline']);
      assert.equal(await $('#opsToolbar').isVisible(),false);
      assert.equal(await $('#pages [aria-current=true]').getAttribute('data-page'),'run');
      assert.equal(await $('button[data-project="'+pid+'"]').getAttribute('aria-current'),'true');
      assert.equal(await $('[data-op-field=teamTask] option').count(),2);
    };
    for (const width of [1290,1081,940,780,390,320]) {
      await page.setViewportSize({width,height:830});
      const project=$('button[data-project="DEMO-P-1"]'), tree=$('#toggleProjects'), pages=$('#pages');
      await project.click();
      await $('#overview:visible').waitFor();
      assert.deepEqual(await pages.locator('button').evaluateAll(items=>items.map(b=>b.dataset.page)),
        ['overview','task','run','versions','settings']);
      assert.equal(await $('.op-brief button').count(),4);
      assert.equal(await $('.op-brief [data-page=team] strong').innerText(),'2');
      await check('最近活动'); await check('63.4%'); await check('执行模型');
      await widths('overview@'+width);
      if(width===1290 || width===390) await shot('summary-'+width);
      await $('.op-brief [data-op-tab=meter]').click();
      await $('.op-monitor [aria-pressed=true][data-op-tab=meter]').waitFor();
      await check('63.4%'); assert.doesNotMatch(await room.innerText(),/78.1%/);
      await widths('meter@'+width);
      await projectTab('timeline');
      await check('86.3%'); await widths('timeline@'+width);
      if(width===1290) {
        await page.reload();
        await $('.op-monitor [data-op-tab=timeline][aria-pressed=true]').waitFor();
        await page.goBack();
        await $('.op-monitor [data-op-tab=meter][aria-pressed=true]').waitFor();
      }
      await projectTab('watch');
      await check('暂停项目派发'); await widths('watch@'+width);
      assert.ok(await $('.op-console>div').evaluate(el=>el.clientWidth>=165),'narrow dispatch description '+width);
      if(width===1290 || width===320) await shot('run-'+width);
      await pages.locator('[data-page=task]').click();
      await $('#detail[data-task="DEMO-T-1"]').waitFor();
      const before=page.url();
      await project.click();
      assert.equal(await project.getAttribute('aria-expanded'),'false');
      assert.equal(await pages.isVisible(),false);
      await $('#refresh').click();
      await page.waitForTimeout(250);
      assert.equal(await pages.isVisible(),false);
      await project.press('Enter');
      assert.equal(await pages.isVisible(),true);
      await tree.click();
      assert.equal(await tree.getAttribute('aria-expanded'),'false');
      assert.equal(await $('#projects').isVisible(),false);
      assert.equal(await pages.isVisible(),false);
      assert.equal(await $('#add').isVisible(),true);
      await tree.press('Space');
      assert.equal(await pages.isVisible(),true);
      assert.equal(page.url(),before);
      await enterTeam('DEMO-P-1');
      assert.ok(page.url().endsWith('&t=DEMO-T-1'));
      assert.equal(await cards.count(),7);
      await widths('team@'+width);
      assert.ok(await cards.first().evaluate(n=>n.getBoundingClientRect().right<=n.closest('.op-canvas').getBoundingClientRect().right),'lead card clipped '+width);
      await cards.filter({hasText:'已退回'}).click();
      await $('#refresh').click();
      await $('button[data-op-node][aria-pressed=true]').filter({hasText:'已退回'}).waitFor();
      await $('#opsRoom [data-op-open]').click();
      await $('#detail[data-task=DEMO-T-1]').waitFor();
      await page.goBack();
      await $('#opsRoom[data-page=run] [data-op-tab=team][aria-pressed=true]').waitFor();
      assert.equal(await $('[data-op-field=teamTask]').inputValue(),'DEMO-T-1');
      await project.click();
      await $('button[data-project="DEMO-P-2"]').click();
      await $('#overview:visible').waitFor();
      assert.equal(await pages.isVisible(),true);
      await enterTeam('DEMO-P-2');
      assert.equal(await $('[data-op-field=teamTask]').inputValue(),'');
      assert.match(await $('[data-op-field=teamTask] option:checked').innerText(),/自动跟随 · 核对重复记录规则/);
      assert.equal(await $('[data-op-open=DEMO-T-1]').count(),0);
      assert.ok(page.url().endsWith('#run?p=DEMO-P-2&tab=team'));
      if (width===1290) await shot('team');
      if (width===320) await shot('team-small');
    }
    // Signal the Python fixture only. Let ordinary foreground polling drive every UI update.
    const change=step=>require('node:fs').writeFileSync(path.join(process.argv[3],step),'');
    await page.setViewportSize({width:1290,height:840});
    change('start-work');
    await $('[data-op-open=DEMO-T-4]').waitFor({timeout:10000});
    const live=cards.filter({hasText:'验收新分工'});
    await live.filter({hasText:'在岗'}).waitFor();
    await live.click();
    change('finish-work');
    await live.filter({hasText:'已验收'}).waitFor({timeout:10000});
    assert.equal(await live.getAttribute('aria-pressed'),'true');
    await select('teamTask','DEMO-T-2');
    await $('[data-op-open=DEMO-T-2]').waitFor();
    await page.reload();
    await $('[data-op-open=DEMO-T-2]').waitFor();
    change('new-work');
    await $('[data-op-field=teamTask] option[value=DEMO-T-5]').waitFor({state:'attached',timeout:10000});
    assert.equal(await $('[data-op-open=DEMO-T-2]').count(),1);
    await select('teamTask','');
    await $('[data-op-open=DEMO-T-5]').waitFor();
    change('relation-work');
    await $('[data-op-field=teamTask] option[value=DEMO-tree]').waitFor({state:'attached',timeout:10000});
    await select('teamTask','DEMO-tree');
    await $('[data-op-open=DEMO-tree]').waitFor();
    const duty='长职责名称'.repeat(12);
    await check('来源对话'); await check('上级未知'); await check(duty);
    assert.equal(await $('.op-wires .op-origin').count(),1);
    assert.equal(await $('.op-wires .op-delegate').count(),3);
    assert.equal(await cards.count(),6);
    const long=cards.filter({hasText:duty});
    assert.equal(await long.count(),1);
    for (const width of [1290,320]) {
      await page.setViewportSize({width,height:840});
      await widths('custom@'+width);
      assert.equal(await long.locator('.node-heading b').innerText(),duty);
      assert.ok(await long.evaluate(n=>n.scrollHeight<=n.clientHeight+1 && n.scrollWidth<=n.clientWidth+1));
      await view('assignments');
      await widths('assignments@'+width);
      assert.equal(await cards.count(),5);
      assert.equal(await long.count(),2);
      assert.equal(await $('.op-wires .op-dependency').count(),2);
      assert.equal(await $('.op-wires .op-retry').count(),1);
      await cards.filter({hasText:'subtask'}).click(); await check('派发方');
      assert.match(await $('.op-facts').innerText(),/统筹研究 · group/);
      await view('events');
      await widths('events@'+width);
      const events=await $('.op-log strong').allTextContents();
      assert.ok(events.indexOf('退回')>=0 && events.indexOf('退回')<events.indexOf('重新派发'));
      await $('[data-op-lead]').click();
      assert.match(await $('button[data-op-node][aria-pressed=true]').innerText(),/任务主控/);
      assert.equal(await $('.op-canvas .op-node').evaluateAll(nodes=>
        nodes.every(n=>n.scrollWidth<=n.clientWidth+1 && n.scrollHeight<=n.clientHeight+1)),true);
      await long.click();
      assert.equal(await $('.op-rounds li').count(),2);
      await $('.op-rounds button').last().click();
      assert.match(await $('button[data-op-node][aria-pressed=true]').innerText(),/retry/);
      await check('返工 / 复验');
      await view('threads');
    }
    await page.setViewportSize({width:1290,height:840});
    await page.goto(process.argv[1]+'/#team?p=DEMO-P-1&t=DEMO-T-1');
    await $('#opsRoom[data-page=run] [data-op-tab=team][aria-pressed=true]').waitFor();
    await page.waitForFunction(()=>location.hash==='#run?p=DEMO-P-1&tab=team&t=DEMO-T-1');
    await projectTab('watch');
    await page.reload();
    await $('.op-monitor [data-op-tab=watch][aria-pressed=true]').waitFor();
    await projectTab('team');
    await $('[data-op-field=teamTask]').waitFor();
    assert.equal(await $('[data-op-field=teamTask]').inputValue(),'DEMO-T-1');
    await page.goto(process.argv[1]+'/#team?p=absent');
    await $('#missing:visible').waitFor();
    assert.equal(await $('.op-node:visible').count(),0);
    assert.deepEqual(failures,[]);
    console.log('72 layouts, scoped tabs, global and project controls, live roster, pinning and history passed');
  } catch(e) {
    await shot('error');
    console.error(e.stack,failures);
    throw e;
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1});
"""



# A separate browser pass exercises the explicit resolution of an old finding.
REPAIR_BROWSER = r"""
const assert=require('node:assert/strict'), path=require('node:path');
const {chromium}=require(require.resolve('playwright',{paths:[process.cwd(),path.dirname(process.execPath)]}));
(async()=>{
  const browser=await chromium.launch({headless:true,channel:'msedge'});
  const page=await browser.newPage({viewport:{width:1280,height:800}});
  const [origin,raw]=process.argv.slice(1), ids=JSON.parse(raw);
  try {
    await page.goto(origin+'/#alerts');
    await page.locator('#opsRoom[data-page=alerts]').waitFor();
    const project=page.locator('[data-op-field=project]');
    const button=page.getByRole('button',{name:'登记后续修复'});
    await project.selectOption('DEMO-P-2');
    assert.equal(await button.count(),0,'other project must not offer resolution');
    await project.selectOption('DEMO-P-3');
    await button.first().waitFor();
    assert.equal(await button.first().getAttribute('data-op-resolve'),ids.old);
    await page.locator('#opsRoom').getByText('成果检查受阻').waitFor();
    const rejected=await page.evaluate(async ids=>{
      try {
        await request('local',{action:'resolve-job',project_id:'DEMO-P-3',task_id:'DEMO-T-3',
          job:ids.old,repair:ids.other,reason:'拒绝跨任务修复',request_id:crypto.randomUUID()});
        return false;
      } catch (error) {
        if (error.status!==409) throw error;
        return true;
      }
    },ids);
    assert.equal(rejected,true,'cross-task repair must be rejected');
    await button.first().click();
    const form=page.locator('#modal'), choice=form.locator('#opRepair');
    await choice.waitFor();
    assert.deepEqual(await choice.locator('option').evaluateAll(es=>es.map(e=>e.value)),['',ids.repair]);
    await form.locator('#opConfirm').click();
    await form.locator('#error:visible').waitFor();
    assert.equal(await form.isVisible(),true);
    await choice.selectOption(ids.repair);
    await form.locator('#opReason').fill('隔离验证原事项已由后续回合修复');
    await form.locator('#opConfirm').click();
    await form.waitFor({state:'hidden'});
    await page.waitForFunction(()=>!document.querySelector('#opsRoom [data-op-resolve]'));
    await page.locator('#opsRoom').getByText('成果检查受阻').waitFor({state:'hidden'});
    assert.equal(await button.count(),0);
    console.log('Repair visibility, scoped choices, rejection and alert resolution passed');
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1});
"""

def repair_fixture(db):
    # All records are synthetic and live only in the temporary demo database.
    from contextlib import closing
    from datetime import datetime, timezone
    from uuid import uuid4
    old, other, repair = (ops_demo.ident('job:2'), ops_demo.ident('job:1'), ops_demo.ident('repair'))
    with closing(ops_demo.store._connect(db)) as conn, conn:
        row = dict(conn.execute('SELECT * FROM jobs WHERE request_id=?', (old,)).fetchone())
        at = datetime.now(timezone.utc).isoformat()
        row.update(request_id=repair, request_hash='synthetic-repair', status='completed',
                   thread_id=ops_demo.ident('repair-thread'), turn_id=ops_demo.ident('repair-turn'),
                   result=ops_demo.store._json('隔离修复结果'), created_at=at, updated_at=at)
        cols = list(row)
        conn.execute('INSERT INTO jobs ('+','.join(cols)+') VALUES ('+','.join('?' for _ in cols)+')',
                     [row[k] for k in cols])
    oversight.record(db, dict(project_id='DEMO-P-3', task_id='DEMO-T-3',
        request_id=str(uuid4()), revision=0, kind='job.review',
        evidence=dict(job=repair, verdict='accepted', reason='隔离修复回合已验收')))
    return dict(old=old, other=other, repair=repair)

def relation_activity(db):
    """Real native lifecycle, synthetic project, no host call or conversation access."""
    from unittest.mock import patch
    team, apply = ops_demo.native_team, ops_demo.store.apply_in
    owner, source = (ops_demo.ident('tree:' + name) for name in ('lead', 'origin'))
    scope = dict(project_id='DEMO-P-2', task_id='DEMO-tree', source=team.SOURCE)
    duty = '长职责名称' * 12
    with ops_demo.jobs._transaction(db, write=True) as conn, patch.object(team, 'actor', return_value=(owner,None)):
        apply(conn, dict(scope, action='task.create', title='分层委派与复验'))
        plan = team.decide(dict(reason='按实际分工登记', required=[dict(role='统筹研究', kind='work'), duty]))
        apply(conn, dict(scope, action='event.record', kind='dialogue.native',
                         evidence=dict(owner=owner, origin=source, plan=plan)))
        apply(conn, dict(scope, action='task.transition', status='running', expected_version=1))

        def start(key, role, **links):
            member = dict(assignment_id=key, thread_id=ops_demo.ident('tree:' + role))
            team.change(conn, scope, owner, dict(member, action='agent.start', role=role, title=key, **links), False)
            return member

        def finish(member, status='accepted'):
            team.change(conn, scope, owner, dict(member, action='agent.finish', expected_version=2,
                status=status, basis='候选', report='分工回执', evidence='裁决'), False)

        first = start('group', '统筹研究')
        child = start('subtask', 'work', parent='group')
        finish(child)
        finish(first)
        finish(start('first', duty, depends=['group']), 'rejected')
        finish(start('retry', duty, depends=['group'], retry_of='first'))
        # A registration predating dispatcher metadata must have no fabricated parent.
        apply(conn, dict(scope, action='assignment.create', assignment_id='legacy', title='旧分工无上级记录',
                         thread_id=ops_demo.ident('tree:legacy'), write_paths=[], evidence=dict(role='work')))


def team_activity(db, step):
    if step == 'relation-work':
        return relation_activity(db)
    from unittest.mock import patch
    team = ops_demo.native_team
    tid = 'DEMO-T-5' if step == 'new-work' else 'DEMO-T-4'
    owner = ops_demo.ident(tid + ':owner')
    scope = dict(project_id='DEMO-P-2', task_id=tid, source=team.SOURCE)
    member = dict(assignment_id='new-test', thread_id=ops_demo.ident(tid + ':member'))
    with ops_demo.jobs._transaction(db, write=True) as conn, patch.object(team, 'actor', return_value=(owner,None)):
        if step == 'finish-work':
            team.change(conn,scope,owner,dict(member,action='agent.finish',expected_version=2,
                status='accepted',basis='演示二',report='验证新分工',evidence='验收完成'),False)
            return
        apply = ops_demo.store.apply_in
        apply(conn,dict(scope,action='task.create',title='轮询任务 '+tid))
        apply(conn,dict(scope,action='event.record',kind='dialogue.native',
            evidence=dict(owner=owner,plan=team.decide(dict(profile='development',reason='验收变化')))))
        apply(conn,dict(scope,action='task.transition',status='running',expected_version=1))
        team.change(conn,scope,owner,dict(member,action='agent.start',role='test',title='验收新分工'),False)


def main():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        for name in ('.desktop-probe', '.continuum-demo'):
            (root/name).write_text(str(root), 'utf8')
        db = ops_demo.build(root/'records/live/control.db', root)
        fresh = root/'new'/'empty.db'
        fresh.parent.mkdir()
        fresh.touch()
        with viewer(db) as port, viewer(fresh) as fresh_port:
            with ThreadPoolExecutor(max_workers=1) as pool:
                run = pool.submit(subprocess.run, ['node','-e',BROWSER,origin(port),origin(fresh_port),str(root)],
                                  env=os.environ,timeout=145)
                for step in ('start-work','finish-work','new-work','relation-work'):
                    while not run.done() and not (root/step).exists():
                        sleep(.05)
                    if run.done():
                        break
                    team_activity(db, step)
                result = run.result()
            assert fresh.stat().st_size == 0
            if result.returncode:
                raise SystemExit(result.returncode)
        (root/'.continuum-demo').unlink()
        ids = repair_fixture(db)
        with viewer(db) as port:
            result = subprocess.run(['node', '-e', REPAIR_BROWSER, origin(port),
                                     json.dumps(ids)], env=os.environ, timeout=60)
            if result.returncode:
                raise SystemExit(result.returncode)


if __name__ == '__main__':
    main()
