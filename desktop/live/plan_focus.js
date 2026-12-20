(function () {
  'use strict';

  function order(groups, project, series) {
    const active = [];
    const unfinished = [];
    const finished = [];
    let selected;
    let matches = 0;

    for (let index = groups.length - 1; index >= 0; index -= 1) {
      const group = groups[index];
      if (project && group.p !== project) {
        continue;
      }
      if (series && group.series === series) {
        selected = group;
        matches += 1;
      }

      if (group.active) {
        active.push(group);
      } else if (group.unfinished) {
        unfinished.push(group);
      } else {
        finished.push(group);
      }
    }

    const ordered = active.concat(unfinished, finished);
    if (matches === 1) {
      ordered.splice(ordered.indexOf(selected), 1);
      ordered.unshift(selected);
    }
    return ordered;
  }

  window.PlanFocus = { order };
}());
