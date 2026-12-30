"""Headless Edge against a disposable local service. No model or external calls."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_context_view import origin, viewer
import dialogue
import observer
import store

BROWSER = r"""
const path=require('node:path'), assert=require('node:assert/strict');
const {chromium}=require(require.resolve('playwright',{paths:[process.cwd(),path.dirname(process.execPath)]}));
const [url,shot]=process.argv.slice(1);
(async()=>{
  const browser=await chromium.launch({channel:'msedge',headless:true});
  try {
    const page=await browser.newPage({serviceWorkers:'block'}), errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.setDefaultTimeout(6000);
    await page.route('**/*',route=>new URL(route.request().url()).origin===url?route.continue():route.abort());
    await page.goto(url+'/#settings?p=trial');
    const el=id=>page.locator('#'+id), click=id=>el(id).click();
    await click('models');
    assert.ok(await el('inheritDispatch').isChecked());
    assert.ok(await el('mode-model').isDisabled());
    await click('inheritDispatch');
    await el('mode-reasoning_effort').selectOption('inherit');
    for(const [width,height] of [[320,640],[360,740],[1280,800]]) {
      await page.setViewportSize({width,height});
      assert.deepEqual(await page.evaluate(()=>[document.documentElement,...document.querySelectorAll('header,#modal,#content')]
        .filter(v=>v.scrollWidth>v.clientWidth+2).map(v=>[v.id,v.scrollWidth,v.clientWidth])),[]);
    }
    if(shot) await el('modal').screenshot({path:shot,animations:'disabled'});
    await el('mode-model').selectOption('pin');
    await click('saveModels');
    assert.ok(await el('pin-model').isVisible());
    await el('pin-model').fill('strict');
    await click('saveModels');
    await el('modal').waitFor({state:'hidden'});
    await el('models').getByText(/strict/).waitFor();
    await click('models');
    assert.equal(await el('pin-model').inputValue(),'strict');
    await el('dispatchScope').selectOption('global');
    await el('mode-model').selectOption('inherit');
    await click('saveModels');
    await el('modal').waitFor({state:'hidden'});
    await click('editRepair');
    assert.equal(await page.locator('#repairForm [name=turns]').count(),0);
    await click('inheritRepair');
    await page.locator('#repairForm [name=minutes]').fill('22');
    await page.locator('#repairForm [type=submit]').click();
    await el('modal').waitFor({state:'hidden'});
    await click('add');
    assert.ok(await el('inheritDispatch').isChecked());
    assert.equal(await el('mode-model').inputValue(),'inherit');
    await click('close');
    assert.deepEqual(errors,[]);
    console.log('Edge',browser.version(),'320, 360, 1280, project, global, initial, repair OK');
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1});
"""


def verify(shot=''):
    with TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        path = root/'control.db'
        project = root/'project'
        project.mkdir()
        store.apply(path, dict(action='project.create', project_id='trial', root=str(project),
                               source='离线检查', name='隔离演示项目'))
        with viewer(path) as port:
            subprocess.run(['node','-e',BROWSER,origin(port),shot], check=True, timeout=60)
        view = observer.read(path, 'trial')
        assert view['dispatch']['preference'] == dict(model='strict', reasoning_effort='inherit')
        assert view['dispatch']['shared'] == dict(model='inherit', reasoning_effort='auto')
        assert view['repair']['repair']['minutes'] == 22
        assert not view['tasks'] and not list(project.iterdir())
        # Resolve the exact saved browser selection against a synthetic capability list.
        with patch.object(dialogue, 'DB', path), patch.object(dialogue.ws, 'directory', return_value=root), \
                patch.dict('os.environ', CODEX_THREAD_ID=str(uuid4())):
            task = dialogue.record_native(str(project), None, dict(action='task.create', goal='offline'))
            assert task['dispatch'] == view['dispatch']
            plan = dialogue.record_native(str(project), task['id'], dict(action='agent.plan', assignment_id='check',
                capabilities=dict(models={'strict':['low']}, parent=None, allow_model=True, allow_effort=True),
                choice=dict(reasoning_effort='low')))
            assert plan['dispatch']['spawn'] == dict(model='strict', fork_turns='none')
            assert not store.snapshot(path)['tasks'][0]['assignments']


if __name__ == '__main__':
    verify(*sys.argv[1:])
