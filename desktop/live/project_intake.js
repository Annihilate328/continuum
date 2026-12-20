(() => {
  const textEntities = {
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  };

  function escapeText(value) {
    return String(value ?? '').replace(/[&<>"']/g, (character) => textEntities[character]);
  }

  function render() {
    return `<div class="project-intake">
  <p id="intake-path-help">选择本机已有的文件夹，或粘贴完整路径。项目还没有文件夹？请先在文件资源管理器里创建，再回来选择。</p>
  <button id="intake-pick" type="button">选择文件夹</button>
  <label for="intake-root">文件夹路径
    <input id="intake-root" type="text" name="root" required aria-describedby="intake-path-help">
  </label>
  <div id="intake-result" aria-live="polite"></div>
  <details>
    <summary>修改自动生成的名称和编号（可选）</summary>
    <div class="intake-fields">
      <label for="intake-name">项目名称
        <input id="intake-name" type="text" name="name" maxlength="80">
      </label>
      <label for="intake-project-id">项目编号
        <input id="intake-project-id" type="text" name="project_id" maxlength="80">
      </label>
    </div>
  </details>
  <p>添加项目只关联文件夹，文件留在原处。执行任务需要另行授权。</p>
</div>`;
  }

  function summary({ state, name, projectId, root, message }) {
    switch (state) {
      case 'ready':
        return `<dl>
  <dt>项目名称</dt><dd>${escapeText(name)}</dd>
  <dt>自动编号</dt><dd>${escapeText(projectId)}</dd>
</dl>`;
      case 'duplicate':
        return `<p>已登记为 <strong>${escapeText(name)}</strong></p>
<code>${escapeText(root)}</code>
<p>可以直接打开已有项目。</p>`;
      case 'invalid':
        return `<p class="intake-error">${escapeText(message)}</p>`;
      case 'picking':
        return '<p>正在选择文件夹…</p>';
      case 'empty':
      default:
        return '';
    }
  }

  window.ProjectIntake = { render, summary };
})();
