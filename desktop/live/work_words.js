(function () {
  'use strict';

  function normalizeNames(names) {
    const normalized = new Set();
    if (Array.isArray(names)) {
      for (const name of names) {
        if (typeof name === 'string') {
          const trimmed = name.trim();
          if (trimmed) {
            normalized.add(trimmed);
          }
        }
      }
    }
    return Array.from(normalized);
  }

  function waits(names) {
    const group = normalizeNames(names);
    return group.length ? `等${group.join('、')}交回` : '可直接开始';
  }

  function sequence(levels) {
    if (!Array.isArray(levels)) {
      return '';
    }

    const groups = [];
    for (const level of levels) {
      const group = normalizeNames(level);
      if (group.length) {
        const names = group.join('、');
        groups.push(group.length > 1 ? `${names}可并行` : names);
      }
    }
    return groups.join(' → ');
  }

  window.WorkWords = { waits, sequence };
})();
