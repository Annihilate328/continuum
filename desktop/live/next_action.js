(function () {
  "use strict";

  function suggest(signal, modes, matched) {
    if (!Array.isArray(modes)) return "";

    let preferred = "record";
    if (signal === "write" && matched === true) {
      preferred = "dev";
    } else if (signal === "read") {
      preferred = "one";
    } else if (signal === "plan") {
      preferred = "plan";
    }

    let recordAvailable = false;
    for (const key of Object.getOwnPropertyNames(modes)) {
      // Array indices are canonical decimal strings below 2**32 - 1.
      if (!/^(?:0|[1-9][0-9]{0,9})$/.test(key)) continue;
      if (key.length === 10 && key > "4294967294") continue;

      const entry = Object.getOwnPropertyDescriptor(modes, key);
      // Read stored values without invoking getters on the input.
      if (!entry || !Object.hasOwn(entry, "value")) continue;
      if (entry.value === preferred) return preferred;
      if (entry.value === "record") recordAvailable = true;
    }

    return recordAvailable ? "record" : "";
  }

  window.NextAction = { suggest };
}());
