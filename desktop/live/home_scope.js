(function () {
  "use strict";

  function compact(route, names) {
    if (route !== "home" || !Array.isArray(names)) {
      return false;
    }

    return names.length === 0 || (
      names.length === 1 &&
      Object.prototype.hasOwnProperty.call(names, 0) &&
      names[0] === "p"
    );
  }

  window.HomeScope = { compact };
})();
