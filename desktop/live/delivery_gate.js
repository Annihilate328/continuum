(function () {
  'use strict';

  function inspect(keys, snapshot) {
    const { phase, verdicts, events, delivery } = snapshot;
    let returns = 0;
    let reviews = 0;
    let latestReturn = 0;
    let latestReview = 0;

    for (const { id, kind } of events) {
      if (kind === 'flow.return') {
        returns += 1;
        latestReturn = id;
      } else if (kind === 'flow.reviewed') {
        reviews += 1;
        latestReview = id;
      }
    }

    const passed = keys.length > 0 && latestReview > latestReturn && keys.every(
      (key) => Object.prototype.hasOwnProperty.call(verdicts, key) && verdicts[key] === 'pass',
    );
    const delivered = passed && phase === 'accepted' && events.some(
      ({ id, kind }) => kind === 'goal.delivered' && id === delivery && id > latestReview,
    );

    return { passed, delivered, receipt: delivered ? delivery : null, returns, reviews };
  }

  window.DeliveryGate = { inspect };
})();
