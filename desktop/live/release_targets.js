(function () {
  "use strict";

  const statuses = new Set([
    "verified", "included", "sending", "failed", "changed", "pending",
  ]);

  function summarize(targets, rows, sha, ref) {
    const latestByPin = new Map();
    for (const row of rows) {
      if (row.retired !== false || row.ref !== ref || row.sha !== sha) {
        continue;
      }

      const pin = row.target.pin;
      const latest = latestByPin.get(pin);
      if (latest === undefined || row.id > latest.id) {
        latestByPin.set(pin, row);
      }
    }

    const items = [];
    let verified = 0;
    for (const target of targets) {
      if (target.local !== false) {
        continue;
      }

      const pin = target.pin;
      const latest = latestByPin.get(pin);
      const id = latest === undefined ? null : latest.id;
      let status = "unchecked";
      if (latest !== undefined) {
        status = statuses.has(latest.status) ? latest.status : "pending";
      }
      if (status === "verified" || status === "included") {
        verified += 1;
      }
      items.push({ pin, id, status });
    }

    return { items, verified, total: items.length };
  }

  window.ReleaseTargets = { summarize };
})();
