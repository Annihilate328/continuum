(() => {
  'use strict';

  const branchKeys = ['a', 'b', 'c', 'd'];
  const htmlEntities = {
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  };

  function escapeText(value) {
    return String(value).replace(/[&<>"']/g, character => htmlEntities[character]);
  }

  function describeAttempt({ key, round, historical }) {
    return `分支 ${key.toUpperCase()} 第 ${round} 轮${historical ? '（历史）' : ''}`;
  }

  function render(f, k) {
    const nodes = Object.entries(f?.nodes ?? {});
    const executionBranches = nodes.filter(([key]) => branchKeys.includes(key));
    const showAll = k === 'plan' || k === 'review';
    if (executionBranches.length < 2 || (!showAll && !executionBranches.some(([key]) => key === k))) {
      return '';
    }

    // 规划和验收的请求也参与归属判重，同一分支内重复的请求同样有歧义。
    const attempts = new Map();
    for (const [key, node] of nodes) {
      if (!Array.isArray(node?.jobs)) continue;
      node.jobs.forEach((job, index, jobs) => {
        if (typeof job !== 'string') return;
        const round = index + 1;
        attempts.set(job, attempts.has(job) ? null : { key, round, historical: round < jobs.length });
      });
    }

    const items = [];
    const overlaps = Array.isArray(f.overlaps) ? f.overlaps : [];
    for (const overlap of overlaps) {
      if (!overlap) continue;
      const { first, second, host_s, observed_s } = overlap;
      const left = attempts.get(first);
      const right = attempts.get(second);
      if (!left || !right || left.key === right.key ||
          !branchKeys.includes(left.key) || !branchKeys.includes(right.key)) continue;
      if (!showAll && k !== left.key && k !== right.key) continue;
      if (!Number.isFinite(host_s) || host_s <= 0 ||
          !Number.isFinite(observed_s) || observed_s <= 0) continue;

      const pair = `${describeAttempt(left)} 与 ${describeAttempt(right)}`;
      items.push(`<li><strong>${escapeText(pair)}</strong>，` +
        `宿主重叠 ${escapeText(host_s)} 秒，回执重叠 ${escapeText(observed_s)} 秒。</li>`);
    }

    if (!items.length) {
      return '<section class="team-timing"><p>暂无可核实的并行重叠。</p></section>';
    }
    return '<section class="team-timing">' +
      `<p>已核实 <strong>${escapeText(items.length)}</strong> 条并行记录。</p>` +
      `<details><summary>并行明细</summary><ul>${items.join('')}</ul></details>` +
      '</section>';
  }

  window.TeamTiming = { render };
})();
