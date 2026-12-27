"""Exercise all seven operations pages against a disposable viewer in real Edge."""
from pathlib import Path
import json
import os
import subprocess
import tempfile

import ops_demo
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
    await $('#opsNav [data-page="'+id+'"]').click();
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
    await fresh.close();
    await page.goto(process.argv[1]);
    await $('#opsRoom[data-page="monitor"] .op-kpi').first().waitFor();
    assert.equal(await $('#opsNav button').count(),7);
    assert.equal(await $('#demoBadge').isVisible(),true);
    assert.equal(await $('.op-project[data-op-project]').count(),3);
    await check('63.4%'); await check('43,200'); await shot('monitor');
    await select('project','DEMO-P-1');
    assert.equal(await $('.op-project[data-op-project]').count(),1);
    await nav('meter');
    await check('63.4%'); await check('80%'); await check('166 Token');
    await select('project','');
    await check('78.1%'); await shot('meter');
    await nav('agents');
    assert.equal(await $('.op-node').count(),5);
    assert.equal(await $('.op-canvas>svg>g>path').count(),8);
    await $('.op-node').nth(3).click();
    await check('前置分工'); await shot('agents');
    await select('task',{index:1});
    assert.ok(await $('.op-node').count()<5);
    await nav('timeline'); await check('86.3%'); await check('82.7%');
    assert.equal(await $('.op-event').count(),4); await shot('timeline');
    await nav('tokens');
    for (const by of ['project','agent','model','task']) {
      await $('[data-op-by="'+by+'"]').click(); await check('43,200');
      const count=await $('.op-table tbody tr').count();
      assert.equal(count,by==='model'?2:3,by);
      if (by==='model') await shot('tokens');
    }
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
    for (const label of ['暂停派发','恢复派发']) {
      assert.ok((await $('#opSwitch').textContent()).includes(label));
      await $('#opSwitch').click(); await $('#opConfirm').click();
      await $('#error:visible').waitFor();
      await $('#opReason').fill('隔离复核 · '+label);
      await $('#opConfirm').click(); await $('#modal').waitFor({state:'hidden'});
      await room.getByText('隔离复核 · '+label,{exact:true}).waitFor();
      if (label==='暂停派发') {
        await follower.getByRole('button',{name:'恢复派发'}).waitFor({timeout:12000});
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
    for (const width of [1290,1081,940,780,390,320]) {
      await page.setViewportSize({width,height:800});
      for (const id of ['monitor','meter','agents','timeline','tokens','alerts','watch']) {
        await nav(id);
        if (id==='monitor' && width===390) await shot('mobile');
        await widths(id+'@'+width);
      }
    }
    assert.deepEqual(failures,[]);
    console.log('Seven operations pages, actions, filters, history and 42 layout checks passed');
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
      } catch { return true; }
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
    ops_demo.oversight.record(db, dict(project_id='DEMO-P-3', task_id='DEMO-T-3',
        request_id=str(uuid4()), revision=0, kind='job.review',
        evidence=dict(job=repair, verdict='accepted', reason='隔离修复回合已验收')))
    return dict(old=old, other=other, repair=repair)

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
            result = subprocess.run(['node', '-e', BROWSER, origin(port), origin(fresh_port)],
                                    env=os.environ, timeout=110)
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
