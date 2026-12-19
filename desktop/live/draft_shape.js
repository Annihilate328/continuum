(function () {
  "use strict";

  const rootFields = ["version", "goal", "name", "start", "rows"];
  const rowFields = ["key", "title", "role", "days", "priority", "depends"];

  function hasFields(value, required, optional) {
    if (value === null || typeof value !== "object" || Array.isArray(value) ||
        Object.getPrototypeOf(value) !== Object.prototype) {
      return false;
    }

    const fields = Reflect.ownKeys(value);
    return required.every((field) => fields.includes(field)) &&
      fields.every((field) => required.includes(field) || field === optional);
  }

  function isText(value, limit) {
    return typeof value === "string" && value.length <= limit && value.trim().length > 0;
  }

  function read(value) {
    if (!hasFields(value, rootFields)) {
      return null;
    }

    const { version, goal, name, start, rows } = value;
    if (version !== 1 || !isText(goal, 3200) || !isText(name, 80) ||
        typeof start !== "string" || (start !== "" && !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(start)) ||
        !Array.isArray(rows) || rows.length < 1 || rows.length > 12) {
      return null;
    }

    const seen = new Set();
    const resultRows = [];
    for (const row of rows) {
      if (!hasFields(row, rowFields, "existing")) {
        return null;
      }

      const { key, title, role, days, priority, depends } = row;
      if (typeof key !== "string" || !/^s[1-9][0-9]?$/.test(key) || seen.has(key) ||
          !isText(title, 80) || !isText(role, 30) ||
          !Number.isInteger(days) || days < 1 || days > 90 ||
          !["P0", "P1", "P2"].includes(priority) || !Array.isArray(depends)) {
        return null;
      }

      const dependencies = new Set();
      for (const dependency of depends) {
        if (!seen.has(dependency) || dependencies.has(dependency)) {
          return null;
        }
        dependencies.add(dependency);
      }

      const resultRow = { key, title, role, days, priority, depends: [...dependencies] };
      if (Object.hasOwn(row, "existing")) {
        const existing = row.existing;
        if (!isText(existing, 80)) {
          return null;
        }
        resultRow.existing = existing;
      }

      seen.add(key);
      resultRows.push(resultRow);
    }

    return { version, goal, name, start, rows: resultRows };
  }

  window.DraftShape = { read };
})();
