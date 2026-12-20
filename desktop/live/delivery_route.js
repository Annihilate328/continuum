(function () {
  "use strict";

  function resolveStage(rows, gate, snapshot) {
    if (gate.delivered) {
      return "delivered";
    }
    if (snapshot.blocked === true) {
      return "blocked";
    }
    if (gate.passed) {
      return "integrating";
    }
    if (rows.every((row) => row.attempts === 0)) {
      return "planning";
    }
    if (rows.some((row) => row.status !== "completed")) {
      return "developing";
    }
    return "reviewing";
  }

  function build(keys, jobs, snapshot) {
    const rows = window.DeliveryRuns.collect(keys, jobs);
    const gate = window.DeliveryGate.inspect(keys, snapshot);
    return { rows, gate, stage: resolveStage(rows, gate, snapshot) };
  }

  window.DeliveryRoute = { build };
})();
