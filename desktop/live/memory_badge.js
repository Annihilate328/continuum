(function () {
  "use strict";

  function describe(state) {
    switch (state) {
      case "conflict":
        return {
          label: "来源冲突",
          tip: "同批引用中的同一文件版本有冲突，请保留一个版本并核对。",
        };
      case "unknown":
        return {
          label: "无法核对",
          tip: "无法读取当前交付文件，请复核原件。",
        };
      case "stale":
        return {
          label: "文件已变更",
          tip: "交付后文件已变更，请核对新版本。",
        };
      case "current":
        return {
          label: "与验收一致",
          tip: "此次所查分支的交付文件与验收时一致，仅供规划参考，不增加权限。",
        };
      case "unchecked":
      default:
        return {
          label: "尚未核对",
          tip: "尚未核对本机文件。",
        };
    }
  }

  window.MemoryBadge = { describe };
}());
