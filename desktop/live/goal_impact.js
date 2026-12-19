(function () {
  'use strict';

  function describe(mode, cap) {
    switch (mode) {
      case 'record':
        return {
          turns: '0 回合',
          write: '仅登记目标，不修改项目文件',
          review: '不启动 Agent，无执行验收',
        };
      case 'plan':
        return {
          turns: '0 回合',
          write: '确认前仅保留本机草稿，不修改项目文件',
          review: '确认前不启动 Agent，无执行验收',
        };
      case 'one':
        return {
          turns: '1 回合',
          write: '只读项目，不写回项目文件',
          review: '由本人验收只读结果',
        };
      case 'team':
        return {
          turns: '首轮 4 回合',
          write: '只读项目，不写回项目文件',
          review: '只读结果须经独立验收',
        };
      case 'dev':
        return {
          turns: cap === null ? '按确认范围核定' : `最多 ${cap} 回合`,
          write: '仅在隔离开发范围内写入',
          review: '独立验收，通过后按授权方式集成',
        };
    }
  }

  window.GoalImpact = { describe };
})();
