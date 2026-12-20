(function () {
  "use strict";

  // Without Unicode matching, \b delimits ASCII letters, digits, and underscores.
  const signals = [
    ["record", /仅记录|只记录|先记下/, /\brecord\s+only\b/i],
    ["read", /只读|仅检查|不修改|不要修改|不改动|不写回/, /\b(?:read-only|read\s+only|do\s+not\s+(?:edit|change))\b/i],
    ["write", /开发|修改|修复|实现|新增|增加|完善|重构|改进|更新|编写|写入|新建/, /\b(?:implement|fix|write|update|edit|modify|refactor|create|change)\b/i],
    ["read", /审阅|审查|检查|核对|分析|评估|体验|查看|优化方向|优化的方向/, /\b(?:review|inspect|assess|audit)\b/i],
    ["plan", /拆成计划|拆解计划|制定计划/, /\bmake\s+a\s+plan\b/i],
  ];

  function classify(value) {
    if (typeof value !== "string" || value.trim() === "") {
      return "unknown";
    }

    for (const [signal, chinese, english] of signals) {
      if (chinese.test(value) || english.test(value)) {
        return signal;
      }
    }
    return "unknown";
  }

  window.IntentSignal = { classify };
})();
