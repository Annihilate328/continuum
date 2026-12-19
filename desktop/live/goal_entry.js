(function () {
  "use strict";

  const goalLimit = 1200;
  const entities = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  };
  const messages = {
    idle: "选择项目并描述目标，即可查看建议范围。",
    checking: "正在核对目标和项目范围。",
    ready: "请核对本次修改范围。",
    blocked: "请补充目标细节，或选择更相关的项目。",
    sending: "正在提交本次执行请求。",
  };

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (character) => entities[character]);
  }

  function render({ projects, selected, goal = "" } = {}) {
    const projectList = Array.isArray(projects) ? projects : [];
    const hasProjects = projectList.length > 0;
    const disabled = hasProjects ? "" : " disabled";
    const hasSelection = projectList.some(({ id }) => id === selected);
    const placeholder = hasProjects ? "请选择项目" : "暂无项目";
    const options = projectList.map(({ id, name }) =>
      `<option value="${escapeHtml(id)}"${id === selected ? " selected" : ""}>${escapeHtml(name)}</option>`
    ).join("");
    const draft = goal.replace(/\r\n?/g, "\n")
      .slice(0, goalLimit).replace(/[\uD800-\uDBFF]$/, "");

    // HTML parsing consumes the first newline after a textarea start tag.
    return `<section class="goal-entry" aria-label="目标输入">
  <div class="goal-entry-projects">
    <div class="goal-entry-project-field">
      <label for="goal-project">下达项目</label>
      <select id="goal-project"${disabled}>
        <option value="" disabled${hasSelection ? "" : " selected"}>${placeholder}</option>
        ${options}
      </select>
    </div>
    <button id="goal-create" type="button">添加已有文件夹</button>
  </div>
  <div>
    <label for="goal-input">你想完成什么？</label>
    <textarea id="goal-input" maxlength="${goalLimit}" rows="3"${disabled}>\n${escapeHtml(draft)}</textarea>
  </div>
  <div id="goal-preview" aria-live="polite"></div>
  <button id="goal-run" type="button" disabled>自动执行</button>
</section>`;
  }

  function pathList(paths) {
    return `<ul class="goal-entry-list">${paths.map((path) =>
      `<li><code>${escapeHtml(path)}</code></li>`
    ).join("")}</ul>`;
  }

  function readyScope(targets, inputs, rounds) {
    return `<div class="goal-entry-scope">
  <div class="goal-entry-branches">
    <div><strong>分支 A 修改的文件</strong>${pathList(targets.a)}</div>
    <div><strong>分支 B 修改的文件</strong>${pathList(targets.b)}</div>
  </div>
  <details class="goal-entry-inputs">
    <summary>只读输入</summary>
    ${inputs.length ? pathList(inputs) : '<p>本次没有只读输入。</p>'}
  </details>
  <p>点击「自动执行」后，工作成果会接受独立验收。验收通过后自动写回本机并结案，最多返工 ${escapeHtml(rounds)} 次。</p>
</div>`;
  }

  function preview({ state = "idle", message, suggestions = [], targets, inputs = [], rounds } = {}) {
    if (!Object.hasOwn(messages, state)) return "";

    if (state === "ready" && (!Array.isArray(targets?.a) || !targets.a.length ||
        !Array.isArray(targets?.b) || !targets.b.length || !Number.isSafeInteger(rounds) || rounds < 0)) {
      return '<p class="goal-entry-status">执行范围或返工次数不完整，请重新核对目标。</p>';
    }

    const status = message?.trim() || messages[state];
    const tips = suggestions.map((suggestion) => suggestion.trim())
      .filter((suggestion) => suggestion && suggestion !== status);
    const tipList = tips.length ? `<ul class="goal-entry-list">${tips.map((tip) =>
      `<li>${escapeHtml(tip)}</li>`
    ).join("")}</ul>` : "";

    return `<p class="goal-entry-status">${escapeHtml(status)}</p>${tipList}${
      state === "ready" ? readyScope(targets, inputs, rounds) : ""
    }`;
  }

  window.GoalEntry = { render, preview };
}());
