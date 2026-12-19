(function () {
  "use strict";

  const workIds = ["home", "projects", "plan", "tasks"];
  const followUpIds = ["agents", "approvals", "watch", "usage"];
  const maintenanceIds = ["memory", "quality", "local"];
  const knownIds = new Set([...workIds, ...followUpIds, ...maintenanceIds]);

  function build(pages, selected) {
    const visibleIds = new Set(pages);
    const visibleItems = (ids) => ids.filter((id) => visibleIds.has(id));
    const extraIds = [...visibleIds].filter((id) => !knownIds.has(id));

    return [
      { title: "工作", items: visibleItems(workIds) },
      { title: "跟进", items: visibleItems(followUpIds) },
      { title: "资料与维护", items: [...visibleItems(maintenanceIds), ...extraIds] },
    ]
      .filter(({ items }) => items.length > 0)
      .map(({ title, items }) => ({ title, items, active: items.includes(selected) }));
  }

  window.NavSections = { build };
})();
