(function () {
  "use strict";

  function addUsage(total, value) {
    if (total === null || value === null) {
      return null;
    }

    const sum = total + value;
    return Number.isSafeInteger(sum) ? sum : null;
  }

  function collect(keys, jobs) {
    const rows = keys.map((key) => ({
      key,
      attempts: 0,
      status: "pending",
      used: null,
      cached: null,
    }));
    const rowsByKey = new Map(rows.map((row) => [row.key, row]));

    for (const job of jobs) {
      const row = rowsByKey.get(job.node);
      if (row === undefined) {
        continue;
      }

      if (row.attempts === 0) {
        row.used = 0;
        row.cached = 0;
      }
      row.attempts += 1;
      row.status = job.status;
      row.used = addUsage(row.used, job.used);
      row.cached = addUsage(row.cached, job.cached);
    }

    return rows;
  }

  window.DeliveryRuns = { collect };
})();
