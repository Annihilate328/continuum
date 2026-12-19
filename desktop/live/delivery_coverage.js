(function () {
  "use strict";

  function inspect(files, checks) {
    const paths = new Map();

    function coverageFor(path) {
      if (!paths.has(path)) {
        paths.set(path, { file: null, check: null, fileCount: 0, checkCount: 0 });
      }
      return paths.get(path);
    }

    for (const file of files) {
      const coverage = coverageFor(file.path);
      coverage.file = file;
      coverage.fileCount += 1;
    }

    for (const check of checks) {
      const coverage = coverageFor(check.path);
      coverage.check = check;
      coverage.checkCount += 1;
    }

    const rows = [];
    for (const [path, { file, check, fileCount, checkCount }] of paths) {
      const branch = checkCount === 1 ? check.branch : null;
      let state;
      if (fileCount > 1 || checkCount > 1) {
        state = "duplicate";
      } else if (file === null) {
        state = "absent";
      } else if (check === null) {
        state = "unchecked";
      } else if (file.after === check.sha256 && file.after.length === 64 && !/[^0-9a-f]/.test(file.after)) {
        state = "verified";
      } else {
        state = "mismatch";
      }
      rows.push({ path, branch, state });
    }
    return rows;
  }

  window.DeliveryCoverage = { inspect };
})();
