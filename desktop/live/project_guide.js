(() => {
  const messages = new Map([
    ['empty', '先选择本机已有的文件夹，添加为项目。'],
    ['registered', '项目已添加，尚未开通执行。打开项目后进入任务列表。'],
    ['paused', '项目已暂停。打开项目后仍可查看任务。'],
    ['manual', '打开项目，在任务列表中选择任务并手动执行。'],
    ['ready', '打开项目查看任务。只有符合运行条件的任务才可在可用范围内自动执行。'],
  ]);
  const actions = ['project', 'new', 'project.toggle', 'desk.launch', 'goal.focus'];
  const entities = {
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  };

  function render({ state, action, label }) {
    const message = messages.get(state) ?? '打开项目，进入任务列表查看执行状态。';
    let button = '';
    if (actions.includes(action) && typeof label === 'string' && label.trim()) {
      const text = label.replace(/[&<>"']/g, character => entities[character]);
      button = `<button type="button" data-guide-action="${action}">${text}</button>`;
    }
    return `<div class="project-guide"><p>${message}</p>${button}</div>`;
  }

  window.ProjectGuide = { render };
})();
