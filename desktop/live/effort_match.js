(function () {
  "use strict";

  const comparableNodes = new Set(["a", "b", "c", "d", "review"]);

  function pairs(rows) {
    const groups = new Map();
    for (const row of rows) {
      const key = JSON.stringify([row.project, row.flow, row.node]);
      if (!groups.has(key)) {
        groups.set(key, []);
      }
      groups.get(key).push(row);
    }

    const matches = [];
    for (const group of groups.values()) {
      const { flow, node, model } = group[0];
      if (flow === "" || !comparableNodes.has(node) || group.length < 2 || model === "") {
        continue;
      }

      group.sort((left, right) => left.ordinal - right.ordinal);
      if (!group.every((row, index) => (
        row.complete === true && row.model === model && row.ordinal === index + 1
      ))) {
        continue;
      }

      const [first, ...more] = group.map(row => row.id);
      matches.push({ first, more });
    }
    return matches;
  }

  window.EffortMatch = { pairs };
})();
