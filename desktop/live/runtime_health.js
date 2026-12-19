(function () {
  "use strict";

  function summarize(items) {
    let passed = 0;
    let hasRequired = false;
    const blocking = [];
    const optional = [];
    const unknown = [];

    for (const { id, required, status } of items) {
      hasRequired = hasRequired || required;

      if (status === "ok") {
        passed += 1;
        continue;
      }

      if (required) {
        blocking.push(id);
      } else {
        optional.push(id);
      }
      if (status === "unknown") {
        unknown.push(id);
      }
    }

    let status = "ready";
    if (blocking.length > 0) {
      status = "blocked";
    } else if (!hasRequired) {
      status = "unknown";
    } else if (optional.length > 0) {
      status = "limited";
    }

    return { status, passed, blocking, optional, unknown };
  }

  window.RuntimeHealth = { summarize };
})();
