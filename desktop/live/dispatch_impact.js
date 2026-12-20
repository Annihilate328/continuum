(function () {
  'use strict';

  const scopes = new Map([
    ['global', '全部项目'],
    ['project', '当前项目'],
    ['task', '当前任务'],
    ['flow', '本组分工'],
  ]);

  function describe(kind, paused) {
    if (typeof paused !== 'boolean' || !scopes.has(kind)) {
      return null;
    }

    const scope = scopes.get(kind);
    if (paused) {
      return {
        title: `恢复${scope}的派发`,
        note: '恢复后，其他层级的暂停仍然有效，权限约束仍然适用。',
      };
    }

    return {
      title: `暂停${scope}的派发`,
      note: '暂停后，仅阻止此范围内的新派发，已发出的回合继续执行。',
    };
  }

  window.DispatchImpact = { describe };
})();
