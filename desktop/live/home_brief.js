(function () {
  'use strict';

  const entities = {
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  };

  function escapeText(value) {
    if (typeof value !== 'string') {
      return '';
    }
    return value.trim().replace(/[&<>"']/g, (character) => entities[character]);
  }

  function summary(title, detail, label) {
    const heading = escapeText(title);
    if (!heading) {
      return '';
    }

    const state = escapeText(label);
    const description = escapeText(detail);
    let html = `<div class="brief-copy"><h3>${heading}</h3>`;
    if (state) {
      html += `<span class="brief-state">${state}</span>`;
    }
    if (description) {
      html += `<p>${description}</p>`;
    }
    return `${html}</div>`;
  }

  window.HomeBrief = { summary };
})();
