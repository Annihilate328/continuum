(function () {
  'use strict';

  function scoreRecord(record, terms) {
    const task = record.task.toLowerCase();
    const title = record.title.toLowerCase();
    const summary = record.summary.toLowerCase();
    const limits = record.limits.toLowerCase();
    const files = record.files.map((path) => path.toLowerCase());
    let score = 0;

    for (const term of terms) {
      if (task === term) {
        score += 6;
      } else if (task.includes(term) || title.includes(term)) {
        score += 4;
      } else if (files.some((path) => path.includes(term))) {
        score += 3;
      } else if (summary.includes(term) || limits.includes(term)) {
        score += 1;
      } else {
        return null;
      }
    }

    return score;
  }

  function rank(records, query) {
    const terms = new Set(query.toLowerCase().match(/\S+/g) ?? []);
    const matches = [];

    for (const record of records) {
      const score = terms.size === 0 ? 0 : scoreRecord(record, terms);
      if (score !== null) {
        matches.push({ event: record.event, pending: record.pending, score });
      }
    }

    matches.sort((a, b) => b.score - a.score || b.pending - a.pending || b.event - a.event);
    return matches.map(({ event }) => event);
  }

  window.MemoryIndex = { rank };
}());
