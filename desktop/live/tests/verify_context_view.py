"""Check the actual viewer in headless Edge with Node Playwright and two disposable ledgers."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_live import ADDRESS, LIVE_PORT, origin
import agent_models
import jobs
import native_team
import server
import store


@contextmanager
def viewer(path, port=0):
    # Each service represents an independent installation. No execution or host connection.
    with patch.object(server.workspaces, 'ROOT', path.parent), server.make_server(path, port=port) as service:
        address, bound = service.server_address
        assert address == ADDRESS and bound != LIVE_PORT and path.samefile(service.db)
        assert not (service.access or service.metering or service.creation_enabled or hasattr(service, 'dispatch'))
        worker = Thread(target=service.serve_forever, kwargs={'poll_interval': 0.05})
        worker.start()
        try:
            yield bound
        finally:
            service.shutdown()
            worker.join()


def populate(path):
    cases = {}
    for pid, mode in [('accepted', 'auto'), ('frozen', 'ask'), ('legacy', 'off')]:
        folder = path.parent / pid
        folder.mkdir()
        owner, target = str(uuid4()), str(uuid4())
        cases[pid] = dict(owner=owner, target=target, mode=mode)
        project = dict(project_id=pid, source=native_team.SOURCE)
        created = store.apply(path, dict(project, action='project.create',
                                         name='隔离项目 ' + pid, root=str(folder)))['entity']
        agent_models.update(path, dict(project_id=pid, created_at=created['created_at'], revision=0,
                                       context=dict(mode=mode, warn=75, at=80)))
        # Use the same name and task ID across projects to detect stale rendering or a bad join.
        scope = dict(project, task_id='TASK-1234567890')
        with jobs._transaction(path, write=True) as db:
            def event(kind, **data):
                store.apply_in(db, dict(scope, action='event.record', kind=kind, evidence=data),
                               relay=kind.startswith('native.'))

            store.apply_in(db, dict(scope, action='task.create', title='同名任务'))
            record = dict(owner=owner)
            if pid != 'legacy':
                record['plan'] = native_team.decide(dict(profile='development', reason='独立核查'))
            event('dialogue.native', **record)
            store.apply_in(db, dict(scope, action='task.transition', status='running', expected_version=1))
            if pid == 'legacy':
                continue
            event('dialogue.context', action='handoff', mode=mode, owner=owner, reason='frozen',
                  permitted=True, remaining=0, threshold=80, window=1000,
                  observed_at='2026-01-02T03:04:00Z', used=827 if pid == 'accepted' else 911,
                  trigger='stage' if pid == 'accepted' else 'PostToolUse')
            event('native.frozen', owner=owner, remaining=0)
            if pid == 'accepted':
                event('native.accepted', owner=target, source=owner, remaining=0)
                with patch.dict(os.environ, CODEX_THREAD_ID=target):
                    event('dialogue.context', action='unavailable', detail='compaction',
                          owner=target, mode=mode, reason='limit', remaining=0)
    return cases


BROWSER = r"""
const assert = require('node:assert/strict');
const path = require('node:path');
const {chromium} = require(require.resolve('playwright', {paths:[process.cwd(), path.dirname(process.execPath)]}));
const [url, data] = process.argv.slice(1), projects = JSON.parse(data);
const task = 'TASK-1234567890';

async function checkLayout(report) {
  await report.scrollIntoViewIfNeeded();
  const overflow = await report.evaluate(box => {
    const root = document.documentElement;
    return [root, box.closest('#detail,dialog'), box, ...box.querySelectorAll('dl,dt,dd,p')]
      .filter(el => el.scrollWidth > el.clientWidth + 1 || el.getBoundingClientRect().right > innerWidth + 1)
      .map(el => [el.tagName, el.id, el.clientWidth, el.scrollWidth]);
  });
  assert.deepEqual(overflow, []);
}

