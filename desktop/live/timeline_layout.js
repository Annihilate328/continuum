(function () {
  "use strict";

  function build(steps) {
    const stepsById = new Map(steps.map((step) => [step.id, step]));
    const scheduleById = new Map();

    function schedule(id) {
      if (scheduleById.has(id)) return scheduleById.get(id);
      const step = stepsById.get(id);
      if (!step) return null;

      // A revisit while evaluating a step detects a cycle. Blocked steps keep null.
      scheduleById.set(id, null);
      let start = 0;
      for (const dependencyId of step.depends) {
        const dependency = schedule(dependencyId);
        if (!dependency) return null;
        start = Math.max(start, dependency.end);
      }

      const row = { id, start, end: start + step.days };
      scheduleById.set(id, row);
      return row;
    }

    let duration = 0;
    const rows = [];
    const unresolved = [];
    for (const { id } of steps) {
      const row = schedule(id);
      if (row) {
        rows.push(row);
        duration = Math.max(duration, row.end);
      } else {
        unresolved.push(id);
      }
    }

    const pending = rows.filter(({ end }) => end === duration);
    const criticalIds = new Set();
    while (pending.length) {
      const row = pending.pop();
      if (criticalIds.has(row.id)) continue;
      criticalIds.add(row.id);
      for (const dependencyId of stepsById.get(row.id).depends) {
        const dependency = scheduleById.get(dependencyId);
        if (dependency.end === row.start) pending.push(dependency);
      }
    }

    const critical = rows.filter(({ id }) => criticalIds.has(id)).map(({ id }) => id);
    return { duration, rows, critical, unresolved };
  }

  window.TimelineLayout = { build };
})();
