(function () {
  "use strict";

  function read({ online, closed, state, remaining = null, expires = null, now }) {
    if (closed) {
      return { mode: "closed", seconds: 0 };
    }

    if ((expires !== null && now >= expires) || remaining === 0) {
      return { mode: "expired", seconds: 0 };
    }

    if (!online || remaining === null || expires === null ||
        (state !== "waiting" && state !== "presenting")) {
      return { mode: "unknown", seconds: 0 };
    }

    const seconds = Math.min(Math.floor((expires - now) / 1000), remaining);
    if (seconds < 1) {
      return { mode: "expired", seconds: 0 };
    }

    return { mode: state, seconds };
  }

  window.ResponseGate = { read };
})();
