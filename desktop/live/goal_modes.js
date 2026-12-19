(function () {
  'use strict';

  function describe(v) {
    const canRead = v.read && !v.blocked;
    const canDevelop = v.dev && !v.blocked;
    const available = ['record', 'plan'];

    if (canRead) {
      available.push('one', 'team');
    }
    if (canDevelop) {
      available.push('dev');
    }

    let preferred = 'record';
    if (v.hasGoal && !v.assessment && v.matched && canDevelop) {
      preferred = 'dev';
    } else if (v.hasGoal && canRead) {
      preferred = 'one';
    }

    return { available, preferred };
  }

  window.GoalModes = { describe };
})();
