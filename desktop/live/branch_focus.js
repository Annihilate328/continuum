(function () {
  'use strict';

  const priority = ['approval', 'blocked', 'decision', 'running', 'waiting', 'other'];
  const stageGroups = new Map([
    ['waiting', 'approval'],
    ['unknown', 'blocked'],
    ['failed', 'blocked'],
    ['blocked', 'blocked'],
    ['decision', 'decision'],
    ['confirm', 'decision'],
    ['revise', 'decision'],
    ['pending', 'decision'],
    ['active', 'running'],
    ['running', 'running'],
    ['starting', 'running'],
    ['queued', 'waiting'],
    ['inqueue', 'waiting'],
    ['paused', 'waiting'],
    ['depends', 'waiting'],
  ]);

  function pick(rows) {
    const groups = {
      approval: [],
      blocked: [],
      decision: [],
      running: [],
      waiting: [],
      other: [],
    };

    for (const { key, stage } of rows) {
      groups[stageGroups.get(stage) ?? 'other'].push(key);
    }

    const group = priority.find((name) => groups[name].length > 0) ?? 'other';
    return {
      first: groups[group][0] ?? null,
      group,
      attention: groups.approval.concat(groups.blocked, groups.decision),
      running: groups.running.length,
      queued: groups.waiting.length,
    };
  }

  window.BranchFocus = { pick };
})();
