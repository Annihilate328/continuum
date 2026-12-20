(function () {
  "use strict";

  const adviceByState = new Map([
    ["unknown", ["回合结果待核实", "请先核对宿主回执，禁止重发回合。"]],
    ["active", ["有回合在途", "请等待在途回合自然结束，再复核重启条件。"]],
    ["approvals", ["有审批待处理", "请由本人逐项处理待办审批，再复核重启条件。"]],
    ["writes", ["写入或接管进行中", "请先回读相关记录，确认写入或接管结果后再评估重启。"]],
    ["refused", ["检查点受阻", "请先核对原授权与相关文件，确认受阻原因。"]],
    ["manual", ["有任务需人工接续", "请根据已有进度人工接续未选择自动续跑的任务。"]],
    ["waiting", ["有任务待准备检查点", "请逐个将未完成任务停在可用检查点，再复核重启条件。"]],
    ["checkpoint", ["任务均已停在检查点", "从检查点启动前，请逐项复核原授权与相关文件。"]],
    ["idle", ["无在途工作", "当前无需自动恢复。"]],
  ]);
  const fallback = ["重启状态待确认", "请先核对宿主回执和未结工作，确认前暂停重启且不要重发。"];

  window.RestartAdvice = {
    describe(state) {
      const [title, action] = adviceByState.get(state) ?? fallback;
      return { title, action };
    },
  };
}());
