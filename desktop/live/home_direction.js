(function () {
  'use strict';

  const priorities = ['permission', 'blocked', 'decision', 'running'];

  function pick(entries, pinned) {
    if (pinned !== '' && entries.some((entry) => entry.id === pinned)) {
      return pinned;
    }

    const active = entries.filter((entry) => !entry.ended);
    for (const flag of priorities) {
      const match = active.find((entry) => entry[flag]);
      if (match) {
        return match.id;
      }
    }

    return active[0]?.id ?? entries[0]?.id ?? '';
  }

  window.HomeDirection = { pick };
})();
