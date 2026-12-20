(function () {
  "use strict";

  function describe(candidates) {
    if (candidates.length === 0) {
      return "none";
    }
    if (candidates.length === 1) {
      return "only";
    }

    const winner = candidates[0];
    const isEarlierPeer = (candidate) =>
      candidate.seq < winner.seq && candidate.effective === winner.effective;

    if (winner.project_busy === false && candidates.some((candidate) =>
      isEarlierPeer(candidate) &&
      candidate.project_id !== winner.project_id &&
      candidate.project_busy === true
    )) {
      return "project";
    }
    if (winner.parent_busy === false && candidates.some((candidate) =>
      isEarlierPeer(candidate) &&
      candidate.project_id === winner.project_id &&
      candidate.parent !== winner.parent &&
      candidate.parent_busy === true
    )) {
      return "parent";
    }
    if (winner.effective > winner.level) {
      return "aged";
    }
    if (candidates.some((candidate) =>
      candidate.seq < winner.seq && candidate.effective < winner.effective
    )) {
      return "priority";
    }
    return "order";
  }

  window.ShareReason = { describe };
})();
