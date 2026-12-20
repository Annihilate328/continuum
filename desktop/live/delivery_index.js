(function () {
  "use strict";

  function group(rows, project) {
    const projects = new Map();
    const groups = [];

    for (const { p, t, version, source, event } of rows) {
      if (project !== "" && p !== project) {
        continue;
      }

      let tasks = projects.get(p);
      if (tasks === undefined) {
        tasks = new Map();
        projects.set(p, tasks);
      }

      let versions = tasks.get(t);
      if (versions === undefined) {
        versions = new Map();
        tasks.set(t, versions);
      }

      let delivery = versions.get(version);
      if (delivery === undefined) {
        delivery = { p, t, version, sources: new Set(), events: new Set() };
        versions.set(version, delivery);
        groups.push(delivery);
      }

      delivery.sources.add(source);
      delivery.events.add(event);
    }

    return groups
      .map(({ p, t, version, sources, events }) => ({
        p,
        t,
        version,
        sources: Array.from(sources),
        events: Array.from(events).sort((a, b) => b - a),
      }))
      .sort((a, b) => b.events[0] - a.events[0]);
  }

  window.DeliveryIndex = { group };
}());
