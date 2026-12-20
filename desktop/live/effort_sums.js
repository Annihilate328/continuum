(function () {
  "use strict";

  function isTokenCount(value) {
    return Number.isSafeInteger(value) && value >= 0;
  }

  function sum(rows) {
    const count = rows.length;
    let complete = 0;
    let partial = 0;
    let input = 0;
    let output = 0;
    let cached = 0;

    for (const row of rows) {
      const cost = row?.cost;
      if (cost == null || typeof cost !== "object") {
        continue;
      }

      const { input: rowInput, output: rowOutput, cached: rowCached, partial: rowPartial } = cost;
      if (
        !isTokenCount(rowInput) ||
        !isTokenCount(rowOutput) ||
        !isTokenCount(rowCached) ||
        typeof rowPartial !== "boolean"
      ) {
        continue;
      }

      if (rowPartial) {
        partial += 1;
      } else {
        complete += 1;
      }
      input += rowInput;
      output += rowOutput;
      cached += rowCached;
    }

    const measured = complete + partial > 0;
    return {
      count,
      complete,
      partial,
      missing: count - complete - partial,
      input: measured ? input : null,
      output: measured ? output : null,
      used: measured ? input + output : null,
      cached: measured ? cached : null,
    };
  }

  window.EffortSums = { sum };
})();
