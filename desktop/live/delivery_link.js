(function () {
  "use strict";

  function resolve(receipt, rows) {
    let review = null;
    for (const row of rows) {
      if (
        row.kind !== "review" ||
        row.project !== receipt.project ||
        row.workflow !== receipt.workflow ||
        row.id <= receipt.id ||
        row.ref !== receipt.id ||
        row.sha256 !== receipt.sha256 ||
        row.task === ""
      ) {
        continue;
      }
      if (review !== null) {
        return { review: null, version: null, ambiguous: true };
      }
      review = row;
    }

    if (review === null) {
      return { review: null, version: null, ambiguous: false };
    }

    let version = null;
    for (const row of rows) {
      if (
        row.kind !== "version" ||
        row.project !== review.project ||
        row.workflow !== review.workflow ||
        row.task !== review.task ||
        row.id <= review.id ||
        row.ref !== review.id
      ) {
        continue;
      }
      if (version !== null) {
        return { review: review.id, version: null, ambiguous: true };
      }
      version = row.id;
    }

    return { review: review.id, version, ambiguous: false };
  }

  window.DeliveryLink = { resolve };
})();
