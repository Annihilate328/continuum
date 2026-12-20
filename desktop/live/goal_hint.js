(function () {
  "use strict";

  const readOnly = /只读|不要修改|仅检查|不改动|(?:^|[^a-z0-9_])read-only(?=$|[^a-z0-9_])/i;
  const write = /开发|修改|修复|实现|增加|新增|完善|更新|改进|重构|编写|(?:^|[^a-z0-9_])(?:implement|fix|write|update|edit|modify|refactor)(?=$|[^a-z0-9_])/i;
  const read = /审阅|分析|检查|核对|评估|走查|查看|体验|列出|优化方向|(?:^|[^a-z0-9_])(?:review|inspect|assess|audit)(?=$|[^a-z0-9_])/i;

  function classify(goal) {
    if (typeof goal !== "string") return "";
    if (readOnly.test(goal)) return "read";
    if (write.test(goal)) return "write";
    if (read.test(goal)) return "read";
    return "";
  }

  window.GoalHint = { classify };
})();
