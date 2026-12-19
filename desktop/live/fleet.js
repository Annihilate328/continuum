(() => {
  "use strict";

  const entities = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  };

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (character) => entities[character]);
  }

  function stateLabel(state) {
    switch (state) {
      case "waiting": return "等待派发";
      case "queued": return "已排队（已占位）";
      case "starting": return "启动中";
      case "running": return "运行中";
      case "unknown":
      default: return "状态未知（仍占位）";
    }
  }

  function renderRow(row, projectParam) {
    const href = `#task?p=${projectParam}&t=${encodeURIComponent(row.task)}`;
    const title = row.title ? ` · ${escapeHtml(row.title)}` : "";
    const sequence = row.seq == null ? "" : `<span>序号 ${escapeHtml(row.seq)}</span>`;
    const reason = row.reason ? `<span class="fleet-reason">原因 ${escapeHtml(row.reason)}</span>` : "";
    return `<li>
      <a href="${escapeHtml(href)}">${escapeHtml(row.task)}${title}</a>
      <span>模型 ${escapeHtml(row.model)}</span>
      <span>${stateLabel(row.state)}</span>
      ${sequence}
      ${reason}
      <span>本地更新 ${escapeHtml(row.at)}</span>
    </li>`;
  }

  function renderProject(project) {
    const projectParam = encodeURIComponent(project.id);
    const href = `#project?p=${projectParam}`;
    const action = project.paused ? "恢复项目" : "暂停项目";
    const pause = project.paused ? '<p class="fleet-paused">项目已暂停，仅影响后续派发</p>' : "";
    return `<article class="fleet-project">
      <h3><a href="${escapeHtml(href)}">${escapeHtml(project.name)}</a></h3>
      <p class="fleet-stats">占位 ${escapeHtml(project.running)} / ${escapeHtml(project.limit)} · 等待 ${escapeHtml(project.waiting)} · 非缓存 token ${escapeHtml(project.used ?? "未知")} · 缓存 token ${escapeHtml(project.cached ?? "未知")}</p>
      ${pause}
      <button type="button" data-op="project.toggle" data-p="${escapeHtml(project.id)}">${action}</button>
      <ol class="fleet-list">${project.rows.map((row) => renderRow(row, projectParam)).join("")}</ol>
    </article>`;
  }

  function render(view) {
    return `<div class="fleet-grid">
      <p>全局占位 ${escapeHtml(view.running)} / ${escapeHtml(view.limit)} · 等待 ${escapeHtml(view.waiting)}</p>
      ${view.projects.map(renderProject).join("")}
    </div>`;
  }

  window.Fleet = { render };
})();
