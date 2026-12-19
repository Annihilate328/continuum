(function () {
  "use strict";

  function select(rows, project, ids) {
    const taskIds = new Set(ids);
    const latest = new Map();

    for (const row of rows) {
      if (row.project_id !== project || !taskIds.has(row.task_id)) {
        continue;
      }

      const key = JSON.stringify([row.project_id, row.task_id, row.origin, row.agent]);
      // Reinsert so Map iteration follows each key's last occurrence.
      latest.delete(key);
      latest.set(key, row);
    }

    const selected = Array.from(latest.values());
    let missing = 0;
    let used = null;
    let cached = null;
    let input = null;
    let output = null;

    for (const row of selected) {
      if (!Number.isSafeInteger(row.used) || !Number.isSafeInteger(row.cached) ||
          !Number.isSafeInteger(row.input) || !Number.isSafeInteger(row.output)) {
        missing += 1;
        continue;
      }

      used = (used ?? 0) + row.used;
      cached = (cached ?? 0) + row.cached;
      input = (input ?? 0) + row.input;
      output = (output ?? 0) + row.output;
    }

    return { rows: selected, missing, used, cached, input, output };
  }

  window.TaskCost = { select };
})();
