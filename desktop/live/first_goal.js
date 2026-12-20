(function () {
  "use strict";

  function prepare(value) {
    if (typeof value !== "string") {
      return null;
    }

    const goal = value.trim();
    if (goal.length === 0 || goal.length > 1200 || goal.includes("\0")) {
      return null;
    }

    const compact = goal.replace(/\s+/gu, " ");
    let codePoints = 0;
    let titleEnd = 0;
    for (const character of compact) {
      if (codePoints === 56 || titleEnd + character.length > 80) {
        break;
      }
      codePoints += 1;
      titleEnd += character.length;
    }

    return { title: compact.slice(0, titleEnd), goal };
  }

  window.FirstGoal = { prepare };
})();
