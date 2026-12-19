(() => {
  "use strict";

  const entities = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  };

  function hasValue(value) {
    return value !== null && value.trim() !== "";
  }

  function display(value) {
    if (value === null) return "缺失";
    if (!hasValue(value)) return "空值";
    return value.replace(/[&<>"']/g, (character) => entities[character]);
  }

  function branchLabel(key) {
    return display(key?.toUpperCase() ?? null);
  }

  function repeated(count) {
    return count > 1 ? ` <small>重复（${count} 条）</small>` : "";
  }

  function renderRecords(records, format) {
    if (!records.length) return "缺少记录";
    return records.map(format).join("、") + repeated(records.length);
  }

  function renderVerdict({ verdict }) {
    if (verdict === "pass") return "通过";
    if (verdict === "fail") return "未通过";
    return display(verdict);
  }

  function renderDependencies(depends) {
    if (depends === null) return "缺少记录";
    if (!depends.length) return "可直接开始";
    const labels = depends.map(branchLabel).join("、");
    const keys = depends.filter(hasValue);
    return keys.length === new Set(keys).size ? labels : `${labels} <small>含重复前置</small>`;
  }

  function renderFile(path, key, manifest, assignedPaths) {
    const checks = hasValue(path)
      ? (manifest.checks ?? []).filter((entry) => entry.path === path)
      : [];
    const versions = hasValue(path)
      ? (manifest.written ?? []).filter((entry) => entry.path === path)
      : [];
    const assignments = hasValue(path) ? assignedPaths.filter((assigned) => assigned === path).length : 0;
    const assignmentNote = assignments > 1 ? ` <small>重复分配（${assignments} 处）</small>` : "";
    const types = renderRecords(checks, ({ branch, check }) => {
      const type = display(check);
      if (hasValue(branch) && branch === key) return type;
      const difference = hasValue(branch) && hasValue(key) ? "，与本分支不符" : "";
      return `${type}（归属：${branchLabel(branch)}${difference}）`;
    });
    const hashes = renderRecords(versions, ({ after }) => `<code>${display(after)}</code>`);

    return `<li><code>${display(path)}</code>${assignmentNote}
      <small>预设检查：${types}</small>
      <details><summary>写回 SHA-256</summary><p>${hashes}</p></details>
    </li>`;
  }

  function renderBranch(row, manifest, assignedPaths) {
    const { key, title, model, depends, files } = row;
    const reviews = hasValue(key) ? (manifest.reviews ?? []).filter((entry) => entry.branch === key) : [];
    const branchCount = hasValue(key) ? manifest.rows.filter((entry) => entry.key === key).length : 0;
    const fileList = files?.length
      ? `<ul>${files.map((path) => renderFile(path, key, manifest, assignedPaths)).join("")}</ul>`
      : `<p>${files === null ? "缺少负责文件记录" : "无负责文件"}</p>`;

    return `<section>
      <p><strong>${branchLabel(key)} · ${display(title)}</strong>${repeated(branchCount)}
        <span>模型：${display(model)} · High</span></p>
      <p><span>前置：${renderDependencies(depends)}</span>
        <span>独立验收：${renderRecords(reviews, renderVerdict)}</span></p>
      ${fileList}
    </section>`;
  }

  function render(manifest) {
    const { rows } = manifest;
    if (rows === null) return '<div class="team-report"><p>缺少分支记录</p></div>';
    if (!rows.length) return '<div class="team-report"><p>无分支记录</p></div>';

    const assignedPaths = rows.flatMap(({ files }) => files ?? []);
    const branches = rows.map((row) => renderBranch(row, manifest, assignedPaths)).join("");
    return `<div class="team-report">${branches}</div>`;
  }

  window.TeamReport = { render };
})();