async function checkReport(report, pid) {
  const text = await report.innerText();
  assert.doesNotMatch(text, /NaN|Invalid Date|undefined|null/);
  if (pid === 'legacy') {
    assert.match(text, /项目偏好 · 关闭/);
    assert.match(text, /最后有效读数\s+未知/);
    assert.match(text, /没有检查记录/);
    assert.match(text, /交接进度\s+未知 · 剩余次数 未知/);
    assert.doesNotMatch(text, /%|已接管|待接管/);
    assert.equal(await report.locator('a').count(), 0);
  } else {
    assert.match(text, /03:04/);
    assert.match(text, /当次阈值 80%/);
    const accepted = pid === 'accepted';
    if (accepted) {
      assert.match(text, /项目偏好 · 授权内自动交接/);
      assert.match(text, /82\.7%/);
      assert.match(text, /无法采样 · 压缩后尚无新读数/);
      assert.match(text, /已接管 · 剩余次数 0/);
      assert.doesNotMatch(text, /91\.1%|待接管/);
    } else {
      assert.match(text, /项目偏好 · 交接前确认/);
      assert.match(text, /91\.1%/);
      assert.match(text, /收到 Hook 信号/);
      assert.match(text, /已停写，待接管 · 剩余次数 0/);
      assert.doesNotMatch(text, /82\.7%|已接管/);
    }
    const id = accepted ? projects[pid].target : projects[pid].owner;
    assert.equal(await report.locator('a').getAttribute('href'), 'codex://threads/' + id);
  }
  await checkLayout(report);
}

async function checkReplacement(context, page, settings, prior) {
  // Exercise the copy button via its manual fallback. Never read or overwrite the system clipboard.
  assert.equal(await page.evaluate(() => history.state.workspace), prior.workspace);
  await page.evaluate(() => { Object.defineProperty(navigator, 'clipboard', {value:undefined}); });
  await page.locator('[data-copy]').click();
  const link = await page.locator('#copyValue').inputValue();
  await page.locator('#close').click();
  const query = new URLSearchParams(new URL(link).hash.split('?')[1]);
  assert.equal(query.get('w'), prior.workspace);
  assert.equal(query.get('p'), 'accepted');
  assert.equal(query.get('t'), task);
  const same = await context.newPage();
  await same.goto(link);
  await same.locator('#detail .contextReport').getByText('项目偏好 · 关闭').waitFor();
  await same.close();
  await page.reload();
  await page.locator('#detail .contextReport').getByText('项目偏好 · 关闭').waitFor();
  // Leave a draft open while the Python runner restarts the viewer on this exact port.
  await settings.locator('#context').click();
  await settings.locator('#mode').selectOption('notice');
  console.log('REPLACE');
  let signal = '';
  for await (const chunk of process.stdin) signal += chunk;
  assert.equal(signal.trim(), 'READY');
  const endpoint = url + '/api/observe?project=accepted';
  const after = await (await context.request.get(endpoint)).json();
  const identity = await (await context.request.get(url + '/api/identity')).json();
  assert.ok(prior.workspace && after.workspace && after.workspace === identity.workspace);
  assert.notEqual(after.workspace, prior.workspace);
  assert.notEqual(after.nonce, prior.nonce);
  assert.equal(after.policy.context.mode, 'auto');
  // Give the new service an otherwise valid write, including its own fresh nonce.
  const wrong = {'X-Continuum-Workspace':prior.workspace, 'X-Continuum':after.nonce, Origin:url};
  assert.equal((await context.request.get(endpoint, {headers:wrong})).status(), 403);
  const project = after.projects.find(p => p.id === 'accepted');
  const write = {project_id:project.id, created_at:project.created_at, revision:after.policy.revision,
    context:{...after.policy.context,mode:'notice'}};
  assert.equal((await context.request.post(url + '/api/agent-models', {headers:wrong, data:write})).status(), 403);
  async function staleRequest(tab, action, path) {
    const response = tab.waitForResponse(r => r.url().startsWith(url + path));
    await action();
    const blocked = await response;
    assert.equal(await blocked.request().headerValue('x-continuum-workspace'), prior.workspace);
    assert.equal(blocked.status(), 403);
  }
  await staleRequest(settings, () => settings.locator('#saveContext').click(), '/api/agent-models');
  await settings.locator('#error').waitFor({state:'visible'});
  await staleRequest(page, () => page.locator('#refresh').click(), '/api/observe?project=accepted');
  await page.locator('#notice').waitFor({state:'visible'});
  assert.match(await page.locator('#notice').innerText(), /保留上次结果/);
  assert.equal(await page.locator('#stop').isDisabled(), true);
  const cached = page.locator('#detail .contextReport');
  assert.match(await cached.innerText(), /项目偏好 · 关闭/);
  assert.equal(await cached.locator('a').getAttribute('href'), 'codex://threads/' + projects.accepted.target);
  console.log('Same-port replacement rejected old GET and POST, old view retained');
  const pasted = await context.newPage();
  for (const tab of [page, pasted]) {
    await staleRequest(tab, () => tab === page ? tab.reload() : tab.goto(link), '/api/observe?project=accepted');
    await tab.locator('#notice').waitFor({state:'visible'});
    assert.match(await tab.locator('#notice').innerText(), /工作区/);
    assert.equal(await tab.locator('#detail .contextReport').count(), 0);
    assert.equal(await tab.locator('#projects [data-project]').count(), 0);
    assert.equal(await tab.locator('#stop').isDisabled(), true);
  }
  assert.deepEqual((await (await context.request.get(endpoint)).json()).policy, after.policy);
  console.log('Reload and copied task link open on original workspace only');
}

