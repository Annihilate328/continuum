(() => {
  "use strict";

  const kindLabels = new Map([
    ["permission", "宿主权限待本人处理"],
    ["receipt", "外部回执待登记"],
    ["plan", "分工待确认"],
    ["revision", "需返工"],
    ["review", "独立验收待核对"],
    ["close", "待结案"],
    ["blocked", "执行受阻"],
  ]);

  const entities = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
    "\r": "&#13;",
  };

  function escapeHtml(text) {
    return text.replace(/[&<>"'\r]/g, (character) => entities[character]);
  }

  function renderItem({ key, project, task, title, detail, action, kind }) {
    const kindClass = kind === "blocked" ? "inbox-kind inbox-kind-urgent" : "inbox-kind";

    return `<button type="button" class="inbox-item" data-home-key="${escapeHtml(key)}">
      <span class="${kindClass}">${kindLabels.get(kind)}</span>
      <span class="inbox-location">${escapeHtml(project)} · ${escapeHtml(task)}</span>
      <span class="inbox-description"><strong>${escapeHtml(title)}</strong> <span class="inbox-detail">${escapeHtml(detail)}</span></span>
      <span class="inbox-action">${escapeHtml(action)}</span>
    </button>`;
  }

  function render(items) {
    if (items.length === 0) return "";

    const visibleCount = 3;
    const visible = items.slice(0, visibleCount).map(renderItem).join("");
    const remaining = items.slice(visibleCount);
    const more = remaining.length === 0 ? "" : `<details class="inbox-more" data-log="more-home-actions">
      <summary>其余 ${remaining.length} 项</summary>
      <div class="inbox-list">${remaining.map(renderItem).join("")}</div>
    </details>`;

    return `<section class="action-inbox" aria-labelledby="action-inbox-title">
      <h2 class="inbox-heading" id="action-inbox-title">待我处理 <span class="inbox-count">${items.length} 项</span></h2>
      <div class="inbox-list">${visible}</div>
      ${more}
    </section>`;
  }

  window.ActionInbox = { render };
})();
