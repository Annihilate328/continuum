(function () {
  "use strict";

  const statesByPriority = [
    ["attention", "需要你处理"],
    ["blocked", "遇到阻碍"],
    ["active", "正在进行"],
    ["queued", "等待执行"],
    ["review", "等待验收"],
    ["delivered", "最近交付"],
    ["closed", "最近任务"],
  ];

  function priorityOf(state) {
    return statesByPriority.findIndex(([knownState]) => knownState === state);
  }

  function pick(states) {
    if (!Array.isArray(states)) {
      return -1;
    }

    let bestIndex = -1;
    let bestPriority = statesByPriority.length;
    for (let index = 0; index < states.length; index += 1) {
      if (!Object.prototype.hasOwnProperty.call(states, index)) {
        continue;
      }

      const priority = priorityOf(states[index]);
      if (priority >= 0 && priority < bestPriority) {
        bestIndex = index;
        bestPriority = priority;
        if (bestPriority === 0) {
          break;
        }
      }
    }
    return bestIndex;
  }

  function caption(state) {
    const priority = priorityOf(state);
    return priority < 0 ? "" : statesByPriority[priority][1];
  }

  window.HomePriority = { pick, caption };
})();
