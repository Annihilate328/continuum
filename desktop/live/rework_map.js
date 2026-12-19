(function () {
  "use strict";

  function trace(rows, targets) {
    const redoKeys = new Set(targets);
    let previousSize;
    do {
      previousSize = redoKeys.size;
      for (const { key, depends } of rows) {
        if (depends.some((dependency) => redoKeys.has(dependency))) {
          redoKeys.add(key);
        }
      }
    } while (redoKeys.size !== previousSize);

    const rowsByKey = new Map(rows.map((row) => [row.key, row]));
    const redo = [];
    const keep = [];
    const files = [];
    const handoffs = [];

    for (const row of rows) {
      if (!redoKeys.has(row.key)) {
        keep.push(row.key);
        continue;
      }

      redo.push(row.key);
      for (const file of row.files) {
        files.push(file);
      }
      for (const from of row.depends) {
        if (!redoKeys.has(from)) {
          handoffs.push({ from, to: row.key, files: rowsByKey.get(from).files.slice() });
        }
      }
    }

    return { redo, keep, files, handoffs };
  }

  window.ReworkMap = { trace };
})();
