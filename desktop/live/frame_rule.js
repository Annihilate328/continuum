(function () {
  "use strict";

  function isVersion(value) {
    return typeof value === "string" && value.length === 32 && /^[0-9a-f]{32}$/.test(value);
  }

  function accept(type, known, base, version) {
    switch (type) {
      case "full":
        return known === null && base === null && isVersion(version);
      case "same":
        return isVersion(known) && base === null && version === known;
      case "change":
        return isVersion(known) && base === known && isVersion(version) && version !== known;
      default:
        return false;
    }
  }

  window.FrameRule = { accept };
})();
