(function () {
  'use strict';

  function countRegisteredIds(registered) {
    const counts = new Map();

    if (Array.isArray(registered)) {
      for (const id of registered) {
        if (typeof id === 'string' && id !== '' && id === id.trim()) {
          counts.set(id, (counts.get(id) || 0) + 1);
        }
      }
    }

    return counts;
  }

  function select(registered, prior, initial, preferred) {
    const counts = countRegisteredIds(registered);

    if (prior !== '') {
      return counts.get(prior) === 1 ? prior : '';
    }
    if (initial !== '') {
      return counts.get(initial) === 1 ? initial : '';
    }
    if (counts.get(preferred) === 1) {
      return preferred;
    }

    for (const [id, count] of counts) {
      if (count === 1) {
        return id;
      }
    }
    return '';
  }

  function matches(registered, selected, visible, preview) {
    return selected === visible && selected === preview &&
      countRegisteredIds(registered).get(selected) === 1;
  }

  window.TargetGuard = { select, matches };
})();
