(function () {
  "use strict";

  function emptyUsage() {
    return { input: 0, output: 0, used: 0, cached: 0 };
  }

  function emptySummary() {
    return {
      count: 0,
      missing: 0,
      known: emptyUsage(),
      partial: emptyUsage(),
      partialCount: 0,
    };
  }

  function isComplete(usage) {
    if (!usage || typeof usage !== "object") {
      return false;
    }

    const { input, output, used, cached } = usage;
    return [input, output, used, cached].every(
      (value) => Number.isSafeInteger(value) && value >= 0,
    ) && used === input + output;
  }

  function addUsage(total, usage) {
    total.input += usage.input;
    total.output += usage.output;
    total.used += usage.used;
    total.cached += usage.cached;
  }

  function sum(rows) {
    const result = {
      host: emptySummary(),
      native: emptySummary(),
      manual: emptySummary(),
      all: emptySummary(),
    };

    for (const row of rows) {
      const { origin } = row;
      if (origin !== "host" && origin !== "native" && origin !== "manual") {
        continue;
      }

      const hasFinal = isComplete(row);
      const partial = hasFinal ? null : row.partial;
      const hasPartial = isComplete(partial);

      for (const summary of [result[origin], result.all]) {
        summary.count += 1;
        if (hasFinal) {
          addUsage(summary.known, row);
        } else {
          summary.missing += 1;
          if (hasPartial) {
            addUsage(summary.partial, partial);
            summary.partialCount += 1;
          }
        }
      }
    }

    return result;
  }

  window.UsageSplit = { sum };
})();
