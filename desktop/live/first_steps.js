(function () {
  'use strict';

  function render(stage, name) {
    let step = 1;
    let title;

    switch (stage) {
      case 'empty':
        title = '添加已有文件夹';
        break;
      case 'folder':
        title = '核对文件夹和项目名';
        break;
      case 'goal': {
        if (typeof name !== 'string' || !name.trim()) {
          return '';
        }

        const escapedName = name
          .replace(/&/g, '&amp;')
          .replace(/</g, '&lt;')
          .replace(/>/g, '&gt;')
          .replace(/"/g, '&quot;')
          .replace(/'/g, '&#39;');
        step = 2;
        title = `给「${escapedName}」写下第一个目标`;
        break;
      }
      default:
        return '';
    }

    return `<div class="first-progress"><small>第 ${step} 步，共 2 步</small><strong>${title}</strong></div>`;
  }

  window.FirstSteps = { render };
}());
