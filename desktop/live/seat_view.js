(function () {
  "use strict";

  const stageLabels = {
    plan: "规划",
    a: "开发分支 A",
    b: "开发分支 B",
    c: "开发分支 C",
    d: "开发分支 D",
    review: "验收",
  };
  const priorityLabels = ["低", "普通", "高"];
  const htmlEntities = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  };

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, character => htmlEntities[character]);
  }

  function formatWait(waitUs) {
    if (waitUs < 1000) return `${waitUs} 微秒`;
    if (waitUs < 1000000) return `${waitUs / 1000} 毫秒`;
    return `${waitUs / 1000000} 秒`;
  }

  function renderAdmission(admission) {
    const { occupied, seatLimit, waitUs, level, effective, promoted,
      parentCount, firstSeatPriority } = admission;
    const originalPriority = escapeHtml(priorityLabels[level]);
    const effectivePriority = escapeHtml(priorityLabels[effective]);
    const promotion = promoted ? "已晋级" : "未晋级";
    const firstSeat = firstSeatPriority === true
      ? "<p>本主任务优先分得首个执行位。</p>"
      : "";

    return `<p>已放行。放行前已占用 ${escapeHtml(occupied)} 个执行位，当时上限为 ${escapeHtml(seatLimit)} 个。</p>` +
      `<p>等待时长为 ${escapeHtml(formatWait(waitUs))}。原始优先级为${originalPriority}，生效优先级为${effectivePriority}（${escapeHtml(promotion)}）。</p>` +
      `<p>同场竞争的主任务共 ${escapeHtml(parentCount)} 个（含本主任务）。</p>` + firstSeat;
  }

  function renderEntry(entry) {
    const { seq, node, status, reason, admission } = entry;
    let detail;
    switch (status) {
      case "waiting":
        detail = reason?.trim()
          ? `<p>排队中。排队原因：${escapeHtml(reason)}</p>`
          : "<p>排队中，排队原因待核对。</p>";
        break;
      case "cancelled":
        detail = "<p>已取消。</p>";
        break;
      case "admitted":
        detail = renderAdmission(admission);
        break;
      default:
        detail = "<p>放行记录待核对。</p>";
        break;
    }

    const heading = `<strong>队号 ${escapeHtml(seq)} · ${escapeHtml(stageLabels[node])}</strong>`;
    return `<li class="seat-entry">${heading}${detail}</li>`;
  }

  function render(summary) {
    const { entries } = summary;
    const content = entries.length
      ? `<ol>${entries.map(renderEntry).join("")}</ol>`
      : "<p>暂无执行位记录。</p>";
    return `<div class="seat-log">${content}</div>`;
  }

  window.SeatView = { render };
})();
