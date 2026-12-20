(function () {
  "use strict";

  const firstUseChecks = ["portable", "intake", "entry", "incremental", "results", "journey"];
  const validName = /^[A-Za-z][A-Za-z0-9_]{0,63}$/;

  function readNames(values) {
    if (!Array.isArray(values) || values.length > 64) {
      return null;
    }

    const names = new Set();
    for (let index = 0; index < values.length; index += 1) {
      if (!Object.prototype.hasOwnProperty.call(values, index)) {
        return null;
      }

      const name = values[index];
      if (typeof name !== "string" || !validName.test(name) || names.has(name)) {
        return null;
      }
      names.add(name);
    }
    return names;
  }

  function classify(required, passed) {
    const requiredNames = readNames(required);
    const passedNames = readNames(passed);
    if (requiredNames === null || passedNames === null) {
      return "invalid";
    }
    for (const name of passedNames) {
      if (!requiredNames.has(name)) {
        return "invalid";
      }
    }

    if (!firstUseChecks.every((name) => requiredNames.has(name))) {
      return "incomplete";
    }
    return firstUseChecks.every((name) => passedNames.has(name)) ? "passed" : "pending";
  }

  window.JourneyGate = { classify };
}());
