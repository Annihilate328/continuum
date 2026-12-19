(function () {
  'use strict';

  function formatCount(count) {
    if (count === null) {
      return '未知';
    }
    return String(count).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  function build(rows) {
    const summaries = rows.map(({ key, depends, used, cached, missing }) => {
      const prefix = missing > 0 ? '已知小计 · ' : '';
      return {
        key,
        before: depends.slice(),
        after: [],
        tokens: `${prefix}${formatCount(used)} token · 缓存 ${formatCount(cached)}`,
        depth: 0,
      };
    });
    const byKey = new Map(summaries.map(summary => [summary.key, summary]));
    const remaining = new Map();
    const ready = [];

    for (const summary of summaries) {
      remaining.set(summary.key, summary.before.length);
      if (summary.before.length === 0) {
        ready.push(summary);
      }
      for (const upstreamKey of summary.before) {
        byKey.get(upstreamKey).after.push(summary.key);
      }
    }

    for (let index = 0; index < ready.length; index += 1) {
      const upstream = ready[index];
      for (const downstreamKey of upstream.after) {
        const downstream = byKey.get(downstreamKey);
        downstream.depth = Math.max(downstream.depth, upstream.depth + 1);
        const pending = remaining.get(downstreamKey) - 1;
        remaining.set(downstreamKey, pending);
        if (pending === 0) {
          ready.push(downstream);
        }
      }
    }

    return summaries;
  }

  window.BranchSummary = { build };
}());
