(function () {
  "use strict";

  function build(steps) {
    const total = steps.length;
    const completedIds = new Set();
    for (const step of steps) {
      if (step.status === "completed") {
        completedIds.add(step.id);
      }
    }

    const completed = completedIds.size;
    const percent = total === 0 ? null : Math.floor((completed * 100) / total);
    const rows = steps.slice().sort((a, b) => a.order - b.order).map((step) => {
      const { id, depends, status } = step;
      const waiting = depends.filter((dependencyId) => !completedIds.has(dependencyId));
      const ready = status === "open" && waiting.length === 0;
      return { id, waiting, ready, status };
    });
    const next = rows.find((row) => row.ready)?.id ?? null;

    return { total, completed, percent, next, rows };
  }

  window.PlanDigest = { build };
})();
