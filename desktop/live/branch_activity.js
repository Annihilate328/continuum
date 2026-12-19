(() => {
  "use strict";

  const numberFormat = new Intl.NumberFormat();
  const shortTime = new Intl.DateTimeFormat(undefined, {
    month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
  const fullTime = new Intl.DateTimeFormat(undefined, {
    year: "numeric", month: "numeric", day: "numeric",
    hour: "2-digit", minute: "2-digit", second: "2-digit", timeZoneName: "short",
  });
  const entities = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

  function escapeHtml(text) {
    return text.replace(/[&<>"']/g, (character) => entities[character]);
  }

  function count(value) {
    return Number.isSafeInteger(value) && value >= 0 ? Math.max(0, value) : null;
  }

  function parseTime(value) {
    const timestamp = typeof value === "string" ? Date.parse(value) : NaN;
    return Number.isFinite(timestamp) ? new Date(timestamp) : null;
  }

  function meterColumn(label, value, unavailable) {
    const display = value === null ? unavailable : numberFormat.format(value);
    return `<span>${label} <strong>${escapeHtml(display)}</strong></span>`;
  }

  function renderMeter(view, attempts) {
    if (attempts === null) return '<span class="activity-details">计量未知</span>';
    if (attempts === 0) return '<span class="activity-details">未启动</span>';

    const used = count(view.used);
    const cached = count(view.cached);
    const missing = count(view.missing);
    const hasUsage = used !== null || cached !== null;
    const unavailable = view.live && !view.offline ? "待回报" : "未知";
    const details = [];
    if (missing > 0 || view.partial || (hasUsage && (used === null || cached === null))) {
      details.push("已知小计");
    } else if (attempts > 1) {
      details.push(`${numberFormat.format(attempts)} 次合计`);
    }
    if (missing > 0) details.push(`缺 ${numberFormat.format(missing)} 个历史回合计量`);
    if (view.partial) {
      details.push(`当前回合仅有快照，最终用量${unavailable}`);
    } else if (view.live && !view.offline) {
      details.push(hasUsage ? "实时更新" : "实时计量待回报");
    }

    const summary = details.length
      ? `<span class="activity-details">${escapeHtml(details.join(" · "))}</span>`
      : "";
    const columns = [
      meterColumn("非缓存 token", used, unavailable),
      meterColumn("缓存 token", cached, unavailable),
    ];
    return `${summary} <span class="activity-meter">${columns.join(" ")}</span>`;
  }

  function render(view) {
    const attempts = count(view.attempts);
    const activity = typeof view.activity === "string" ? view.activity.trim() : "";
    const at = parseTime(view.at);
    const meterAt = attempts > 0 ? parseTime(view.meterAt) : null;
    const title = [];
    if (at) title.push(`最近进度 ${fullTime.format(at)}`);
    if (meterAt) title.push(`最近计量 ${fullTime.format(meterAt)}`);
    const tooltip = title.length ? ` title="${escapeHtml(title.join("\n"))}"` : "";
    const recent = at
      ? `<span>最近 <time datetime="${at.toISOString()}">${escapeHtml(shortTime.format(at))}</time></span>`
      : "<span>进度时间未知</span>";
    const offline = view.offline ? " <span>离线记录</span>" : "";

    return `<span class="branch-activity"${tooltip}>
      <span class="activity-text">${escapeHtml(activity || "暂无进度回报")}</span>
      <span class="activity-meta">${recent}${offline}</span>
      ${renderMeter(view, attempts)}
    </span>`;
  }

  window.BranchActivity = { render };
})();
