(function () {
  'use strict';

  window.WorkRank = {
    of(stage) {
      switch (stage) {
        case 'starting':
        case 'running':
        case 'active':
        case 'issued':
        case 'queued':
        case 'inqueue':
          return 0;
        case 'blocked':
        case 'unknown':
        case 'failed':
        case 'waiting':
        case 'pending':
        case 'confirm':
        case 'decision':
        case 'revise':
        case 'rejected':
          return 1;
        default:
          return 2;
      }
    },
  };
})();