async function run() {
  const browser = await chromium.launch({channel:'msedge', headless:true});
  try {
    const context = await browser.newContext({timezoneId:'UTC', serviceWorkers:'block'});
    context.setDefaultTimeout(5000);
    const errors = [];
    context.on('weberror', event => errors.push(event.error().message));
    const checkStatus = r => { if (!r.ok()) errors.push([r.status(),r.url()]); };
    context.on('response', checkStatus);
    await context.route('**/*', route => {
      const request = route.request(), target = new URL(request.url());
      if (target.origin === url && (request.method() === 'GET' ||
          request.method() === 'POST' && (target.pathname === '/api/agent-models' ||
          target.pathname === '/api/local' && request.postDataJSON()?.action === 'leave'))) return route.continue();
      errors.push(request.url());
      return route.abort();
    });
    const page = await context.newPage();
    for (const [width,height] of [[1366,768],[360,740],[320,640]]) {
      await page.setViewportSize({width,height});
      for (const [pid,item] of Object.entries(projects)) {
        await page.goto(url + '/#task?p=' + pid + '&t=' + task);
        const detail = page.locator('#detail[data-project="' + pid + '"][data-task="' + task + '"]');
        await detail.waitFor({state:'visible'});
        assert.match(await detail.innerText(), /同名任务/);
        assert.equal(await detail.locator('.detail-meta a').getAttribute('href'), 'codex://threads/' + item.owner);
        await checkReport(detail.locator('.contextReport'), pid);
        await page.locator('#pages [data-page=settings]').click();
        await page.locator('#context').click();
        assert.equal(await page.locator('#mode').inputValue(), item.mode);
        await checkReport(page.locator('#modal .contextReport'), pid);
        await page.locator('#close').click();
      }
      console.log('Edge', browser.version(), width, height, 'task and project views OK');
    }
    await page.goto(url + '/#task?p=accepted&t=' + task);
    await page.locator('#detail[data-project=accepted] .contextReport').waitFor();
    const settings = await context.newPage();
    await settings.goto(url + '/#settings?p=accepted');
    await settings.locator('#context').click();
    await settings.locator('#mode').selectOption('off');
    await settings.locator('#saveContext').click();
    await settings.locator('#modal').waitFor({state:'hidden'});
    const synced = page.waitForResponse(r => r.url().includes('/api/observe?project=accepted'));
    await page.locator('#refresh').click();
    const prior = await (await synced).json();
    assert.equal(prior.policy.context.mode, 'off');
    await page.locator('#detail .contextReport').getByText('项目偏好 · 关闭').waitFor();
    assert.deepEqual(errors, []);
    console.log('Preference update in second tab and task refresh OK');
    context.off('response', checkStatus);
    await checkReplacement(context, page, settings, prior);
    assert.deepEqual(errors, []);
    await context.close();
  } finally {
    await browser.close();
  }
}
run().catch(error => {console.error(error); process.exitCode=1;});
"""


def verify(tmp):
    first, second = [Path(tmp) / name / 'control.db' for name in ('first', 'second')]
    first.parent.mkdir()
    second.parent.mkdir()
    cases = populate(first)
    populate(second)
    before = store.snapshot(second)
    with viewer(first) as port:
        print('Disposable ledgers on', origin(port), flush=True)
        node = subprocess.Popen(['node', '-e', BROWSER, origin(port), json.dumps(cases)],
                                encoding='utf-8', stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                env=dict(os.environ, TEMP=tmp, TMP=tmp, TMPDIR=tmp))
        for line in node.stdout:
            if line.strip() == 'REPLACE':
                break
            print(line.strip())
        else:
            raise RuntimeError(f'Browser stopped before replacement, exit code {node.wait()}')
    with node, viewer(second, port) as bound:
        assert bound == port
        output, _ = node.communicate('READY\n')
        print(output.strip())
        assert node.returncode == 0, node.returncode
    assert store.snapshot(second) == before
    print('Second ledger unchanged')


if __name__ == '__main__':
    with TemporaryDirectory(prefix='continuum-view-') as tmp:
        verify(tmp)
