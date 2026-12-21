'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path');
const root = fs.existsSync(path.join(__dirname,'monitor.html')) ? __dirname : path.resolve(__dirname,'..');
const read = file => fs.readFileSync(path.join(root,file),'utf8');
const html = read('monitor.html'), js = read('monitor.js') + '\n' + read('monitor_graph.js');

test('Monitor uses the packaged wordmark and no external assets', () => {
  assert.match(html, /class="brand" src="\/continuum\.svg"/);
  assert.doesNotMatch(html, /(?:src|href)="(?!\/[\w.-]+")/);
});
test('All direct control references have a corresponding element', () => {
  const ids = [...html.matchAll(/\bid="([\w-]+)"/g)].map(m => m[1]);
  assert.equal(new Set(ids).size, ids.length);
  const present = new Set([...ids, ...[...js.matchAll(/\bid="([\w-]+)"/g)].map(m => m[1])]);
  for (const [,id] of js.matchAll(/\$\('([\w-]+)'\)/g)) assert(present.has(id),id);
});
test('Buttons without text have accessible names', () => {
  for (const [tag] of html.matchAll(/<button\b[^>]*><\/button>/g)) assert.match(tag, /aria-label="[^"]+"/);
  // The narrow layout hides the trash count and leaves just its icon.
  assert.match(js, /\$\('bin'\)\.setAttribute\('aria-label'/);
});
test('Graph controls and the router load before the viewer at every width', () => {
  assert.match(html, /team_graph\.js[\s\S]*monitor_graph\.js[\s\S]*monitor\.js/);
  assert.doesNotMatch(read('monitor.css'), /team-graph__wires[^{]*\{[^}]*display\s*:\s*none/);
  for (const key of ['in','out','fit','expand'])
    assert.match(js, new RegExp('data-map="' + key + '"[^>]+aria-label='));
  assert.match(js, /aria-haspopup="menu"/);
  assert.doesNotMatch(html, /id="manage"/);
});

test('A late Git response cannot clear or replace the active project', async () => {
  const box = {replaceChildren() { this.innerHTML = ''; }};
  const pending = [];
  const source = js.slice(js.indexOf('async function refreshGit('), js.indexOf('function list()'));
  const refresh = require('node:vm').runInNewContext('let gitRead, stopped = false;\n' + source + '\nrefreshGit', {
    $: () => box, gitLine: data => data,
    request: () => new Promise(resolve => pending.push(resolve))
  });
  const first = refresh('a', true);
  await refresh('a', false);
  assert.equal(pending.length, 1);
  const second = refresh('b', true);
  const latest = refresh('a', true);
  await refresh('a', false);
  assert.equal(pending.length, 3);
  pending[2]('current');
  await latest;
  pending[0]('old');
  pending[1]('other');
  await Promise.all([first, second]);
  assert.equal(box.innerHTML, 'current');
  const changed = refresh('b', false);
  assert.equal(box.innerHTML, '');
  pending[3]('new');
  await changed;
  assert.equal(box.innerHTML, 'new');
});

test('Project and global repair edits stay separate until the selected scope is saved', async () => {
  const defaults = {checks:4, turns:10, minutes:0, after:2, audits:1, pause:3, early:true, mode:'auto', model:'review'};
  const fields = Object.fromEntries(Object.keys(defaults).map(k => [k, {validity:{valid:true}, setCustomValidity() {}}]));
  const ui = {repairForm:{elements:{namedItem:k => fields[k]}}, repairScope:{value:'project'},
    repairFields:{}, inheritRow:{}, inheritRepair:{}, repairHint:{classList:{toggle() {}}},
    repairApplies:{}, resetRepair:{}, modal:{close() {}}};
  const saved = [];
  const edit = require('node:vm').runInNewContext(js.slice(js.indexOf('function repairSettings('),
    js.indexOf('const operations =')) + '\nrepairSettings', {
    $:id => ui[id], choice:() => ({}), identity:() => ({}), esc:String, modal() {},
    act:fn => fn(), request:(_,body) => saved.push(body), refresh() {}
  });
  edit({channels:[],repair:{defaults,shared:defaults,repair:defaults,inherited:true,ranges:new Proxy({}, {get:()=>[1,12]})}});
  const inherit = value => { ui.inheritRepair.checked = value; ui.inheritRepair.onchange(); };
  const scope = value => { ui.repairScope.value = value; ui.repairScope.onchange(); };
  const save = () => ui.repairForm.onsubmit({preventDefault() {}});
  assert(ui.repairFields.disabled);
  inherit(false);
  fields.checks.value = '6';
  inherit(true);
  scope('global');
  fields.checks.value = '7';
  save();
  assert.equal(saved[0].repair.checks,7);
  scope('project');
  assert(ui.repairFields.disabled);
  inherit(false);
  assert.equal(fields.checks.value,'6');
  fields.audits.value = '0';
  ui.repairForm.oninput();
  assert(fields.after.disabled && fields.mode.disabled && fields.model.disabled);
  save();
  assert.equal(saved[1].repair.checks,6);
  assert.equal(saved[1].repair.audits,0);
  inherit(true);
  save();
  assert.equal(saved[2].repair,null);
});
