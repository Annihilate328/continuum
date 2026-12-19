(function () {
  "use strict";

  function describe(v) {
    if (v.trouble) {
      return {
        code: "check",
        label: "执行待核对",
        hint: "请先核对原回执，勿重复派发。",
      };
    }
    if (v.active) {
      return {
        code: "pending",
        label: "执行或排队中",
        hint: "请查看分工与执行，了解当前进度。",
      };
    }
    if (v.turns > 0) {
      return {
        code: "turns",
        label: "已有宿主回合",
        hint: "请在回合结束后核对成果。",
      };
    }
    if (v.requests > 0) {
      return {
        code: "request",
        label: "未确认回合",
        hint: "请核对原请求，勿重发。",
      };
    }
    if (v.native > 0) {
      return {
        code: "recorded",
        label: "已登记分工",
        hint: "请查看主控登记的分工回执。",
      };
    }
    if (v.enabled) {
      return {
        code: "manual",
        label: "未派发",
        hint: "当前仅登记，若需执行可先预览任务。",
      };
    }
    return {
      code: "offline",
      label: "未接入执行 · 未派发",
      hint: "可继续记录，需执行时请先申请项目接入。",
    };
  }

  window.RecordState = { describe };
})();
