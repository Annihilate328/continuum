(function () {
  "use strict";

  const titles = {
    __proto__: null,
    portable: "解压、启动与重开",
    intake: "添加文件夹与首个目标",
    entry: "已有项目下达入口",
    incremental: "断线重连与回执",
    results: "找回成果",
    journey: "实际任务全程",
    target: "下达项目",
    intent: "目标建议",
    offline: "离线待办",
    small: "窄屏操作",
    keyboard: "键盘操作",
    expiry: "草稿到期",
    budget: "首页加载量",
    versions: "版本备份",
    sync: "用量与审批同步",
    lazy: "按需读取详情",
    zoom: "桌面放大",
    lookup: "分工检索",
    pagination: "历史分页",
    archive: "历史完整性",
    testAgent: "测试 Agent",
    integration: "分支集成",
    source: "源码与程序包",
    functional: "功能实测",
  };

  window.JourneyNames = {
    label(key) {
      return typeof key === "string" ? (titles[key] ?? "") : "";
    },
  };
})();
